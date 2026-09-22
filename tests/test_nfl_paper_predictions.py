from __future__ import annotations

import json
import hashlib
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import joblib
import numpy as np
import pytest
from typer.testing import CliRunner

import nfl_betting_bot.cli as nfl_cli
from mlb_betting_bot.artifact_security import artifact_sha256
from nfl_betting_bot.cli import app
from nfl_betting_bot.features import NFL_FEATURE_VERSION, NFL_GAME_FEATURE_COLUMNS
from nfl_betting_bot.modeling import (
    NFL_MODEL_MODE,
    NFL_MODEL_NAME,
    NFL_MODEL_VERSION,
    BlendedPointModel,
    NFLGameDistributionArtifact,
)
from nfl_betting_bot.paper_predictions import (
    NFLPaperPredictionContractError,
    build_nfl_paper_prediction_batch,
    load_nfl_paper_prediction_policy,
    load_trusted_nfl_paper_artifact,
)
from nfl_betting_bot.pregame_features import (
    NFL_PREGAME_FEATURE_VERSION,
    nfl_pregame_feature_sha256,
    nfl_pregame_source_manifest_sha256,
)
from nfl_betting_bot.prospective import (
    build_nfl_prospective_cohort_manifest,
    save_nfl_prospective_cohort_manifest,
)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POLICY = ROOT / "docs/model-policies/nfl-paper-moneyline-v0.1.0.json"
CLOCK_MIGRATION = ROOT / "infra/postgres/migrations/027_nfl_paper_creation_clock.sql"


class ConstantRegressor:
    def __init__(self, value: float):
        self.value = value

    def predict(self, features):
        return np.full(len(features), self.value, dtype=float)


def test_creation_clock_migration_blocks_new_post_kickoff_evidence_but_allows_replay() -> None:
    sql = CLOCK_MIGRATION.read_text()

    assert "validate_nfl_paper_run_creation_clock" in sql
    assert "validate_nfl_paper_prediction_creation_clock" in sql
    assert sql.count("statement_timestamp() >=") == 2
    assert "new paper runs cannot be created at or after kickoff" in sql
    assert "new paper predictions cannot be created at or after kickoff" in sql
    assert "WHERE run_key = NEW.run_key" in sql
    assert "WHERE prediction_key = NEW.prediction_key" in sql


def test_shadow_runner_scores_both_declared_moneyline_selections(tmp_path: Path) -> None:
    artifact_path = _artifact_file(tmp_path)
    policy = _policy(tmp_path, artifact_sha256(artifact_path))
    kickoff = _kickoff()
    event = _event(kickoff)
    manifest = _manifest(kickoff)
    snapshot = _feature_snapshot(event, kickoff)
    artifact_load = load_trusted_nfl_paper_artifact(artifact_path, policy=policy)

    first = build_nfl_paper_prediction_batch(
        cohort_manifest=manifest,
        policy=policy,
        event=event,
        snapshot_role="t90",
        feature_snapshot=snapshot,
        artifact_load=artifact_load,
        observed_at=kickoff - timedelta(minutes=89),
    )
    second = build_nfl_paper_prediction_batch(
        cohort_manifest=manifest,
        policy=policy,
        event=event,
        snapshot_role="t90",
        feature_snapshot=snapshot,
        artifact_load=artifact_load,
        observed_at=kickoff - timedelta(minutes=89),
    )

    assert first.run == second.run
    assert first.predictions == second.predictions
    assert first.summary["availability_status"] == "available"
    assert len(first.predictions) == 2
    assert {row["selection_key"] for row in first.predictions} == {
        "nfl:team:LA",
        "nfl:team:SEA",
    }
    assert all(row["availability_status"] == "available" for row in first.predictions)
    assert all(row["model_eligible"] is False for row in first.predictions)
    assert all(row["feature_snapshot_id"] == 42 for row in first.predictions)
    assert all(row["model_probability"] is not None for row in first.predictions)
    home = next(row for row in first.predictions if row["selection_key"] == "nfl:team:LA")
    away = next(row for row in first.predictions if row["selection_key"] == "nfl:team:SEA")
    assert home["model_probability"] + away["model_probability"] + home["push_probability"] == (
        pytest.approx(1.0)
    )
    assert home["push_probability"] == away["push_probability"]
    assert first.run["cash_stakes_enabled"] is False
    assert first.run["order_submission_enabled"] is False


def test_missing_artifact_preserves_the_two_selection_denominator(tmp_path: Path) -> None:
    policy = load_nfl_paper_prediction_policy(DEFAULT_POLICY)
    kickoff = _kickoff()
    event = _event(kickoff)
    batch = build_nfl_paper_prediction_batch(
        cohort_manifest=_manifest(kickoff),
        policy=policy,
        event=event,
        snapshot_role="t90",
        feature_snapshot=_feature_snapshot(event, kickoff),
        artifact_load=load_trusted_nfl_paper_artifact(None, policy=policy),
        observed_at=kickoff - timedelta(minutes=90),
    )

    assert batch.summary["availability_status"] == "unavailable"
    assert batch.summary["missing_reasons"] == ["model_artifact_missing"]
    assert len(batch.predictions) == 2
    assert all(row["model_probability"] is None for row in batch.predictions)
    assert all(row["push_probability"] == 0 for row in batch.predictions)
    assert all(row["missing_reason"] == "model_artifact_missing" for row in batch.predictions)


def test_artifact_digest_drift_is_rejected_before_deserialization(tmp_path: Path) -> None:
    path = tmp_path / "not-a-joblib.bin"
    path.write_bytes(b"untrusted artifact bytes")
    load = load_trusted_nfl_paper_artifact(
        path,
        policy=load_nfl_paper_prediction_policy(DEFAULT_POLICY),
    )

    assert load.status == "unavailable"
    assert load.missing_reason == "model_artifact_untrusted"
    assert load.artifact is None


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        (
            lambda row, _kickoff: row.update(canonical_event_id="wrong-event"),
            "feature_snapshot_event_mismatch",
        ),
        (
            lambda row, kickoff: row.update(source_cutoff=kickoff),
            "feature_snapshot_future_source",
        ),
        (
            lambda row, _kickoff: row.update(feature_sha256="0" * 64),
            "feature_snapshot_hash_mismatch",
        ),
    ],
)
def test_invalid_point_in_time_features_fail_closed(
    tmp_path: Path,
    mutation,
    reason: str,
) -> None:
    artifact_path = _artifact_file(tmp_path)
    policy = _policy(tmp_path, artifact_sha256(artifact_path))
    kickoff = _kickoff()
    event = _event(kickoff)
    snapshot = _feature_snapshot(event, kickoff)
    mutation(snapshot, kickoff)

    batch = build_nfl_paper_prediction_batch(
        cohort_manifest=_manifest(kickoff),
        policy=policy,
        event=event,
        snapshot_role="t90",
        feature_snapshot=snapshot,
        artifact_load=load_trusted_nfl_paper_artifact(artifact_path, policy=policy),
        observed_at=kickoff - timedelta(minutes=90),
    )

    assert batch.summary["availability_status"] == "unavailable"
    assert reason in batch.summary["missing_reasons"]
    assert all(row["feature_snapshot_id"] is None for row in batch.predictions)


def test_runner_rejects_cross_cohort_and_post_kickoff_creation(tmp_path: Path) -> None:
    policy = load_nfl_paper_prediction_policy(DEFAULT_POLICY)
    kickoff = _kickoff()
    event = _event(kickoff)
    load = load_trusted_nfl_paper_artifact(None, policy=policy)

    with pytest.raises(NFLPaperPredictionContractError, match="exact NFL cohort"):
        build_nfl_paper_prediction_batch(
            cohort_manifest=_manifest(kickoff),
            policy=policy,
            event={**event, "provider_event_id": "2026_03_ARI_SF"},
            snapshot_role="t90",
            feature_snapshot=None,
            artifact_load=load,
            observed_at=kickoff - timedelta(minutes=90),
        )
    with pytest.raises(NFLPaperPredictionContractError, match="after kickoff"):
        build_nfl_paper_prediction_batch(
            cohort_manifest=_manifest(kickoff),
            policy=policy,
            event=event,
            snapshot_role="t90",
            feature_snapshot=None,
            artifact_load=load,
            observed_at=kickoff,
        )


def test_missed_execution_window_is_explicitly_unavailable(tmp_path: Path) -> None:
    policy = load_nfl_paper_prediction_policy(DEFAULT_POLICY)
    kickoff = _kickoff()
    event = _event(kickoff)

    batch = build_nfl_paper_prediction_batch(
        cohort_manifest=_manifest(kickoff),
        policy=policy,
        event=event,
        snapshot_role="t90",
        feature_snapshot=_feature_snapshot(event, kickoff),
        artifact_load=load_trusted_nfl_paper_artifact(None, policy=policy),
        observed_at=kickoff - timedelta(minutes=80),
    )

    assert batch.summary["missing_reasons"][0] == "prediction_window_missed"
    assert "model_artifact_missing" in batch.summary["missing_reasons"]


def test_provider_free_cli_emits_unavailable_without_an_artifact(
    tmp_path: Path,
    monkeypatch,
) -> None:
    kickoff = _kickoff()
    event = _event(kickoff)
    manifest = _manifest(kickoff)
    manifest_file = tmp_path / "cohort.json"
    save_nfl_prospective_cohort_manifest(manifest, manifest_file)

    class Store:
        inserted_runs = 0
        inserted_predictions = 0

        def __init__(self, _database_url: str):
            pass

        def fetch_canonical_sports_events(self, **_kwargs):
            return [event]

        def fetch_sports_feature_snapshot(self, **_kwargs):
            return _feature_snapshot(event, kickoff)

        def insert_nfl_paper_run(self, _record):
            Store.inserted_runs += 1
            return 1

        def insert_nfl_paper_predictions(self, records):
            Store.inserted_predictions += len(records)
            return len(records)

    monkeypatch.setattr(
        nfl_cli,
        "load_settings",
        lambda: SimpleNamespace(database_url="postgresql://fixture.invalid/test"),
    )
    monkeypatch.setattr(nfl_cli, "PostgresStore", Store)
    monkeypatch.setattr(nfl_cli, "_utc_now", lambda: kickoff - timedelta(minutes=90))

    rejected = CliRunner().invoke(
        app,
        [
            "paper-shadow-predictions",
            "--manifest-file",
            str(manifest_file),
            "--nflverse-game-id",
            "2026_03_SEA_LA",
            "--observed-at",
            (kickoff - timedelta(minutes=90)).isoformat(),
            "--write",
        ],
    )
    assert rejected.exit_code == 2
    assert Store.inserted_runs == 0
    assert Store.inserted_predictions == 0

    result = CliRunner().invoke(
        app,
        [
            "paper-shadow-predictions",
            "--manifest-file",
            str(manifest_file),
            "--nflverse-game-id",
            "2026_03_SEA_LA",
            "--write",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["summary"]["availability_status"] == "unavailable"
    assert payload["summary"]["missing_reasons"] == ["model_artifact_missing"]
    assert payload["writes"] == {"runs_inserted": 1, "predictions_inserted": 2}
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert payload["order_submission_enabled"] is False


def test_default_policy_is_locked_to_reviewed_research_artifacts() -> None:
    policy = load_nfl_paper_prediction_policy(DEFAULT_POLICY)
    payload = json.loads(DEFAULT_POLICY.read_text())

    assert policy.model_version == "nfl-phase4-calibration-challenger-v0.1.0"
    assert policy.model_artifact_sha256 == (
        "375373abaf1112272dd086f391857820a4c3dbe6be6993dfe8395b269f922d74"
    )
    assert policy.model_artifact_feature_version == NFL_FEATURE_VERSION
    assert policy.snapshot_feature_version == NFL_PREGAME_FEATURE_VERSION
    assert policy.feature_columns == NFL_GAME_FEATURE_COLUMNS
    assert policy.model_eligible is False
    for path_key, hash_key in (
        ("base_artifact_manifest", "base_artifact_manifest_sha256"),
        ("challenger_readiness_card", "challenger_readiness_card_sha256"),
    ):
        source_path = ROOT / payload["provenance"][path_key]
        assert (
            hashlib.sha256(source_path.read_bytes()).hexdigest() == payload["provenance"][hash_key]
        )


def test_policy_file_cannot_replace_the_approved_artifact_digest(tmp_path: Path) -> None:
    payload = json.loads(DEFAULT_POLICY.read_text())
    payload["base_model"]["artifact_sha256"] = "0" * 64
    path = tmp_path / "unapproved-policy.json"
    path.write_text(json.dumps(payload))

    with pytest.raises(NFLPaperPredictionContractError, match="artifact hash drifted"):
        load_nfl_paper_prediction_policy(path)


def _kickoff() -> datetime:
    return datetime(2026, 9, 27, 20, 5, tzinfo=timezone.utc)


def _event(kickoff: datetime) -> dict:
    return {
        "id": "11111111-1111-4111-8111-111111111111",
        "provider": "nflverse",
        "provider_event_id": "2026_03_SEA_LA",
        "scheduled_start": kickoff,
        "home_participant_key": "nfl:team:LA",
        "away_participant_key": "nfl:team:SEA",
        "venue_key": "nfl:venue:sofi-stadium",
    }


def _manifest(kickoff: datetime) -> dict:
    dependencies = {
        name: {
            "filename": f"{name}.json",
            "sha256": character * 64,
            "eligible": False,
            "operating_mode": "zero_stake_shadow",
        }
        for name, character in (
            ("phase4_model_card", "a"),
            ("phase5_opportunity_card", "b"),
            ("phase5_coupled_card", "c"),
        )
    }
    return build_nfl_prospective_cohort_manifest(
        cohort_key="nfl-2026-week-03-paper",
        season=2026,
        starts_at=kickoff - timedelta(days=3),
        ends_at=kickoff + timedelta(days=1),
        dependencies=dependencies,
        source_commit="d" * 40,
        nflverse_game_ids=("2026_03_SEA_LA",),
        snapshot_roles=("t90",),
    )


def _feature_snapshot(event: dict, kickoff: datetime) -> dict:
    as_of = kickoff - timedelta(minutes=90)
    features = {column: 0.0 for column in NFL_GAME_FEATURE_COLUMNS}
    features.update(
        {
            "home_prior_games": 2.0,
            "away_prior_games": 2.0,
            "home_plays_prior": 64.0,
            "away_plays_prior": 63.0,
            "home_drives_prior": 11.0,
            "away_drives_prior": 11.0,
            "home_points_for_prior": 24.0,
            "away_points_for_prior": 21.0,
            "home_points_against_prior": 20.0,
            "away_points_against_prior": 23.0,
            "roof_outdoors": 0.0,
            "surface_grass": 0.0,
        }
    )
    missingness = {"baseline_features": False, "context_inactives": True}
    source_manifest = {
        "schema_version": 1,
        "operating_mode": "zero_stake_shadow",
        "fixture": "paper-prediction-contract",
        "canonical_event_id": event["id"],
        "canonical_event_start": kickoff.isoformat(),
        "cutoff_role": "t90",
        "as_of": as_of.isoformat(),
        "nflverse_schedule_lines_used_as_prices": False,
    }
    source_hash = nfl_pregame_source_manifest_sha256(source_manifest)
    return {
        "id": 42,
        "sport_key": "nfl",
        "canonical_event_id": event["id"],
        "feature_version": NFL_PREGAME_FEATURE_VERSION,
        "cutoff_role": "t90",
        "as_of": as_of,
        "source_cutoff": as_of - timedelta(minutes=1),
        "features": features,
        "missingness": missingness,
        "leakage_safe": True,
        "canonical_event_start": kickoff,
        "context_source_cutoff": as_of - timedelta(minutes=2),
        "market_source_cutoff": None,
        "baseline_source_cutoff": as_of - timedelta(minutes=10),
        "source_manifest": source_manifest,
        "source_manifest_sha256": source_hash,
        "feature_sha256": nfl_pregame_feature_sha256(
            event_id=event["id"],
            cutoff_role="t90",
            as_of=as_of,
            features=features,
            missingness=missingness,
            source_manifest_sha256=source_hash,
        ),
        "operating_mode": "zero_stake_shadow",
    }


def _artifact_file(tmp_path: Path) -> Path:
    artifact = NFLGameDistributionArtifact(
        model_name=NFL_MODEL_NAME,
        model_version=NFL_MODEL_VERSION,
        operating_mode=NFL_MODEL_MODE,
        feature_version=NFL_FEATURE_VERSION,
        feature_columns=NFL_GAME_FEATURE_COLUMNS,
        train_end_season=2023,
        calibration_season=2024,
        holdout_season=2025,
        margin_model=BlendedPointModel(ConstantRegressor(3.0), ConstantRegressor(3.0), 0.5),
        total_model=BlendedPointModel(ConstantRegressor(44.0), ConstantRegressor(44.0), 0.5),
        residual_pairs=np.array(
            [[0.0, 0.0], [-3.0, 0.0], [3.0, 0.0], [-7.0, 2.0], [7.0, -2.0]],
            dtype=float,
        ),
    )
    path = tmp_path / "model.joblib"
    joblib.dump(artifact, path)
    return path


def _policy(_tmp_path: Path, digest: str):
    policy = load_nfl_paper_prediction_policy(DEFAULT_POLICY)
    return replace(
        policy,
        model_artifact_sha256=digest,
        policy_sha256=hashlib.sha256(f"fixture:{digest}".encode()).hexdigest(),
    )
