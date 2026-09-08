from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.model_card import (
    NFLModelCardReviewError,
    review_nfl_walk_forward_artifacts,
    save_nfl_model_card,
)
from nfl_betting_bot.walk_forward import (
    nfl_walk_forward_manifest_sha256,
    run_nfl_walk_forward_benchmarks,
    save_nfl_walk_forward_artifacts,
)
from test_nfl_walk_forward import _config, _walk_forward_frame


REVIEWED_AT = datetime(2026, 9, 8, 16, 0, tzinfo=timezone.utc)
SOURCE_COMMIT = "a" * 40


@pytest.fixture(scope="module")
def artifact_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    output = tmp_path_factory.mktemp("nfl-model-card") / "walk-forward"
    result = run_nfl_walk_forward_benchmarks(_walk_forward_frame(), config=_config())
    save_nfl_walk_forward_artifacts(result, output, source_commit=SOURCE_COMMIT)
    return output


def test_model_card_verifies_artifacts_and_fails_closed_for_synthetic_evidence(
    artifact_dir: Path,
    tmp_path: Path,
) -> None:
    review = _review(artifact_dir)

    assert review.card["artifact_integrity"]["verified"] is True
    assert review.card["artifact_integrity"]["executable_model_loaded"] is False
    assert review.card["independent_holdout_review"]["test_seasons"] == [2024, 2025]
    assert review.card["independent_holdout_review"]["embargo_audit_passed"] is True
    assert review.card["economic_evidence"]["complete"] is False
    assert review.card["phase5_game_environment_dependency"]["eligible"] is False
    assert review.card["promotion"]["eligible"] is False
    assert review.card["promotion"]["stake_units"] == 0
    assert review.card["provider_requests_made"] == 0
    assert review.card["paid_credits_used"] == 0
    assert "artifact_directory" not in review.card

    saved = save_nfl_model_card(review, tmp_path / "model-card.json")
    assert len(saved.sha256) == 64
    with pytest.raises(NFLModelCardReviewError, match="already exists"):
        save_nfl_model_card(review, Path(saved.path))


def test_model_card_cli_is_offline_and_reports_blocked_status(
    artifact_dir: Path,
    tmp_path: Path,
) -> None:
    output_file = tmp_path / "model-card.json"
    result = CliRunner().invoke(
        app,
        [
            "model-card-review",
            "--artifact-dir",
            str(artifact_dir),
            "--output-file",
            str(output_file),
            "--evidence-kind",
            "synthetic_fixture",
            "--reviewed-at",
            REVIEWED_AT.isoformat(),
            "--expected-source-commit",
            SOURCE_COMMIT,
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["phase5_game_environment_dependency"]["eligible"] is False
    assert payload["promotion"]["eligible"] is False
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert output_file.exists()


def test_model_card_rejects_file_hash_tampering(artifact_dir: Path, tmp_path: Path) -> None:
    tampered = tmp_path / "tampered"
    shutil.copytree(artifact_dir, tampered)
    with (tampered / "predictions.csv").open("a") as handle:
        handle.write("\n")

    with pytest.raises(NFLModelCardReviewError, match="file hash for predictions.csv mismatch"):
        _review(tampered)


def test_model_card_rejects_holdout_identity_overlap_after_rehash(
    artifact_dir: Path,
    tmp_path: Path,
) -> None:
    tampered = tmp_path / "identity-overlap"
    shutil.copytree(artifact_dir, tampered)
    split = json.loads((tampered / "split_manifest.json").read_text())
    split["folds"][0]["train_event_ids"][0] = split["folds"][0]["test_event_ids"][0]
    _write_json(tampered / "split_manifest.json", split)
    _refresh_manifest_chain(tampered, split)

    with pytest.raises(NFLModelCardReviewError, match="overlapping event identities"):
        _review(tampered)


def test_model_card_rejects_market_feature_in_learned_model_manifest(
    artifact_dir: Path,
    tmp_path: Path,
) -> None:
    tampered = tmp_path / "market-feature"
    shutil.copytree(artifact_dir, tampered)
    metrics = json.loads((tampered / "metrics.json").read_text())
    metrics["model_details"][0]["benchmarks"]["linear_only"]["feature_columns"].append(
        "market_total"
    )
    _write_json(tampered / "metrics.json", metrics)
    provenance = json.loads((tampered / "provenance.json").read_text())
    provenance["files"]["metrics.json"]["sha256"] = _file_sha256(tampered / "metrics.json")
    _write_json(tampered / "provenance.json", provenance)

    with pytest.raises(NFLModelCardReviewError, match="prohibited market feature"):
        _review(tampered)


def test_model_card_recalculates_gates_instead_of_trusting_stored_flags(
    artifact_dir: Path,
    tmp_path: Path,
) -> None:
    tampered = tmp_path / "gate-tampering"
    shutil.copytree(artifact_dir, tampered)
    metrics = json.loads((tampered / "metrics.json").read_text())
    checks = metrics["gate_results"]["phase3_context_blend"]["checks"]
    checks["moneyline_ece"] = not checks["moneyline_ece"]
    metrics["gate_results"]["phase3_context_blend"]["passes_all"] = all(checks.values())
    _write_json(tampered / "metrics.json", metrics)
    provenance = json.loads((tampered / "provenance.json").read_text())
    provenance["files"]["metrics.json"]["sha256"] = _file_sha256(tampered / "metrics.json")
    _write_json(tampered / "provenance.json", provenance)

    with pytest.raises(NFLModelCardReviewError, match="gate checks differ from raw metrics"):
        _review(tampered)


def test_model_card_recalculates_subgroup_eligibility_from_sample_size(
    artifact_dir: Path,
    tmp_path: Path,
) -> None:
    tampered = tmp_path / "subgroup-eligibility-tampering"
    shutil.copytree(artifact_dir, tampered)
    metrics = json.loads((tampered / "metrics.json").read_text())
    row = next(
        value
        for value in metrics["subgroups"]
        if value["benchmark"] == "phase3_context_blend" and value["meets_minimum"]
    )
    row["meets_minimum"] = False
    _write_json(tampered / "metrics.json", metrics)
    provenance = json.loads((tampered / "provenance.json").read_text())
    provenance["files"]["metrics.json"]["sha256"] = _file_sha256(
        tampered / "metrics.json"
    )
    _write_json(tampered / "provenance.json", provenance)

    with pytest.raises(NFLModelCardReviewError, match="eligibility differs from its sample size"):
        _review(tampered)


def _review(artifact_dir: Path):
    return review_nfl_walk_forward_artifacts(
        artifact_dir,
        evidence_kind="synthetic_fixture",
        selected_benchmark="phase3_context_blend",
        reviewer="test-reviewer",
        reviewed_at=REVIEWED_AT,
        expected_source_commit=SOURCE_COMMIT,
    )


def _refresh_manifest_chain(artifact_dir: Path, split: dict) -> None:
    split_hash = nfl_walk_forward_manifest_sha256(split)
    metrics = json.loads((artifact_dir / "metrics.json").read_text())
    metrics["input_provenance"]["split_manifest_sha256"] = split_hash
    _write_json(artifact_dir / "metrics.json", metrics)
    provenance = json.loads((artifact_dir / "provenance.json").read_text())
    provenance["split_manifest_sha256"] = split_hash
    provenance["files"]["split_manifest.json"]["sha256"] = _file_sha256(
        artifact_dir / "split_manifest.json"
    )
    provenance["files"]["metrics.json"]["sha256"] = _file_sha256(artifact_dir / "metrics.json")
    _write_json(artifact_dir / "provenance.json", provenance)


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()
