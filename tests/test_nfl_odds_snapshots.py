from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from mlb_betting_bot.odds import OddsAPIResponse
from nfl_betting_bot.odds_snapshots import (
    NFLProviderSchemaDriftError,
    estimate_nfl_historical_snapshot_credits,
    estimate_nfl_snapshot_credits,
    ingest_nfl_odds_snapshot,
)
from sports_betting_core.domain import SnapshotRole


FIXTURES = Path(__file__).parent / "fixtures" / "the_odds_api"


def _fixture(name: str) -> object:
    return json.loads((FIXTURES / name).read_text())


class _Store:
    def __init__(self) -> None:
        self.raw_payloads: list[dict] = []
        self.quotes: list[dict] = []
        self.quarantine: list[dict] = []
        self.mappings: dict[tuple[str, str], list[dict]] = {
            ("player", "joshallen"): [
                {
                    "canonical_key": "nfl:player:00-0034857",
                    "mapping_status": "matched",
                    "evidence": {"source": "nflverse"},
                }
            ]
        }
        self.events = [
            {
                "id": "11111111-1111-1111-1111-111111111111",
                "provider": "nflverse",
                "provider_event_id": "2026_01_SEA_LA",
                "canonical_key": "nfl:nflverse:2026_01_SEA_LA",
                "scheduled_start": datetime(2026, 9, 10, 0, 20, tzinfo=timezone.utc),
                "home_participant_key": "nfl:team:LA",
                "away_participant_key": "nfl:team:SEA",
            },
            {
                "id": "22222222-2222-2222-2222-222222222222",
                "provider": "nflverse",
                "provider_event_id": "2026_04_NE_BUF",
                "canonical_key": "nfl:nflverse:2026_04_NE_BUF",
                "scheduled_start": datetime(2026, 10, 4, 17, 0, tzinfo=timezone.utc),
                "home_participant_key": "nfl:team:BUF",
                "away_participant_key": "nfl:team:NE",
            },
        ]

    def save_raw_payload(self, provider, endpoint, params, payload):
        self.raw_payloads.append(
            {"provider": provider, "endpoint": endpoint, "params": params, "payload": payload}
        )
        return len(self.raw_payloads)

    def fetch_canonical_sports_events(self, **kwargs):
        return [
            event
            for event in self.events
            if kwargs["start_at"] <= event["scheduled_start"] <= kwargs["end_at"]
        ]

    def fetch_sports_provider_identity_mappings(self, **kwargs):
        return self.mappings.get((kwargs["entity_type"], kwargs["provider_id"]), [])

    def upsert_sports_provider_identity_mappings(self, records):
        for record in records:
            key = (record["entity_type"], record["provider_id"])
            self.mappings[key] = [
                {
                    "canonical_key": record["canonical_key"],
                    "mapping_status": record["mapping_status"],
                    "evidence": record["evidence"],
                }
            ]
        return len(records)

    def insert_sports_market_quotes(self, records):
        inserted = 0
        identities = {_quote_identity(record) for record in self.quotes}
        for record in records:
            identity = _quote_identity(record)
            if identity not in identities:
                self.quotes.append(record)
                identities.add(identity)
                inserted += 1
        return inserted

    def insert_sports_market_ingest_quarantine(self, records):
        incoming = list(records)
        self.quarantine.extend(incoming)
        return len(incoming)


def _quote_identity(record: dict) -> tuple:
    return (
        record["sport_key"],
        record["provider"],
        record["provider_event_id"],
        record["bookmaker"],
        record["market_key"],
        record["period_key"],
        record["participant_key"],
        record["selection_key"],
        record["line"],
        record["american_odds"],
        record["snapshot_role"],
        record["observed_at"],
    )


def _response(name: str, received_at: datetime) -> OddsAPIResponse:
    payload = _fixture(name)
    events = payload if isinstance(payload, list) else [payload]
    return OddsAPIResponse(
        events=events,
        usage={"requests_last": 3, "requests_used": 30, "requests_remaining": 470},
        received_at=received_at,
    )


def _response_with_updates(name: str, captured_at: datetime) -> OddsAPIResponse:
    payload = _fixture(name)
    events = payload if isinstance(payload, list) else [payload]
    updated_at = (captured_at - timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
    for event in events:
        for bookmaker in event["bookmakers"]:
            if "last_update" in bookmaker:
                bookmaker["last_update"] = updated_at
            for market in bookmaker["markets"]:
                market["last_update"] = updated_at
    return OddsAPIResponse(events=events, usage={"requests_last": 3}, received_at=captured_at)


def _ingest(
    response: OddsAPIResponse,
    store: _Store,
    role: SnapshotRole,
    *,
    captured_at: datetime | None = None,
    event_specific: bool = False,
    allowed_canonical_event_ids: tuple[str, ...] | None = None,
):
    endpoint = (
        "/v4/sports/americanfootball_nfl/events/fixture-event/odds"
        if event_specific
        else "/v4/sports/americanfootball_nfl/odds"
    )
    return ingest_nfl_odds_snapshot(
        response,
        store=store,
        snapshot_role=role,
        endpoint=endpoint,
        request_params={"regions": "us", "markets": "h2h,spreads,totals"},
        credit_request_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        credit_cost=3,
        provider_snapshot_at=captured_at,
        allowed_canonical_event_ids=allowed_canonical_event_ids,
    )


def test_credit_estimate_is_dry_and_conservative_for_all_snapshot_roles() -> None:
    estimate = estimate_nfl_snapshot_credits(
        event_count=16,
        kickoff_clusters=4,
        player_prop_markets=("player_pass_yds", "player_rush_yds"),
    )

    assert estimate.dry_run is True
    assert len(estimate.snapshot_roles) == 7
    assert estimate.featured_requests == 28
    assert estimate.featured_credits == 84
    assert estimate.player_prop_requests == 112
    assert estimate.player_prop_credits == 224
    assert estimate.total_credit_ceiling == 308
    assert estimate.worst_case_featured_credits == 336
    assert estimate.request_cost_multiplier == 1
    assert estimate.source_mode == "live"


def test_historical_credit_estimate_applies_documented_ten_x_multiplier() -> None:
    estimate = estimate_nfl_historical_snapshot_credits(
        event_count=272,
        kickoff_clusters=80,
        snapshot_roles=("t24",),
    )

    assert estimate.dry_run is True
    assert estimate.featured_requests == 80
    assert estimate.featured_credits == 2400
    assert estimate.total_credit_ceiling == 2400
    assert estimate.worst_case_featured_credits == 8160
    assert estimate.request_cost_multiplier == 10
    assert estimate.source_mode == "historical"


def test_featured_snapshot_preserves_identity_timestamps_price_and_provenance() -> None:
    captured = datetime(2026, 9, 9, 0, 20, tzinfo=timezone.utc)
    store = _Store()

    result = _ingest(_response("nfl_featured.json", captured), store, SnapshotRole.T24)

    assert result.quotes_inserted == 6
    assert result.quarantined == 0
    quote = next(record for record in store.quotes if record["market_key"] == "spread")
    assert quote["canonical_event_id"] == "11111111-1111-1111-1111-111111111111"
    assert quote["participant_key"] == "nfl:team:LA"
    assert quote["provider_sport_key"] == "americanfootball_nfl"
    assert quote["provider_participant_name"] == "Los Angeles Rams"
    assert quote["provider_market_key"] == "spreads"
    assert quote["provider_selection_name"] == "Los Angeles Rams"
    assert quote["line"] == -2.5
    assert quote["american_odds"] == -110
    assert quote["snapshot_role"] == "t24"
    assert quote["provider_snapshot_at"] == captured
    assert quote["requested_snapshot_at"] == captured
    assert quote["provider_market_updated_at"] == datetime(2026, 9, 9, 0, 17, tzinfo=timezone.utc)
    assert quote["raw_provider_payload_id"] == 1
    assert quote["provider_credit_cost"] == 3
    assert len(quote["raw_outcome_sha256"]) == 64
    assert store.mappings[("event", "odds-event-sea-lar")][0]["mapping_status"] == "matched"


def test_snapshot_quarantines_resolved_event_outside_planned_capture_scope() -> None:
    captured = datetime(2026, 9, 9, 0, 20, tzinfo=timezone.utc)
    store = _Store()

    result = _ingest(
        _response("nfl_featured.json", captured),
        store,
        SnapshotRole.T24,
        allowed_canonical_event_ids=("22222222-2222-2222-2222-222222222222",),
    )

    assert result.quotes_inserted == 0
    assert result.quarantined == 1
    assert store.quarantine[0]["reason_code"] == "outside_capture_scope"
    assert store.quarantine[0]["details"]["canonical_event_id"] == (
        "11111111-1111-1111-1111-111111111111"
    )


def test_same_quote_is_idempotent_per_role_but_retained_across_all_roles() -> None:
    store = _Store()
    kickoff = datetime(2026, 9, 10, 0, 20, tzinfo=timezone.utc)
    captures = {
        SnapshotRole.OPEN: kickoff - timedelta(days=7),
        SnapshotRole.T72: kickoff - timedelta(hours=72),
        SnapshotRole.T24: kickoff - timedelta(hours=24),
        SnapshotRole.T90: kickoff - timedelta(minutes=90),
        SnapshotRole.T30: kickoff - timedelta(minutes=30),
        SnapshotRole.T5: kickoff - timedelta(minutes=5),
        SnapshotRole.CLOSE: kickoff - timedelta(seconds=1),
    }

    for role in SnapshotRole:
        response = _response_with_updates("nfl_featured.json", captures[role])
        assert _ingest(response, store, role).quotes_inserted == 6
    duplicate = _ingest(
        _response_with_updates("nfl_featured.json", captures[SnapshotRole.T24]),
        store,
        SnapshotRole.T24,
    )

    assert len(store.quotes) == 42
    assert {record["snapshot_role"] for record in store.quotes} == {
        "open",
        "t72",
        "t24",
        "t90",
        "t30",
        "t5",
        "close",
    }
    assert duplicate.quotes_inserted == 0
    assert duplicate.duplicate_quotes == 6


def test_player_props_require_and_preserve_canonical_nflverse_identity() -> None:
    captured = datetime(2026, 10, 4, 15, 30, tzinfo=timezone.utc)
    response = _response("nfl_player_props.json", captured)
    store = _Store()

    result = _ingest(response, store, SnapshotRole.T90, event_specific=True)

    assert result.quotes_inserted == 3
    assert {record["market_key"] for record in store.quotes} == {
        "player_pass_yds",
        "player_anytime_td",
    }
    assert {record["participant_key"] for record in store.quotes} == {"nfl:player:00-0034857"}
    assert {record["provider_participant_name"] for record in store.quotes} == {"Josh Allen"}


def test_ambiguous_player_mapping_is_quarantined_without_quote_insertion() -> None:
    captured = datetime(2026, 10, 4, 15, 30, tzinfo=timezone.utc)
    store = _Store()
    store.mappings[("player", "joshallen")] = [
        {"canonical_key": "nfl:player:one", "mapping_status": "ambiguous"},
        {"canonical_key": "nfl:player:two", "mapping_status": "ambiguous"},
    ]

    result = _ingest(
        _response("nfl_player_props.json", captured),
        store,
        SnapshotRole.T90,
        event_specific=True,
    )

    assert result.quotes_inserted == 0
    assert result.quarantined == 3
    assert {record["reason_code"] for record in store.quarantine} == {"ambiguous_player"}


def test_ambiguous_event_mapping_is_quarantined() -> None:
    captured = datetime(2026, 9, 9, 0, 20, tzinfo=timezone.utc)
    store = _Store()
    store.events.append({**store.events[0], "id": "33333333-3333-3333-3333-333333333333"})

    result = _ingest(_response("nfl_featured.json", captured), store, SnapshotRole.T24)

    assert result.quotes_inserted == 0
    assert result.quarantined == 1
    assert store.quarantine[0]["reason_code"] == "ambiguous_event"


def test_post_kickoff_capture_is_rejected_and_audited() -> None:
    captured = datetime(2026, 9, 10, 0, 20, tzinfo=timezone.utc)
    store = _Store()

    result = _ingest(_response("nfl_featured.json", captured), store, SnapshotRole.CLOSE)

    assert result.quotes_inserted == 0
    assert result.quarantined == 1
    assert store.quarantine[0]["reason_code"] == "post_kickoff"
    assert len(store.raw_payloads) == 1


def test_delayed_fixed_role_is_quarantined_instead_of_relabeled() -> None:
    captured = datetime(2026, 9, 9, 0, 21, tzinfo=timezone.utc)
    store = _Store()

    result = _ingest(_response("nfl_featured.json", captured), store, SnapshotRole.T24)

    assert result.quotes_inserted == 0
    assert result.quarantined == 1
    assert store.quarantine[0]["reason_code"] == "missed_snapshot_cutoff"
    assert store.quarantine[0]["requested_snapshot_at"] == datetime(
        2026, 9, 9, 0, 20, tzinfo=timezone.utc
    )


def test_future_provider_update_is_quarantined_without_quote_insertion() -> None:
    captured = datetime(2026, 9, 9, 0, 20, tzinfo=timezone.utc)
    payload = _fixture("nfl_featured.json")
    payload[0]["bookmakers"][0]["last_update"] = "2026-09-09T00:21:00Z"
    store = _Store()

    result = _ingest(
        OddsAPIResponse(events=payload, usage={}, received_at=captured),
        store,
        SnapshotRole.T24,
    )

    assert result.quotes_inserted == 0
    assert result.quarantined == 6
    assert {record["reason_code"] for record in store.quarantine} == {"future_provider_timestamp"}


def test_wrong_provider_sport_fails_schema_contract_before_any_write() -> None:
    captured = datetime(2026, 9, 9, 0, 20, tzinfo=timezone.utc)
    payload = _fixture("nfl_featured.json")
    payload[0]["sport_key"] = "basketball_nba"
    store = _Store()

    with pytest.raises(NFLProviderSchemaDriftError, match="sport_key"):
        _ingest(
            OddsAPIResponse(events=payload, usage={}, received_at=captured),
            store,
            SnapshotRole.T24,
        )

    assert store.raw_payloads == []


def test_schema_drift_is_rejected_before_any_write() -> None:
    captured = datetime(2026, 9, 9, 0, 20, tzinfo=timezone.utc)
    payload = _fixture("nfl_featured.json")
    payload[0]["bookmakers"][0]["markets"][0].pop("outcomes")
    store = _Store()

    with pytest.raises(NFLProviderSchemaDriftError, match="outcomes"):
        _ingest(
            OddsAPIResponse(events=payload, usage={}, received_at=captured),
            store,
            SnapshotRole.T24,
        )

    assert store.raw_payloads == []
    assert store.quotes == []
    assert store.quarantine == []


def test_request_provenance_rejects_credentials_before_any_write() -> None:
    captured = datetime(2026, 9, 9, 0, 20, tzinfo=timezone.utc)
    store = _Store()

    with pytest.raises(ValueError, match="must not contain credentials"):
        ingest_nfl_odds_snapshot(
            _response("nfl_featured.json", captured),
            store=store,
            snapshot_role=SnapshotRole.T24,
            endpoint="/v4/sports/americanfootball_nfl/odds",
            request_params={"apiKey": "do-not-store"},
            credit_request_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            credit_cost=3,
        )

    assert store.raw_payloads == []


def test_request_provenance_rejects_credential_bearing_endpoint() -> None:
    captured = datetime(2026, 9, 9, 0, 20, tzinfo=timezone.utc)
    store = _Store()

    with pytest.raises(ValueError, match="credential-free"):
        ingest_nfl_odds_snapshot(
            _response("nfl_featured.json", captured),
            store=store,
            snapshot_role=SnapshotRole.T24,
            endpoint=(
                "/v4/sports/americanfootball_nfl/odds?apiKey=credential-must-not-be-persisted"
            ),
            request_params={"regions": "us"},
            credit_request_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            credit_cost=3,
        )

    assert store.raw_payloads == []
