from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from typer.testing import CliRunner

import nfl_betting_bot.cli as nfl_cli
from nfl_betting_bot.cli import app
from nfl_betting_bot.context import NFLContextResponse, ingest_nfl_context_snapshot
from nfl_betting_bot.nflverse_context import (
    NFLverseContextContractError,
    build_nflverse_depth_chart_context,
    build_nflverse_injury_context,
)


FETCHED_AT = datetime(2026, 9, 11, 10, 0, tzinfo=timezone.utc)
KICKOFF = datetime(2026, 9, 13, 20, 25, tzinfo=timezone.utc)
EVENT = {
    "id": "11111111-1111-1111-1111-111111111111",
    "provider": "nflverse",
    "provider_event_id": "2026_01_ARI_LV",
    "canonical_key": "nfl:nflverse:2026_01_ARI_LV",
    "scheduled_start": KICKOFF,
    "home_participant_key": "nfl:team:LV",
    "away_participant_key": "nfl:team:ARI",
    "venue_key": "VEG00",
}


def _injuries(path: Path) -> None:
    pd.DataFrame(
        [
            {
                "season": 2026,
                "season_type": "REG",
                "game_type": "REG",
                "team": "ARI",
                "week": 1,
                "gsis_id": "00-0000001",
                "position": "QB",
                "full_name": "Example Quarterback",
                "first_name": "Example",
                "last_name": "Quarterback",
                "report_primary_injury": "Knee",
                "report_status": "Questionable",
                "practice_primary_injury": "Knee",
                "practice_secondary_injury": None,
                "practice_status": "Limited Participation in Practice",
            },
            {
                "season": 2026,
                "season_type": "REG",
                "game_type": "REG",
                "team": "SEA",
                "week": 1,
                "gsis_id": "00-0000002",
                "position": "WR",
                "full_name": "Unrelated Player",
                "first_name": "Unrelated",
                "last_name": "Player",
                "report_primary_injury": None,
                "report_status": None,
                "practice_primary_injury": "Back",
                "practice_secondary_injury": None,
                "practice_status": "Did Not Participate In Practice",
            },
        ]
    ).to_parquet(path, index=False)


def _depth_charts(path: Path) -> None:
    pd.DataFrame(
        [
            {
                "dt": "2026-09-09T08:00:00Z",
                "team": "ARI",
                "player_name": "Old Quarterback",
                "espn_id": "1",
                "gsis_id": "00-0000003",
                "pos_grp_id": "21",
                "pos_grp": "3WR 1TE",
                "pos_id": "8",
                "pos_name": "Quarterback",
                "pos_abb": "QB",
                "pos_slot": 9,
                "pos_rank": 1,
            },
            {
                "dt": "2026-09-10T08:00:00Z",
                "team": "ARI",
                "player_name": "Example Quarterback",
                "espn_id": "2",
                "gsis_id": "00-0000001",
                "pos_grp_id": "21",
                "pos_grp": "3WR 1TE",
                "pos_id": "8",
                "pos_name": "Quarterback",
                "pos_abb": "QB",
                "pos_slot": 9,
                "pos_rank": 1,
            },
            {
                "dt": "2026-09-10T08:00:00Z",
                "team": "ARI",
                "player_name": "Example Running Back",
                "espn_id": "3",
                "gsis_id": "00-0000004",
                "pos_grp_id": "21",
                "pos_grp": "3WR 1TE",
                "pos_id": "7",
                "pos_name": "Running Back",
                "pos_abb": "RB",
                "pos_slot": 8,
                "pos_rank": 1,
            },
        ]
    ).to_parquet(path, index=False)


def test_nflverse_builders_preserve_first_known_and_provider_times(tmp_path: Path) -> None:
    injuries = tmp_path / "injuries_2026.parquet"
    depths = tmp_path / "depth_charts_2026.parquet"
    _injuries(injuries)
    _depth_charts(depths)

    injury = build_nflverse_injury_context(
        [EVENT], injuries_file=injuries, fetched_at=FETCHED_AT
    )
    depth = build_nflverse_depth_chart_context(
        [EVENT], depth_charts_file=depths, fetched_at=FETCHED_AT
    )

    assert injury.records_built == 3
    assert injury.events_covered == 1
    assert injury.rows_skipped == 1
    assert {row["family"] for row in injury.payload["records"]} == {  # type: ignore[index]
        "injury",
        "practice",
        "qb_status",
    }
    assert all(
        row["observed_at"] == FETCHED_AT.isoformat()
        for row in injury.payload["records"]  # type: ignore[index]
    )
    assert depth.records_built == 3
    assert depth.events_covered == 1
    depth_records = depth.payload["records"]  # type: ignore[index]
    assert {row["player"]["name"] for row in depth_records} == {
        "Example Quarterback",
        "Example Running Back",
    }
    assert all(
        row["provider_updated_at"] == "2026-09-10T08:00:00+00:00"
        for row in depth_records
    )


def test_built_payloads_pass_the_existing_context_ingestion_contract(tmp_path: Path) -> None:
    injuries = tmp_path / "injuries_2026.parquet"
    depths = tmp_path / "depth_charts_2026.parquet"
    _injuries(injuries)
    _depth_charts(depths)
    builds = (
        build_nflverse_injury_context(
            [EVENT], injuries_file=injuries, fetched_at=FETCHED_AT
        ),
        build_nflverse_depth_chart_context(
            [EVENT], depth_charts_file=depths, fetched_at=FETCHED_AT
        ),
    )

    class Store:
        def __init__(self) -> None:
            self.snapshots: list[dict] = []

        def save_raw_payload(self, *_args, **_kwargs):
            return 1

        def fetch_canonical_sports_events(self, **_kwargs):
            return [EVENT]

        def fetch_sports_provider_identity_mappings(self, **kwargs):
            if kwargs["entity_type"] == "player":
                return [
                    {
                        "canonical_key": f"nfl:player:{kwargs['provider_id']}",
                        "mapping_status": "matched",
                    }
                ]
            return []

        def upsert_sports_provider_identity_mappings(self, records):
            return len(list(records))

        def fetch_nfl_context_identity_overrides(self, **_kwargs):
            return []

        def insert_nfl_context_snapshots(self, records):
            incoming = list(records)
            self.snapshots.extend(incoming)
            return len(incoming)

        def insert_nfl_context_ingest_quarantine(self, _records):
            raise AssertionError("valid nflverse context must not be quarantined")

    store = Store()
    for build in builds:
        result = ingest_nfl_context_snapshot(
            NFLContextResponse(payload=build.payload, fetched_at=FETCHED_AT),  # type: ignore[arg-type]
            store=store,
            source_key="nflverse",
            endpoint="/nflverse/releases/context",
        )
        assert result.quarantined == 0
        assert result.snapshots_inserted == build.records_built


def test_depth_chart_schema_drift_fails_before_building_records(tmp_path: Path) -> None:
    depths = tmp_path / "depth_charts_2026.parquet"
    pd.DataFrame([{"dt": "2026-09-10T08:00:00Z", "team": "ARI"}]).to_parquet(
        depths, index=False
    )

    with pytest.raises(NFLverseContextContractError, match="missing columns"):
        build_nflverse_depth_chart_context(
            [EVENT], depth_charts_file=depths, fetched_at=FETCHED_AT
        )


def test_context_cli_is_zero_write_by_default_and_persists_explicitly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    injuries = tmp_path / "injuries_2026.parquet"
    depths = tmp_path / "depth_charts_2026.parquet"
    _injuries(injuries)
    _depth_charts(depths)

    class Store:
        def __init__(self, _database_url: str):
            pass

        def fetch_canonical_sports_events(self, **_kwargs):
            return [EVENT]

    ingested = []

    def fake_ingest(response, **kwargs):
        ingested.append((response, kwargs))
        return SimpleNamespace(
            raw_provider_payload_id=len(ingested),
            records_seen=len(response.payload["records"]),
            snapshots_inserted=len(response.payload["records"]),
            duplicate_snapshots=0,
            quarantined=0,
        )

    monkeypatch.setattr(
        nfl_cli,
        "load_settings",
        lambda: SimpleNamespace(database_url="postgresql://fixture.invalid/test"),
    )
    monkeypatch.setattr(nfl_cli, "PostgresStore", Store)
    monkeypatch.setattr(nfl_cli, "ingest_nfl_context_snapshot", fake_ingest)
    monkeypatch.setattr(nfl_cli, "_utc_now", lambda: FETCHED_AT)
    base_args = [
        "collect-nflverse-context",
        "--injuries-file",
        str(injuries),
        "--depth-charts-file",
        str(depths),
        "--start-at",
        "2026-09-11T00:00:00Z",
        "--end-at",
        "2026-09-14T00:00:00Z",
    ]

    dry_run = CliRunner().invoke(app, base_args)
    assert dry_run.exit_code == 0, dry_run.output
    dry_payload = json.loads(dry_run.stdout)
    assert dry_payload["mode"] == "dry_run"
    assert dry_payload["provider_requests_made"] == 0
    assert not ingested

    persisted = CliRunner().invoke(app, [*base_args, "--persist"])
    assert persisted.exit_code == 0, persisted.output
    persisted_payload = json.loads(persisted.stdout)
    assert persisted_payload["mode"] == "persist"
    assert persisted_payload["paid_credits_used"] == 0
    assert set(persisted_payload["ingested"]) == {"injuries", "depth_charts"}
    assert [kwargs["source_key"] for _, kwargs in ingested] == ["nflverse", "nflverse"]


def test_nflverse_live_context_migration_is_additive_and_free() -> None:
    sql = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "postgres"
        / "migrations"
        / "023_nflverse_live_context.sql"
    ).read_text().lower()

    assert "update data_source_registry" in sql
    assert "'nflverse'" in sql
    assert '"automated_acquisition":true' in sql
    assert '"official_inactives_available":false' in sql
    assert "drop table" not in sql
