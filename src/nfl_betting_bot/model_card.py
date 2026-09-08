from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from nfl_betting_bot.features import NFL_FEATURE_VERSION
from nfl_betting_bot.pregame_features import (
    NFL_PREGAME_FEATURE_VERSION,
    NFL_PREGAME_OPERATING_MODE,
)
from nfl_betting_bot.walk_forward import (
    NFL_PHASE4_BENCHMARKS,
    NFL_PHASE4_MARKET_COLUMNS,
    NFL_WALK_FORWARD_VERSION,
    nfl_walk_forward_input_sha256,
    nfl_walk_forward_manifest_sha256,
    nfl_walk_forward_predictions_sha256,
)


NFL_MODEL_CARD_VERSION = "nfl-game-model-card-v0.1.0"
NFL_MODEL_CARD_EVIDENCE_KINDS = ("synthetic_fixture", "real_timestamp_matched")
_REQUIRED_ARTIFACT_FILES = (
    "canonical_features.csv",
    "predictions.csv",
    "metrics.json",
    "split_manifest.json",
    "provenance.json",
)
_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
_PROBABILITY_FAMILIES = (
    ("p_home_win", "p_away_win", "p_tie"),
    ("p_home_cover", "p_spread_push", "p_away_cover"),
    ("p_over", "p_total_push", "p_under"),
)


class NFLModelCardReviewError(ValueError):
    """Raised when Phase 4 evidence fails an integrity or governance review."""


@dataclass(frozen=True)
class NFLModelCardReview:
    card: dict[str, Any]
    verified_artifact_hashes: dict[str, str]


@dataclass(frozen=True)
class NFLModelCardFile:
    path: str
    sha256: str


def review_nfl_walk_forward_artifacts(
    artifact_dir: Path,
    *,
    evidence_kind: str,
    selected_benchmark: str,
    reviewer: str,
    reviewed_at: datetime,
    expected_source_commit: str | None = None,
) -> NFLModelCardReview:
    """Verify a Phase 4.1 artifact set and issue a fail-closed model-card decision."""

    if evidence_kind not in NFL_MODEL_CARD_EVIDENCE_KINDS:
        raise NFLModelCardReviewError(
            "evidence_kind must be one of: " + ", ".join(NFL_MODEL_CARD_EVIDENCE_KINDS)
        )
    if selected_benchmark not in NFL_PHASE4_BENCHMARKS:
        raise NFLModelCardReviewError("selected_benchmark is not a Phase 4 benchmark")
    if not reviewer.strip():
        raise NFLModelCardReviewError("reviewer cannot be empty")
    if reviewed_at.tzinfo is None or reviewed_at.utcoffset() is None:
        raise NFLModelCardReviewError("reviewed_at must include a timezone")
    if expected_source_commit is not None and not _COMMIT_PATTERN.fullmatch(expected_source_commit):
        raise NFLModelCardReviewError("expected_source_commit must be a 40-character commit")

    paths = {name: artifact_dir / name for name in _REQUIRED_ARTIFACT_FILES}
    missing_files = sorted(name for name, path in paths.items() if not path.is_file())
    if missing_files:
        raise NFLModelCardReviewError(
            "walk-forward artifact directory missing files: " + ", ".join(missing_files)
        )

    metrics = _load_json_object(paths["metrics.json"])
    split_manifest = _load_json_object(paths["split_manifest.json"])
    provenance = _load_json_object(paths["provenance.json"])
    verified_hashes = _verify_file_hashes(paths, provenance)
    _verify_top_level_contracts(
        metrics,
        split_manifest,
        provenance,
        expected_source_commit=expected_source_commit,
        evidence_kind=evidence_kind,
    )

    features = pd.read_csv(paths["canonical_features.csv"], float_precision="round_trip")
    predictions = pd.read_csv(paths["predictions.csv"], float_precision="round_trip")
    input_sha256 = nfl_walk_forward_input_sha256(features)
    predictions_sha256 = nfl_walk_forward_predictions_sha256(predictions)
    split_manifest_sha256 = nfl_walk_forward_manifest_sha256(split_manifest)
    _expect_equal("input hash", input_sha256, provenance["input_sha256"])
    _expect_equal("prediction hash", predictions_sha256, provenance["predictions_sha256"])
    _expect_equal(
        "split manifest hash",
        split_manifest_sha256,
        provenance["split_manifest_sha256"],
    )
    _expect_equal("split input hash", split_manifest["input_sha256"], input_sha256)
    input_provenance = _require_object(metrics, "input_provenance")
    _expect_equal(
        "metrics input hash",
        input_provenance["canonical_feature_frame_sha256"],
        input_sha256,
    )
    _expect_equal(
        "metrics prediction hash",
        input_provenance["predictions_sha256"],
        predictions_sha256,
    )
    _expect_equal(
        "metrics split hash",
        input_provenance["split_manifest_sha256"],
        split_manifest_sha256,
    )
    _expect_equal("metrics input rows", input_provenance.get("rows"), len(features))
    _expect_equal(
        "metrics schedule-line price flag",
        input_provenance.get("nflverse_schedule_lines_used_as_prices"),
        False,
    )

    _verify_prediction_contract(predictions)
    fold_review = _verify_folds(features, predictions, metrics, split_manifest)
    _verify_model_details(metrics, fold_review["fold_ids"])
    gate_review = _verify_gate_decision(metrics, selected_benchmark=selected_benchmark)
    economic_review = _economic_evidence_review(metrics)

    test_seasons = fold_review["test_seasons"]
    phase5_blockers: list[str] = []
    if evidence_kind != "real_timestamp_matched":
        phase5_blockers.append("evidence is synthetic fixture validation, not a real cohort")
    if len(test_seasons) < 2:
        phase5_blockers.append("fewer than two independent test seasons were reviewed")
    if not gate_review["passes_all"]:
        phase5_blockers.append("selected benchmark failed one or more predeclared gates")

    promotion_blockers = [
        "Phase 4 cannot authorize staking or model promotion",
        "prospective Phase 6 calibration, CLV, availability, and drawdown evidence is incomplete",
    ]
    promotion_blockers.extend(phase5_blockers)
    if not economic_review["complete"]:
        promotion_blockers.append("exact-price economic diagnostics are absent or incomplete")

    card = {
        "schema_version": 1,
        "model_card_version": NFL_MODEL_CARD_VERSION,
        "reviewed_at": reviewed_at.isoformat(),
        "reviewer": reviewer.strip(),
        "artifact_set_id": f"{NFL_WALK_FORWARD_VERSION}:{input_sha256[:16]}",
        "evidence_kind": evidence_kind,
        "operating_mode": NFL_PREGAME_OPERATING_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "artifact_integrity": {
            "verified": True,
            "benchmark_version": NFL_WALK_FORWARD_VERSION,
            "feature_version": NFL_PREGAME_FEATURE_VERSION,
            "source_commit": provenance.get("source_commit"),
            "input_sha256": input_sha256,
            "split_manifest_sha256": split_manifest_sha256,
            "predictions_sha256": predictions_sha256,
            "files": {name: {"sha256": digest} for name, digest in sorted(verified_hashes.items())},
            "nflverse_schedule_lines_used_as_prices": False,
            "executable_model_loaded": False,
        },
        "independent_holdout_review": fold_review,
        "statistical_gate_decision": gate_review,
        "economic_evidence": economic_review,
        "phase5_game_environment_dependency": {
            "eligible": not phase5_blockers,
            "status": "reviewed" if not phase5_blockers else "blocked",
            "blockers": phase5_blockers,
        },
        "promotion": {
            "eligible": False,
            "decision": "do_not_promote",
            "stake_units": 0,
            "blockers": list(dict.fromkeys(promotion_blockers)),
        },
        "residual_risks": [
            "NFL seasons are small and subgroup estimates can remain noisy",
            "identity, injury, QB, weather, and quote coverage can drift after review",
            "a statistical holdout result does not establish executable betting value",
            "serialized model loading remains outside this review path",
        ],
    }
    return NFLModelCardReview(card=card, verified_artifact_hashes=verified_hashes)


def save_nfl_model_card(review: NFLModelCardReview, output_file: Path) -> NFLModelCardFile:
    """Write a reviewed card once; existing evidence is never overwritten."""

    output_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        with output_file.open("x") as handle:
            json.dump(review.card, handle, indent=2, sort_keys=True)
            handle.write("\n")
    except FileExistsError as exc:
        raise NFLModelCardReviewError("model-card output already exists") from exc
    return NFLModelCardFile(path=str(output_file), sha256=_file_sha256(output_file))


def _verify_file_hashes(
    paths: dict[str, Path],
    provenance: dict[str, Any],
) -> dict[str, str]:
    declared = _require_object(provenance, "files")
    verified: dict[str, str] = {}
    for name in _REQUIRED_ARTIFACT_FILES[:-1]:
        metadata = declared.get(name)
        if not isinstance(metadata, dict) or not isinstance(metadata.get("sha256"), str):
            raise NFLModelCardReviewError(f"provenance missing file hash for {name}")
        if not _HASH_PATTERN.fullmatch(metadata["sha256"]):
            raise NFLModelCardReviewError(f"provenance hash for {name} is invalid")
        digest = _file_sha256(paths[name])
        _expect_equal(f"file hash for {name}", digest, metadata["sha256"])
        verified[name] = digest
    verified["provenance.json"] = _file_sha256(paths["provenance.json"])
    return verified


def _verify_top_level_contracts(
    metrics: dict[str, Any],
    split_manifest: dict[str, Any],
    provenance: dict[str, Any],
    *,
    expected_source_commit: str | None,
    evidence_kind: str,
) -> None:
    for source_name, source in (
        ("metrics", metrics),
        ("split manifest", split_manifest),
        ("provenance", provenance),
    ):
        _expect_equal(
            f"{source_name} benchmark version",
            source.get("benchmark_version"),
            NFL_WALK_FORWARD_VERSION,
        )
    _expect_equal(
        "metrics operating mode", metrics.get("operating_mode"), NFL_PREGAME_OPERATING_MODE
    )
    _expect_equal(
        "provenance operating mode",
        provenance.get("operating_mode"),
        NFL_PREGAME_OPERATING_MODE,
    )
    _expect_equal(
        "provenance feature version",
        provenance.get("feature_version"),
        NFL_PREGAME_FEATURE_VERSION,
    )
    _expect_equal(
        "provenance baseline feature version",
        provenance.get("baseline_feature_version"),
        NFL_FEATURE_VERSION,
    )
    _expect_equal(
        "provenance probability calibration",
        provenance.get("probability_calibration"),
        "calibration-season isotonic with identity fallback",
    )
    for source_name, source in (("metrics", metrics), ("provenance", provenance)):
        _expect_equal(f"{source_name} stake", source.get("stake_units"), 0)
    _expect_equal("provider requests", provenance.get("provider_requests_made"), 0)
    _expect_equal("paid credits", provenance.get("paid_credits_used"), 0)
    _expect_equal(
        "nflverse schedule-line price flag",
        provenance.get("nflverse_schedule_lines_used_as_prices"),
        False,
    )
    promotion = _require_object(metrics, "promotion")
    _expect_equal("walk-forward promotion eligibility", promotion.get("eligible"), False)
    _expect_equal("walk-forward promotion stake", promotion.get("stake_units"), 0)
    source_commit = provenance.get("source_commit")
    if expected_source_commit is not None:
        _expect_equal("source commit", source_commit, expected_source_commit)
    if evidence_kind == "real_timestamp_matched" and (
        not isinstance(source_commit, str) or not _COMMIT_PATTERN.fullmatch(source_commit)
    ):
        raise NFLModelCardReviewError("real evidence requires an exact source commit")


def _verify_prediction_contract(predictions: pd.DataFrame) -> None:
    required = {
        "fold_id",
        "test_season",
        "benchmark",
        "canonical_event_id",
        "nflverse_game_id",
        "cutoff_role",
        "as_of",
        "operating_mode",
        "stake_units",
        *{column for family in _PROBABILITY_FAMILIES for column in family},
    }
    missing = sorted(required - set(predictions.columns))
    if missing:
        raise NFLModelCardReviewError("prediction artifact missing columns: " + ", ".join(missing))
    if predictions.empty:
        raise NFLModelCardReviewError("prediction artifact cannot be empty")
    if set(predictions["benchmark"].astype(str)) != set(NFL_PHASE4_BENCHMARKS):
        raise NFLModelCardReviewError("prediction benchmark set is incomplete or unknown")
    if set(predictions["operating_mode"].astype(str)) != {NFL_PREGAME_OPERATING_MODE}:
        raise NFLModelCardReviewError("prediction operating mode is not zero-stake shadow")
    stake = pd.to_numeric(predictions["stake_units"], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(stake).all() or not np.allclose(stake, 0.0):
        raise NFLModelCardReviewError("prediction artifact contains a nonzero or invalid stake")
    if predictions.duplicated(["fold_id", "benchmark", "canonical_event_id"]).any():
        raise NFLModelCardReviewError("prediction artifact contains duplicate identities")
    if predictions["canonical_event_id"].astype(str).str.strip().eq("").any():
        raise NFLModelCardReviewError("prediction canonical identity cannot be empty")
    for columns in _PROBABILITY_FAMILIES:
        values = predictions[list(columns)].apply(pd.to_numeric, errors="coerce").to_numpy(float)
        finite_count = np.isfinite(values).sum(axis=1)
        if not np.isin(finite_count, [0, 3]).all():
            raise NFLModelCardReviewError("prediction probability family is partially populated")
        available = finite_count == 3
        if available.any():
            selected = values[available]
            if ((selected < 0) | (selected > 1)).any() or not np.allclose(
                selected.sum(axis=1), 1.0, atol=1e-8
            ):
                raise NFLModelCardReviewError("prediction probabilities are invalid")


def _verify_folds(
    features: pd.DataFrame,
    predictions: pd.DataFrame,
    metrics: dict[str, Any],
    split_manifest: dict[str, Any],
) -> dict[str, Any]:
    folds = split_manifest.get("folds")
    if not isinstance(folds, list) or not folds:
        raise NFLModelCardReviewError("split manifest must contain folds")
    config = _require_object(split_manifest, "config")
    if metrics.get("config") != config:
        raise NFLModelCardReviewError("metrics config disagrees with the split manifest")
    embargo_days = int(config.get("embargo_days", -1))
    if embargo_days < 0:
        raise NFLModelCardReviewError("split embargo is invalid")
    fold_ids: list[str] = []
    test_seasons: list[int] = []
    cutoff_roles: list[str] = []
    for fold in folds:
        if not isinstance(fold, dict):
            raise NFLModelCardReviewError("split fold must be an object")
        fold_id = str(fold.get("fold_id", ""))
        cutoff_role = str(fold.get("cutoff_role", ""))
        test_season = int(fold.get("test_season"))
        if not fold_id or fold_id in fold_ids:
            raise NFLModelCardReviewError("split fold IDs must be non-empty and unique")
        if fold.get("embargo_audit_passed") is not True:
            raise NFLModelCardReviewError(f"fold {fold_id} did not pass its embargo audit")
        if fold.get("cutoff_roles") != [cutoff_role]:
            raise NFLModelCardReviewError(f"fold {fold_id} mixes cutoff roles")
        calibration_season = int(fold.get("calibration_season"))
        train_seasons = [int(value) for value in fold.get("train_seasons", [])]
        if (
            calibration_season != test_season - 1
            or not train_seasons
            or any(value >= calibration_season for value in train_seasons)
        ):
            raise NFLModelCardReviewError(f"fold {fold_id} season ordering is invalid")
        _verify_fold_embargo(fold, embargo_days=embargo_days)
        _verify_fold_identity_sets(fold, fold_id=fold_id)
        _verify_fold_feature_partitions(
            features,
            fold,
            fold_id=fold_id,
            cutoff_role=cutoff_role,
        )
        _verify_fold_predictions(
            features,
            predictions,
            fold,
            fold_id=fold_id,
            cutoff_role=cutoff_role,
            test_season=test_season,
        )
        fold_ids.append(fold_id)
        test_seasons.append(test_season)
        cutoff_roles.append(cutoff_role)

    expected_test_seasons = sorted(int(value) for value in config.get("test_seasons", []))
    if sorted(set(test_seasons)) != expected_test_seasons:
        raise NFLModelCardReviewError("fold test seasons disagree with the frozen config")
    expected_pairs = {
        (role, season) for role in set(cutoff_roles) for season in expected_test_seasons
    }
    if set(zip(cutoff_roles, test_seasons, strict=True)) != expected_pairs:
        raise NFLModelCardReviewError("not every cutoff role has every frozen test season")
    fold_metrics = metrics.get("folds")
    if not isinstance(fold_metrics, list) or {
        str(row.get("fold_id")) for row in fold_metrics if isinstance(row, dict)
    } != set(fold_ids):
        raise NFLModelCardReviewError("metric folds disagree with the split manifest")
    return {
        "verified": True,
        "fold_ids": fold_ids,
        "fold_count": len(fold_ids),
        "test_seasons": sorted(set(test_seasons)),
        "cutoff_roles": sorted(set(cutoff_roles)),
        "embargo_days": embargo_days,
        "embargo_audit_passed": True,
        "test_outcomes_used_for_fit_or_calibration": False,
    }


def _verify_fold_embargo(fold: dict[str, Any], *, embargo_days: int) -> None:
    train_end = pd.Timestamp(fold["train_date_max"])
    calibration_start = pd.Timestamp(fold["calibration_date_min"])
    calibration_end = pd.Timestamp(fold["calibration_date_max"])
    test_start = pd.Timestamp(fold["test_date_min"])
    embargo = pd.Timedelta(days=embargo_days)
    if not train_end + embargo < calibration_start:
        raise NFLModelCardReviewError(f"fold {fold['fold_id']} train/calibration embargo failed")
    if not calibration_end + embargo < test_start:
        raise NFLModelCardReviewError(f"fold {fold['fold_id']} calibration/test embargo failed")


def _verify_fold_identity_sets(fold: dict[str, Any], *, fold_id: str) -> None:
    for prefix in ("", "canonical_"):
        train = set(str(value) for value in fold[f"train_{prefix}event_ids"])
        calibration = set(str(value) for value in fold[f"calibration_{prefix}event_ids"])
        test = set(str(value) for value in fold[f"test_{prefix}event_ids"])
        if train & calibration or train & test or calibration & test:
            raise NFLModelCardReviewError(f"fold {fold_id} has overlapping event identities")
        if len(train) != int(fold["train_games"]):
            raise NFLModelCardReviewError(f"fold {fold_id} train identity count is inconsistent")
        if len(calibration) != int(fold["calibration_games"]):
            raise NFLModelCardReviewError(
                f"fold {fold_id} calibration identity count is inconsistent"
            )
        if len(test) != int(fold["test_games"]):
            raise NFLModelCardReviewError(f"fold {fold_id} test identity count is inconsistent")


def _verify_fold_feature_partitions(
    features: pd.DataFrame,
    fold: dict[str, Any],
    *,
    fold_id: str,
    cutoff_role: str,
) -> None:
    role_features = features[features["cutoff_role"].astype(str) == cutoff_role]
    for partition in ("train", "calibration", "test"):
        event_ids = set(str(value) for value in fold[f"{partition}_event_ids"])
        canonical_ids = set(str(value) for value in fold[f"{partition}_canonical_event_ids"])
        selected = role_features[role_features["nflverse_game_id"].astype(str).isin(event_ids)]
        if len(selected) != int(fold[f"{partition}_games"]):
            raise NFLModelCardReviewError(f"fold {fold_id} {partition} feature row count differs")
        if set(selected["canonical_event_id"].astype(str)) != canonical_ids:
            raise NFLModelCardReviewError(
                f"fold {fold_id} {partition} canonical feature identities differ"
            )
        digest = nfl_walk_forward_input_sha256(selected)
        _expect_equal(f"fold {fold_id} {partition} hash", digest, fold[f"{partition}_sha256"])


def _verify_fold_predictions(
    features: pd.DataFrame,
    predictions: pd.DataFrame,
    fold: dict[str, Any],
    *,
    fold_id: str,
    cutoff_role: str,
    test_season: int,
) -> None:
    fold_predictions = predictions[predictions["fold_id"].astype(str) == fold_id]
    expected_nflverse = set(str(value) for value in fold["test_event_ids"])
    expected_canonical = set(str(value) for value in fold["test_canonical_event_ids"])
    for benchmark in NFL_PHASE4_BENCHMARKS:
        selected = fold_predictions[fold_predictions["benchmark"].astype(str) == benchmark]
        if set(selected["nflverse_game_id"].astype(str)) != expected_nflverse:
            raise NFLModelCardReviewError(
                f"fold {fold_id} {benchmark} nflverse prediction identities differ"
            )
        if set(selected["canonical_event_id"].astype(str)) != expected_canonical:
            raise NFLModelCardReviewError(
                f"fold {fold_id} {benchmark} canonical prediction identities differ"
            )
        if len(selected) != len(expected_nflverse):
            raise NFLModelCardReviewError(f"fold {fold_id} {benchmark} prediction count differs")
        if set(pd.to_numeric(selected["test_season"], errors="raise").astype(int)) != {test_season}:
            raise NFLModelCardReviewError(f"fold {fold_id} prediction season differs")
        if set(selected["cutoff_role"].astype(str)) != {cutoff_role}:
            raise NFLModelCardReviewError(f"fold {fold_id} prediction cutoff differs")
    feature_test = features[
        (pd.to_numeric(features["season"], errors="raise").astype(int) == test_season)
        & (features["cutoff_role"].astype(str) == cutoff_role)
    ]
    if set(feature_test["nflverse_game_id"].astype(str)) != expected_nflverse:
        raise NFLModelCardReviewError(f"fold {fold_id} feature identities differ")
    if set(feature_test["canonical_event_id"].astype(str)) != expected_canonical:
        raise NFLModelCardReviewError(f"fold {fold_id} canonical feature identities differ")


def _verify_model_details(metrics: dict[str, Any], fold_ids: list[str]) -> None:
    details = metrics.get("model_details")
    if not isinstance(details, list) or {
        str(row.get("fold_id")) for row in details if isinstance(row, dict)
    } != set(fold_ids):
        raise NFLModelCardReviewError("model details disagree with the split manifest")
    forbidden_features = set(NFL_PHASE4_MARKET_COLUMNS)
    expected_model_benchmarks = set(NFL_PHASE4_BENCHMARKS[:5])
    expected_calibration_classes = {
        "moneyline": set(_PROBABILITY_FAMILIES[0]),
        "spread": set(_PROBABILITY_FAMILIES[1]),
        "total": set(_PROBABILITY_FAMILIES[2]),
    }
    for fold in details:
        benchmarks = _require_object(fold, "benchmarks")
        if set(benchmarks) != expected_model_benchmarks:
            raise NFLModelCardReviewError("model detail benchmark set is incomplete or unknown")
        for benchmark, detail in benchmarks.items():
            if benchmark not in NFL_PHASE4_BENCHMARKS[:5] or not isinstance(detail, dict):
                raise NFLModelCardReviewError("model details contain an unknown benchmark")
            feature_columns = detail.get("feature_columns")
            if not isinstance(feature_columns, list) or not feature_columns:
                raise NFLModelCardReviewError("model feature manifest is missing")
            if forbidden_features & set(str(value) for value in feature_columns) or any(
                str(value).startswith("market_") for value in feature_columns
            ):
                raise NFLModelCardReviewError("learned model includes a prohibited market feature")
            calibration = _require_object(detail, "probability_calibration")
            _expect_equal("probability calibration method", calibration.get("method"), "isotonic")
            families = _require_object(calibration, "families")
            if set(families) != {"moneyline", "spread", "total"}:
                raise NFLModelCardReviewError("probability calibration families are incomplete")
            for family_name, family in families.items():
                if not isinstance(family, dict) or not isinstance(family.get("classes"), dict):
                    raise NFLModelCardReviewError("probability calibration class audit is missing")
                if set(family["classes"]) != expected_calibration_classes[family_name]:
                    raise NFLModelCardReviewError("probability calibration class set is incomplete")
                methods = {
                    value.get("method")
                    for value in family["classes"].values()
                    if isinstance(value, dict)
                }
                if not methods or not methods <= {"isotonic", "identity"}:
                    raise NFLModelCardReviewError("probability calibration method is invalid")


def _verify_gate_decision(
    metrics: dict[str, Any],
    *,
    selected_benchmark: str,
) -> dict[str, Any]:
    aggregate = _require_object(metrics, "aggregate")
    gates = _require_object(metrics, "gate_results")
    ranking = metrics.get("candidate_ranking")
    expected = set(NFL_PHASE4_BENCHMARKS)
    if set(aggregate) != expected or set(gates) != expected:
        raise NFLModelCardReviewError("aggregate metrics or gate results are incomplete")
    if (
        not isinstance(ranking, list)
        or {str(row.get("benchmark")) for row in ranking if isinstance(row, dict)} != expected
    ):
        raise NFLModelCardReviewError("candidate ranking is incomplete")
    config = _require_object(metrics, "config")
    predeclared = _require_object(metrics, "predeclared_gates")
    for key in (
        "minimum_test_games",
        "minimum_subgroup_games",
        "max_moneyline_ece",
        "minimum_probability_availability",
        "interval_80_min_coverage",
        "interval_80_max_coverage",
    ):
        _expect_equal(f"predeclared gate {key}", predeclared.get(key), config.get(key))
    for benchmark in NFL_PHASE4_BENCHMARKS:
        stored = gates[benchmark]
        if not isinstance(stored, dict) or not isinstance(stored.get("checks"), dict):
            raise NFLModelCardReviewError(f"{benchmark} gate result is invalid")
        recalculated = _recalculate_gate_checks(
            metrics,
            benchmark=benchmark,
            fold_count=len(metrics["folds"]),
        )
        if stored["checks"] != recalculated:
            raise NFLModelCardReviewError(f"{benchmark} gate checks differ from raw metrics")
        if stored.get("passes_all") is not all(recalculated.values()):
            raise NFLModelCardReviewError(f"{benchmark} gate summary is inconsistent")

    selected = gates[selected_benchmark]
    checks = selected["checks"]
    passes_all = all(checks.values())
    return {
        "selected_benchmark": selected_benchmark,
        "passes_all": passes_all,
        "checks": checks,
        "failed_checks": sorted(name for name, passed in checks.items() if not passed),
        "selection_basis": "predeclared gate review; ROI is not a promotion criterion",
    }


def _recalculate_gate_checks(
    metrics: dict[str, Any],
    *,
    benchmark: str,
    fold_count: int,
) -> dict[str, bool]:
    aggregate = _require_object(metrics, "aggregate")[benchmark]
    if not isinstance(aggregate, dict):
        raise NFLModelCardReviewError(f"{benchmark} aggregate metrics are invalid")
    config = _require_object(metrics, "config")
    max_ece = float(config["max_moneyline_ece"])
    minimum_availability = float(config["minimum_probability_availability"])
    subgroup_rows = metrics.get("subgroups")
    if not isinstance(subgroup_rows, list):
        raise NFLModelCardReviewError("subgroup metrics must be a list")
    minimum_subgroup_games = int(config["minimum_subgroup_games"])
    for row in subgroup_rows:
        if not isinstance(row, dict) or row.get("benchmark") != benchmark:
            continue
        expected_eligibility = int(row.get("games", 0)) >= minimum_subgroup_games
        if row.get("meets_minimum") is not expected_eligibility:
            raise NFLModelCardReviewError(
                f"{benchmark} subgroup eligibility differs from its sample size"
            )
    eligible_subgroup_ece = [
        float(row["moneyline_home_ece"])
        for row in subgroup_rows
        if isinstance(row, dict)
        and row.get("benchmark") == benchmark
        and int(row.get("games", 0)) >= minimum_subgroup_games
        and row.get("moneyline_home_ece") is not None
    ]
    maximum_subgroup_ece = max(eligible_subgroup_ece, default=float("inf"))
    checks = {
        "minimum_test_games": int(aggregate["games"])
        >= int(config["minimum_test_games"]) * fold_count,
        "moneyline_ece": float(aggregate.get("moneyline_home_ece", float("inf"))) <= max_ece,
        "moneyline_availability": float(aggregate.get("moneyline_availability", 0.0))
        >= minimum_availability,
        "spread_availability": float(aggregate.get("spread_availability", 0.0))
        >= minimum_availability,
        "total_availability": float(aggregate.get("total_availability", 0.0))
        >= minimum_availability,
        "eligible_subgroup_moneyline_ece": maximum_subgroup_ece <= max_ece,
    }
    if "margin_interval_80_coverage" in aggregate:
        interval_minimum = float(config["interval_80_min_coverage"])
        interval_maximum = float(config["interval_80_max_coverage"])
        checks["margin_interval_80_coverage"] = (
            interval_minimum <= float(aggregate["margin_interval_80_coverage"]) <= interval_maximum
        )
        checks["total_interval_80_coverage"] = (
            interval_minimum <= float(aggregate["total_interval_80_coverage"]) <= interval_maximum
        )
    return checks


def _economic_evidence_review(metrics: dict[str, Any]) -> dict[str, Any]:
    economic = metrics.get("economic_diagnostics")
    required = {
        "uses_exact_stored_quotes",
        "price_availability",
        "edge_distribution",
        "line_movement",
        "closing_line_value",
        "drawdown",
        "realized_roi",
    }
    complete = (
        isinstance(economic, dict)
        and required <= set(economic)
        and economic.get("uses_exact_stored_quotes") is True
        and economic.get("nflverse_schedule_lines_used_as_prices") is False
    )
    return {
        "complete": complete,
        "status": "reviewed_exact_prices" if complete else "not_available",
        "uses_exact_stored_quotes": bool(
            isinstance(economic, dict) and economic.get("uses_exact_stored_quotes") is True
        ),
        "nflverse_schedule_lines_used_as_prices": False,
        "diagnostics": economic if complete else None,
        "decision_rule": "economic results are reported separately and cannot promote alone",
    }


def _load_json_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise NFLModelCardReviewError(f"cannot read {path.name} as JSON") from exc
    if not isinstance(value, dict):
        raise NFLModelCardReviewError(f"{path.name} must contain a JSON object")
    return value


def _require_object(value: dict[str, Any], key: str) -> dict[str, Any]:
    selected = value.get(key)
    if not isinstance(selected, dict):
        raise NFLModelCardReviewError(f"{key} must be an object")
    return selected


def _expect_equal(label: str, actual: object, expected: object) -> None:
    if actual != expected:
        raise NFLModelCardReviewError(f"{label} mismatch")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
