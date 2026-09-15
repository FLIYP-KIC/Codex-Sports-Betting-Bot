from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from urllib.request import Request
from uuid import UUID

import pytest

from mlb_betting_bot.clients.provider_http import ProviderResponse
from mlb_betting_bot.clients.sportradar_nfl import SportradarNFLClient
from nfl_betting_bot.identity import normalize_identity
from nfl_betting_bot.sportradar_inactives import (
    NFLInactiveContractError,
    build_sportradar_event_mappings,
    build_sportradar_inactive_context,
    plan_sportradar_inactive_capture,
    run_sportradar_inactive_cycle,
)


KICKOFF = datetime(2026, 9, 13, 20, 25, tzinfo=timezone.utc)
CAPTURED = KICKOFF - timedelta(minutes=75)
GAME_ID = "11111111-2222-4333-8444-555555555555"
HOME_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
AWAY_ID = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
EVENT = {
    "id": "11111111-1111-4111-8111-111111111111",
    "provider": "nflverse",
    "provider_event_id": "2026_01_SEA_LA",
    "canonical_key": "nfl:nflverse:2026_01_SEA_LA",
    "scheduled_start": KICKOFF,
    "home_participant_key": "nfl:team:LA",
    "away_participant_key": "nfl:team:SEA",
    "venue_key": "LAX01",
}


def _player_id(side: int, number: int) -> str:
    return str(UUID(int=side * 100 + number + 1))


def _players(side: int, prefix: str) -> list[dict[str, object]]:
    return [
        {
            "id": _player_id(side, number),
            "name": f"{prefix} Player {number}",
            "position": "QB" if number == 0 else "WR",
            **({"status": "deactivated"} if number == 0 else {}),
        }
        for number in range(45)
    ]


def _schedule_payload() -> dict[str, object]:
    return {
        "week": {
            "sequence": 1,
            "games": [
                {
                    "id": GAME_ID,
                    "scheduled": KICKOFF.isoformat(),
                    "status": "scheduled",
                    "home": {"id": HOME_ID, "alias": "LA"},
                    "away": {"id": AWAY_ID, "alias": "SEA"},
                }
            ],
        }
    }


def _roster_payload() -> dict[str, object]:
    return {
        "id": GAME_ID,
        "scheduled": KICKOFF.isoformat(),
        "status": "scheduled",
        "home": {"id": HOME_ID, "alias": "LA", "players": _players(1, "Home")},
        "away": {"id": AWAY_ID, "alias": "SEA", "players": _players(2, "Away")},
    }


def test_client_uses_reviewed_production_endpoint_and_header_only_key() -> None:
    requests: list[Request] = []

    def transport(request: Request, _timeout: float) -> ProviderResponse:
        requests.append(request)
        return ProviderResponse(payload=_schedule_payload(), headers={})

    client = SportradarNFLClient("private-key-value", transport=transport)
    client.fetch_weekly_schedule(season=2026, season_type="reg", week=1)

    assert len(requests) == 1
    assert requests[0].full_url.endswith("/games/2026/REG/1/schedule.json")
    assert "private-key-value" not in requests[0].full_url
    assert requests[0].get_header("X-api-key") == "private-key-value"
    assert "private-key-value" not in repr(client)


@pytest.mark.parametrize(
    "base_url",
    [
        "https://api.sportradar.com/nfl/official/trial/v7/en",
        "https://example.com/nfl/official/production/v7/en",
        "https://api.sportradar.com/nfl/official/production/v7/en?api_key=secret",
    ],
)
def test_client_rejects_unreviewed_or_nonproduction_endpoint(base_url: str) -> None:
    with pytest.raises(ValueError, match="reviewed production"):
        SportradarNFLClient("private-key-value", base_url=base_url)


def test_weekly_mapping_and_t75_plan_are_exact() -> None:
    mappings, blockers = build_sportradar_event_mappings(
        _schedule_payload(), [EVENT], observed_at=KICKOFF - timedelta(days=6)
    )

    assert blockers == ()
    assert len(mappings) == 1
    assert mappings[0]["provider_id"] == GAME_ID
    plan = plan_sportradar_inactive_capture([EVENT], mappings)
    assert plan.blockers == ()
    assert plan.jobs[0].dispatch_at == CAPTURED
    assert plan.jobs[0].expires_at == KICKOFF - timedelta(minutes=45)


def test_roster_normalization_requires_complete_pregame_lists_for_both_teams() -> None:
    payload = build_sportradar_inactive_context(
        EVENT, roster_payload=_roster_payload(), fetched_at=CAPTURED
    )

    assert payload["inactive_counts"] == {"home": 1, "away": 1}
    assert len(payload["records"]) == 2
    assert {record["team"]["provider_id"] for record in payload["records"]} == {
        "LA",
        "SEA",
    }
    assert all(record["facts"]["is_active"] is False for record in payload["records"])
    assert all(
        record["facts"]["publication_time_semantics"] == "local_capture_is_first_known_time"
        for record in payload["records"]
    )


def test_roster_normalization_fails_closed_on_partial_or_postkickoff_data() -> None:
    partial = _roster_payload()
    partial["home"]["players"] = partial["home"]["players"][:44]
    with pytest.raises(NFLInactiveContractError, match="complete game roster"):
        build_sportradar_inactive_context(EVENT, roster_payload=partial, fetched_at=CAPTURED)

    no_away_inactives = _roster_payload()
    for player in no_away_inactives["away"]["players"]:
        player.pop("status", None)
    with pytest.raises(NFLInactiveContractError, match="inactive declaration"):
        build_sportradar_inactive_context(
            EVENT, roster_payload=no_away_inactives, fetched_at=CAPTURED
        )

    with pytest.raises(NFLInactiveContractError, match="before kickoff"):
        build_sportradar_inactive_context(
            EVENT, roster_payload=_roster_payload(), fetched_at=KICKOFF
        )


class _Store:
    def __init__(self) -> None:
        self.events = [EVENT]
        self.mappings: list[dict[str, object]] = []
        self.runs: dict[str, dict[str, object]] = {}
        self.raw_payloads: list[dict[str, object]] = []
        self.snapshots: list[dict[str, object]] = []
        self.quarantine: list[dict[str, object]] = []
        self.quota_categories: list[str] = []
        self.unmatched_names: set[str] = set()

    def fetch_canonical_sports_events(self, **kwargs):
        return [
            event
            for event in self.events
            if kwargs["start_at"] <= event["scheduled_start"] <= kwargs["end_at"]
        ]

    def fetch_sports_provider_event_mappings(self, **kwargs):
        return [
            mapping
            for mapping in self.mappings
            if mapping["provider"] == kwargs["provider"]
            and mapping["canonical_key"] in kwargs["canonical_keys"]
        ]

    def fetch_sports_provider_identity_mappings(self, **kwargs):
        if kwargs["entity_type"] == "event":
            return [
                mapping
                for mapping in self.mappings
                if mapping["provider"] == kwargs["provider"]
                and mapping["provider_id"] == kwargs["provider_id"]
            ]
        if kwargs["provider"] == "nflverse_name":
            if kwargs["provider_id"] in self.unmatched_names:
                return []
            names = {
                normalize_identity("Home Player 0"): "nfl:player:00-0000001",
                normalize_identity("Away Player 0"): "nfl:player:00-0000002",
            }
            canonical_key = names.get(kwargs["provider_id"])
            if canonical_key:
                return [{"canonical_key": canonical_key, "mapping_status": "matched"}]
        return []

    def upsert_sports_provider_identity_mappings(self, records):
        incoming = list(records)
        self.mappings.extend(incoming)
        return len(incoming)

    def fetch_nfl_context_identity_overrides(self, **_kwargs):
        return []

    def save_raw_payload(self, provider, endpoint, params, payload):
        self.raw_payloads.append(
            {"provider": provider, "endpoint": endpoint, "params": params, "payload": payload}
        )
        return len(self.raw_payloads)

    def claim_provider_requests(self, **kwargs):
        self.quota_categories.append(kwargs["category"])
        return {"allowed": True}

    def claim_scheduled_run(self, **kwargs):
        if kwargs["run_key"] in self.runs:
            return None
        run = {
            "id": str(len(self.runs) + 1),
            "attempt": 1,
            "status": "running",
            "run_key": kwargs["run_key"],
        }
        self.runs[kwargs["run_key"]] = run
        return run

    def finish_scheduled_run(self, run_id, **kwargs):
        run = next(run for run in self.runs.values() if run["id"] == run_id)
        run.update(kwargs)

    def insert_nfl_context_snapshots(self, records):
        incoming = list(records)
        self.snapshots.extend(incoming)
        return len(incoming)

    def insert_nfl_context_ingest_quarantine(self, records):
        incoming = list(records)
        self.quarantine.extend(incoming)
        return len(incoming)


def test_cycle_maps_week_and_persists_one_complete_t75_capture() -> None:
    store = _Store()
    paths: list[str] = []

    def transport(request: Request, _timeout: float) -> ProviderResponse:
        paths.append(request.full_url)
        payload = _schedule_payload() if "schedule.json" in request.full_url else _roster_payload()
        return ProviderResponse(payload=copy.deepcopy(payload), headers={})

    report = run_sportradar_inactive_cycle(
        store=store,
        client=SportradarNFLClient("private-key-value", transport=transport),
        canonical_events=[EVENT],
        season=2026,
        season_type="REG",
        week=1,
        as_of=CAPTURED,
        daily_request_budget=20,
        recovery_reserve=1,
    )

    assert report["status"] == "ok"
    assert report["provider_requests_made"] == 2
    assert report["paid_credits_used"] == 0
    assert report["executed"][0]["inactive_counts"] == {"home": 1, "away": 1}
    assert store.quota_categories == ["nfl_schedule", "nfl_inactives"]
    assert len(paths) == 2
    assert len(store.raw_payloads) == 2
    assert len(store.snapshots) == 2
    assert store.quarantine == []


def test_cycle_retains_raw_roster_but_accepts_no_partial_identity_set() -> None:
    store = _Store()
    store.unmatched_names.add(normalize_identity("Away Player 0"))

    def transport(request: Request, _timeout: float) -> ProviderResponse:
        payload = _schedule_payload() if "schedule.json" in request.full_url else _roster_payload()
        return ProviderResponse(payload=copy.deepcopy(payload), headers={})

    report = run_sportradar_inactive_cycle(
        store=store,
        client=SportradarNFLClient("private-key-value", transport=transport),
        canonical_events=[EVENT],
        season=2026,
        season_type="REG",
        week=1,
        as_of=CAPTURED,
        daily_request_budget=20,
        recovery_reserve=1,
    )

    assert report["status"] == "error"
    assert report["errors"][0]["reason_code"] == "NFLInactiveContractError"
    assert len(store.raw_payloads) == 2
    assert store.snapshots == []
    assert store.quarantine == []
