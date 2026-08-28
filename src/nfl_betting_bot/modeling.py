from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import joblib
import numpy as np
import pandas as pd
from sklearn.compose import TransformedTargetRegressor
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from nfl_betting_bot.features import NFL_GAME_FEATURE_COLUMNS, NFL_FEATURE_VERSION


NFL_MODEL_NAME = "nfl-game-distribution-ensemble"
NFL_MODEL_VERSION = "0.1.0"
NFL_MODEL_MODE = "zero_stake_shadow"


@dataclass
class BlendedPointModel:
    linear: Any
    tree: Any
    tree_weight: float

    def predict(self, features: pd.DataFrame) -> np.ndarray:
        linear_prediction = np.asarray(self.linear.predict(features), dtype=float)
        tree_prediction = np.asarray(self.tree.predict(features), dtype=float)
        return (1 - self.tree_weight) * linear_prediction + self.tree_weight * tree_prediction


@dataclass
class NFLGameDistributionArtifact:
    model_name: str
    model_version: str
    operating_mode: str
    feature_version: str
    feature_columns: tuple[str, ...]
    train_end_season: int
    calibration_season: int
    holdout_season: int
    margin_model: BlendedPointModel
    total_model: BlendedPointModel
    residual_pairs: np.ndarray


@dataclass(frozen=True)
class NFLTrainingResult:
    artifact: NFLGameDistributionArtifact
    metrics: dict[str, Any]
    holdout_predictions: pd.DataFrame


@dataclass(frozen=True)
class NFLArtifactFiles:
    output_dir: str
    model_path: str
    metrics_path: str
    predictions_path: str
    provenance_path: str
    model_sha256: str


def train_nfl_game_distribution_model(
    frame: pd.DataFrame,
    *,
    train_end_season: int = 2023,
    calibration_season: int = 2024,
    holdout_season: int = 2025,
    simulation_samples: int = 4000,
) -> NFLTrainingResult:
    if not train_end_season < calibration_season < holdout_season:
        raise ValueError(
            "NFL splits must be strictly chronological: "
            "train_end_season < calibration_season < holdout_season"
        )
    _assert_training_frame(frame)
    ordered = frame.sort_values(["game_date", "nflverse_game_id"]).reset_index(drop=True)
    input_fingerprint = _training_frame_fingerprint(ordered)
    train = ordered[ordered["season"] <= train_end_season].copy()
    calibration = ordered[ordered["season"] == calibration_season].copy()
    holdout = ordered[ordered["season"] == holdout_season].copy()
    if len(train) < 100:
        raise ValueError("NFL training window requires at least 100 completed games")
    if len(calibration) < 25:
        raise ValueError("NFL calibration window requires at least 25 completed games")
    if len(holdout) < 25:
        raise ValueError("NFL holdout window requires at least 25 completed games")

    feature_columns = list(NFL_GAME_FEATURE_COLUMNS)
    margin_model = _fit_blended_model(
        train[feature_columns],
        train["home_margin"].astype(float),
        calibration[feature_columns],
        calibration["home_margin"].astype(float),
    )
    total_model = _fit_blended_model(
        train[feature_columns],
        train["total_points"].astype(float),
        calibration[feature_columns],
        calibration["total_points"].astype(float),
    )
    calibration_margin = margin_model.predict(calibration[feature_columns])
    calibration_total = total_model.predict(calibration[feature_columns])
    residual_pairs = np.column_stack(
        [
            calibration["home_margin"].to_numpy(dtype=float) - calibration_margin,
            calibration["total_points"].to_numpy(dtype=float) - calibration_total,
        ]
    )
    artifact = NFLGameDistributionArtifact(
        model_name=NFL_MODEL_NAME,
        model_version=NFL_MODEL_VERSION,
        operating_mode=NFL_MODEL_MODE,
        feature_version=NFL_FEATURE_VERSION,
        feature_columns=tuple(feature_columns),
        train_end_season=train_end_season,
        calibration_season=calibration_season,
        holdout_season=holdout_season,
        margin_model=margin_model,
        total_model=total_model,
        residual_pairs=residual_pairs,
    )
    calibration_predictions = predict_game_distributions(
        calibration,
        artifact,
        simulation_samples=simulation_samples,
    )
    holdout_predictions = predict_game_distributions(
        holdout,
        artifact,
        simulation_samples=simulation_samples,
    )
    metrics = {
        "model_name": NFL_MODEL_NAME,
        "model_version": NFL_MODEL_VERSION,
        "operating_mode": NFL_MODEL_MODE,
        "feature_version": NFL_FEATURE_VERSION,
        "feature_columns": feature_columns,
        "input_provenance": {
            "rows": len(ordered),
            "date_min": str(ordered["game_date"].min()),
            "date_max": str(ordered["game_date"].max()),
            "canonical_training_frame_sha256": input_fingerprint,
        },
        "split": {
            "train_end_season": train_end_season,
            "calibration_season": calibration_season,
            "holdout_season": holdout_season,
            "train_games": len(train),
            "calibration_games": len(calibration),
            "holdout_games": len(holdout),
        },
        "component_weights": {
            "margin_tree": margin_model.tree_weight,
            "margin_linear": 1 - margin_model.tree_weight,
            "total_tree": total_model.tree_weight,
            "total_linear": 1 - total_model.tree_weight,
        },
        "calibration": evaluate_distribution_predictions(calibration_predictions),
        "holdout": evaluate_distribution_predictions(holdout_predictions),
        "promotion": {
            "eligible": False,
            "status": NFL_MODEL_MODE,
            "stake_units": 0,
            "blockers": [
                "no timestamp-matched historical price evaluation in this artifact",
                "no prospective 2026 calibration or closing-line-value evidence",
                "QB, injury, and inactive point-in-time features are not yet connected",
            ],
        },
    }
    return NFLTrainingResult(
        artifact=artifact,
        metrics=metrics,
        holdout_predictions=holdout_predictions,
    )


def predict_game_distributions(
    frame: pd.DataFrame,
    artifact: NFLGameDistributionArtifact,
    *,
    simulation_samples: int = 4000,
) -> pd.DataFrame:
    if simulation_samples < 250:
        raise ValueError("simulation_samples must be at least 250")
    features = frame[list(artifact.feature_columns)]
    expected_margin = artifact.margin_model.predict(features)
    expected_total = artifact.total_model.predict(features)
    output_rows: list[dict[str, Any]] = []
    for index, (_, game) in enumerate(frame.reset_index(drop=True).iterrows()):
        event_id = str(game["nflverse_game_id"])
        seed = int(hashlib.sha256(event_id.encode("utf-8")).hexdigest()[:16], 16)
        rng = np.random.default_rng(seed)
        residual_indices = rng.integers(
            0,
            len(artifact.residual_pairs),
            size=simulation_samples,
        )
        residuals = artifact.residual_pairs[residual_indices]
        simulated_margin = expected_margin[index] + residuals[:, 0]
        simulated_total = np.maximum(0.0, expected_total[index] + residuals[:, 1])
        simulated_home = np.maximum(0, np.rint((simulated_total + simulated_margin) / 2))
        simulated_away = np.maximum(0, np.rint((simulated_total - simulated_margin) / 2))
        discrete_margin = simulated_home - simulated_away
        discrete_total = simulated_home + simulated_away

        spread_line = _optional_float(game.get("closing_home_favorite_points"))
        total_line = _optional_float(game.get("closing_total_points"))
        row = game.to_dict()
        row.update(
            {
                "expected_home_points": float(simulated_home.mean()),
                "expected_away_points": float(simulated_away.mean()),
                "predicted_home_margin": float(discrete_margin.mean()),
                "predicted_total_points": float(discrete_total.mean()),
                "p_home_win": float(np.mean(discrete_margin > 0)),
                "p_away_win": float(np.mean(discrete_margin < 0)),
                "p_tie": float(np.mean(discrete_margin == 0)),
                "p_home_cover": _probability(discrete_margin > spread_line)
                if spread_line is not None
                else None,
                "p_spread_push": _probability(discrete_margin == spread_line)
                if spread_line is not None
                else None,
                "p_away_cover": _probability(discrete_margin < spread_line)
                if spread_line is not None
                else None,
                "p_over": _probability(discrete_total > total_line)
                if total_line is not None
                else None,
                "p_total_push": _probability(discrete_total == total_line)
                if total_line is not None
                else None,
                "p_under": _probability(discrete_total < total_line)
                if total_line is not None
                else None,
                "model_name": artifact.model_name,
                "model_version": artifact.model_version,
                "operating_mode": artifact.operating_mode,
                "stake_units": 0.0,
            }
        )
        output_rows.append(row)
    return pd.DataFrame(output_rows)


def evaluate_distribution_predictions(predictions: pd.DataFrame) -> dict[str, Any]:
    if predictions.empty:
        raise ValueError("cannot evaluate an empty NFL prediction frame")
    margin_error = predictions["predicted_home_margin"] - predictions["home_margin"]
    total_error = predictions["predicted_total_points"] - predictions["total_points"]
    actual = predictions[["label_home_win", "label_away_win", "label_tie"]].to_numpy(
        dtype=float
    )
    probability = predictions[["p_home_win", "p_away_win", "p_tie"]].to_numpy(
        dtype=float
    )
    probability = np.clip(probability, 1e-9, 1 - 1e-9)
    probability /= probability.sum(axis=1, keepdims=True)
    home_calibration = _calibration_bins(
        predictions["p_home_win"].to_numpy(dtype=float),
        predictions["label_home_win"].to_numpy(dtype=float),
    )
    metrics: dict[str, Any] = {
        "games": len(predictions),
        "margin_mae": float(np.mean(np.abs(margin_error))),
        "margin_rmse": float(np.sqrt(np.mean(np.square(margin_error)))),
        "total_mae": float(np.mean(np.abs(total_error))),
        "total_rmse": float(np.sqrt(np.mean(np.square(total_error)))),
        "moneyline_multiclass_brier": float(np.mean(np.sum(np.square(probability - actual), axis=1))),
        "moneyline_log_loss": float(-np.mean(np.sum(actual * np.log(probability), axis=1))),
        "mean_tie_probability": float(predictions["p_tie"].mean()),
        "moneyline_home_ece": float(
            sum(
                row["count"] / len(predictions)
                * abs(row["mean_probability"] - row["observed_rate"])
                for row in home_calibration
            )
        ),
        "moneyline_home_calibration_bins": home_calibration,
    }
    spread = predictions.dropna(
        subset=["closing_home_favorite_points", "p_home_cover", "p_spread_push", "p_away_cover"]
    )
    if not spread.empty:
        line = spread["closing_home_favorite_points"].to_numpy(dtype=float)
        margin = spread["home_margin"].to_numpy(dtype=float)
        spread_actual = np.column_stack([margin > line, margin == line, margin < line]).astype(float)
        spread_probability = spread[["p_home_cover", "p_spread_push", "p_away_cover"]].to_numpy(
            dtype=float
        )
        metrics["spread_games"] = len(spread)
        metrics["spread_multiclass_brier"] = float(
            np.mean(np.sum(np.square(spread_probability - spread_actual), axis=1))
        )
    totals = predictions.dropna(
        subset=["closing_total_points", "p_over", "p_total_push", "p_under"]
    )
    if not totals.empty:
        line = totals["closing_total_points"].to_numpy(dtype=float)
        total = totals["total_points"].to_numpy(dtype=float)
        total_actual = np.column_stack([total > line, total == line, total < line]).astype(float)
        total_probability = totals[["p_over", "p_total_push", "p_under"]].to_numpy(dtype=float)
        metrics["total_line_games"] = len(totals)
        metrics["total_line_multiclass_brier"] = float(
            np.mean(np.sum(np.square(total_probability - total_actual), axis=1))
        )
    return metrics


def load_nfl_feature_mart(
    duckdb_path: Path,
    *,
    table_name: str = "mart_nfl_game_backtest",
) -> pd.DataFrame:
    if not table_name.replace("_", "").isalnum():
        raise ValueError("unsafe NFL feature mart table name")
    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        tables = {str(row[0]) for row in conn.execute("SHOW TABLES").fetchall()}
        if table_name not in tables:
            raise ValueError(f"NFL feature mart does not exist: {table_name}")
        return conn.execute(
            f"SELECT * FROM {table_name} ORDER BY game_date, nflverse_game_id"
        ).fetchdf()


def save_nfl_training_artifacts(
    result: NFLTrainingResult,
    output_root: Path,
    *,
    source_commit: str | None = None,
) -> NFLArtifactFiles:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_dir = output_root / NFL_MODEL_NAME / timestamp
    output_dir.mkdir(parents=True, exist_ok=False)
    model_path = output_dir / "model.joblib"
    metrics_path = output_dir / "metrics.json"
    predictions_path = output_dir / "holdout_predictions.csv"
    provenance_path = output_dir / "provenance.json"
    joblib.dump(result.artifact, model_path)
    model_sha256 = _sha256(model_path)
    metrics_path.write_text(json.dumps(result.metrics, indent=2, sort_keys=True) + "\n")
    result.holdout_predictions.to_csv(predictions_path, index=False)
    provenance = {
        "schema_version": 1,
        "model_name": NFL_MODEL_NAME,
        "model_version": NFL_MODEL_VERSION,
        "operating_mode": NFL_MODEL_MODE,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_commit": source_commit,
        "feature_version": NFL_FEATURE_VERSION,
        "feature_columns": list(NFL_GAME_FEATURE_COLUMNS),
        "data_contract": "nflverse schedules plus play-by-play; REG games only",
        "input_provenance": result.metrics["input_provenance"],
        "files": {
            "model.joblib": {"sha256": model_sha256},
            "metrics.json": {"sha256": _sha256(metrics_path)},
            "holdout_predictions.csv": {"sha256": _sha256(predictions_path)},
        },
    }
    provenance_path.write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
    return NFLArtifactFiles(
        output_dir=str(output_dir),
        model_path=str(model_path),
        metrics_path=str(metrics_path),
        predictions_path=str(predictions_path),
        provenance_path=str(provenance_path),
        model_sha256=model_sha256,
    )


def artifact_files_payload(files: NFLArtifactFiles) -> dict[str, str]:
    return asdict(files)


def _fit_blended_model(
    train_features: pd.DataFrame,
    train_target: pd.Series,
    calibration_features: pd.DataFrame,
    calibration_target: pd.Series,
) -> BlendedPointModel:
    linear = TransformedTargetRegressor(
        regressor=make_pipeline(
            SimpleImputer(strategy="median"),
            StandardScaler(),
            Ridge(alpha=8.0),
        ),
        transformer=StandardScaler(),
    )
    tree = HistGradientBoostingRegressor(
        learning_rate=0.04,
        max_iter=250,
        max_leaf_nodes=15,
        min_samples_leaf=20,
        l2_regularization=2.0,
        random_state=42,
    )
    linear.fit(train_features, train_target)
    tree.fit(train_features, train_target)
    linear_prediction = np.asarray(linear.predict(calibration_features), dtype=float)
    tree_prediction = np.asarray(tree.predict(calibration_features), dtype=float)
    target = calibration_target.to_numpy(dtype=float)
    candidates = np.linspace(0.0, 1.0, 21)
    tree_weight = min(
        candidates,
        key=lambda weight: mean_absolute_error(
            target,
            (1 - weight) * linear_prediction + weight * tree_prediction,
        ),
    )
    return BlendedPointModel(linear=linear, tree=tree, tree_weight=float(tree_weight))


def _assert_training_frame(frame: pd.DataFrame) -> None:
    required = {
        "nflverse_game_id",
        "season",
        "game_date",
        "home_margin",
        "total_points",
        "label_home_win",
        "label_away_win",
        "label_tie",
        *NFL_GAME_FEATURE_COLUMNS,
    }
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"NFL training frame is missing columns: {', '.join(missing)}")
    if frame[list(NFL_GAME_FEATURE_COLUMNS)].isna().any().any():
        raise ValueError("NFL training features contain missing values")
    if frame["nflverse_game_id"].duplicated().any():
        raise ValueError("NFL training frame contains duplicate game IDs")
    numeric_targets = frame[["home_margin", "total_points"]].to_numpy(dtype=float)
    if not np.isfinite(numeric_targets).all():
        raise ValueError("NFL training targets must be finite")


def _optional_float(value: Any) -> float | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(parsed) else parsed


def _training_frame_fingerprint(frame: pd.DataFrame) -> str:
    columns = [
        "nflverse_game_id",
        "season",
        "game_date",
        "home_margin",
        "total_points",
        *NFL_GAME_FEATURE_COLUMNS,
    ]
    canonical = frame[columns].copy()
    canonical["game_date"] = canonical["game_date"].astype(str)
    payload = canonical.to_csv(index=False, lineterminator="\n").encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _probability(mask: np.ndarray) -> float:
    return float(np.mean(mask))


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


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
