from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from typer.testing import CliRunner

import nfl_betting_bot.cli as nfl_cli
from nfl_betting_bot.cli import app
from nfl_betting_bot.evidence import (
    NFLPhase4EvidenceError,
    audit_nfl_phase4_evidence_inventory,
    assemble_nfl_phase4_evidence,
    save_nfl_phase4_evidence,
)
from nfl_betting_bot.features import NFL_FEATURE_VERSION, NFL_GAME_FEATURE_COLUMNS
from nfl_betting_bot.pregame_features import build_nfl_pregame_feature_snapshot
from sports_betting_core.domain import SnapshotRole


EVENT_ID = "11111111-1111-1111-1111-111111111111"
GAME_ID = "2024_01_SEA_LA"
KICKOFF = datetime(2024, 9, 10, 0, 20, tzinfo=timezone.utc)


def _snapshot_row() -> dict:
    event = {
        "id": EVENT_ID,
        "scheduled_start": KICKOFF,
        "home_participant_key": "nfl:team:LA",
        "away_participant_key": "nfl:team:SEA",
        "venue_key": "LAX01",
        "neutral_site": False,
        "source_updated_at": KICKOFF - timedelta(days=30),
    }
    baseline = {
        column: float(index) / 100
        for index, column in enumerate(NFL_GAME_FEATURE_COLUMNS)
    }
    snapshot = build_nfl_pregame_feature_snapshot(
        event=event,
        cutoff_role=SnapshotRole.T24,
        baseline_features=baseline,
        baseline_source_cutoff=KICKOFF - timedelta(days=2),
        context_records=[],
        market_quotes=[],
        prior_schedule_records=[],
        baseline_feature_version=NFL_FEATURE_VERSION,
    ).as_record()
    return {
        "canonical_event_id": EVENT_ID,
        "event_provider": "nflverse",
        "nflverse_game_id": GAME_ID,
        "season": 2024,
        "week": 1,
        "event_date": date(2024, 9, 9),
        "scheduled_start": KICKOFF,
        "home_participant_key": "nfl:team:LA",
        "away_participant_key": "nfl:team:SEA",
        "event_status": "final",
        **snapshot,
    }


def _schedules(*, completed: bool = True) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "game_id": GAME_ID,
                "season": 2024,
                "game_type": "REG",
                "week": 1,
                "gameday": "2024-09-09",
                "away_team": "SEA",
                "home_team": "LA",
                "away_score": 20 if completed else None,
                "home_score": 24 if completed else None,
                "spread_line": -3.5,
                "total_line": 44.5,
            }
        ]
    )


def test_phase4_evidence_assembles_stored_snapshot_and_outcome_only() -> None:
    first = assemble_nfl_phase4_evidence([_snapshot_row()], _schedules())
    changed_lines = _schedules().assign(spread_line=50.0, total_line=100.0)
    second = assemble_nfl_phase4_evidence([_snapshot_row()], changed_lines)

    assert len(first.frame) == 1
    row = first.frame.iloc[0]
    assert row["home_margin"] == 4
    assert row["total_points"] == 44
    assert row["market_price_source"] == "sports_market_quotes"
    assert row["missing_market_moneyline"]
    assert first.report["canonical_input_sha256"] == second.report["canonical_input_sha256"]
    assert first.report["nflverse_schedule_lines_used_as_prices"] is False
    assert first.report["provider_requests_made"] == 0
    assert first.report["paid_credits_used"] == 0


def test_phase4_inventory_reports_empty_storage_without_network() -> None:
    report = audit_nfl_phase4_evidence_inventory([])

    assert report["snapshot_rows"] == 0
    assert report["ready_for_outcome_assembly"] is False
    assert "no_stored_nfl_v0_2_feature_snapshots" in report["blockers"]
    assert report["provider_requests_made"] == 0
    assert report["paid_credits_used"] == 0


def test_phase4_evidence_rejects_snapshot_hash_and_identity_drift() -> None:
    bad_hash = {**_snapshot_row(), "feature_sha256": "0" * 64}
    with pytest.raises(NFLPhase4EvidenceError, match="feature hash mismatch"):
        assemble_nfl_phase4_evidence([bad_hash], _schedules())

    wrong_team = {**_snapshot_row(), "home_participant_key": "nfl:team:SF"}
    with pytest.raises(NFLPhase4EvidenceError, match="home identity differs"):
        assemble_nfl_phase4_evidence([wrong_team], _schedules())


def test_phase4_evidence_reports_pending_and_requires_a_completed_outcome() -> None:
    with pytest.raises(NFLPhase4EvidenceError, match="completed nflverse outcomes"):
        assemble_nfl_phase4_evidence([_snapshot_row()], _schedules(completed=False))


def test_phase4_evidence_artifact_is_create_once(tmp_path: Path) -> None:
    assembly = assemble_nfl_phase4_evidence([_snapshot_row()], _schedules())
    output = tmp_path / "phase4-input"

    files = save_nfl_phase4_evidence(assembly, output, source_commit="a" * 40)

    manifest = json.loads(Path(files.manifest_path).read_text())
    assert manifest["input_file_sha256"] == files.input_file_sha256
    assert manifest["canonical_input_sha256"] == assembly.report["canonical_input_sha256"]
    assert manifest["stake_units"] == 0
    with pytest.raises(FileExistsError):
        save_nfl_phase4_evidence(assembly, output, source_commit="a" * 40)


def test_phase4_evidence_cli_reads_injected_store_without_provider_io(
    tmp_path: Path, monkeypatch
) -> None:
    schedules = tmp_path / "schedules.csv"
    _schedules().to_csv(schedules, index=False)

    class Store:
        def __init__(self, _database_url: str) -> None:
            pass

        def fetch_nfl_walk_forward_feature_snapshots(self, **_kwargs):
            return [_snapshot_row()]

    monkeypatch.setattr(
        nfl_cli,
        "load_settings",
        lambda: SimpleNamespace(database_url="postgresql://fixture.invalid/test"),
    )
    monkeypatch.setattr(nfl_cli, "PostgresStore", Store)

    result = CliRunner().invoke(
        app,
        [
            "assemble-phase4-evidence",
            "--schedules-file",
            str(schedules),
            "--output-dir",
            str(tmp_path / "evidence"),
            "--start-season",
            "2024",
            "--end-season",
            "2025",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["report"]["completed_rows"] == 1
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0

    status = CliRunner().invoke(
        app,
        ["phase4-evidence-status", "--start-season", "2024", "--end-season", "2025"],
    )
    assert status.exit_code == 0
    status_payload = json.loads(status.stdout)
    assert status_payload["snapshot_rows"] == 1
    assert status_payload["provider_requests_made"] == 0


def test_phase4_real_evidence_readiness_record_stays_blocked() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "docs"
        / "model-cards"
        / "nfl-phase4-real-evidence-v0.1.0-readiness.json"
    )
    card = json.loads(path.read_text())

    assert card["source_provenance"]["implementation_commit"] == (
        "11266bff006b9d10d0367aa9223131cf9b025c50"
    )
    assert card["implementation_decision"]["status"] == (
        "accepted_for_real_evidence_preparation"
    )
    assert card["historical_credit_dry_run"]["t24_only_credit_ceiling"] == 7530
    assert card["minimum_evaluator_cohort_dry_run"]["t24_credit_floor"] == 21510
    assert card["minimum_evaluator_cohort_dry_run"]["historical_context_inputs_included"] is False
    assert card["current_operational_state"]["hard_credit_budget_approved"] is False
    assert card["phase4_decision"]["eligible"] is False
    assert card["stakes_enabled"] is False
    assert card["stake_units"] == 0
