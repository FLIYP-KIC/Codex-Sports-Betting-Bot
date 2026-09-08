from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd
from sklearn.compose import TransformedTargetRegressor
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from nfl_betting_bot.features import NFL_FEATURE_VERSION, NFL_GAME_FEATURE_COLUMNS
from nfl_betting_bot.modeling import BlendedPointModel
from nfl_betting_bot.pregame_features import (
    NFL_PREGAME_FEATURE_VERSION,
    NFL_PREGAME_OPERATING_MODE,
)


NFL_WALK_FORWARD_VERSION = "nfl-walk-forward-v0.1.0"
NFL_PHASE4_CONTEXT_FEATURE_COLUMNS = tuple(
    f"{side}_{suffix}"
    for side in ("home", "away")
    for suffix in (
        "qb_starter_probability",
        "practice_dnp_count",
        "practice_limited_count",
        "injury_out_count",
        "injury_questionable_count",
        "inactive_count",
        "active_roster_count",
        "expected_starter_count",
        "ol_expected_starters",
        "ol_continuity",
        "coach_prior_neutral_pass_rate",
        "coach_prior_early_down_pass_rate",
        "rest_days",
        "travel_miles",
        "timezone_displacement_hours",
        "short_week",
    )
) + (
    "weather_temperature_f",
    "weather_wind_mph",
    "weather_precipitation_probability",
    "weather_high_wind",
)
NFL_PHASE4_MISSINGNESS_COLUMNS = tuple(
    f"missing_{side}_{suffix}"
    for side in ("home", "away")
    for suffix in (
        "qb_status",
        "practice",
        "injury",
        "inactive",
        "roster",
        "depth_chart",
        "offensive_line",
        "ol_continuity",
        "coaching",
        "coaching_tendencies",
        "prior_schedule",
        "travel",
    )
) + (
    "missing_venue",
    "missing_weather",
)
NFL_PHASE4_MODEL_FEATURE_COLUMNS = tuple(
    dict.fromkeys(
        (
            *NFL_GAME_FEATURE_COLUMNS,
            *NFL_PHASE4_CONTEXT_FEATURE_COLUMNS,
            *NFL_PHASE4_MISSINGNESS_COLUMNS,
        )
    )
)
NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS = (
    "missing_market_moneyline",
    "missing_market_spread",
    "missing_market_total",
)
NFL_PHASE4_MARKET_COLUMNS = (
    "market_home_win_probability",
    "market_home_cover_probability",
    "market_over_probability",
    "market_home_spread",
    "market_total",
    "market_moneyline_book_count",
    "market_spread_book_count",
    "market_total_book_count",
)
NFL_PHASE4_BENCHMARKS = (
    "elo_only",
    "linear_only",
    "tree_only",
    "phase1_blend",
    "phase3_context_blend",
    "market_no_vig",
    "model_market_blend",
)
_PROBABILITY_FAMILY_COLUMNS = {
    "moneyline": ("p_home_win", "p_away_win", "p_tie"),
    "spread": ("p_home_cover", "p_spread_push", "p_away_cover"),
    "total": ("p_over", "p_total_push", "p_under"),
}
_POINT_BENCHMARKS = NFL_PHASE4_BENCHMARKS[:5]
_FIXED_ROLE_OFFSETS = {
    "t72": pd.Timedelta(hours=72),
    "t24": pd.Timedelta(hours=24),
    "t90": pd.Timedelta(minutes=90),
    "t30": pd.Timedelta(minutes=30),
    "t5": pd.Timedelta(minutes=5),
}
_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class NFLWalkForwardContractError(ValueError):
    """Raised when evaluation inputs violate a temporal or provenance contract."""


@dataclass(frozen=True)
class NFLWalkForwardConfig:
    test_seasons: tuple[int, ...]
    embargo_days: int = 7
    minimum_train_games: int = 100
    minimum_calibration_games: int = 25
    minimum_test_games: int = 25
    minimum_subgroup_games: int = 25
    simulation_samples: int = 1000
    tree_max_iter: int = 150
    max_moneyline_ece: float = 0.12
    minimum_probability_availability: float = 0.80
    interval_80_min_coverage: float = 0.70
    interval_80_max_coverage: float = 0.90
    model_weight_candidates: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0)

    def __post_init__(self) -> None:
        if not self.test_seasons or tuple(sorted(set(self.test_seasons))) != self.test_seasons:
            raise ValueError("test_seasons must be non-empty, unique, and sorted")
        if self.embargo_days < 0:
            raise ValueError("embargo_days cannot be negative")
        if (
            min(
                self.minimum_train_games,
                self.minimum_calibration_games,
                self.minimum_test_games,
                self.minimum_subgroup_games,
            )
            < 1
        ):
            raise ValueError("walk-forward minimum sample sizes must be positive")
        if self.simulation_samples < 250:
            raise ValueError("simulation_samples must be at least 250")
        if self.tree_max_iter < 10:
            raise ValueError("tree_max_iter must be at least 10")
        if not 0 <= self.max_moneyline_ece <= 1:
            raise ValueError("max_moneyline_ece must be between zero and one")
        if not 0 <= self.minimum_probability_availability <= 1:
            raise ValueError("minimum_probability_availability must be between zero and one")
        if not 0 <= self.interval_80_min_coverage <= self.interval_80_max_coverage <= 1:
            raise ValueError("interval coverage bounds are invalid")
        if not self.model_weight_candidates or any(
            value < 0 or value > 1 for value in self.model_weight_candidates
        ):
            raise ValueError("model_weight_candidates must be probabilities")


@dataclass(frozen=True)
class NFLWalkForwardResult:
    canonical_features: pd.DataFrame
    predictions: pd.DataFrame
    metrics: dict[str, Any]
    split_manifest: dict[str, Any]
    input_sha256: str
    split_manifest_sha256: str
    predictions_sha256: str


@dataclass(frozen=True)
class NFLWalkForwardArtifactFiles:
    output_dir: str
    features_path: str
    predictions_path: str
    metrics_path: str
    split_manifest_path: str
    provenance_path: str
    hashes: dict[str, str]


@dataclass(frozen=True)
class _PointBenchmark:
    margin_model: Any
    total_model: Any
    residual_pairs: np.ndarray
    feature_columns: tuple[str, ...]
    details: dict[str, Any]


@dataclass(frozen=True)
class _ProbabilityCalibration:
    calibrators: dict[str, IsotonicRegression | None]
    details: dict[str, Any]


def run_nfl_walk_forward_benchmarks(
    frame: pd.DataFrame,
    *,
    config: NFLWalkForwardConfig,
) -> NFLWalkForwardResult:
    """Run frozen expanding folds without using a future outcome to make a prediction."""

    canonical = validate_nfl_walk_forward_frame(frame)
    input_sha256 = _frame_sha256(canonical)
    fold_manifests: list[dict[str, Any]] = []
    fold_predictions: list[pd.DataFrame] = []
    fold_metrics: list[dict[str, Any]] = []
    model_details: list[dict[str, Any]] = []

    for cutoff_role in sorted(canonical["cutoff_role"].astype(str).unique()):
        for test_season in config.test_seasons:
            fold_id = f"{cutoff_role}-test-{test_season}"
            train, calibration, test, manifest = _split_fold(
                canonical,
                cutoff_role=cutoff_role,
                test_season=test_season,
                config=config,
            )
            point_benchmarks = _fit_point_benchmarks(train, calibration, config=config)
            point_predictions: dict[str, pd.DataFrame] = {}
            calibrated_predictions: dict[str, pd.DataFrame] = {}
            probability_calibration: dict[str, _ProbabilityCalibration] = {}
            for name, fitted in point_benchmarks.items():
                raw_calibration = _predict_point_benchmark(
                    calibration,
                    benchmark=name,
                    fold_id=f"{fold_id}-calibration",
                    fitted=fitted,
                    simulation_samples=config.simulation_samples,
                )
                probability_calibrator = _fit_probability_calibration(
                    raw_calibration,
                    minimum_games=config.minimum_calibration_games,
                )
                raw_test = _predict_point_benchmark(
                    test,
                    benchmark=name,
                    fold_id=fold_id,
                    fitted=fitted,
                    simulation_samples=config.simulation_samples,
                )
                probability_calibration[name] = probability_calibrator
                calibrated_predictions[name] = _apply_probability_calibration(
                    raw_calibration,
                    probability_calibrator,
                )
                point_predictions[name] = _apply_probability_calibration(
                    raw_test,
                    probability_calibrator,
                )
            calibration_model = calibrated_predictions["phase3_context_blend"]
            market_calibration = _market_benchmark_predictions(
                calibration,
                benchmark="market_no_vig",
                fold_id=f"{fold_id}-calibration",
            )
            model_weight = _select_model_market_weight(
                calibration_model,
                market_calibration,
                candidates=config.model_weight_candidates,
            )
            market_test = _market_benchmark_predictions(
                test,
                benchmark="market_no_vig",
                fold_id=fold_id,
            )
            blended_test = _blend_model_and_market_predictions(
                point_predictions["phase3_context_blend"],
                market_test,
                model_weight=model_weight,
            )
            predictions = pd.concat(
                [
                    *(point_predictions[name] for name in _POINT_BENCHMARKS),
                    market_test,
                    blended_test,
                ],
                ignore_index=True,
            ).sort_values(["benchmark", "game_date", "nflverse_game_id"])
            predictions = predictions.reset_index(drop=True)
            if not (predictions["operating_mode"] == NFL_PREGAME_OPERATING_MODE).all():
                raise RuntimeError("walk-forward prediction escaped zero-stake mode")
            if float(predictions["stake_units"].sum()) != 0:
                raise RuntimeError("walk-forward benchmark emitted a nonzero stake")

            fold_manifests.append(manifest)
            fold_predictions.append(predictions)
            fold_metrics.append(
                {
                    "fold_id": fold_id,
                    "cutoff_role": cutoff_role,
                    "test_season": test_season,
                    "model_market_model_weight": model_weight,
                    "benchmarks": _benchmark_metric_map(predictions),
                }
            )
            model_details.append(
                {
                    "fold_id": fold_id,
                    "cutoff_role": cutoff_role,
                    "model_market_model_weight": model_weight,
                    "benchmarks": {
                        name: {
                            **fitted.details,
                            "probability_calibration": probability_calibration[name].details,
                        }
                        for name, fitted in point_benchmarks.items()
                    },
                }
            )

    all_predictions = pd.concat(fold_predictions, ignore_index=True).sort_values(
        ["test_season", "benchmark", "game_date", "nflverse_game_id"]
    )
    all_predictions = all_predictions.reset_index(drop=True)
    split_manifest = {
        "schema_version": 1,
        "benchmark_version": NFL_WALK_FORWARD_VERSION,
        "input_sha256": input_sha256,
        "config": _config_payload(config),
        "folds": fold_manifests,
    }
    split_manifest_sha256 = _json_sha256(split_manifest)
    predictions_sha256 = _frame_sha256(all_predictions)
    aggregate = _benchmark_metric_map(all_predictions)
    subgroup_metrics = _subgroup_metrics(
        all_predictions,
        minimum_games=config.minimum_subgroup_games,
    )
    ranking = _benchmark_ranking(aggregate)
    gate_results = _gate_results(
        aggregate,
        subgroup_metrics=subgroup_metrics,
        fold_count=len(fold_manifests),
        config=config,
    )
    metrics = {
        "schema_version": 1,
        "benchmark_version": NFL_WALK_FORWARD_VERSION,
        "operating_mode": NFL_PREGAME_OPERATING_MODE,
        "stake_units": 0,
        "input_provenance": {
            "rows": len(canonical),
            "date_min": str(canonical["game_date"].min().date()),
            "date_max": str(canonical["game_date"].max().date()),
            "feature_version": NFL_PREGAME_FEATURE_VERSION,
            "baseline_feature_version": NFL_FEATURE_VERSION,
            "canonical_feature_frame_sha256": input_sha256,
            "split_manifest_sha256": split_manifest_sha256,
            "predictions_sha256": predictions_sha256,
            "nflverse_schedule_lines_used_as_prices": False,
        },
        "config": _config_payload(config),
        "folds": fold_metrics,
        "aggregate": aggregate,
        "subgroups": subgroup_metrics,
        "candidate_ranking": ranking,
        "model_details": model_details,
        "predeclared_gates": {
            "minimum_test_games": config.minimum_test_games,
            "minimum_subgroup_games": config.minimum_subgroup_games,
            "max_moneyline_ece": config.max_moneyline_ece,
            "minimum_probability_availability": config.minimum_probability_availability,
            "interval_80_min_coverage": config.interval_80_min_coverage,
            "interval_80_max_coverage": config.interval_80_max_coverage,
        },
        "gate_results": gate_results,
        "promotion": {
            "eligible": False,
            "status": NFL_PREGAME_OPERATING_MODE,
            "stake_units": 0,
            "blockers": [
                "Phase 4.1 produces benchmark evidence but does not promote a model",
                "Phase 4.2 independent model-card review is incomplete",
                "prospective 2026 fixed-cutoff evidence is incomplete",
            ],
        },
    }
    return NFLWalkForwardResult(
        canonical_features=canonical,
        predictions=all_predictions,
        metrics=metrics,
        split_manifest=split_manifest,
        input_sha256=input_sha256,
        split_manifest_sha256=split_manifest_sha256,
        predictions_sha256=predictions_sha256,
    )


def nfl_walk_forward_input_sha256(frame: pd.DataFrame) -> str:
    """Validate and hash an evaluation frame using the versioned canonical ordering."""

    return _frame_sha256(validate_nfl_walk_forward_frame(frame))


def nfl_walk_forward_predictions_sha256(frame: pd.DataFrame) -> str:
    """Hash persisted predictions after restoring their canonical timestamp types."""

    canonical = frame.copy()
    required = {"game_date", "as_of", "benchmark", "nflverse_game_id", "cutoff_role"}
    missing = sorted(required - set(canonical.columns))
    if missing:
        raise NFLWalkForwardContractError(
            "NFL prediction frame missing columns: " + ", ".join(missing)
        )
    for column in ("game_date", "as_of"):
        canonical[column] = pd.to_datetime(canonical[column], utc=True, errors="raise")
    return _frame_sha256(canonical)


def nfl_walk_forward_manifest_sha256(payload: Any) -> str:
    """Hash a JSON-compatible manifest with the Phase 4 canonical encoding."""

    return _json_sha256(payload)


def validate_nfl_walk_forward_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Normalize and fail closed on incomplete point-in-time evaluation rows."""

    required = {
        "canonical_event_id",
        "nflverse_game_id",
        "season",
        "week",
        "game_date",
        "home_team",
        "away_team",
        "canonical_event_start",
        "cutoff_role",
        "as_of",
        "source_cutoff",
        "feature_version",
        "baseline_feature_version",
        "source_manifest_sha256",
        "feature_sha256",
        "operating_mode",
        "leakage_safe",
        "nflverse_schedule_lines_used_as_prices",
        "market_price_source",
        "market_snapshot_role",
        "context_source_cutoff",
        "market_source_cutoff",
        "baseline_source_cutoff",
        "home_margin",
        "total_points",
        "label_home_win",
        "label_away_win",
        "label_tie",
        *NFL_PHASE4_MODEL_FEATURE_COLUMNS,
        *NFL_PHASE4_MARKET_COLUMNS,
        *NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS,
    }
    missing = sorted(required - set(frame.columns))
    if missing:
        raise NFLWalkForwardContractError(
            "NFL walk-forward frame missing columns: " + ", ".join(missing)
        )
    if frame.empty:
        raise NFLWalkForwardContractError("NFL walk-forward frame cannot be empty")

    canonical = frame.copy()
    for column in ("game_date", "canonical_event_start", "as_of", "source_cutoff"):
        canonical[column] = pd.to_datetime(canonical[column], utc=True, errors="raise")
    for column in ("context_source_cutoff", "market_source_cutoff", "baseline_source_cutoff"):
        if column in canonical:
            canonical[column] = pd.to_datetime(canonical[column], utc=True, errors="coerce")
            invalid = frame[column].notna() & canonical[column].isna()
            if invalid.any():
                raise NFLWalkForwardContractError(f"{column} contains an invalid timestamp")
            if (
                canonical[column].dropna() > canonical.loc[canonical[column].notna(), "as_of"]
            ).any():
                raise NFLWalkForwardContractError(f"{column} exceeds as_of")
            if (
                canonical[column].dropna()
                > canonical.loc[canonical[column].notna(), "source_cutoff"]
            ).any():
                raise NFLWalkForwardContractError(f"{column} exceeds source_cutoff")
    if canonical["baseline_source_cutoff"].isna().any():
        raise NFLWalkForwardContractError("baseline_source_cutoff is required")

    canonical["season"] = pd.to_numeric(canonical["season"], errors="raise").astype(int)
    canonical["week"] = pd.to_numeric(canonical["week"], errors="raise").astype(int)
    if (canonical["week"] < 1).any():
        raise NFLWalkForwardContractError("week must be positive")
    if canonical.duplicated(["nflverse_game_id", "cutoff_role"]).any():
        raise NFLWalkForwardContractError("duplicate event/cutoff rows are prohibited")
    if canonical.duplicated(["canonical_event_id", "cutoff_role"]).any():
        raise NFLWalkForwardContractError("duplicate canonical event/cutoff rows are prohibited")
    if (
        canonical.groupby("nflverse_game_id")["canonical_event_id"].nunique().gt(1).any()
        or canonical.groupby("canonical_event_id")["nflverse_game_id"].nunique().gt(1).any()
    ):
        raise NFLWalkForwardContractError(
            "canonical event and nflverse game identities must be one-to-one"
        )
    if canonical["canonical_event_id"].astype(str).str.strip().eq("").any():
        raise NFLWalkForwardContractError("canonical_event_id cannot be empty")
    if (canonical["home_team"].astype(str) == canonical["away_team"].astype(str)).any():
        raise NFLWalkForwardContractError("home and away teams must differ")
    if set(canonical["feature_version"].astype(str)) != {NFL_PREGAME_FEATURE_VERSION}:
        raise NFLWalkForwardContractError(f"feature_version must be {NFL_PREGAME_FEATURE_VERSION}")
    if set(canonical["baseline_feature_version"].astype(str)) != {NFL_FEATURE_VERSION}:
        raise NFLWalkForwardContractError(f"baseline_feature_version must be {NFL_FEATURE_VERSION}")
    if set(canonical["operating_mode"].astype(str)) != {NFL_PREGAME_OPERATING_MODE}:
        raise NFLWalkForwardContractError("walk-forward input must remain zero_stake_shadow")

    for column in (
        "leakage_safe",
        "nflverse_schedule_lines_used_as_prices",
        *NFL_PHASE4_MISSINGNESS_COLUMNS,
        *NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS,
    ):
        canonical[column] = canonical[column].map(lambda value: _parse_bool(value, column))
    if not canonical["leakage_safe"].all():
        raise NFLWalkForwardContractError("every input row must be leakage_safe")
    if canonical["nflverse_schedule_lines_used_as_prices"].any():
        raise NFLWalkForwardContractError("nflverse schedule lines cannot be prices or features")
    if set(canonical["market_price_source"].astype(str)) != {"sports_market_quotes"}:
        raise NFLWalkForwardContractError(
            "market probabilities and lines must come from sports_market_quotes"
        )
    if not (
        canonical["market_snapshot_role"].astype(str) == canonical["cutoff_role"].astype(str)
    ).all():
        raise NFLWalkForwardContractError("market snapshot role must equal feature cutoff role")
    if (canonical["source_cutoff"] > canonical["as_of"]).any():
        raise NFLWalkForwardContractError("source_cutoff exceeds as_of")
    if (canonical["as_of"] >= canonical["canonical_event_start"]).any():
        raise NFLWalkForwardContractError("feature snapshot must precede kickoff")
    _validate_role_cutoffs(canonical)

    for column in ("source_manifest_sha256", "feature_sha256"):
        if (
            not canonical[column]
            .astype(str)
            .map(lambda value: bool(_HASH_PATTERN.fullmatch(value)))
            .all()
        ):
            raise NFLWalkForwardContractError(f"{column} must contain SHA-256 values")
    numeric_columns = {
        "home_margin",
        "total_points",
        "label_home_win",
        "label_away_win",
        "label_tie",
        *NFL_PHASE4_MODEL_FEATURE_COLUMNS,
        *NFL_PHASE4_MARKET_COLUMNS,
    }
    for column in numeric_columns:
        canonical[column] = pd.to_numeric(canonical[column], errors="coerce")
    required_finite = [
        "home_margin",
        "total_points",
        "label_home_win",
        "label_away_win",
        "label_tie",
        *NFL_PHASE4_MODEL_FEATURE_COLUMNS,
    ]
    if not np.isfinite(canonical[required_finite].to_numpy(dtype=float)).all():
        raise NFLWalkForwardContractError("required outcome or model features are non-finite")
    labels = canonical[["label_home_win", "label_away_win", "label_tie"]].to_numpy(dtype=float)
    if not np.isin(labels, [0.0, 1.0]).all() or not np.allclose(labels.sum(axis=1), 1.0):
        raise NFLWalkForwardContractError("moneyline labels must be one-hot")
    expected_labels = np.column_stack(
        [
            canonical["home_margin"] > 0,
            canonical["home_margin"] < 0,
            canonical["home_margin"] == 0,
        ]
    ).astype(float)
    if not np.array_equal(labels, expected_labels):
        raise NFLWalkForwardContractError("moneyline labels disagree with home_margin")
    if (canonical["total_points"] < canonical["home_margin"].abs()).any():
        raise NFLWalkForwardContractError("total_points is incompatible with home_margin")
    if (
        canonical.get("contains_postgame_corrections", pd.Series(False, index=canonical.index))
        .map(lambda value: _parse_bool(value, "contains_postgame_corrections"))
        .any()
    ):
        raise NFLWalkForwardContractError("postgame-corrected feature inputs are prohibited")
    _validate_market_columns(canonical)
    return canonical.sort_values(["game_date", "nflverse_game_id"]).reset_index(drop=True)


def load_nfl_walk_forward_frame(path: Path) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        return pd.read_parquet(path)
    if suffix == ".csv":
        return pd.read_csv(path)
    raise ValueError("walk-forward input must be a .parquet or .csv file")


def save_nfl_walk_forward_artifacts(
    result: NFLWalkForwardResult,
    output_dir: Path,
    *,
    source_commit: str | None,
) -> NFLWalkForwardArtifactFiles:
    """Write sanitized, hash-manifested evidence; never serialize executable models."""

    output_dir.mkdir(parents=True, exist_ok=False)
    features_path = output_dir / "canonical_features.csv"
    predictions_path = output_dir / "predictions.csv"
    metrics_path = output_dir / "metrics.json"
    split_manifest_path = output_dir / "split_manifest.json"
    provenance_path = output_dir / "provenance.json"
    result.canonical_features.to_csv(features_path, index=False, lineterminator="\n")
    result.predictions.to_csv(predictions_path, index=False, lineterminator="\n")
    metrics_path.write_text(json.dumps(result.metrics, indent=2, sort_keys=True) + "\n")
    split_manifest_path.write_text(
        json.dumps(result.split_manifest, indent=2, sort_keys=True) + "\n"
    )
    hashes = {
        "canonical_features.csv": _file_sha256(features_path),
        "predictions.csv": _file_sha256(predictions_path),
        "metrics.json": _file_sha256(metrics_path),
        "split_manifest.json": _file_sha256(split_manifest_path),
    }
    provenance = {
        "schema_version": 1,
        "benchmark_version": NFL_WALK_FORWARD_VERSION,
        "feature_version": NFL_PREGAME_FEATURE_VERSION,
        "baseline_feature_version": NFL_FEATURE_VERSION,
        "operating_mode": NFL_PREGAME_OPERATING_MODE,
        "stake_units": 0,
        "probability_calibration": "calibration-season isotonic with identity fallback",
        "source_commit": source_commit,
        "input_sha256": result.input_sha256,
        "split_manifest_sha256": result.split_manifest_sha256,
        "predictions_sha256": result.predictions_sha256,
        "nflverse_schedule_lines_used_as_prices": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "files": {name: {"sha256": digest} for name, digest in hashes.items()},
    }
    provenance_path.write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
    hashes["provenance.json"] = _file_sha256(provenance_path)
    return NFLWalkForwardArtifactFiles(
        output_dir=str(output_dir),
        features_path=str(features_path),
        predictions_path=str(predictions_path),
        metrics_path=str(metrics_path),
        split_manifest_path=str(split_manifest_path),
        provenance_path=str(provenance_path),
        hashes=hashes,
    )


def _split_fold(
    frame: pd.DataFrame,
    *,
    cutoff_role: str,
    test_season: int,
    config: NFLWalkForwardConfig,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    frame = frame[frame["cutoff_role"].astype(str) == cutoff_role].copy()
    calibration_season = test_season - 1
    test = frame[frame["season"] == test_season].copy()
    calibration = frame[frame["season"] == calibration_season].copy()
    if test.empty or calibration.empty:
        raise NFLWalkForwardContractError(
            f"fold {test_season} requires calibration season {calibration_season} and test rows"
        )
    embargo = pd.Timedelta(days=config.embargo_days)
    test_start = test["game_date"].min()
    calibration = calibration[calibration["game_date"] < test_start - embargo]
    if calibration.empty:
        raise NFLWalkForwardContractError(f"fold {test_season} calibration emptied by embargo")
    calibration_start = calibration["game_date"].min()
    train = frame[
        (frame["season"] < calibration_season) & (frame["game_date"] < calibration_start - embargo)
    ].copy()
    if len(train) < config.minimum_train_games:
        raise NFLWalkForwardContractError(
            f"fold {test_season} has {len(train)} train games; "
            f"requires {config.minimum_train_games}"
        )
    if len(calibration) < config.minimum_calibration_games:
        raise NFLWalkForwardContractError(
            f"fold {test_season} has {len(calibration)} calibration games; "
            f"requires {config.minimum_calibration_games}"
        )
    if len(test) < config.minimum_test_games:
        raise NFLWalkForwardContractError(
            f"fold {test_season} has {len(test)} test games; requires {config.minimum_test_games}"
        )
    train_end = train["game_date"].max()
    calibration_end = calibration["game_date"].max()
    if not train_end + embargo < calibration_start:
        raise NFLWalkForwardContractError("train/calibration embargo audit failed")
    if not calibration_end + embargo < test_start:
        raise NFLWalkForwardContractError("calibration/test embargo audit failed")
    role_values = sorted(test["cutoff_role"].astype(str).unique())
    manifest = {
        "fold_id": f"{cutoff_role}-test-{test_season}",
        "cutoff_role": cutoff_role,
        "train_seasons": sorted(int(value) for value in train["season"].unique()),
        "calibration_season": calibration_season,
        "test_season": test_season,
        "embargo_days": config.embargo_days,
        "train_games": len(train),
        "calibration_games": len(calibration),
        "test_games": len(test),
        "train_date_max": train_end.isoformat(),
        "calibration_date_min": calibration_start.isoformat(),
        "calibration_date_max": calibration_end.isoformat(),
        "test_date_min": test_start.isoformat(),
        "cutoff_roles": role_values,
        "train_event_ids": sorted(train["nflverse_game_id"].astype(str)),
        "calibration_event_ids": sorted(calibration["nflverse_game_id"].astype(str)),
        "test_event_ids": sorted(test["nflverse_game_id"].astype(str)),
        "train_canonical_event_ids": sorted(train["canonical_event_id"].astype(str)),
        "calibration_canonical_event_ids": sorted(calibration["canonical_event_id"].astype(str)),
        "test_canonical_event_ids": sorted(test["canonical_event_id"].astype(str)),
        "train_sha256": _frame_sha256(train),
        "calibration_sha256": _frame_sha256(calibration),
        "test_sha256": _frame_sha256(test),
        "embargo_audit_passed": True,
    }
    return train, calibration, test, manifest


def _fit_point_benchmarks(
    train: pd.DataFrame,
    calibration: pd.DataFrame,
    *,
    config: NFLWalkForwardConfig,
) -> dict[str, _PointBenchmark]:
    specifications = {
        "elo_only": ("linear", ("elo_diff", "neutral_site")),
        "linear_only": ("linear", NFL_PHASE4_MODEL_FEATURE_COLUMNS),
        "tree_only": ("tree", NFL_PHASE4_MODEL_FEATURE_COLUMNS),
        "phase1_blend": ("blend", tuple(NFL_GAME_FEATURE_COLUMNS)),
        "phase3_context_blend": ("blend", NFL_PHASE4_MODEL_FEATURE_COLUMNS),
    }
    fitted: dict[str, _PointBenchmark] = {}
    for name, (kind, columns) in specifications.items():
        margin_model, margin_details = _fit_point_model(
            kind,
            train[list(columns)],
            train["home_margin"],
            calibration[list(columns)],
            calibration["home_margin"],
            tree_max_iter=config.tree_max_iter,
        )
        total_model, total_details = _fit_point_model(
            kind,
            train[list(columns)],
            train["total_points"],
            calibration[list(columns)],
            calibration["total_points"],
            tree_max_iter=config.tree_max_iter,
        )
        residual_pairs = np.column_stack(
            [
                calibration["home_margin"].to_numpy(dtype=float)
                - np.asarray(margin_model.predict(calibration[list(columns)]), dtype=float),
                calibration["total_points"].to_numpy(dtype=float)
                - np.asarray(total_model.predict(calibration[list(columns)]), dtype=float),
            ]
        )
        fitted[name] = _PointBenchmark(
            margin_model=margin_model,
            total_model=total_model,
            residual_pairs=residual_pairs,
            feature_columns=tuple(columns),
            details={
                "kind": kind,
                "feature_columns": list(columns),
                "margin": margin_details,
                "total": total_details,
                "residual_pairs": len(residual_pairs),
                "residual_correlation": _safe_correlation(residual_pairs),
            },
        )
    return fitted


def _fit_point_model(
    kind: str,
    train_features: pd.DataFrame,
    train_target: pd.Series,
    calibration_features: pd.DataFrame,
    calibration_target: pd.Series,
    *,
    tree_max_iter: int,
) -> tuple[Any, dict[str, Any]]:
    if kind == "linear":
        model = _linear_model()
        model.fit(train_features, train_target)
        return model, {"tree_weight": 0.0, "linear_weight": 1.0}
    if kind == "tree":
        model = _tree_model(tree_max_iter=tree_max_iter)
        model.fit(train_features, train_target)
        return model, {"tree_weight": 1.0, "linear_weight": 0.0}
    linear = _linear_model()
    tree = _tree_model(tree_max_iter=tree_max_iter)
    linear.fit(train_features, train_target)
    tree.fit(train_features, train_target)
    linear_prediction = np.asarray(linear.predict(calibration_features), dtype=float)
    tree_prediction = np.asarray(tree.predict(calibration_features), dtype=float)
    target = calibration_target.to_numpy(dtype=float)
    candidate_weights = np.linspace(0.0, 1.0, 21)
    tree_weight = float(
        min(
            candidate_weights,
            key=lambda weight: mean_absolute_error(
                target,
                (1 - weight) * linear_prediction + weight * tree_prediction,
            ),
        )
    )
    model = BlendedPointModel(linear=linear, tree=tree, tree_weight=tree_weight)
    return model, {"tree_weight": tree_weight, "linear_weight": 1 - tree_weight}


def _linear_model() -> TransformedTargetRegressor:
    return TransformedTargetRegressor(
        regressor=make_pipeline(
            SimpleImputer(strategy="median"),
            StandardScaler(),
            Ridge(alpha=8.0),
        ),
        transformer=StandardScaler(),
    )


def _tree_model(*, tree_max_iter: int) -> HistGradientBoostingRegressor:
    return HistGradientBoostingRegressor(
        learning_rate=0.04,
        max_iter=tree_max_iter,
        max_leaf_nodes=15,
        min_samples_leaf=20,
        l2_regularization=2.0,
        random_state=42,
    )


def _predict_point_benchmark(
    frame: pd.DataFrame,
    *,
    benchmark: str,
    fold_id: str,
    fitted: _PointBenchmark,
    simulation_samples: int,
) -> pd.DataFrame:
    columns = list(fitted.feature_columns)
    expected_margin = np.asarray(fitted.margin_model.predict(frame[columns]), dtype=float)
    expected_total = np.asarray(fitted.total_model.predict(frame[columns]), dtype=float)
    rows: list[dict[str, Any]] = []
    for index, (_, game) in enumerate(frame.reset_index(drop=True).iterrows()):
        seed_text = f"{NFL_WALK_FORWARD_VERSION}:{fold_id}:{benchmark}:{game['nflverse_game_id']}"
        seed = int(hashlib.sha256(seed_text.encode()).hexdigest()[:16], 16)
        rng = np.random.default_rng(seed)
        residual_indices = rng.integers(
            0,
            len(fitted.residual_pairs),
            size=simulation_samples,
        )
        residuals = fitted.residual_pairs[residual_indices]
        simulated_margin = expected_margin[index] + residuals[:, 0]
        simulated_total = np.maximum(0.0, expected_total[index] + residuals[:, 1])
        simulated_home = np.maximum(0, np.rint((simulated_total + simulated_margin) / 2))
        simulated_away = np.maximum(0, np.rint((simulated_total - simulated_margin) / 2))
        discrete_margin = simulated_home - simulated_away
        discrete_total = simulated_home + simulated_away
        row = _prediction_identity(game, benchmark=benchmark, fold_id=fold_id)
        row.update(
            {
                "predicted_home_margin": float(discrete_margin.mean()),
                "predicted_total_points": float(discrete_total.mean()),
                "margin_q10": float(np.quantile(discrete_margin, 0.10)),
                "margin_q50": float(np.quantile(discrete_margin, 0.50)),
                "margin_q90": float(np.quantile(discrete_margin, 0.90)),
                "total_q10": float(np.quantile(discrete_total, 0.10)),
                "total_q50": float(np.quantile(discrete_total, 0.50)),
                "total_q90": float(np.quantile(discrete_total, 0.90)),
                "p_home_win": float(np.mean(discrete_margin > 0)),
                "p_away_win": float(np.mean(discrete_margin < 0)),
                "p_tie": float(np.mean(discrete_margin == 0)),
            }
        )
        if not bool(game["missing_market_spread"]):
            spread_result = discrete_margin + float(game["market_home_spread"])
            row.update(
                {
                    "p_home_cover": float(np.mean(spread_result > 0)),
                    "p_spread_push": float(np.mean(spread_result == 0)),
                    "p_away_cover": float(np.mean(spread_result < 0)),
                }
            )
        if not bool(game["missing_market_total"]):
            total_result = discrete_total - float(game["market_total"])
            row.update(
                {
                    "p_over": float(np.mean(total_result > 0)),
                    "p_total_push": float(np.mean(total_result == 0)),
                    "p_under": float(np.mean(total_result < 0)),
                }
            )
        rows.append(row)
    return pd.DataFrame(rows)


def _market_benchmark_predictions(
    frame: pd.DataFrame,
    *,
    benchmark: str,
    fold_id: str,
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for _, game in frame.iterrows():
        row = _prediction_identity(game, benchmark=benchmark, fold_id=fold_id)
        if not bool(game["missing_market_moneyline"]):
            home = float(game["market_home_win_probability"])
            row.update({"p_home_win": home, "p_away_win": 1 - home, "p_tie": 0.0})
        if not bool(game["missing_market_spread"]):
            home = float(game["market_home_cover_probability"])
            row.update({"p_home_cover": home, "p_spread_push": 0.0, "p_away_cover": 1 - home})
        if not bool(game["missing_market_total"]):
            over = float(game["market_over_probability"])
            row.update({"p_over": over, "p_total_push": 0.0, "p_under": 1 - over})
        rows.append(row)
    return pd.DataFrame(rows)


def _fit_probability_calibration(
    predictions: pd.DataFrame,
    *,
    minimum_games: int,
) -> _ProbabilityCalibration:
    calibrators: dict[str, IsotonicRegression | None] = {}
    details: dict[str, Any] = {"method": "isotonic", "families": {}}
    families = _probability_family_actuals(predictions)
    for family, (probability_columns, actual) in families.items():
        probability = predictions[list(probability_columns)].to_numpy(dtype=float)
        available = np.isfinite(probability).all(axis=1)
        family_details: dict[str, Any] = {
            "available_games": int(available.sum()),
            "minimum_games": minimum_games,
            "classes": {},
        }
        for class_index, column in enumerate(probability_columns):
            selected_probability = probability[available, class_index]
            selected_actual = actual[available, class_index]
            reason: str | None = None
            if int(available.sum()) < minimum_games:
                reason = "insufficient_games"
            elif len(np.unique(selected_probability)) < 2:
                reason = "constant_probability"
            elif len(np.unique(selected_actual)) < 2:
                reason = "single_outcome_class"
            if reason is None:
                calibrator = IsotonicRegression(out_of_bounds="clip")
                calibrator.fit(selected_probability, selected_actual)
                calibrators[column] = calibrator
                family_details["classes"][column] = {"method": "isotonic", "reason": None}
            else:
                calibrators[column] = None
                family_details["classes"][column] = {"method": "identity", "reason": reason}
        details["families"][family] = family_details
    return _ProbabilityCalibration(calibrators=calibrators, details=details)


def _apply_probability_calibration(
    predictions: pd.DataFrame,
    calibration: _ProbabilityCalibration,
) -> pd.DataFrame:
    calibrated = predictions.copy()
    for probability_columns in _PROBABILITY_FAMILY_COLUMNS.values():
        probability = predictions[list(probability_columns)].to_numpy(dtype=float)
        available = np.isfinite(probability).all(axis=1)
        if not available.any():
            continue
        transformed = probability[available].copy()
        for class_index, column in enumerate(probability_columns):
            calibrator = calibration.calibrators[column]
            if calibrator is not None:
                transformed[:, class_index] = calibrator.transform(transformed[:, class_index])
        transformed = np.clip(transformed, 0.0, 1.0)
        sums = transformed.sum(axis=1, keepdims=True)
        zero_sum = sums[:, 0] <= 1e-12
        if zero_sum.any():
            transformed[zero_sum] = probability[available][zero_sum]
            sums = transformed.sum(axis=1, keepdims=True)
        transformed /= sums
        calibrated.loc[available, list(probability_columns)] = transformed
    return calibrated


def _probability_family_actuals(
    predictions: pd.DataFrame,
) -> dict[str, tuple[tuple[str, str, str], np.ndarray]]:
    return {
        "moneyline": (
            _PROBABILITY_FAMILY_COLUMNS["moneyline"],
            predictions[["label_home_win", "label_away_win", "label_tie"]].to_numpy(dtype=float),
        ),
        "spread": (
            _PROBABILITY_FAMILY_COLUMNS["spread"],
            np.column_stack(
                [
                    predictions["home_margin"] + predictions["market_home_spread"] > 0,
                    predictions["home_margin"] + predictions["market_home_spread"] == 0,
                    predictions["home_margin"] + predictions["market_home_spread"] < 0,
                ]
            ).astype(float),
        ),
        "total": (
            _PROBABILITY_FAMILY_COLUMNS["total"],
            np.column_stack(
                [
                    predictions["total_points"] > predictions["market_total"],
                    predictions["total_points"] == predictions["market_total"],
                    predictions["total_points"] < predictions["market_total"],
                ]
            ).astype(float),
        ),
    }


def _prediction_identity(
    game: pd.Series,
    *,
    benchmark: str,
    fold_id: str,
) -> dict[str, Any]:
    return {
        "fold_id": fold_id,
        "test_season": int(game["season"]),
        "benchmark": benchmark,
        "canonical_event_id": str(game["canonical_event_id"]),
        "nflverse_game_id": str(game["nflverse_game_id"]),
        "season": int(game["season"]),
        "week": int(game["week"]),
        "game_date": game["game_date"],
        "home_team": str(game["home_team"]),
        "away_team": str(game["away_team"]),
        "cutoff_role": str(game["cutoff_role"]),
        "market_price_source": str(game["market_price_source"]),
        "market_snapshot_role": str(game["market_snapshot_role"]),
        "as_of": game["as_of"],
        "source_manifest_sha256": str(game["source_manifest_sha256"]),
        "feature_sha256": str(game["feature_sha256"]),
        "home_margin": float(game["home_margin"]),
        "total_points": float(game["total_points"]),
        "label_home_win": float(game["label_home_win"]),
        "label_away_win": float(game["label_away_win"]),
        "label_tie": float(game["label_tie"]),
        "market_home_spread": _finite_or_nan(game["market_home_spread"]),
        "market_total": _finite_or_nan(game["market_total"]),
        "market_moneyline_book_count": float(game["market_moneyline_book_count"]),
        "market_spread_book_count": float(game["market_spread_book_count"]),
        "market_total_book_count": float(game["market_total_book_count"]),
        "missing_market_moneyline": bool(game["missing_market_moneyline"]),
        "missing_market_spread": bool(game["missing_market_spread"]),
        "missing_market_total": bool(game["missing_market_total"]),
        "home_qb_starter_probability": float(game["home_qb_starter_probability"]),
        "away_qb_starter_probability": float(game["away_qb_starter_probability"]),
        "missing_home_qb_status": bool(game["missing_home_qb_status"]),
        "missing_away_qb_status": bool(game["missing_away_qb_status"]),
        "weather_wind_mph": float(game["weather_wind_mph"]),
        "weather_precipitation_probability": float(game["weather_precipitation_probability"]),
        "operating_mode": NFL_PREGAME_OPERATING_MODE,
        "stake_units": 0.0,
        "predicted_home_margin": math.nan,
        "predicted_total_points": math.nan,
        "margin_q10": math.nan,
        "margin_q50": math.nan,
        "margin_q90": math.nan,
        "total_q10": math.nan,
        "total_q50": math.nan,
        "total_q90": math.nan,
        "p_home_win": math.nan,
        "p_away_win": math.nan,
        "p_tie": math.nan,
        "p_home_cover": math.nan,
        "p_spread_push": math.nan,
        "p_away_cover": math.nan,
        "p_over": math.nan,
        "p_total_push": math.nan,
        "p_under": math.nan,
    }


def _select_model_market_weight(
    model: pd.DataFrame,
    market: pd.DataFrame,
    *,
    candidates: Iterable[float],
) -> float:
    return float(
        min(
            candidates,
            key=lambda weight: _mean_probability_brier(
                _blend_model_and_market_predictions(
                    model,
                    market,
                    model_weight=float(weight),
                    benchmark="calibration_model_market_blend",
                )
            ),
        )
    )


def _blend_model_and_market_predictions(
    model: pd.DataFrame,
    market: pd.DataFrame,
    *,
    model_weight: float,
    benchmark: str = "model_market_blend",
) -> pd.DataFrame:
    if list(model["nflverse_game_id"]) != list(market["nflverse_game_id"]):
        raise RuntimeError("model and market prediction identities differ")
    blended = model.copy()
    blended["benchmark"] = benchmark
    markets = (
        (
            "missing_market_moneyline",
            ("p_home_win", "p_away_win", "p_tie"),
        ),
        (
            "missing_market_spread",
            ("p_home_cover", "p_spread_push", "p_away_cover"),
        ),
        (
            "missing_market_total",
            ("p_over", "p_total_push", "p_under"),
        ),
    )
    for missing_column, probability_columns in markets:
        available = ~market[missing_column].astype(bool)
        for column in probability_columns:
            blended.loc[available, column] = model_weight * model.loc[available, column].to_numpy(
                dtype=float
            ) + (1 - model_weight) * market.loc[available, column].to_numpy(dtype=float)
    return blended


def _benchmark_metric_map(predictions: pd.DataFrame) -> dict[str, dict[str, Any]]:
    return {
        benchmark: evaluate_nfl_benchmark_predictions(
            predictions[predictions["benchmark"] == benchmark]
        )
        for benchmark in NFL_PHASE4_BENCHMARKS
    }


def evaluate_nfl_benchmark_predictions(predictions: pd.DataFrame) -> dict[str, Any]:
    if predictions.empty:
        raise ValueError("cannot evaluate empty NFL benchmark predictions")
    result: dict[str, Any] = {"games": len(predictions)}
    _add_probability_metrics(
        result,
        predictions,
        prefix="moneyline",
        probability_columns=("p_home_win", "p_away_win", "p_tie"),
        actual=np.column_stack(
            [
                predictions["label_home_win"],
                predictions["label_away_win"],
                predictions["label_tie"],
            ]
        ).astype(float),
        calibration_probability_column="p_home_win",
        calibration_outcome_column="label_home_win",
    )
    spread_actual = np.column_stack(
        [
            predictions["home_margin"] + predictions["market_home_spread"] > 0,
            predictions["home_margin"] + predictions["market_home_spread"] == 0,
            predictions["home_margin"] + predictions["market_home_spread"] < 0,
        ]
    ).astype(float)
    _add_probability_metrics(
        result,
        predictions,
        prefix="spread",
        probability_columns=("p_home_cover", "p_spread_push", "p_away_cover"),
        actual=spread_actual,
    )
    total_actual = np.column_stack(
        [
            predictions["total_points"] > predictions["market_total"],
            predictions["total_points"] == predictions["market_total"],
            predictions["total_points"] < predictions["market_total"],
        ]
    ).astype(float)
    _add_probability_metrics(
        result,
        predictions,
        prefix="total",
        probability_columns=("p_over", "p_total_push", "p_under"),
        actual=total_actual,
    )
    point = predictions.dropna(
        subset=[
            "predicted_home_margin",
            "predicted_total_points",
            "margin_q10",
            "margin_q50",
            "margin_q90",
            "total_q10",
            "total_q50",
            "total_q90",
        ]
    )
    if not point.empty:
        margin_actual = point["home_margin"].to_numpy(dtype=float)
        total_actual_values = point["total_points"].to_numpy(dtype=float)
        margin_error = point["predicted_home_margin"].to_numpy(dtype=float) - margin_actual
        total_error = point["predicted_total_points"].to_numpy(dtype=float) - total_actual_values
        result.update(
            {
                "point_games": len(point),
                "margin_mae": float(np.mean(np.abs(margin_error))),
                "margin_rmse": float(np.sqrt(np.mean(np.square(margin_error)))),
                "total_mae": float(np.mean(np.abs(total_error))),
                "total_rmse": float(np.sqrt(np.mean(np.square(total_error)))),
                "margin_pinball_mean": _mean_pinball(
                    margin_actual,
                    point[["margin_q10", "margin_q50", "margin_q90"]].to_numpy(dtype=float),
                ),
                "total_pinball_mean": _mean_pinball(
                    total_actual_values,
                    point[["total_q10", "total_q50", "total_q90"]].to_numpy(dtype=float),
                ),
                "margin_interval_80_coverage": float(
                    np.mean(
                        (margin_actual >= point["margin_q10"].to_numpy(dtype=float))
                        & (margin_actual <= point["margin_q90"].to_numpy(dtype=float))
                    )
                ),
                "total_interval_80_coverage": float(
                    np.mean(
                        (total_actual_values >= point["total_q10"].to_numpy(dtype=float))
                        & (total_actual_values <= point["total_q90"].to_numpy(dtype=float))
                    )
                ),
            }
        )
    return result


def _add_probability_metrics(
    result: dict[str, Any],
    predictions: pd.DataFrame,
    *,
    prefix: str,
    probability_columns: tuple[str, str, str],
    actual: np.ndarray,
    calibration_probability_column: str | None = None,
    calibration_outcome_column: str | None = None,
) -> None:
    probability = predictions[list(probability_columns)].to_numpy(dtype=float)
    available = np.isfinite(probability).all(axis=1)
    result[f"{prefix}_games"] = int(available.sum())
    result[f"{prefix}_availability"] = float(available.mean())
    if not available.any():
        return
    selected = np.clip(probability[available], 1e-9, 1 - 1e-9)
    selected /= selected.sum(axis=1, keepdims=True)
    selected_actual = actual[available]
    result[f"{prefix}_multiclass_brier"] = float(
        np.mean(np.sum(np.square(selected - selected_actual), axis=1))
    )
    result[f"{prefix}_log_loss"] = float(
        -np.mean(np.sum(selected_actual * np.log(selected), axis=1))
    )
    if calibration_probability_column and calibration_outcome_column:
        bins = _calibration_bins(
            predictions.loc[available, calibration_probability_column].to_numpy(dtype=float),
            predictions.loc[available, calibration_outcome_column].to_numpy(dtype=float),
        )
        result[f"{prefix}_home_ece"] = float(
            sum(
                row["count"]
                / int(available.sum())
                * abs(row["mean_probability"] - row["observed_rate"])
                for row in bins
            )
        )
        result[f"{prefix}_home_calibration_bins"] = bins


def _subgroup_metrics(
    predictions: pd.DataFrame,
    *,
    minimum_games: int,
) -> list[dict[str, Any]]:
    enriched = predictions.copy()
    enriched["home_favorite_state"] = np.select(
        [
            enriched["market_home_spread"] < 0,
            enriched["market_home_spread"] > 0,
        ],
        ["home_favorite", "home_underdog"],
        default="pickem_or_missing",
    )
    enriched["spread_range"] = pd.cut(
        enriched["market_home_spread"].abs(),
        bins=[-math.inf, 3, 7, math.inf],
        labels=["0_to_3", "over_3_to_7", "over_7"],
    ).astype(str)
    enriched["total_range"] = pd.cut(
        enriched["market_total"],
        bins=[-math.inf, 42, 48, math.inf],
        labels=["under_42", "42_to_48", "over_48"],
    ).astype(str)
    minimum_books = enriched[
        [
            "market_moneyline_book_count",
            "market_spread_book_count",
            "market_total_book_count",
        ]
    ].min(axis=1)
    enriched["book_coverage"] = np.select(
        [minimum_books <= 0, minimum_books == 1],
        ["none", "one"],
        default="two_plus",
    )
    enriched["qb_status_state"] = np.select(
        [
            enriched["missing_home_qb_status"] | enriched["missing_away_qb_status"],
            (enriched["home_qb_starter_probability"] < 0.75)
            | (enriched["away_qb_starter_probability"] < 0.75),
        ],
        ["missing", "uncertain"],
        default="stable",
    )
    enriched["weather_severity"] = np.select(
        [
            (enriched["weather_wind_mph"] >= 15)
            | (enriched["weather_precipitation_probability"] >= 0.5)
        ],
        ["severe"],
        default="normal",
    )
    dimensions = (
        "season",
        "week",
        "home_team",
        "away_team",
        "cutoff_role",
        "home_favorite_state",
        "spread_range",
        "total_range",
        "book_coverage",
        "qb_status_state",
        "weather_severity",
    )
    rows: list[dict[str, Any]] = []
    for benchmark in NFL_PHASE4_BENCHMARKS:
        benchmark_rows = enriched[enriched["benchmark"] == benchmark]
        for dimension in dimensions:
            for value, group in benchmark_rows.groupby(dimension, dropna=False, observed=True):
                metrics = evaluate_nfl_benchmark_predictions(group)
                rows.append(
                    {
                        "benchmark": benchmark,
                        "dimension": dimension,
                        "value": str(value),
                        "games": len(group),
                        "meets_minimum": len(group) >= minimum_games,
                        "moneyline_home_ece": metrics.get("moneyline_home_ece"),
                        "moneyline_multiclass_brier": metrics.get("moneyline_multiclass_brier"),
                        "margin_mae": metrics.get("margin_mae"),
                        "total_mae": metrics.get("total_mae"),
                    }
                )
    return rows


def _benchmark_ranking(aggregate: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for benchmark, metrics in aggregate.items():
        values = [
            metrics.get("moneyline_multiclass_brier"),
            metrics.get("spread_multiclass_brier"),
            metrics.get("total_multiclass_brier"),
        ]
        present = [float(value) for value in values if value is not None]
        rows.append(
            {
                "benchmark": benchmark,
                "mean_probability_brier": float(np.mean(present)) if present else None,
            }
        )
    return sorted(
        rows,
        key=lambda row: (
            row["mean_probability_brier"] is None,
            row["mean_probability_brier"]
            if row["mean_probability_brier"] is not None
            else math.inf,
            row["benchmark"],
        ),
    )


def _gate_results(
    aggregate: dict[str, dict[str, Any]],
    *,
    subgroup_metrics: list[dict[str, Any]],
    fold_count: int,
    config: NFLWalkForwardConfig,
) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for benchmark, metrics in aggregate.items():
        benchmark_subgroups = [
            row
            for row in subgroup_metrics
            if row["benchmark"] == benchmark
            and row["meets_minimum"]
            and row["moneyline_home_ece"] is not None
        ]
        maximum_subgroup_ece = max(
            (float(row["moneyline_home_ece"]) for row in benchmark_subgroups),
            default=math.inf,
        )
        checks: dict[str, bool] = {
            "minimum_test_games": metrics["games"] >= config.minimum_test_games * fold_count,
            "moneyline_ece": metrics.get("moneyline_home_ece", math.inf)
            <= config.max_moneyline_ece,
            "moneyline_availability": metrics.get("moneyline_availability", 0.0)
            >= config.minimum_probability_availability,
            "spread_availability": metrics.get("spread_availability", 0.0)
            >= config.minimum_probability_availability,
            "total_availability": metrics.get("total_availability", 0.0)
            >= config.minimum_probability_availability,
            "eligible_subgroup_moneyline_ece": maximum_subgroup_ece <= config.max_moneyline_ece,
        }
        if "margin_interval_80_coverage" in metrics:
            checks["margin_interval_80_coverage"] = (
                config.interval_80_min_coverage
                <= metrics["margin_interval_80_coverage"]
                <= config.interval_80_max_coverage
            )
            checks["total_interval_80_coverage"] = (
                config.interval_80_min_coverage
                <= metrics["total_interval_80_coverage"]
                <= config.interval_80_max_coverage
            )
        results[benchmark] = {
            "checks": checks,
            "eligible_subgroup_count": len(benchmark_subgroups),
            "maximum_eligible_subgroup_moneyline_ece": (
                maximum_subgroup_ece if math.isfinite(maximum_subgroup_ece) else None
            ),
            "passes_all": all(checks.values()),
        }
    return results


def _validate_role_cutoffs(frame: pd.DataFrame) -> None:
    for role, offset in _FIXED_ROLE_OFFSETS.items():
        selected = frame["cutoff_role"].astype(str) == role
        if selected.any():
            expected = frame.loc[selected, "canonical_event_start"] - offset
            if not (frame.loc[selected, "as_of"] == expected).all():
                raise NFLWalkForwardContractError(
                    f"{role} rows do not use the exact kickoff cutoff"
                )
    allowed = {*_FIXED_ROLE_OFFSETS, "open", "close"}
    unknown = sorted(set(frame["cutoff_role"].astype(str)) - allowed)
    if unknown:
        raise NFLWalkForwardContractError("unsupported cutoff roles: " + ", ".join(unknown))


def _validate_market_columns(frame: pd.DataFrame) -> None:
    any_market_available = ~frame[list(NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS)].all(axis=1)
    if frame.loc[any_market_available, "market_source_cutoff"].isna().any():
        raise NFLWalkForwardContractError("available market rows require market_source_cutoff")
    contracts = (
        (
            "missing_market_moneyline",
            "market_home_win_probability",
            "market_moneyline_book_count",
            None,
        ),
        (
            "missing_market_spread",
            "market_home_cover_probability",
            "market_spread_book_count",
            "market_home_spread",
        ),
        (
            "missing_market_total",
            "market_over_probability",
            "market_total_book_count",
            "market_total",
        ),
    )
    for missing_column, probability_column, books_column, line_column in contracts:
        available = ~frame[missing_column]
        probability = frame[probability_column]
        if (available & (~probability.between(0, 1) | probability.isna())).any():
            raise NFLWalkForwardContractError(
                f"available {probability_column} values must be probabilities"
            )
        if (available & ((frame[books_column] < 1) | frame[books_column].isna())).any():
            raise NFLWalkForwardContractError(f"available {books_column} must be positive")
        if line_column and (available & ~np.isfinite(frame[line_column])).any():
            raise NFLWalkForwardContractError(f"available {line_column} must be finite")


def _mean_probability_brier(predictions: pd.DataFrame) -> float:
    metrics = evaluate_nfl_benchmark_predictions(predictions)
    values = [
        metrics.get("moneyline_multiclass_brier"),
        metrics.get("spread_multiclass_brier"),
        metrics.get("total_multiclass_brier"),
    ]
    present = [float(value) for value in values if value is not None]
    return float(np.mean(present)) if present else math.inf


def _mean_pinball(actual: np.ndarray, quantiles: np.ndarray) -> float:
    levels = np.array([0.10, 0.50, 0.90])
    error = actual[:, None] - quantiles
    loss = np.maximum(levels * error, (levels - 1) * error)
    return float(loss.mean())


def _calibration_bins(
    probabilities: np.ndarray,
    outcomes: np.ndarray,
    *,
    bins: int = 10,
) -> list[dict[str, float | int]]:
    bin_indices = np.minimum((np.clip(probabilities, 0, 1) * bins).astype(int), bins - 1)
    rows: list[dict[str, float | int]] = []
    for bin_index in range(bins):
        selected = bin_indices == bin_index
        count = int(selected.sum())
        if count == 0:
            continue
        rows.append(
            {
                "bin_lower": bin_index / bins,
                "bin_upper": (bin_index + 1) / bins,
                "count": count,
                "mean_probability": float(probabilities[selected].mean()),
                "observed_rate": float(outcomes[selected].mean()),
            }
        )
    return rows


def _safe_correlation(residual_pairs: np.ndarray) -> float | None:
    if len(residual_pairs) < 2:
        return None
    correlation = float(np.corrcoef(residual_pairs[:, 0], residual_pairs[:, 1])[0, 1])
    return correlation if math.isfinite(correlation) else None


def _parse_bool(value: object, column: str) -> bool:
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    raise NFLWalkForwardContractError(f"{column} must contain booleans")


def _finite_or_nan(value: object) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return math.nan
    return parsed if math.isfinite(parsed) else math.nan


def _config_payload(config: NFLWalkForwardConfig) -> dict[str, Any]:
    payload = asdict(config)
    payload["test_seasons"] = list(config.test_seasons)
    payload["model_weight_candidates"] = list(config.model_weight_candidates)
    return payload


def _frame_sha256(frame: pd.DataFrame) -> str:
    ordered_columns = sorted(frame.columns)
    canonical = frame[ordered_columns].copy()
    for column in canonical.columns:
        if pd.api.types.is_datetime64_any_dtype(canonical[column]):
            canonical[column] = canonical[column].map(
                lambda value: value.isoformat() if pd.notna(value) else ""
            )
    sort_columns = [
        column
        for column in ("benchmark", "game_date", "nflverse_game_id", "cutoff_role")
        if column in canonical
    ]
    if sort_columns:
        canonical = canonical.sort_values(sort_columns).reset_index(drop=True)
    return hashlib.sha256(canonical.to_csv(index=False, lineterminator="\n").encode()).hexdigest()


def _json_sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
