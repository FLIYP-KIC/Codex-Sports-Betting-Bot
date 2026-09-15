from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from nfl_betting_bot.context import (
    NFL_CONTEXT_FAMILIES,
    NFLContextResponse,
    NFLContextSchemaDriftError,
    audit_nfl_context_cutoff,
    ingest_nfl_context_snapshot,
    list_nfl_context_sources,
)


FIXTURES = Path(__file__).parent / "fixtures" / "nfl_context"
KICKOFF = datetime(2026, 9, 10, 0, 20, tzinfo=timezone.utc)


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


class _Store:
    def __init__(self) -> None:
        self.raw_payloads: list[dict] = []
        self.snapshots: list[dict] = []
        self.quarantine: list[dict] = []
        self.overrides: dict[tuple[str, str, str], list[dict]] = {}
        self.mappings: dict[tuple[str, str, str], list[dict]] = {
            ("nflverse", "player", "00-0026498"): [
                {
                    "canonical_key": "nfl:player:00-0026498",
                    "mapping_status": "matched",
                    "evidence": {"source_field": "gsis_id"},
                }
            ],
            ("nflverse_name", "player", "matthewstafford"): [
                {
                    "canonical_key": "nfl:player:00-0026498",
                    "mapping_status": "matched",
                    "evidence": {"source_field": "player_name_alias"},
                }
            ],
        }
        self.events = [
            {
                "id": "11111111-1111-1111-1111-111111111111",
                "provider": "nflverse",
                "provider_event_id": "2026_01_SEA_LA",
                "canonical_key": "nfl:nflverse:2026_01_SEA_LA",
                "scheduled_start": KICKOFF,
                "home_participant_key": "nfl:team:LA",
                "away_participant_key": "nfl:team:SEA",
                "venue_key": "LAX01",
            }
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
        return self.mappings.get(
            (kwargs["provider"], kwargs["entity_type"], kwargs["provider_id"]), []
        )

    def upsert_sports_provider_identity_mappings(self, records):
        incoming = list(records)
        for record in incoming:
            self.mappings[(record["provider"], record["entity_type"], record["provider_id"])] = [
                record
            ]
        return len(incoming)

    def fetch_nfl_context_identity_overrides(self, **kwargs):
        return self.overrides.get(
            (kwargs["source_key"], kwargs["entity_type"], kwargs["provider_id"]), []
        )

    def insert_nfl_context_snapshots(self, records):
        incoming = list(records)
        identities = {
            (
                row["source_key"],
                row["context_family"],
                row["provider_record_id"],
                row["canonical_event_id"],
                row["observed_at"],
                row["raw_record_sha256"],
            )
            for row in self.snapshots
        }
        inserted = 0
        for record in incoming:
            identity = (
                record["source_key"],
                record["context_family"],
                record["provider_record_id"],
                record["canonical_event_id"],
                record["observed_at"],
                record["raw_record_sha256"],
            )
            if identity not in identities:
                self.snapshots.append(record)
                identities.add(identity)
                inserted += 1
        return inserted

    def insert_nfl_context_ingest_quarantine(self, records):
        incoming = list(records)
        self.quarantine.extend(incoming)
        return len(incoming)


def _ingest(name: str, store: _Store, fetched_at: datetime):
    payload = _fixture(name)
    return ingest_nfl_context_snapshot(
        NFLContextResponse(payload=payload, fetched_at=fetched_at),
        store=store,
        source_key=payload["source_key"],
        endpoint=f"/fixtures/nfl-context/{name}",
    )


def test_source_registry_covers_every_context_family_and_governs_paid_source() -> None:
    sources = list_nfl_context_sources()

    covered = {family for source in sources for family in source["allowed_families"]}
    assert covered == NFL_CONTEXT_FAMILIES
    paid = [source for source in sources if source["paid"]]
    assert [source["source_key"] for source in paid] == ["sportradar_nfl_official"]
    assert paid[0]["automated_acquisition"] is True
    assert paid[0]["authentication_required"] is True
    assert paid[0]["review_status"] == "implementation_ready_production_license_required"
    assert all(source["fixture_only_in_tests"] is True for source in sources)
    manual = next(source for source in sources if source["source_key"] == "nfl_official_reports")
    assert manual["automated_acquisition"] is False
    assert "automated_scraping_not_approved" in manual["review_status"]


@pytest.mark.parametrize(
    ("fixture_name", "fetched_at", "families"),
    [
        ("nflverse_roster.json", datetime(2026, 9, 1, 12, 6, tzinfo=timezone.utc), {"roster"}),
        (
            "nfl_official_reports.json",
            datetime(2026, 9, 9, 22, 52, tzinfo=timezone.utc),
            {"qb_status", "practice", "injury", "inactive"},
        ),
        (
            "nfl_team_depth_chart.json",
            datetime(2026, 9, 7, 18, 3, tzinfo=timezone.utc),
            {"depth_chart"},
        ),
        ("nws_weather.json", datetime(2026, 9, 9, 0, 2, tzinfo=timezone.utc), {"weather"}),
        (
            "manual_coaching_venue.json",
            datetime(2026, 8, 1, 0, 1, tzinfo=timezone.utc),
            {"coaching", "venue"},
        ),
    ],
)
def test_injected_fixtures_preserve_point_in_time_identity_and_provenance(
    fixture_name: str,
    fetched_at: datetime,
    families: set[str],
) -> None:
    store = _Store()

    result = _ingest(fixture_name, store, fetched_at)

    assert result.snapshots_inserted == len(store.snapshots)
    assert result.quarantined == 0
    assert {record["context_family"] for record in store.snapshots} == families
    for record in store.snapshots:
        assert record["canonical_event_id"] == "11111111-1111-1111-1111-111111111111"
        assert record["canonical_event_start"] == KICKOFF
        assert record["provider_event_start"] == KICKOFF
        assert record["team_key"] == "nfl:team:LA"
        assert record["published_at"] <= record["observed_at"] <= record["fetched_at"]
        assert record["raw_provider_payload_id"] == 1
        assert len(record["raw_record_sha256"]) == 64
        assert record["facts"]
    assert store.raw_payloads[0]["params"]["transport"] == "injected"
    assert "local_fetched_at" in store.raw_payloads[0]["payload"]


def test_fixture_replay_is_idempotent_but_retains_changed_provider_observation() -> None:
    store = _Store()
    fetched = datetime(2026, 9, 7, 18, 3, tzinfo=timezone.utc)

    first = _ingest("nfl_team_depth_chart.json", store, fetched)
    duplicate = _ingest("nfl_team_depth_chart.json", store, fetched)
    changed_payload = _fixture("nfl_team_depth_chart.json")
    changed_payload["records"][0]["observed_at"] = "2026-09-07T19:02:00Z"
    changed_payload["records"][0]["provider_updated_at"] = "2026-09-07T19:00:00Z"
    changed_payload["records"][0]["facts"]["starter_probability"] = 0.9
    changed = ingest_nfl_context_snapshot(
        NFLContextResponse(
            payload=changed_payload,
            fetched_at=datetime(2026, 9, 7, 19, 3, tzinfo=timezone.utc),
        ),
        store=store,
        source_key="nfl_team_publications",
        endpoint="/fixtures/nfl-context/depth-update.json",
    )

    assert first.snapshots_inserted == 1
    assert duplicate.snapshots_inserted == 0
    assert duplicate.duplicate_snapshots == 1
    assert changed.snapshots_inserted == 1
    assert len(store.snapshots) == 2


def test_ingest_can_reuse_a_previously_persisted_raw_payload() -> None:
    store = _Store()
    payload = _fixture("nfl_team_depth_chart.json")
    raw_id = store.save_raw_payload(
        "nfl_team_publications",
        "/licensed/context.json",
        {"transport": "licensed_api"},
        payload,
    )

    result = ingest_nfl_context_snapshot(
        NFLContextResponse(
            payload=payload,
            fetched_at=datetime(2026, 9, 7, 18, 3, tzinfo=timezone.utc),
        ),
        store=store,
        source_key="nfl_team_publications",
        endpoint="/licensed/context.json",
        raw_provider_payload_id=raw_id,
    )

    assert result.raw_provider_payload_id == raw_id
    assert len(store.raw_payloads) == 1
    assert result.snapshots_inserted == 1


def test_ambiguous_player_mapping_is_quarantined_without_context_write() -> None:
    store = _Store()
    store.overrides[("nfl_official_reports", "player", "official-matthew-stafford")] = [
        {"canonical_key": "nfl:player:one", "mapping_status": "ambiguous"},
        {"canonical_key": "nfl:player:two", "mapping_status": "ambiguous"},
    ]

    result = _ingest(
        "nfl_official_reports.json",
        store,
        datetime(2026, 9, 9, 22, 52, tzinfo=timezone.utc),
    )

    assert result.snapshots_inserted == 0
    assert result.quarantined == 4
    assert {record["reason_code"] for record in store.quarantine} == {"ambiguous_player"}


def test_ambiguous_event_mapping_is_quarantined() -> None:
    store = _Store()
    store.events.append(
        {
            **store.events[0],
            "id": "22222222-2222-2222-2222-222222222222",
            "canonical_key": "nfl:nflverse:duplicate",
        }
    )

    result = _ingest(
        "nws_weather.json",
        store,
        datetime(2026, 9, 9, 0, 2, tzinfo=timezone.utc),
    )

    assert result.snapshots_inserted == 0
    assert result.quarantined == 1
    assert store.quarantine[0]["reason_code"] == "ambiguous_event"


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("observed_at", "2026-09-09T00:03:00Z", "future_observation"),
        ("published_at", "2026-09-09T00:03:00Z", "future_publication"),
        ("provider_updated_at", "2026-09-09T00:03:00Z", "future_provider_timestamp"),
    ],
)
def test_future_knowledge_timestamps_are_quarantined(field: str, value: str, reason: str) -> None:
    payload = _fixture("nws_weather.json")
    payload["records"][0][field] = value
    store = _Store()

    result = ingest_nfl_context_snapshot(
        NFLContextResponse(
            payload=payload,
            fetched_at=datetime(2026, 9, 9, 0, 2, tzinfo=timezone.utc),
        ),
        store=store,
        source_key="nws_noaa",
        endpoint="/fixtures/nfl-context/nws-weather.json",
    )

    assert result.snapshots_inserted == 0
    assert result.quarantined == 1
    assert store.quarantine[0]["reason_code"] == reason


def test_post_kickoff_capture_is_quarantined() -> None:
    store = _Store()

    result = _ingest("nws_weather.json", store, KICKOFF)

    assert result.snapshots_inserted == 0
    assert result.quarantined == 1
    assert store.quarantine[0]["reason_code"] == "post_kickoff"
    assert len(store.raw_payloads) == 1


def test_schema_drift_and_unreviewed_source_fail_before_any_write() -> None:
    payload = _fixture("nws_weather.json")
    payload["records"][0]["unexpected"] = True
    store = _Store()

    with pytest.raises(NFLContextSchemaDriftError, match="schema drift"):
        ingest_nfl_context_snapshot(
            NFLContextResponse(
                payload=payload,
                fetched_at=datetime(2026, 9, 9, 0, 2, tzinfo=timezone.utc),
            ),
            store=store,
            source_key="nws_noaa",
            endpoint="/fixtures/nfl-context/nws-weather.json",
        )

    assert store.raw_payloads == []
    payload = _fixture("nws_weather.json")
    payload["source_key"] = "unreviewed_source"
    with pytest.raises(NFLContextSchemaDriftError, match="unreviewed"):
        ingest_nfl_context_snapshot(
            NFLContextResponse(
                payload=payload,
                fetched_at=datetime(2026, 9, 9, 0, 2, tzinfo=timezone.utc),
            ),
            store=store,
            source_key="unreviewed_source",
            endpoint="/fixtures/nfl-context/unreviewed.json",
        )
    assert store.raw_payloads == []


def test_credential_bearing_endpoint_fails_before_any_write() -> None:
    payload = _fixture("nws_weather.json")
    store = _Store()

    with pytest.raises(ValueError, match="credential-free"):
        ingest_nfl_context_snapshot(
            NFLContextResponse(
                payload=payload,
                fetched_at=datetime(2026, 9, 9, 0, 2, tzinfo=timezone.utc),
            ),
            store=store,
            source_key="nws_noaa",
            endpoint="/fixtures/nfl-context?nws-key=secret",
        )

    assert store.raw_payloads == []


def test_cutoff_audit_excludes_final_inactive_and_future_depth_updates() -> None:
    store = _Store()
    _ingest(
        "nfl_official_reports.json",
        store,
        datetime(2026, 9, 9, 22, 52, tzinfo=timezone.utc),
    )
    _ingest(
        "nfl_team_depth_chart.json",
        store,
        datetime(2026, 9, 7, 18, 3, tzinfo=timezone.utc),
    )
    later_depth = copy.deepcopy(
        next(record for record in store.snapshots if record["context_family"] == "depth_chart")
    )
    later_depth["id"] = 99
    later_depth["observed_at"] = KICKOFF - timedelta(minutes=30)
    later_depth["fetched_at"] = KICKOFF - timedelta(minutes=29)
    later_depth["facts"] = {**later_depth["facts"], "starter_probability": 0.1}
    records = [*store.snapshots, later_depth]

    at_t90 = audit_nfl_context_cutoff(
        records,
        as_of=KICKOFF - timedelta(minutes=90),
        valid_at=KICKOFF,
        required_families={"qb_status", "practice", "injury", "inactive", "depth_chart"},
    )
    at_t5 = audit_nfl_context_cutoff(
        records,
        as_of=KICKOFF - timedelta(minutes=5),
        valid_at=KICKOFF,
        required_families={"qb_status", "practice", "injury", "inactive", "depth_chart"},
    )

    assert "inactive" in at_t90.missing_families
    assert "inactive" not in at_t5.missing_families
    t90_depth = next(
        record for record in at_t90.selected_records if record["context_family"] == "depth_chart"
    )
    assert t90_depth["facts"]["starter_probability"] == 0.85
    assert at_t90.excluded_counts["observed_at_after_cutoff"] >= 2


def test_weather_forecast_valid_at_kickoff_can_be_known_before_cutoff() -> None:
    store = _Store()
    _ingest("nws_weather.json", store, datetime(2026, 9, 9, 0, 2, tzinfo=timezone.utc))

    audit = audit_nfl_context_cutoff(
        store.snapshots,
        as_of=KICKOFF - timedelta(hours=24),
        valid_at=KICKOFF,
        required_families={"weather"},
    )

    assert audit.missing_families == ()
    assert len(audit.selected_records) == 1
    assert audit.selected_records[0]["facts"]["forecast_valid_at"] == KICKOFF.isoformat().replace(
        "+00:00", "Z"
    )
