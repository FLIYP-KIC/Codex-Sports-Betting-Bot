from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from mlb_betting_bot.backtesting import DEFAULT_SPLIT
from mlb_betting_bot.artifact_security import artifact_sha256, read_verified_model_artifact
from mlb_betting_bot.mart_model import MART_FEATURE_COLUMNS, build_live_mart_feature_rows
from mlb_betting_bot.modeling import GamePrediction, RunLineProjection
from mlb_betting_bot.runline_backtest import evaluate_priced_runline_shadow


RUNLINE_MODEL_NAME = "full-game-runline-ensemble"
RUNLINE_MODEL_VERSION = "0.1.0"
RUNLINE_TARGET = "full_game_runline_standard_1_5"
RUNLINE_CLASS_ORDER = ("AWAY_2_PLUS", "ONE_RUN_GAME", "HOME_2_PLUS")
RUNLINE_COMPONENT_ORDER = (
    "multinomial_logistic",
    "hist_gradient_boosting",
    "negative_binomial_score",
)
HISTORICAL_ODDS_IDENTITY_VERSION = 2
RUNLINE_FEATURE_COLUMNS = [
    *MART_FEATURE_COLUMNS,
    "scheduled_innings",
    "doubleheader_ordinal",
]

_OUTCOME_ONLY_COLUMNS = {
    "actual_runs_for",
    "actual_runs_against",
    "away_score",
    "home_score",
    "total_runs",
    "home_run_differential",
    "label_home_win",
    "label_away_win",
    "label_total_runs",
    "label_runline_class",
    "result",
}
_MIN_ISOTONIC_CLASS_ROWS = 75
_EPSILON = 1e-12


@dataclass(frozen=True)
class RunLineTrainingResult:
    artifact_dir: Path
    model_artifact: Path
    metrics_artifact: Path
    predictions_artifact: Path
    priced_backtest_artifact: Path
    model_card_artifact: Path
    metrics: dict[str, Any]


@dataclass
class NegativeBinomialScoreModel:
    home_model: Any
    away_model: Any
    home_dispersion: float
    away_dispersion: float
    max_runs: int = 30

    def predict_proba(self, features: pd.DataFrame) -> np.ndarray:
        home_means = np.maximum(self.home_model.predict(features), 0.05)
        away_means = np.maximum(self.away_model.predict(features), 0.05)
        rows = [
            _margin_bucket_probabilities(
                home_mean=float(home_mean),
                away_mean=float(away_mean),
                home_dispersion=self.home_dispersion,
                away_dispersion=self.away_dispersion,
                max_runs=self.max_runs,
            )
            for home_mean, away_mean in zip(home_means, away_means, strict=True)
        ]
        return np.asarray(rows, dtype=float)


@dataclass(frozen=True)
class IdentityCalibrator:
    method: str = "identity"

    def transform(self, probabilities: np.ndarray) -> np.ndarray:
        return _normalize_probabilities(probabilities)


@dataclass(frozen=True)
class TemperatureCalibrator:
    temperature: float
    method: str = "temperature"

    def transform(self, probabilities: np.ndarray) -> np.ndarray:
        logits = np.log(np.clip(probabilities, _EPSILON, 1.0)) / self.temperature
        return _softmax(logits)


@dataclass(frozen=True)
class VectorScalingCalibrator:
    scales: np.ndarray
    biases: np.ndarray
    regularization: float
    method: str = "vector_scaling"

    def transform(self, probabilities: np.ndarray) -> np.ndarray:
        logits = np.log(np.clip(probabilities, _EPSILON, 1.0))
        return _softmax(logits * self.scales + self.biases)


@dataclass(frozen=True)
class IsotonicMulticlassCalibrator:
    calibrators: tuple[Any, ...]
    method: str = "one_vs_rest_isotonic"

    def transform(self, probabilities: np.ndarray) -> np.ndarray:
        calibrated = np.column_stack(
            [
                calibrator.predict(probabilities[:, class_index])
                for class_index, calibrator in enumerate(self.calibrators)
            ]
        )
        return _normalize_probabilities(calibrated)


def train_runline_model(
    duckdb_path: Path,
    *,
    table_name: str = "mart_mlb_game_backtest",
    odds_table_name: str = "stg_mlb_historical_odds",
    identity_audit_table_name: str = "audit_mlb_historical_odds_identity",
    artifact_root: Path = Path("data/artifacts/models"),
) -> RunLineTrainingResult:
    """Train the full-game standard +/-1.5 model with chronological controls."""
    source_frame = _load_mart_frame(duckdb_path, table_name)
    odds_frame, identity_verification = _load_verified_runline_odds(
        duckdb_path,
        odds_table_name,
        identity_audit_table_name,
    )
    frame, exclusions = prepare_runline_training_frame(source_frame)
    _assert_training_frame(frame)

    development = frame.loc[
        _date_mask(frame, DEFAULT_SPLIT["train_start"], DEFAULT_SPLIT["train_end"])
    ]
    validation = frame.loc[
        _date_mask(frame, DEFAULT_SPLIT["validation_start"], DEFAULT_SPLIT["validation_end"])
    ]
    holdout = frame.loc[
        _date_mask(frame, DEFAULT_SPLIT["holdout_start"], DEFAULT_SPLIT["holdout_end"])
    ]
    if development.empty or validation.empty or holdout.empty:
        raise ValueError("Run-line training requires non-empty 2016-2023, 2024, and 2025 windows")
    for window_name, window in (
        ("development", development),
        ("validation", validation),
        ("holdout", holdout),
    ):
        _assert_all_classes(window["label_runline_class"], window_name)

    oof_predictions, fold_metadata, selected_parameters = _build_chronological_oof(development)
    component_weights = optimize_component_weights(
        {
            name: oof_predictions[_component_probability_columns(name)].to_numpy(dtype=float)
            for name in RUNLINE_COMPONENT_ORDER
        },
        oof_predictions["label_runline_class"].to_numpy(dtype=int),
    )

    evaluation_models = _fit_components(development, selected_parameters)
    validation_components = _predict_components(evaluation_models, validation)
    holdout_components = _predict_components(evaluation_models, holdout)
    validation_raw = _blend_component_probabilities(validation_components, component_weights)
    holdout_raw = _blend_component_probabilities(holdout_components, component_weights)

    calibration_fit_mask, calibration_selection_mask = _blocked_calibration_masks(validation)
    calibrator, calibration_metrics = select_calibrator(
        validation_raw[calibration_fit_mask],
        validation.loc[calibration_fit_mask, "label_runline_class"].to_numpy(dtype=int),
        validation_raw[calibration_selection_mask],
        validation.loc[calibration_selection_mask, "label_runline_class"].to_numpy(dtype=int),
    )
    validation_calibrated = calibrator.transform(validation_raw)
    holdout_calibrated = calibrator.transform(holdout_raw)

    logistic_calibrator, logistic_calibration_metrics = select_calibrator(
        validation_components["multinomial_logistic"][calibration_fit_mask],
        validation.loc[calibration_fit_mask, "label_runline_class"].to_numpy(dtype=int),
        validation_components["multinomial_logistic"][calibration_selection_mask],
        validation.loc[calibration_selection_mask, "label_runline_class"].to_numpy(dtype=int),
    )
    validation_logistic_calibrated = logistic_calibrator.transform(
        validation_components["multinomial_logistic"]
    )
    holdout_logistic_calibrated = logistic_calibrator.transform(
        holdout_components["multinomial_logistic"]
    )

    oof_raw = _blend_component_probabilities(
        {
            name: oof_predictions[_component_probability_columns(name)].to_numpy(dtype=float)
            for name in RUNLINE_COMPONENT_ORDER
        },
        component_weights,
    )
    oof_metrics = evaluate_runline_probabilities(
        oof_predictions["label_runline_class"].to_numpy(dtype=int),
        oof_raw,
    )
    validation_metrics = evaluate_runline_probabilities(
        validation["label_runline_class"].to_numpy(dtype=int),
        validation_calibrated,
    )
    holdout_metrics = evaluate_runline_probabilities(
        holdout["label_runline_class"].to_numpy(dtype=int),
        holdout_calibrated,
    )
    validation_component_metrics = _component_metrics(validation, validation_components)
    holdout_component_metrics = _component_metrics(holdout, holdout_components)
    validation_component_metrics["calibrated_multinomial_logistic"] = (
        evaluate_runline_probabilities(
            validation["label_runline_class"].to_numpy(dtype=int),
            validation_logistic_calibrated,
        )
    )
    holdout_component_metrics["calibrated_multinomial_logistic"] = evaluate_runline_probabilities(
        holdout["label_runline_class"].to_numpy(dtype=int),
        holdout_logistic_calibrated,
    )
    holdout_prior = _empirical_prior_probabilities(
        development["label_runline_class"].to_numpy(dtype=int),
        len(holdout),
    )
    holdout_prior_metrics = evaluate_runline_probabilities(
        holdout["label_runline_class"].to_numpy(dtype=int),
        holdout_prior,
    )
    validation_subgroup_metrics = _subgroup_metrics(validation, validation_calibrated)
    holdout_subgroup_metrics = _subgroup_metrics(holdout, holdout_calibrated)
    promotion_gate = _promotion_gate(
        champion=holdout_metrics,
        logistic=holdout_component_metrics["calibrated_multinomial_logistic"],
        prior=holdout_prior_metrics,
        subgroups=holdout_subgroup_metrics,
    )

    oof_components = {
        name: oof_predictions[_component_probability_columns(name)].to_numpy(dtype=float)
        for name in RUNLINE_COMPONENT_ORDER
    }
    priced_oof_probabilities, priced_oof_weight_folds = _chronological_oof_pricing_probabilities(
        oof_predictions
    )
    prediction_rows = pd.concat(
        [
            _prediction_frame(
                oof_predictions,
                oof_components,
                oof_raw,
                oof_raw,
                split="oof_development_2019_2023",
            ),
            _prediction_frame(
                validation,
                validation_components,
                validation_raw,
                validation_calibrated,
                split="validation_2024",
            ),
            _prediction_frame(
                holdout,
                holdout_components,
                holdout_raw,
                holdout_calibrated,
                split="holdout_2025",
            ),
        ],
        ignore_index=True,
    )
    priced_prediction_rows = pd.concat(
        [
            _prediction_frame(
                oof_predictions,
                oof_components,
                priced_oof_probabilities,
                priced_oof_probabilities,
                split="oof_development_2019_2023",
            ),
            prediction_rows[prediction_rows["split"] != "oof_development_2019_2023"],
        ],
        ignore_index=True,
    )
    priced_backtest = evaluate_priced_runline_shadow(priced_prediction_rows, odds_frame)

    deployment = frame.loc[
        _date_mask(frame, DEFAULT_SPLIT["train_start"], DEFAULT_SPLIT["holdout_end"])
    ]
    deployment_models = _fit_components(deployment, selected_parameters)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    metrics: dict[str, Any] = {
        "model_name": RUNLINE_MODEL_NAME,
        "model_version": RUNLINE_MODEL_VERSION,
        "target": RUNLINE_TARGET,
        "class_order": list(RUNLINE_CLASS_ORDER),
        "feature_columns": RUNLINE_FEATURE_COLUMNS,
        "historical_odds_identity_version": identity_verification["identity_version"],
        "historical_odds_identity": identity_verification,
        "recommendation_mode": "shadow_watchlist",
        "stakes_enabled": False,
        "split": {key: value.isoformat() for key, value in DEFAULT_SPLIT.items()},
        "dataset": {
            "source_rows": int(len(source_frame)),
            "eligible_rows": int(len(frame)),
            "excluded": exclusions,
            "date_min": str(frame["game_date"].min()),
            "date_max": str(frame["game_date"].max()),
            "seasons": [int(season) for season in sorted(frame["season"].unique())],
        },
        "ensemble": {
            "component_order": list(RUNLINE_COMPONENT_ORDER),
            "weights": component_weights,
            "selected_hyperparameters": selected_parameters,
            "oof_folds": fold_metadata,
            "priced_oof_weights_by_target_season": priced_oof_weight_folds,
            "priced_oof_probability_metrics": evaluate_runline_probabilities(
                oof_predictions["label_runline_class"].to_numpy(dtype=int),
                priced_oof_probabilities,
            ),
        },
        "calibration": {
            **calibration_metrics,
            "ensemble": calibration_metrics,
            "calibrated_logistic_baseline": logistic_calibration_metrics,
        },
        "windows": {
            "oof_development_2019_2023": oof_metrics,
            "validation_2024": validation_metrics,
            "holdout_2025": holdout_metrics,
        },
        "component_windows": {
            "validation_2024": validation_component_metrics,
            "holdout_2025": holdout_component_metrics,
        },
        "baselines": {"holdout_empirical_prior": holdout_prior_metrics},
        "subgroups": {
            "validation_2024": validation_subgroup_metrics,
            "holdout_2025": holdout_subgroup_metrics,
        },
        "priced_runline_backtest": priced_backtest.metrics,
        "promotion_gate": promotion_gate,
        "deployment_training": {
            "rows": int(len(deployment)),
            "date_max": str(deployment["game_date"].max()),
            "refit_after_locked_evaluation": True,
        },
        "leakage_guard": {
            "outcome_columns_blocked": sorted(_OUTCOME_ONLY_COLUMNS),
            "same_date_results_excluded_from_mart_features": True,
            "feature_schema_checked": True,
            "priced_oof_weights_fit_on_prior_oof_seasons_only": True,
            "priced_oof_calibration": "identity",
        },
    }

    artifact_dir = artifact_root / RUNLINE_MODEL_NAME / timestamp
    artifact_dir.mkdir(parents=True, exist_ok=True)
    model_artifact = artifact_dir / "model.joblib"
    metrics_artifact = artifact_dir / "metrics.json"
    predictions_artifact = artifact_dir / "predictions.csv"
    priced_backtest_artifact = artifact_dir / "priced-runline-shadow.csv"
    model_card_artifact = artifact_dir / "model-card.json"
    payload = {
        "model_name": RUNLINE_MODEL_NAME,
        "model_version": RUNLINE_MODEL_VERSION,
        "target": RUNLINE_TARGET,
        "class_order": list(RUNLINE_CLASS_ORDER),
        "feature_columns": RUNLINE_FEATURE_COLUMNS,
        "historical_odds_identity_version": identity_verification["identity_version"],
        "historical_odds_identity": identity_verification,
        "component_models": deployment_models,
        "component_weights": component_weights,
        "component_hyperparameters": selected_parameters,
        "calibrator": calibrator,
        "calibration_method": calibrator.method,
        "recommendation_mode": "shadow_watchlist",
        "stakes_enabled": False,
        "trained_at": timestamp,
        "deployment_training": metrics["deployment_training"],
        "priced_runline_backtest": priced_backtest.metrics,
        "promotion_gate": promotion_gate,
    }
    joblib.dump(payload, model_artifact)
    metrics["artifact_security"] = {
        "model_bytes": model_artifact.stat().st_size,
        "model_sha256": artifact_sha256(model_artifact),
        "verified_before_deserialization": True,
    }
    metrics_artifact.write_text(json.dumps(metrics, indent=2, sort_keys=True))
    prediction_rows.to_csv(predictions_artifact, index=False)
    priced_backtest.evaluated.to_csv(priced_backtest_artifact, index=False)
    model_card_artifact.write_text(
        json.dumps(
            {
                "model_name": RUNLINE_MODEL_NAME,
                "model_version": RUNLINE_MODEL_VERSION,
                "intended_use": "Simulated full-game standard +/-1.5 run-line tracking",
                "prohibited_use": "Real-wager placement or alternate/partial-game run lines",
                "classes": list(RUNLINE_CLASS_ORDER),
                "recommendation_mode": "shadow_watchlist",
                "stakes_enabled": False,
                "training_window": metrics["dataset"],
                "evaluation": metrics["windows"],
                "historical_odds_identity": identity_verification,
                "priced_runline_backtest": priced_backtest.metrics,
                "promotion_gate": promotion_gate,
                "known_limitations": [
                    "Advanced Statcast and scraped context are excluded until point-in-time backfills pass ablation tests.",
                    "The negative-binomial component assumes independent team scores conditional on features.",
                    "Calibration selected on blocked 2024 data must be monitored prospectively in 2026.",
                    "Verified free historical closing run-line data ends in 2021, so locked 2024 and 2025 priced coverage is zero.",
                ],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return RunLineTrainingResult(
        artifact_dir=artifact_dir,
        model_artifact=model_artifact,
        metrics_artifact=metrics_artifact,
        predictions_artifact=predictions_artifact,
        priced_backtest_artifact=priced_backtest_artifact,
        model_card_artifact=model_card_artifact,
        metrics=metrics,
    )


def prepare_runline_training_frame(frame: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """Create leakage-safe targets and pregame-only derived features."""
    required = {
        "game_date",
        "season",
        "home_score",
        "away_score",
        "retrosheet_game_key",
        *MART_FEATURE_COLUMNS,
    }
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError("Backtest mart is missing columns: " + ", ".join(missing))
    working = frame.copy()
    source_rows = len(working)
    working["game_date"] = pd.to_datetime(working["game_date"]).dt.date
    working["home_score"] = pd.to_numeric(working["home_score"], errors="coerce")
    working["away_score"] = pd.to_numeric(working["away_score"], errors="coerce")
    missing_scores = working["home_score"].isna() | working["away_score"].isna()
    tied_scores = (~missing_scores) & (working["home_score"] == working["away_score"])
    working = working.loc[~missing_scores & ~tied_scores].copy()

    margin = working["home_score"] - working["away_score"]
    working["label_runline_class"] = np.select(
        [margin <= -2, margin.abs() == 1, margin >= 2],
        [0, 1, 2],
        default=-1,
    ).astype(int)
    invalid_margin = working["label_runline_class"] < 0
    working = working.loc[~invalid_margin].copy()
    working["scheduled_innings"] = _historical_scheduled_innings(working)
    working["doubleheader_ordinal"] = _historical_doubleheader_ordinal(working)
    working = working.sort_values(["game_date", "retrosheet_game_key"]).reset_index(drop=True)
    return working, {
        "missing_or_unfinished": int(missing_scores.sum()),
        "tied_final_score": int(tied_scores.sum()),
        "invalid_margin": int(invalid_margin.sum()),
        "total": int(source_rows - len(working)),
    }


def runline_target_from_scores(home_score: int, away_score: int) -> str:
    margin = int(home_score) - int(away_score)
    if margin <= -2:
        return RUNLINE_CLASS_ORDER[0]
    if abs(margin) == 1:
        return RUNLINE_CLASS_ORDER[1]
    if margin >= 2:
        return RUNLINE_CLASS_ORDER[2]
    raise ValueError("Completed MLB run-line targets cannot be derived from a tied score")


def optimize_component_weights(
    component_probabilities: dict[str, np.ndarray],
    labels: np.ndarray,
    *,
    grid_step: float = 0.02,
) -> dict[str, float]:
    """Minimize multiclass log loss over the three-component probability simplex."""
    if set(component_probabilities) != set(RUNLINE_COMPONENT_ORDER):
        raise ValueError("Component probabilities do not match the required run-line components")
    if not 0 < grid_step <= 0.25:
        raise ValueError("grid_step must be within (0, 0.25]")
    arrays = [
        _validate_probability_matrix(component_probabilities[name], rows=len(labels))
        for name in RUNLINE_COMPONENT_ORDER
    ]
    units = max(int(round(1.0 / grid_step)), 2)
    best_loss = math.inf
    best_units = (units, 0, 0)
    for first in range(units + 1):
        for second in range(units - first + 1):
            third = units - first - second
            weights = np.asarray([first, second, third], dtype=float) / units
            blended = sum(weight * array for weight, array in zip(weights, arrays, strict=True))
            loss = multiclass_log_loss(labels, blended)
            candidate_units = (first, second, third)
            if loss < best_loss - 1e-12 or (
                math.isclose(loss, best_loss, abs_tol=1e-12) and candidate_units > best_units
            ):
                best_loss = loss
                best_units = candidate_units
    values = np.asarray(best_units, dtype=float) / units
    values[-1] = 1.0 - float(values[:-1].sum())
    return {name: float(value) for name, value in zip(RUNLINE_COMPONENT_ORDER, values, strict=True)}


def select_calibrator(
    fit_probabilities: np.ndarray,
    fit_labels: np.ndarray,
    selection_probabilities: np.ndarray,
    selection_labels: np.ndarray,
) -> tuple[Any, dict[str, Any]]:
    fit_probabilities = _validate_probability_matrix(fit_probabilities, rows=len(fit_labels))
    selection_probabilities = _validate_probability_matrix(
        selection_probabilities,
        rows=len(selection_labels),
    )
    _assert_label_values(fit_labels)
    _assert_label_values(selection_labels)
    candidates: list[Any] = [
        IdentityCalibrator(),
        _fit_temperature_calibrator(fit_probabilities, fit_labels),
        _fit_vector_scaling_calibrator(fit_probabilities, fit_labels),
    ]
    availability = {
        "identity": "available",
        "temperature": "available",
        "vector_scaling": "available",
        "one_vs_rest_isotonic": "insufficient_class_samples",
    }
    class_counts = np.bincount(fit_labels.astype(int), minlength=len(RUNLINE_CLASS_ORDER))
    if int(class_counts.min()) >= _MIN_ISOTONIC_CLASS_ROWS:
        candidates.append(_fit_isotonic_calibrator(fit_probabilities, fit_labels))
        availability["one_vs_rest_isotonic"] = "available"
    scored: list[tuple[float, int, Any]] = []
    candidate_metrics: dict[str, Any] = {}
    for priority, candidate in enumerate(candidates):
        transformed = candidate.transform(selection_probabilities)
        metrics = evaluate_runline_probabilities(selection_labels, transformed)
        candidate_metrics[candidate.method] = metrics
        scored.append((float(metrics["log_loss"]), priority, candidate))
    _, _, selected = min(scored, key=lambda item: (item[0], item[1]))
    return selected, {
        "method": selected.method,
        "fit_rows": int(len(fit_labels)),
        "selection_rows": int(len(selection_labels)),
        "fit_class_counts": {
            class_name: int(class_counts[index])
            for index, class_name in enumerate(RUNLINE_CLASS_ORDER)
        },
        "candidate_availability": availability,
        "selection_metrics": candidate_metrics,
        "simplex_preserving": True,
    }


def evaluate_runline_probabilities(labels: np.ndarray, probabilities: np.ndarray) -> dict[str, Any]:
    labels = np.asarray(labels, dtype=int)
    probabilities = _validate_probability_matrix(probabilities, rows=len(labels))
    _assert_label_values(labels)
    one_hot = np.eye(len(RUNLINE_CLASS_ORDER), dtype=float)[labels]
    classwise_brier = np.mean(np.square(probabilities - one_hot), axis=0)
    cumulative_probabilities = np.cumsum(probabilities, axis=1)[:, :-1]
    cumulative_outcomes = np.cumsum(one_hot, axis=1)[:, :-1]
    predictions = np.argmax(probabilities, axis=1)
    return {
        "games": int(len(labels)),
        "log_loss": round(multiclass_log_loss(labels, probabilities), 6),
        "brier_score": round(float(np.mean(np.sum(np.square(probabilities - one_hot), axis=1))), 6),
        "ranked_probability_score": round(
            float(
                np.mean(
                    np.sum(np.square(cumulative_probabilities - cumulative_outcomes), axis=1) / 2
                )
            ),
            6,
        ),
        "accuracy": round(float(np.mean(predictions == labels)), 6),
        "ece": round(_expected_calibration_error(labels, probabilities), 6),
        "classwise_brier": {
            class_name: round(float(classwise_brier[index]), 6)
            for index, class_name in enumerate(RUNLINE_CLASS_ORDER)
        },
        "calibration": _classwise_calibration(labels, probabilities),
        "average_probabilities": {
            class_name: round(float(probabilities[:, index].mean()), 6)
            for index, class_name in enumerate(RUNLINE_CLASS_ORDER)
        },
        "actual_rates": {
            class_name: round(float(np.mean(labels == index)), 6)
            for index, class_name in enumerate(RUNLINE_CLASS_ORDER)
        },
    }


def multiclass_log_loss(labels: np.ndarray, probabilities: np.ndarray) -> float:
    labels = np.asarray(labels, dtype=int)
    probabilities = _validate_probability_matrix(probabilities, rows=len(labels))
    _assert_label_values(labels)
    selected = probabilities[np.arange(len(labels)), labels]
    return float(-np.mean(np.log(np.clip(selected, _EPSILON, 1.0))))


def load_runline_model_artifact(
    model_artifact: Path,
    *,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    verified, _ = read_verified_model_artifact(
        model_artifact,
        digest_env="MLB_BOT_RUNLINE_MODEL_SHA256",
        expected_sha256=expected_sha256,
    )
    payload = joblib.load(BytesIO(verified))
    required = {
        "model_name",
        "model_version",
        "target",
        "class_order",
        "feature_columns",
        "component_models",
        "component_weights",
        "calibrator",
        "calibration_method",
        "historical_odds_identity",
        "recommendation_mode",
        "stakes_enabled",
    }
    missing = sorted(required - set(payload))
    if missing:
        raise ValueError("Run-line model artifact is missing keys: " + ", ".join(missing))
    if payload["target"] != RUNLINE_TARGET:
        raise ValueError(f"Run-line artifact target must be '{RUNLINE_TARGET}'")
    if list(payload["class_order"]) != list(RUNLINE_CLASS_ORDER):
        raise ValueError("Run-line artifact class order is incompatible")
    if list(payload["feature_columns"]) != RUNLINE_FEATURE_COLUMNS:
        raise ValueError("Run-line artifact feature columns do not match the live feature builder")
    identity = payload["historical_odds_identity"]
    if not isinstance(identity, dict) or not identity.get("verified"):
        raise ValueError("Run-line artifact lacks verified historical odds identity")
    if int(identity.get("identity_version") or 0) != HISTORICAL_ODDS_IDENTITY_VERSION:
        raise ValueError("Run-line artifact historical odds identity version is incompatible")
    if payload["recommendation_mode"] != "shadow_watchlist" or payload["stakes_enabled"] is not False:
        raise ValueError("Run-line artifact must remain shadow-only with stakes disabled")
    if set(payload["component_models"]) != set(RUNLINE_COMPONENT_ORDER):
        raise ValueError("Run-line artifact component models are incompatible")
    weights = payload["component_weights"]
    if set(weights) != set(RUNLINE_COMPONENT_ORDER):
        raise ValueError("Run-line artifact component weights are incompatible")
    if any(float(value) < 0 for value in weights.values()) or not math.isclose(
        sum(float(value) for value in weights.values()),
        1.0,
        abs_tol=1e-6,
    ):
        raise ValueError("Run-line artifact component weights must form a simplex")
    return payload


def predict_runline_probabilities(
    features: pd.DataFrame,
    artifact: Path | dict[str, Any],
) -> np.ndarray:
    _base, calibrated = predict_runline_probability_stages(features, artifact)
    return calibrated


def predict_runline_probability_stages(
    features: pd.DataFrame,
    artifact: Path | dict[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    """Return coherent pre-calibration and post-calibration distributions."""
    payload = load_runline_model_artifact(artifact) if isinstance(artifact, Path) else artifact
    missing = sorted(set(RUNLINE_FEATURE_COLUMNS) - set(features.columns))
    if missing:
        raise ValueError("Live run-line features are missing columns: " + ", ".join(missing))
    selected = features[RUNLINE_FEATURE_COLUMNS]
    component_probabilities = _predict_components(payload["component_models"], selected)
    blended = _blend_component_probabilities(
        component_probabilities,
        {name: float(payload["component_weights"][name]) for name in RUNLINE_COMPONENT_ORDER},
    )
    calibrated = payload["calibrator"].transform(blended)
    return (
        _validate_probability_matrix(blended, rows=len(features)),
        _validate_probability_matrix(calibrated, rows=len(features)),
    )


def predict_live_runline_projections(
    games: list[dict[str, Any]],
    card_date: date,
    model_artifact: Path,
    *,
    as_of: datetime | None = None,
    weather_by_game: dict[int, dict[str, Any]] | None = None,
    expected_sha256: str | None = None,
) -> dict[int, RunLineProjection]:
    payload = load_runline_model_artifact(
        model_artifact,
        expected_sha256=expected_sha256,
    )
    live_rows = build_live_mart_feature_rows(
        games,
        card_date,
        as_of=as_of,
        weather_by_game=weather_by_game,
    )
    if not live_rows:
        return {}
    games_by_pk = {int(game["mlb_game_pk"]): game for game in games}
    feature_records: list[dict[str, Any]] = []
    for row in live_rows:
        game = games_by_pk[row.mlb_game_pk]
        feature_records.append(
            {
                **row.features,
                "scheduled_innings": _live_scheduled_innings(game),
                "doubleheader_ordinal": _live_doubleheader_ordinal(game),
            }
        )
    base_probabilities, calibrated_probabilities = predict_runline_probability_stages(
        pd.DataFrame(feature_records), payload
    )
    projection_time = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    weights = {name: float(payload["component_weights"][name]) for name in RUNLINE_COMPONENT_ORDER}
    return {
        row.mlb_game_pk: RunLineProjection(
            away_2_plus_probability=float(calibrated_probability[0]),
            one_run_probability=float(calibrated_probability[1]),
            home_2_plus_probability=float(calibrated_probability[2]),
            component_weights=weights,
            calibration_method=str(payload["calibration_method"]),
            model_version=str(payload["model_version"]),
            as_of=projection_time,
            base_away_2_plus_probability=float(base_probability[0]),
            base_one_run_probability=float(base_probability[1]),
            base_home_2_plus_probability=float(base_probability[2]),
        )
        for row, base_probability, calibrated_probability in zip(
            live_rows,
            base_probabilities,
            calibrated_probabilities,
            strict=True,
        )
    }


def attach_runline_projections(
    predictions: list[GamePrediction],
    games: list[dict[str, Any]],
    card_date: date,
    model_artifact: Path,
    *,
    as_of: datetime | None = None,
    weather_by_game: dict[int, dict[str, Any]] | None = None,
    expected_sha256: str | None = None,
) -> list[GamePrediction]:
    projections = predict_live_runline_projections(
        games,
        card_date,
        model_artifact,
        as_of=as_of,
        weather_by_game=weather_by_game,
        expected_sha256=expected_sha256,
    )
    return [
        replace(prediction, runline_projection=projections.get(prediction.mlb_game_pk))
        for prediction in predictions
    ]


def build_runline_model_run_payload(result: RunLineTrainingResult) -> dict[str, Any]:
    return {
        "model_name": RUNLINE_MODEL_NAME,
        "model_version": RUNLINE_MODEL_VERSION,
        "target": RUNLINE_TARGET,
        "train_start": DEFAULT_SPLIT["train_start"],
        "train_end": DEFAULT_SPLIT["train_end"],
        "validation_start": DEFAULT_SPLIT["validation_start"],
        "validation_end": DEFAULT_SPLIT["validation_end"],
        "holdout_start": DEFAULT_SPLIT["holdout_start"],
        "holdout_end": DEFAULT_SPLIT["holdout_end"],
        "metrics": result.metrics,
        "artifact_uri": str(result.artifact_dir),
    }


def _build_chronological_oof(
    development: pd.DataFrame,
) -> tuple[pd.DataFrame, list[dict[str, Any]], dict[str, dict[str, Any]]]:
    fold_frames: list[pd.DataFrame] = []
    metadata: list[dict[str, Any]] = []
    selected_ids: dict[str, list[str]] = {name: [] for name in RUNLINE_COMPONENT_ORDER}
    for target_season in range(2019, 2024):
        outer_train = development.loc[development["season"] < target_season]
        outer_test = development.loc[development["season"] == target_season]
        if outer_train.empty or outer_test.empty:
            continue
        _assert_all_classes(outer_train["label_runline_class"], f"OOF train <{target_season}")
        _assert_all_classes(outer_test["label_runline_class"], f"OOF test {target_season}")
        selected, tuning = _tune_fold_parameters(outer_train)
        models = _fit_components(outer_train, selected)
        component_predictions = _predict_components(models, outer_test)
        fold = outer_test[
            [
                "retrosheet_game_key",
                "game_date",
                "season",
                "home_team_id",
                "away_team_id",
                "home_score",
                "away_score",
                "label_runline_class",
                "scheduled_innings",
                "doubleheader_ordinal",
            ]
        ].copy()
        for name in RUNLINE_COMPONENT_ORDER:
            columns = _component_probability_columns(name)
            fold[columns] = component_predictions[name]
            selected_ids[name].append(str(selected[name]["candidate_id"]))
        fold_frames.append(fold)
        metadata.append(
            {
                "target_season": target_season,
                "train_seasons": [int(value) for value in sorted(outer_train["season"].unique())],
                "train_rows": int(len(outer_train)),
                "test_rows": int(len(outer_test)),
                "selected_candidates": {
                    name: str(selected[name]["candidate_id"]) for name in RUNLINE_COMPONENT_ORDER
                },
                "inner_tuning": tuning,
            }
        )
    if not fold_frames:
        raise ValueError("No 2019-2023 expanding-season OOF folds could be built")
    final_parameters: dict[str, dict[str, Any]] = {}
    for name in RUNLINE_COMPONENT_ORDER:
        winner_id = _mode_with_catalog_priority(selected_ids[name], _parameter_catalog(name))
        final_parameters[name] = _catalog_entry(name, winner_id)
    return pd.concat(fold_frames, ignore_index=True), metadata, final_parameters


def _chronological_oof_pricing_probabilities(
    oof_predictions: pd.DataFrame,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Blend each OOF season using weights learned only from prior OOF seasons."""
    components = {
        name: oof_predictions[_component_probability_columns(name)].to_numpy(dtype=float)
        for name in RUNLINE_COMPONENT_ORDER
    }
    blended = np.zeros((len(oof_predictions), len(RUNLINE_CLASS_ORDER)), dtype=float)
    metadata: list[dict[str, Any]] = []
    seasons = sorted(oof_predictions["season"].astype(int).unique())
    for target_season in seasons:
        target_mask = oof_predictions["season"].astype(int).to_numpy() == target_season
        prior_mask = oof_predictions["season"].astype(int).to_numpy() < target_season
        if prior_mask.any():
            weights = optimize_component_weights(
                {name: values[prior_mask] for name, values in components.items()},
                oof_predictions.loc[prior_mask, "label_runline_class"].to_numpy(dtype=int),
            )
            method = "optimized_on_prior_oof_seasons"
        else:
            weights = {
                "multinomial_logistic": 1.0,
                "hist_gradient_boosting": 0.0,
                "negative_binomial_score": 0.0,
            }
            method = "predeclared_logistic_only_first_fold"
        blended[target_mask] = _blend_component_probabilities(
            {name: values[target_mask] for name, values in components.items()},
            weights,
        )
        metadata.append(
            {
                "target_season": int(target_season),
                "weight_fit_seasons": [int(value) for value in seasons if value < target_season],
                "weight_fit_rows": int(prior_mask.sum()),
                "method": method,
                "weights": weights,
                "calibration": "identity",
            }
        )
    return _validate_probability_matrix(blended, rows=len(oof_predictions)), metadata


def _tune_fold_parameters(
    outer_train: pd.DataFrame,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    inner_validation_season = int(outer_train["season"].max())
    inner_train = outer_train.loc[outer_train["season"] < inner_validation_season]
    inner_validation = outer_train.loc[outer_train["season"] == inner_validation_season]
    selected: dict[str, dict[str, Any]] = {}
    diagnostics: dict[str, Any] = {
        "validation_season": inner_validation_season,
        "train_rows": int(len(inner_train)),
        "validation_rows": int(len(inner_validation)),
        "candidates": {},
    }
    usable = (
        not inner_train.empty
        and not inner_validation.empty
        and len(set(inner_train["label_runline_class"])) == len(RUNLINE_CLASS_ORDER)
        and len(set(inner_validation["label_runline_class"])) == len(RUNLINE_CLASS_ORDER)
    )
    for name in RUNLINE_COMPONENT_ORDER:
        catalog = _parameter_catalog(name)
        scores: dict[str, float | None] = {}
        if usable:
            for entry in catalog:
                candidate_id = str(entry["candidate_id"])
                model = _fit_component(name, inner_train, entry)
                probabilities = _predict_component(name, model, inner_validation)
                scores[candidate_id] = round(
                    multiclass_log_loss(
                        inner_validation["label_runline_class"].to_numpy(dtype=int),
                        probabilities,
                    ),
                    8,
                )
            winner_id = min(
                (str(entry["candidate_id"]) for entry in catalog),
                key=lambda candidate_id: (
                    float(scores[candidate_id]),
                    _catalog_priority(candidate_id, catalog),
                ),
            )
        else:
            winner_id = str(catalog[0]["candidate_id"])
            scores = {str(entry["candidate_id"]): None for entry in catalog}
        selected[name] = _catalog_entry(name, winner_id)
        diagnostics["candidates"][name] = {
            "scores": scores,
            "selected": winner_id,
            "fallback_default": not usable,
        }
    return selected, diagnostics


def _fit_components(
    frame: pd.DataFrame,
    parameters: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    return {name: _fit_component(name, frame, parameters[name]) for name in RUNLINE_COMPONENT_ORDER}


def _fit_component(name: str, frame: pd.DataFrame, parameters: dict[str, Any]) -> Any:
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression, PoissonRegressor
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    features = frame[RUNLINE_FEATURE_COLUMNS]
    labels = frame["label_runline_class"].to_numpy(dtype=int)
    _assert_all_classes(pd.Series(labels), f"{name} fit")
    if name == "multinomial_logistic":
        model = Pipeline(
            steps=[
                ("imputer", SimpleImputer(strategy="median")),
                ("scaler", StandardScaler()),
                (
                    "model",
                    LogisticRegression(
                        C=float(parameters["C"]),
                        max_iter=2000,
                        random_state=42,
                    ),
                ),
            ]
        )
        return model.fit(features, labels)
    if name == "hist_gradient_boosting":
        model = Pipeline(
            steps=[
                ("imputer", SimpleImputer(strategy="median")),
                (
                    "model",
                    HistGradientBoostingClassifier(
                        learning_rate=float(parameters["learning_rate"]),
                        max_iter=int(parameters["max_iter"]),
                        max_leaf_nodes=int(parameters["max_leaf_nodes"]),
                        min_samples_leaf=int(parameters["min_samples_leaf"]),
                        l2_regularization=float(parameters["l2_regularization"]),
                        random_state=42,
                    ),
                ),
            ]
        )
        return model.fit(features, labels)
    if name == "negative_binomial_score":

        def score_pipeline() -> Any:
            return Pipeline(
                steps=[
                    ("imputer", SimpleImputer(strategy="median")),
                    ("scaler", StandardScaler()),
                    (
                        "model",
                        PoissonRegressor(
                            alpha=float(parameters["alpha"]),
                            max_iter=1000,
                        ),
                    ),
                ]
            )

        home_model = score_pipeline().fit(features, frame["home_score"].astype(float))
        away_model = score_pipeline().fit(features, frame["away_score"].astype(float))
        home_mean = np.maximum(home_model.predict(features), 0.05)
        away_mean = np.maximum(away_model.predict(features), 0.05)
        return NegativeBinomialScoreModel(
            home_model=home_model,
            away_model=away_model,
            home_dispersion=_estimate_nb2_dispersion(frame["home_score"], home_mean),
            away_dispersion=_estimate_nb2_dispersion(frame["away_score"], away_mean),
            max_runs=int(parameters["max_runs"]),
        )
    raise ValueError(f"Unknown run-line component: {name}")


def _predict_components(models: dict[str, Any], frame: pd.DataFrame) -> dict[str, np.ndarray]:
    return {name: _predict_component(name, models[name], frame) for name in RUNLINE_COMPONENT_ORDER}


def _predict_component(name: str, model: Any, frame: pd.DataFrame) -> np.ndarray:
    features = frame[RUNLINE_FEATURE_COLUMNS]
    probabilities = model.predict_proba(features)
    if name != "negative_binomial_score":
        classes = np.asarray(model.classes_, dtype=int)
        fixed = np.zeros((len(features), len(RUNLINE_CLASS_ORDER)), dtype=float)
        fixed[:, classes] = probabilities
        probabilities = fixed
    return _validate_probability_matrix(probabilities, rows=len(frame))


def _parameter_catalog(name: str) -> list[dict[str, Any]]:
    if name == "multinomial_logistic":
        return [
            {"candidate_id": "c_0_10", "C": 0.1},
            {"candidate_id": "c_0_50", "C": 0.5},
        ]
    if name == "hist_gradient_boosting":
        return [
            {
                "candidate_id": "compact_15",
                "learning_rate": 0.04,
                "max_iter": 180,
                "max_leaf_nodes": 15,
                "min_samples_leaf": 30,
                "l2_regularization": 5.0,
            },
            {
                "candidate_id": "compact_31",
                "learning_rate": 0.03,
                "max_iter": 220,
                "max_leaf_nodes": 31,
                "min_samples_leaf": 40,
                "l2_regularization": 8.0,
            },
        ]
    if name == "negative_binomial_score":
        return [
            {"candidate_id": "ridge_0_30", "alpha": 0.3, "max_runs": 30},
            {"candidate_id": "ridge_1_00", "alpha": 1.0, "max_runs": 30},
        ]
    raise ValueError(f"Unknown run-line component: {name}")


def _catalog_entry(name: str, candidate_id: str) -> dict[str, Any]:
    entry = next(
        item for item in _parameter_catalog(name) if str(item["candidate_id"]) == candidate_id
    )
    return dict(entry)


def _catalog_priority(candidate_id: str, catalog: list[dict[str, Any]]) -> int:
    return next(
        index for index, entry in enumerate(catalog) if str(entry["candidate_id"]) == candidate_id
    )


def _mode_with_catalog_priority(values: list[str], catalog: list[dict[str, Any]]) -> str:
    if not values:
        return str(catalog[0]["candidate_id"])
    counts = Counter(values)
    return min(
        counts,
        key=lambda value: (-counts[value], _catalog_priority(value, catalog)),
    )


def _fit_temperature_calibrator(
    probabilities: np.ndarray,
    labels: np.ndarray,
) -> TemperatureCalibrator:
    temperatures = np.geomspace(0.4, 3.0, 121)
    losses = [
        multiclass_log_loss(labels, TemperatureCalibrator(float(value)).transform(probabilities))
        for value in temperatures
    ]
    return TemperatureCalibrator(float(temperatures[int(np.argmin(losses))]))


def _fit_vector_scaling_calibrator(
    probabilities: np.ndarray,
    labels: np.ndarray,
    *,
    regularization: float = 0.02,
    learning_rate: float = 0.03,
    iterations: int = 1200,
) -> VectorScalingCalibrator:
    logits = np.log(np.clip(probabilities, _EPSILON, 1.0))
    one_hot = np.eye(len(RUNLINE_CLASS_ORDER), dtype=float)[labels]
    scales = np.ones(len(RUNLINE_CLASS_ORDER), dtype=float)
    biases = np.zeros(len(RUNLINE_CLASS_ORDER), dtype=float)
    best_loss = math.inf
    best_scales = scales.copy()
    best_biases = biases.copy()
    for iteration in range(iterations):
        transformed = _softmax(logits * scales + biases)
        delta = transformed - one_hot
        scale_gradient = np.mean(delta * logits, axis=0) + regularization * (scales - 1)
        bias_gradient = np.mean(delta, axis=0) + regularization * biases
        step = learning_rate / math.sqrt(1 + iteration / 100)
        scales = np.clip(scales - step * scale_gradient, 0.1, 10.0)
        biases = biases - step * bias_gradient
        biases -= biases.mean()
        if iteration % 20 == 0 or iteration == iterations - 1:
            candidate = _softmax(logits * scales + biases)
            loss = (
                multiclass_log_loss(labels, candidate)
                + regularization
                * float(np.sum(np.square(scales - 1)) + np.sum(np.square(biases)))
                / 2
            )
            if loss < best_loss:
                best_loss = loss
                best_scales = scales.copy()
                best_biases = biases.copy()
    return VectorScalingCalibrator(best_scales, best_biases, regularization)


def _fit_isotonic_calibrator(
    probabilities: np.ndarray,
    labels: np.ndarray,
) -> IsotonicMulticlassCalibrator:
    from sklearn.isotonic import IsotonicRegression

    calibrators = tuple(
        IsotonicRegression(out_of_bounds="clip").fit(
            probabilities[:, class_index],
            (labels == class_index).astype(int),
        )
        for class_index in range(len(RUNLINE_CLASS_ORDER))
    )
    return IsotonicMulticlassCalibrator(calibrators)


def _blocked_calibration_masks(validation: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    order = np.argsort(pd.to_datetime(validation["game_date"]).to_numpy(), kind="stable")
    cutoff = max(1, min(len(order) - 1, int(math.floor(len(order) * 0.6))))
    fit_mask = np.zeros(len(validation), dtype=bool)
    fit_mask[order[:cutoff]] = True
    selection_mask = ~fit_mask
    if not _mask_has_all_classes(validation, fit_mask) or not _mask_has_all_classes(
        validation,
        selection_mask,
    ):
        # Preserve chronological order while moving the cutoff until both
        # blocked segments represent all three classes.
        valid_cutoffs = [
            index
            for index in range(3, len(order) - 2)
            if _ordered_segment_has_all_classes(validation, order[:index])
            and _ordered_segment_has_all_classes(validation, order[index:])
        ]
        if not valid_cutoffs:
            raise ValueError(
                "2024 validation requires all classes in calibration fit and selection blocks"
            )
        cutoff = min(valid_cutoffs, key=lambda value: abs(value - len(order) * 0.6))
        fit_mask[:] = False
        fit_mask[order[:cutoff]] = True
        selection_mask = ~fit_mask
    return fit_mask, selection_mask


def _mask_has_all_classes(frame: pd.DataFrame, mask: np.ndarray) -> bool:
    return len(set(frame.loc[mask, "label_runline_class"].astype(int))) == len(RUNLINE_CLASS_ORDER)


def _ordered_segment_has_all_classes(frame: pd.DataFrame, indices: np.ndarray) -> bool:
    return len(set(frame.iloc[indices]["label_runline_class"].astype(int))) == len(
        RUNLINE_CLASS_ORDER
    )


def _blend_component_probabilities(
    component_probabilities: dict[str, np.ndarray],
    weights: dict[str, float],
) -> np.ndarray:
    blended = sum(
        float(weights[name]) * component_probabilities[name] for name in RUNLINE_COMPONENT_ORDER
    )
    return _normalize_probabilities(blended)


def _component_metrics(
    frame: pd.DataFrame,
    component_probabilities: dict[str, np.ndarray],
) -> dict[str, Any]:
    labels = frame["label_runline_class"].to_numpy(dtype=int)
    return {
        name: evaluate_runline_probabilities(labels, component_probabilities[name])
        for name in RUNLINE_COMPONENT_ORDER
    }


def _subgroup_metrics(frame: pd.DataFrame, probabilities: np.ndarray) -> dict[str, Any]:
    groups = {
        "standard_nine_inning": frame["scheduled_innings"].astype(int) == 9,
        "scheduled_seven_inning": frame["scheduled_innings"].astype(int) == 7,
        "doubleheader": frame["doubleheader_ordinal"].astype(int) > 0,
        "single_game": frame["doubleheader_ordinal"].astype(int) == 0,
    }
    results: dict[str, Any] = {}
    for name, mask in groups.items():
        if not mask.any():
            results[name] = {"games": 0}
            continue
        selected = np.asarray(mask, dtype=bool)
        results[name] = evaluate_runline_probabilities(
            frame.loc[selected, "label_runline_class"].to_numpy(dtype=int),
            probabilities[selected],
        )
    return results


def _prediction_frame(
    frame: pd.DataFrame,
    components: dict[str, np.ndarray],
    raw: np.ndarray,
    calibrated: np.ndarray,
    *,
    split: str,
) -> pd.DataFrame:
    output = frame[
        [
            "retrosheet_game_key",
            "game_date",
            "season",
            "home_team_id",
            "away_team_id",
            "home_score",
            "away_score",
            "label_runline_class",
            "scheduled_innings",
            "doubleheader_ordinal",
        ]
    ].copy()
    output["split"] = split
    output["label_runline_name"] = output["label_runline_class"].map(
        dict(enumerate(RUNLINE_CLASS_ORDER))
    )
    for name in RUNLINE_COMPONENT_ORDER:
        output[_component_probability_columns(name)] = components[name]
    output[[f"raw_{value.lower()}" for value in RUNLINE_CLASS_ORDER]] = raw
    output[[f"probability_{value.lower()}" for value in RUNLINE_CLASS_ORDER]] = calibrated
    return output


def _promotion_gate(
    *,
    champion: dict[str, Any],
    logistic: dict[str, Any],
    prior: dict[str, Any],
    subgroups: dict[str, Any],
) -> dict[str, Any]:
    champion_loss = float(champion["log_loss"])
    doubleheader = subgroups.get("doubleheader") or {"games": 0}
    doubleheader_games = int(doubleheader.get("games") or 0)
    checks = {
        "beats_empirical_prior_log_loss": champion_loss < float(prior["log_loss"]),
        "beats_logistic_log_loss": champion_loss < float(logistic["log_loss"]),
        "brier_not_materially_worse_than_logistic": (
            float(champion["brier_score"]) <= float(logistic["brier_score"]) + 0.002
        ),
        "ece_not_materially_worse_than_logistic": (
            float(champion["ece"]) <= float(logistic["ece"]) + 0.01
        ),
        "finite_calibration": math.isfinite(float(champion["ece"])),
        "doubleheader_sample_minimum": doubleheader_games >= 100,
        "doubleheader_ece_not_materially_worse": (
            doubleheader_games >= 100
            and math.isfinite(float(doubleheader.get("ece", math.inf)))
            and float(doubleheader["ece"]) <= float(champion["ece"]) + 0.03
        ),
    }
    return {
        "comparison_baseline": "calibrated_multinomial_logistic",
        "offline_checks": checks,
        "offline_passed": all(checks.values()),
        "prospective_requirements": {
            "completed_2026_slates": 30,
            "priced_candidates": 100,
            "closing_line_coverage_min": 0.9,
            "doubleheader_mismatches_max": 0,
            "completed_doubleheader_games_min": 25,
            "quota_overruns_max": 0,
            "positive_mean_no_vig_clv": True,
        },
        "paper_promotion_automatic": False,
        "recommendation_mode": "shadow_watchlist",
    }


def _empirical_prior_probabilities(labels: np.ndarray, rows: int) -> np.ndarray:
    counts = np.bincount(labels.astype(int), minlength=len(RUNLINE_CLASS_ORDER)).astype(float)
    prior = (counts + 1.0) / (counts.sum() + len(RUNLINE_CLASS_ORDER))
    return np.tile(prior, (rows, 1))


def _expected_calibration_error(
    labels: np.ndarray,
    probabilities: np.ndarray,
    *,
    bins: int = 10,
) -> float:
    confidence = probabilities.max(axis=1)
    predicted = probabilities.argmax(axis=1)
    correct = (predicted == labels).astype(float)
    edges = np.linspace(0.0, 1.0, bins + 1)
    total = 0.0
    for index in range(bins):
        if index == bins - 1:
            mask = (confidence >= edges[index]) & (confidence <= edges[index + 1])
        else:
            mask = (confidence >= edges[index]) & (confidence < edges[index + 1])
        if mask.any():
            total += float(mask.mean()) * abs(float(correct[mask].mean() - confidence[mask].mean()))
    return total


def _classwise_calibration(labels: np.ndarray, probabilities: np.ndarray) -> dict[str, Any]:
    from sklearn.linear_model import LogisticRegression

    results: dict[str, Any] = {}
    for index, class_name in enumerate(RUNLINE_CLASS_ORDER):
        outcomes = (labels == index).astype(int)
        clipped = np.clip(probabilities[:, index], 1e-6, 1 - 1e-6)
        logits = np.log(clipped / (1 - clipped)).reshape(-1, 1)
        if len(set(outcomes)) < 2:
            results[class_name] = {"intercept": None, "slope": None}
            continue
        model = LogisticRegression(C=1e6, max_iter=1000).fit(logits, outcomes)
        results[class_name] = {
            "intercept": round(float(model.intercept_[0]), 6),
            "slope": round(float(model.coef_[0][0]), 6),
        }
    return results


def _margin_bucket_probabilities(
    *,
    home_mean: float,
    away_mean: float,
    home_dispersion: float,
    away_dispersion: float,
    max_runs: int,
) -> np.ndarray:
    home = _negative_binomial_pmf(home_mean, home_dispersion, max_runs)
    away = _negative_binomial_pmf(away_mean, away_dispersion, max_runs)
    joint = np.outer(home, away)
    home_runs = np.arange(max_runs + 1)[:, None]
    away_runs = np.arange(max_runs + 1)[None, :]
    away_cover = float(joint[(away_runs - home_runs) >= 2].sum())
    one_run = float(joint[np.abs(home_runs - away_runs) == 1].sum())
    home_cover = float(joint[(home_runs - away_runs) >= 2].sum())
    non_tie = away_cover + one_run + home_cover
    if non_tie <= 0:
        return np.full(len(RUNLINE_CLASS_ORDER), 1 / len(RUNLINE_CLASS_ORDER))
    return np.asarray([away_cover, one_run, home_cover], dtype=float) / non_tie


def _negative_binomial_pmf(mean: float, dispersion: float, max_runs: int) -> np.ndarray:
    mean = max(float(mean), 0.001)
    dispersion = max(float(dispersion), 1e-6)
    size = 1.0 / dispersion
    success_probability = size / (size + mean)
    values = np.arange(max_runs + 1, dtype=float)
    log_values = np.asarray(
        [
            math.lgamma(value + size)
            - math.lgamma(size)
            - math.lgamma(value + 1)
            + size * math.log(success_probability)
            + value * math.log1p(-success_probability)
            for value in values
        ]
    )
    probabilities = np.exp(log_values)
    return probabilities / probabilities.sum()


def _estimate_nb2_dispersion(
    actual: pd.Series | np.ndarray,
    expected: np.ndarray,
    *,
    fallback: float = 0.12,
) -> float:
    values = np.asarray(actual, dtype=float)
    expected = np.asarray(expected, dtype=float)
    if not len(values) or len(values) != len(expected):
        return fallback
    denominator = float(np.mean(np.square(expected)))
    if denominator <= 0:
        return fallback
    estimate = (
        float(np.mean(np.square(values - expected))) - float(np.mean(expected))
    ) / denominator
    return float(np.clip(estimate, 0.02, 1.0))


def _historical_scheduled_innings(frame: pd.DataFrame) -> pd.Series:
    if "scheduled_innings" in frame.columns:
        supplied = pd.to_numeric(frame["scheduled_innings"], errors="coerce")
    else:
        supplied = pd.Series(np.nan, index=frame.index, dtype=float)
    seven_inning_doubleheader = frame["season"].astype(int).isin({2020, 2021}) & frame[
        "is_doubleheader_game"
    ].fillna(False).astype(bool)
    derived = pd.Series(np.where(seven_inning_doubleheader, 7, 9), index=frame.index)
    return supplied.where(supplied.isin({7, 9}), derived).astype(int)


def _historical_doubleheader_ordinal(frame: pd.DataFrame) -> pd.Series:
    is_doubleheader = frame["is_doubleheader_game"].fillna(False).astype(bool)
    if "game_number" in frame.columns:
        game_number = pd.to_numeric(frame["game_number"], errors="coerce").fillna(1).astype(int)
    else:
        game_number = pd.Series(1, index=frame.index, dtype=int)
    game_number = game_number.clip(lower=1, upper=2)
    return game_number.where(is_doubleheader, 0).astype(int)


def _live_scheduled_innings(game: dict[str, Any]) -> int:
    metadata = game.get("metadata") or {}
    supplied = game.get("scheduled_innings")
    if supplied in (None, "") and isinstance(metadata, dict):
        supplied = metadata.get("scheduledInnings") or metadata.get("scheduled_innings")
    try:
        parsed = int(supplied)
    except (TypeError, ValueError):
        parsed = 0
    if parsed in {7, 9}:
        return parsed
    game_date = str(game.get("game_date") or game.get("start_time") or "")[:10]
    season = int(game_date[:4]) if len(game_date) >= 4 and game_date[:4].isdigit() else 0
    return 7 if season in {2020, 2021} and _live_is_doubleheader(game) else 9


def _live_doubleheader_ordinal(game: dict[str, Any]) -> int:
    if not _live_is_doubleheader(game):
        return 0
    metadata = game.get("metadata") or {}
    supplied = game.get("game_number")
    if supplied in (None, "") and isinstance(metadata, dict):
        supplied = metadata.get("gameNumber") or metadata.get("game_number")
    try:
        return min(max(int(supplied), 1), 2)
    except (TypeError, ValueError):
        return 1


def _live_is_doubleheader(game: dict[str, Any]) -> bool:
    metadata = game.get("metadata") or {}
    if not isinstance(metadata, dict):
        metadata = {}
    raw = str(
        game.get("doubleheader")
        or metadata.get("doubleHeader")
        or metadata.get("doubleheader")
        or ""
    ).lower()
    if raw in {"y", "yes", "true", "split", "doubleheader"}:
        return True
    game_number = game.get("game_number") or metadata.get("gameNumber") or 1
    try:
        return int(game_number) > 1
    except (TypeError, ValueError):
        return False


def _component_probability_columns(name: str) -> list[str]:
    return [f"{name}_{class_name.lower()}" for class_name in RUNLINE_CLASS_ORDER]


def _load_verified_runline_odds(
    duckdb_path: Path,
    odds_table_name: str,
    identity_audit_table_name: str,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load closing run lines only after the persisted identity-v2 audit is verified."""
    for table_name in (odds_table_name, identity_audit_table_name):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table_name):
            raise ValueError(f"Unsafe DuckDB table name: {table_name}")

    import duckdb

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        tables = {str(row[0]) for row in conn.execute("SHOW TABLES").fetchall()}
        missing_tables = sorted({odds_table_name, identity_audit_table_name} - tables)
        if missing_tables:
            raise ValueError(
                "Run-line training requires verified historical odds identity-v2 tables: "
                + ", ".join(missing_tables)
            )

        required_odds_columns = {
            "source_id",
            "source_file",
            "source_event_key",
            "game_date",
            "retrosheet_game_key",
            "mapping_status",
            "historical_odds_identity_version",
            "market",
            "selection_team_id",
            "line",
            "close_price",
        }
        odds_columns = {
            str(row[0]) for row in conn.execute(f'DESCRIBE "{odds_table_name}"').fetchall()
        }
        missing_odds_columns = sorted(required_odds_columns - odds_columns)
        if missing_odds_columns:
            raise ValueError(
                "Historical odds identity-v2 stage is missing columns: "
                + ", ".join(missing_odds_columns)
            )

        audit_columns = {
            str(row[0])
            for row in conn.execute(f'DESCRIBE "{identity_audit_table_name}"').fetchall()
        }
        required_audit_columns = {
            "historical_odds_identity_version",
            "built_at",
            "eligible_staged_rows",
        }
        missing_audit_columns = sorted(required_audit_columns - audit_columns)
        if missing_audit_columns:
            raise ValueError(
                "Historical odds identity audit is missing columns: "
                + ", ".join(missing_audit_columns)
            )

        audit = conn.execute(
            f'SELECT * FROM "{identity_audit_table_name}" ORDER BY built_at DESC LIMIT 1'
        ).df()
        if audit.empty:
            raise ValueError("Historical odds identity audit has no completed build record")
        stage = conn.execute(
            f"""
            SELECT
                source_id,
                source_file,
                source_event_key,
                game_date,
                retrosheet_game_key,
                mapping_status,
                historical_odds_identity_version,
                market,
                selection_team_id,
                line,
                close_price
            FROM "{odds_table_name}"
            """
        ).df()

    if stage.empty:
        raise ValueError("Historical odds identity-v2 stage is empty")
    versions = pd.to_numeric(stage["historical_odds_identity_version"], errors="coerce")
    observed_versions = set(versions.dropna().astype(int).unique())
    if versions.isna().any() or observed_versions != {HISTORICAL_ODDS_IDENTITY_VERSION}:
        raise ValueError(
            "Historical odds stage failed identity-v2 verification; found versions "
            f"{sorted(observed_versions)}"
        )
    mapping_statuses = set(stage["mapping_status"].dropna().astype(str).unique())
    if mapping_statuses != {"matched"}:
        raise ValueError(
            f"Historical odds stage contains non-matched identity rows: {sorted(mapping_statuses)}"
        )
    identity_columns = [
        "source_id",
        "source_file",
        "source_event_key",
        "retrosheet_game_key",
    ]
    if stage[identity_columns].isna().any().any():
        raise ValueError("Historical odds stage contains incomplete canonical identities")

    source_event_groups = stage.groupby(
        ["source_id", "source_file", "source_event_key"],
        dropna=False,
    )["retrosheet_game_key"].nunique(dropna=False)
    source_event_fanout = int((source_event_groups != 1).sum())
    canonical_groups = stage.groupby(
        ["source_id", "source_file", "retrosheet_game_key"],
        dropna=False,
    )["source_event_key"].nunique(dropna=False)
    canonical_duplicate_events = int((canonical_groups != 1).sum())
    if source_event_fanout or canonical_duplicate_events:
        raise ValueError(
            "Historical odds stage violates one-to-one event identity "
            f"(fanout={source_event_fanout}, duplicate_events={canonical_duplicate_events})"
        )

    audit_row = audit.iloc[0]
    audit_version = int(audit_row["historical_odds_identity_version"])
    if audit_version != HISTORICAL_ODDS_IDENTITY_VERSION:
        raise ValueError(f"Historical odds audit is not identity version 2: {audit_version}")
    if "identity_version" in audit.columns and int(audit_row["identity_version"]) != audit_version:
        raise ValueError("Historical odds audit version fields disagree")
    audit_staged_rows = int(audit_row["eligible_staged_rows"])
    if audit_staged_rows != len(stage):
        raise ValueError(
            "Historical odds audit row count does not match the staged data "
            f"({audit_staged_rows} != {len(stage)})"
        )

    runline = stage[stage["market"].astype(str).str.lower() == "runline"].copy()
    if runline.empty:
        raise ValueError("Historical odds identity-v2 stage has no run-line rows")
    audit_count_columns = [
        "source_events",
        "matched_events",
        "ambiguous_events",
        "unmatched_events",
        "invalid_source_events",
        "duplicate_conflicts",
        "eligible_staged_rows",
    ]
    audit_counts = {
        column: int(audit_row[column])
        for column in audit_count_columns
        if column in audit.columns and not pd.isna(audit_row[column])
    }
    return runline, {
        "verified": True,
        "identity_version": HISTORICAL_ODDS_IDENTITY_VERSION,
        "odds_table": odds_table_name,
        "audit_table": identity_audit_table_name,
        "audit_built_at": pd.Timestamp(audit_row["built_at"]).isoformat(),
        "audit_counts": audit_counts,
        "staged_rows_verified": int(len(stage)),
        "runline_rows": int(len(runline)),
        "runline_source_events": int(
            runline[["source_id", "source_file", "source_event_key"]].drop_duplicates().shape[0]
        ),
        "source_event_fanout": source_event_fanout,
        "canonical_duplicate_events": canonical_duplicate_events,
    }


def _load_mart_frame(duckdb_path: Path, table_name: str) -> pd.DataFrame:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table_name):
        raise ValueError(f"Unsafe DuckDB table name: {table_name}")
    import duckdb

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        return conn.execute(f'SELECT * FROM "{table_name}" ORDER BY game_date').df()


def _assert_training_frame(frame: pd.DataFrame) -> None:
    if frame.empty:
        raise ValueError("Run-line training frame is empty")
    leaked = sorted(set(RUNLINE_FEATURE_COLUMNS) & _OUTCOME_ONLY_COLUMNS)
    if leaked:
        raise ValueError(
            "Run-line feature schema contains outcome-only fields: " + ", ".join(leaked)
        )
    missing = sorted(set(RUNLINE_FEATURE_COLUMNS) - set(frame.columns))
    if missing:
        raise ValueError("Run-line training frame is missing features: " + ", ".join(missing))
    _assert_all_classes(frame["label_runline_class"], "full dataset")


def _assert_all_classes(labels: pd.Series, window_name: str) -> None:
    observed = set(pd.Series(labels).dropna().astype(int))
    expected = set(range(len(RUNLINE_CLASS_ORDER)))
    if observed != expected:
        missing = [RUNLINE_CLASS_ORDER[index] for index in sorted(expected - observed)]
        raise ValueError(f"{window_name} is missing run-line classes: {', '.join(missing)}")


def _assert_label_values(labels: np.ndarray) -> None:
    labels = np.asarray(labels, dtype=int)
    if not len(labels):
        raise ValueError("At least one run-line label is required")
    if np.any(labels < 0) or np.any(labels >= len(RUNLINE_CLASS_ORDER)):
        raise ValueError("Run-line labels fall outside the declared class order")


def _validate_probability_matrix(probabilities: np.ndarray, *, rows: int) -> np.ndarray:
    values = np.asarray(probabilities, dtype=float)
    if values.shape != (rows, len(RUNLINE_CLASS_ORDER)):
        raise ValueError(
            "Run-line probabilities must have shape "
            f"({rows}, {len(RUNLINE_CLASS_ORDER)}), got {values.shape}"
        )
    if not np.isfinite(values).all() or np.any(values < -1e-10):
        raise ValueError("Run-line probabilities must be finite and nonnegative")
    normalized = _normalize_probabilities(values)
    if not np.allclose(normalized.sum(axis=1), 1.0, atol=1e-9):
        raise ValueError("Run-line probabilities must sum to one")
    return normalized


def _normalize_probabilities(probabilities: np.ndarray) -> np.ndarray:
    values = np.clip(np.asarray(probabilities, dtype=float), _EPSILON, None)
    totals = values.sum(axis=1, keepdims=True)
    if np.any(~np.isfinite(totals)) or np.any(totals <= 0):
        raise ValueError("Run-line probability rows must have positive finite mass")
    return values / totals


def _softmax(logits: np.ndarray) -> np.ndarray:
    values = np.asarray(logits, dtype=float)
    shifted = values - np.max(values, axis=1, keepdims=True)
    exponentiated = np.exp(shifted)
    return exponentiated / exponentiated.sum(axis=1, keepdims=True)


def _date_mask(frame: pd.DataFrame, start: date, end: date) -> pd.Series:
    values = pd.to_datetime(frame["game_date"]).dt.date
    return (values >= start) & (values <= end)


def _ordered_unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))
