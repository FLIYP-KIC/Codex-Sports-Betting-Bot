from __future__ import annotations

import json
from io import BytesIO
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from mlb_betting_bot.backtesting import DEFAULT_SPLIT
from mlb_betting_bot.artifact_security import artifact_sha256, read_verified_model_artifact
from mlb_betting_bot.ballparks import BALLPARKS
from mlb_betting_bot.metrics import brier_score, log_loss, mean_absolute_error
from mlb_betting_bot.modeling import GamePrediction


MART_MODEL_NAME = "mart-hybrid-ensemble"
MART_MODEL_VERSION = "0.3.0"
MART_TARGET = "moneyline_and_totals"
DEFAULT_TOTAL_RUNS_DISPERSION = 0.13
MONEYLINE_LOGISTIC_WEIGHT = 0.30
TOTALS_RIDGE_WEIGHT = 0.45

MART_FEATURE_COLUMNS = [
    "is_day_game",
    "is_night_game",
    "is_doubleheader_game",
    "home_season_games_prior",
    "home_season_win_pct_prior",
    "home_season_runs_for_pg_prior",
    "home_season_runs_against_pg_prior",
    "home_season_run_diff_pg_prior",
    "home_rest_days",
    "away_season_games_prior",
    "away_season_win_pct_prior",
    "away_season_runs_for_pg_prior",
    "away_season_runs_against_pg_prior",
    "away_season_run_diff_pg_prior",
    "away_rest_days",
    "home_last10_games_prior",
    "home_last10_win_pct_prior",
    "home_last10_runs_for_pg_prior",
    "home_last10_runs_against_pg_prior",
    "home_last10_run_diff_pg_prior",
    "away_last10_games_prior",
    "away_last10_win_pct_prior",
    "away_last10_runs_for_pg_prior",
    "away_last10_runs_against_pg_prior",
    "away_last10_run_diff_pg_prior",
    "home_last30_games_prior",
    "home_last30_win_pct_prior",
    "home_last30_runs_for_pg_prior",
    "home_last30_runs_against_pg_prior",
    "home_last30_run_diff_pg_prior",
    "away_last30_games_prior",
    "away_last30_win_pct_prior",
    "away_last30_runs_for_pg_prior",
    "away_last30_runs_against_pg_prior",
    "away_last30_run_diff_pg_prior",
    "season_games_prior_diff",
    "season_win_pct_diff",
    "season_runs_for_pg_diff",
    "season_runs_against_pg_diff",
    "season_run_diff_pg_diff",
    "last10_win_pct_diff",
    "last10_run_diff_pg_diff",
    "last30_win_pct_diff",
    "last30_run_diff_pg_diff",
    "rest_days_diff",
    "home_sp_starts_prior",
    "home_sp_win_pct_prior",
    "home_sp_runs_allowed_pg_prior",
    "home_sp_run_support_pg_prior",
    "home_sp_total_runs_pg_prior",
    "home_sp_rest_days",
    "away_sp_starts_prior",
    "away_sp_win_pct_prior",
    "away_sp_runs_allowed_pg_prior",
    "away_sp_run_support_pg_prior",
    "away_sp_total_runs_pg_prior",
    "away_sp_rest_days",
    "sp_starts_prior_diff",
    "sp_win_pct_diff",
    "sp_runs_allowed_pg_diff",
    "sp_run_support_pg_diff",
    "sp_total_runs_pg_diff",
    "sp_rest_days_diff",
    "park_games_prior",
    "park_total_runs_pg_prior",
    "park_home_win_pct_prior",
    "park_run_factor_total_runs_prior",
    "park_altitude_ft",
    "park_roof_type_code",
    "park_is_dome",
    "park_is_retractable",
    "league_total_runs_pg_prior",
    "weather_temperature_2m_f",
    "weather_relative_humidity_2m",
    "weather_precipitation_in",
    "weather_wind_speed_10m_mph",
    "weather_wind_direction_10m",
    "weather_surface_pressure_hpa",
    "weather_has_precipitation",
    "weather_is_missing",
]


@dataclass(frozen=True)
class MartTrainingResult:
    artifact_dir: Path
    model_artifact: Path
    metrics_artifact: Path
    predictions_artifact: Path
    metrics: dict[str, Any]


@dataclass(frozen=True)
class LiveMartFeatureRow:
    mlb_game_pk: int
    home_team: str
    away_team: str
    as_of: datetime
    features: dict[str, float | int | None]


@dataclass(frozen=True)
class _TeamGameResult:
    game_date: date
    season: int
    team_key: str
    runs_for: int
    runs_against: int
    win: bool
    starting_pitcher_key: str | None = None
    venue_key: str | None = None
    is_home: bool = False


@dataclass
class BlendedClassifier:
    linear_model: Any
    nonlinear_model: Any
    linear_weight: float = MONEYLINE_LOGISTIC_WEIGHT

    def predict_proba(self, features) -> np.ndarray:
        linear = self.linear_model.predict_proba(features)
        nonlinear = self.nonlinear_model.predict_proba(features)
        return self.linear_weight * linear + (1 - self.linear_weight) * nonlinear


@dataclass
class BlendedRegressor:
    linear_model: Any
    nonlinear_model: Any
    linear_weight: float = TOTALS_RIDGE_WEIGHT

    def predict(self, features) -> np.ndarray:
        linear = self.linear_model.predict(features)
        nonlinear = self.nonlinear_model.predict(features)
        return self.linear_weight * linear + (1 - self.linear_weight) * nonlinear


def train_mart_baseline_model(
    duckdb_path: Path,
    *,
    table_name: str = "mart_mlb_game_backtest",
    artifact_root: Path = Path("data/artifacts/models"),
) -> MartTrainingResult:
    frame = _load_mart_frame(duckdb_path, table_name)
    if frame.empty:
        raise ValueError(f"DuckDB table '{table_name}' has no rows")

    _assert_required_columns(frame)
    split_masks = _split_masks(frame)
    if not split_masks["train"].any():
        raise ValueError("Training split is empty")

    evaluation_moneyline_model, evaluation_totals_model = _fit_models(
        frame,
        split_masks["train"],
    )
    predictions = _predict_frame(
        frame,
        evaluation_moneyline_model,
        evaluation_totals_model,
    )
    metrics = _build_metrics(frame, predictions, split_masks)
    calibration_mask = split_masks["validation"] | split_masks["holdout"]
    total_runs_dispersion = estimate_total_runs_dispersion(
        predictions.loc[calibration_mask, "label_total_runs"],
        predictions.loc[calibration_mask, "expected_total_runs"],
    )
    metrics["distribution"] = {
        "family": "negative_binomial",
        "dispersion": round(total_runs_dispersion, 6),
        "estimated_from": "2024_validation_plus_2025_holdout_residuals",
    }

    # Metrics remain untouched holdouts. The saved production artifact is then
    # refit on every completed season so a 2026 card does not deploy a model
    # whose effective knowledge stops at the end of 2023.
    deployment_mask = split_masks["all"]
    moneyline_model, totals_model = _fit_models(frame, deployment_mask)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    artifact_dir = artifact_root / MART_MODEL_NAME / timestamp
    artifact_dir.mkdir(parents=True, exist_ok=True)
    model_artifact = artifact_dir / "model.joblib"
    metrics_artifact = artifact_dir / "metrics.json"
    predictions_artifact = artifact_dir / "predictions.csv"

    model_payload = {
        "model_name": MART_MODEL_NAME,
        "model_version": MART_MODEL_VERSION,
        "target": MART_TARGET,
        "feature_columns": MART_FEATURE_COLUMNS,
        "split": {key: value.isoformat() for key, value in DEFAULT_SPLIT.items()},
        "moneyline_model": moneyline_model,
        "totals_model": totals_model,
        "total_runs_dispersion": total_runs_dispersion,
        "deployment_training": {
            "rows": int(deployment_mask.sum()),
            "date_max": str(frame.loc[deployment_mask, "game_date"].max()),
            "refit_after_evaluation": True,
        },
        "trained_at": timestamp,
    }
    joblib.dump(model_payload, model_artifact)
    metrics["artifact_security"] = {
        "model_bytes": model_artifact.stat().st_size,
        "model_sha256": artifact_sha256(model_artifact),
        "verified_before_deserialization": True,
    }
    metrics_artifact.write_text(json.dumps(metrics, indent=2, sort_keys=True))
    predictions.to_csv(predictions_artifact, index=False)

    return MartTrainingResult(
        artifact_dir=artifact_dir,
        model_artifact=model_artifact,
        metrics_artifact=metrics_artifact,
        predictions_artifact=predictions_artifact,
        metrics=metrics,
    )


def build_model_run_payload(result: MartTrainingResult) -> dict[str, Any]:
    return {
        "model_name": MART_MODEL_NAME,
        "model_version": MART_MODEL_VERSION,
        "target": MART_TARGET,
        "train_start": DEFAULT_SPLIT["train_start"],
        "train_end": DEFAULT_SPLIT["train_end"],
        "validation_start": DEFAULT_SPLIT["validation_start"],
        "validation_end": DEFAULT_SPLIT["validation_end"],
        "holdout_start": DEFAULT_SPLIT["holdout_start"],
        "holdout_end": DEFAULT_SPLIT["holdout_end"],
        "metrics": result.metrics,
        "artifact_uri": str(result.artifact_dir),
    }


def load_mart_model_artifact(
    model_artifact: Path,
    *,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    verified, _ = read_verified_model_artifact(
        model_artifact,
        digest_env="MLB_BOT_MART_MODEL_SHA256",
        expected_sha256=expected_sha256,
    )
    payload = joblib.load(BytesIO(verified))
    missing = {"moneyline_model", "totals_model", "feature_columns"} - set(payload)
    if missing:
        raise ValueError("Model artifact is missing keys: " + ", ".join(sorted(missing)))
    if list(payload["feature_columns"]) != MART_FEATURE_COLUMNS:
        raise ValueError("Model artifact feature columns do not match the live feature builder")
    return payload


def predict_live_games_with_artifact(
    games: list[dict[str, Any]],
    card_date: date,
    model_artifact: Path,
    *,
    as_of: datetime | None = None,
    weather_by_game: dict[int, dict[str, Any]] | None = None,
    expected_sha256: str | None = None,
) -> list[GamePrediction]:
    rows = build_live_mart_feature_rows(
        games,
        card_date,
        as_of=as_of,
        weather_by_game=weather_by_game,
    )
    if not rows:
        return []

    payload = load_mart_model_artifact(
        model_artifact,
        expected_sha256=expected_sha256,
    )
    frame = pd.DataFrame([row.features for row in rows])
    features = frame[MART_FEATURE_COLUMNS]
    probabilities = payload["moneyline_model"].predict_proba(features)[:, 1]
    expected_totals = np.maximum(payload["totals_model"].predict(features), 0.0)
    total_runs_dispersion = float(
        payload.get("total_runs_dispersion", DEFAULT_TOTAL_RUNS_DISPERSION)
    )

    return [
        GamePrediction(
            mlb_game_pk=row.mlb_game_pk,
            home_team=row.home_team,
            away_team=row.away_team,
            home_win_probability=round(float(probability), 4),
            expected_total_runs=round(float(expected_total), 2),
            moneyline_lean=_moneyline_lean(float(probability)),
            total_lean=_total_lean(float(expected_total)),
            as_of=row.as_of.isoformat(),
            total_runs_dispersion=round(total_runs_dispersion, 6),
        )
        for row, probability, expected_total in zip(
            rows,
            probabilities,
            expected_totals,
            strict=True,
        )
    ]


def build_live_mart_feature_rows(
    games: list[dict[str, Any]],
    card_date: date,
    *,
    as_of: datetime | None = None,
    weather_by_game: dict[int, dict[str, Any]] | None = None,
) -> list[LiveMartFeatureRow]:
    """Build live scoring features that match the Retrosheet mart columns.

    The historical mart uses prior dates only, so this live path also excludes
    same-date results even when a doubleheader game has already finished.
    """
    timestamp = as_of or datetime.now(timezone.utc)
    history = _completed_team_history(games, timestamp)
    rows: list[LiveMartFeatureRow] = []

    for game in sorted(games, key=_game_sort_key):
        game_day = _parse_game_date(game)
        if game_day != card_date:
            continue

        home_key = _team_key(game, "home")
        away_key = _team_key(game, "away")
        home_season = _team_features(history, home_key, game_day, game_day.year, season_only=True)
        away_season = _team_features(history, away_key, game_day, game_day.year, season_only=True)
        home_last10 = _team_features(history, home_key, game_day, game_day.year, limit=10)
        away_last10 = _team_features(history, away_key, game_day, game_day.year, limit=10)
        home_last30 = _team_features(history, home_key, game_day, game_day.year, limit=30)
        away_last30 = _team_features(history, away_key, game_day, game_day.year, limit=30)
        home_pitcher = _pitcher_features(history, _pitcher_key(game, "home"), game_day)
        away_pitcher = _pitcher_features(history, _pitcher_key(game, "away"), game_day)
        park = _park_features(history, _venue_key(game), game_day)
        park_static = _ballpark_static_features(game)
        weather_snapshot = (weather_by_game or {}).get(int(game["mlb_game_pk"]))
        roof_type = str(
            (weather_snapshot or {}).get("roof_type")
            or ("dome" if park_static["is_dome"] else "outdoor")
        )
        weather = _live_weather_features(weather_snapshot, roof_type=roof_type)
        start_time = _parse_datetime(game.get("start_time")) or datetime.combine(
            game_day,
            time.min,
            tzinfo=timezone.utc,
        )
        day_night = _day_night(game, start_time)

        rows.append(
            LiveMartFeatureRow(
                mlb_game_pk=int(game["mlb_game_pk"]),
                home_team=str(game["home_team_name"]),
                away_team=str(game["away_team_name"]),
                as_of=start_time,
                features={
                    "is_day_game": int(day_night == "day"),
                    "is_night_game": int(day_night == "night"),
                    "is_doubleheader_game": int(_is_doubleheader(game)),
                    "home_season_games_prior": home_season["games_prior"],
                    "home_season_win_pct_prior": home_season["win_pct"],
                    "home_season_runs_for_pg_prior": home_season["runs_for_pg"],
                    "home_season_runs_against_pg_prior": home_season["runs_against_pg"],
                    "home_season_run_diff_pg_prior": home_season["run_diff_pg"],
                    "home_rest_days": home_season["rest_days"],
                    "away_season_games_prior": away_season["games_prior"],
                    "away_season_win_pct_prior": away_season["win_pct"],
                    "away_season_runs_for_pg_prior": away_season["runs_for_pg"],
                    "away_season_runs_against_pg_prior": away_season["runs_against_pg"],
                    "away_season_run_diff_pg_prior": away_season["run_diff_pg"],
                    "away_rest_days": away_season["rest_days"],
                    "home_last10_games_prior": home_last10["games_prior"],
                    "home_last10_win_pct_prior": home_last10["win_pct"],
                    "home_last10_runs_for_pg_prior": home_last10["runs_for_pg"],
                    "home_last10_runs_against_pg_prior": home_last10["runs_against_pg"],
                    "home_last10_run_diff_pg_prior": home_last10["run_diff_pg"],
                    "away_last10_games_prior": away_last10["games_prior"],
                    "away_last10_win_pct_prior": away_last10["win_pct"],
                    "away_last10_runs_for_pg_prior": away_last10["runs_for_pg"],
                    "away_last10_runs_against_pg_prior": away_last10["runs_against_pg"],
                    "away_last10_run_diff_pg_prior": away_last10["run_diff_pg"],
                    "home_last30_games_prior": home_last30["games_prior"],
                    "home_last30_win_pct_prior": home_last30["win_pct"],
                    "home_last30_runs_for_pg_prior": home_last30["runs_for_pg"],
                    "home_last30_runs_against_pg_prior": home_last30["runs_against_pg"],
                    "home_last30_run_diff_pg_prior": home_last30["run_diff_pg"],
                    "away_last30_games_prior": away_last30["games_prior"],
                    "away_last30_win_pct_prior": away_last30["win_pct"],
                    "away_last30_runs_for_pg_prior": away_last30["runs_for_pg"],
                    "away_last30_runs_against_pg_prior": away_last30["runs_against_pg"],
                    "away_last30_run_diff_pg_prior": away_last30["run_diff_pg"],
                    "season_games_prior_diff": (
                        home_season["games_prior"] - away_season["games_prior"]
                    ),
                    "season_win_pct_diff": home_season["win_pct"] - away_season["win_pct"],
                    "season_runs_for_pg_diff": (
                        home_season["runs_for_pg"] - away_season["runs_for_pg"]
                    ),
                    "season_runs_against_pg_diff": (
                        home_season["runs_against_pg"] - away_season["runs_against_pg"]
                    ),
                    "season_run_diff_pg_diff": (
                        home_season["run_diff_pg"] - away_season["run_diff_pg"]
                    ),
                    "last10_win_pct_diff": home_last10["win_pct"] - away_last10["win_pct"],
                    "last10_run_diff_pg_diff": (
                        home_last10["run_diff_pg"] - away_last10["run_diff_pg"]
                    ),
                    "last30_win_pct_diff": home_last30["win_pct"] - away_last30["win_pct"],
                    "last30_run_diff_pg_diff": (
                        home_last30["run_diff_pg"] - away_last30["run_diff_pg"]
                    ),
                    "rest_days_diff": _optional_diff(
                        home_season["rest_days"],
                        away_season["rest_days"],
                    ),
                    "home_sp_starts_prior": home_pitcher["starts_prior"],
                    "home_sp_win_pct_prior": home_pitcher["win_pct"],
                    "home_sp_runs_allowed_pg_prior": home_pitcher["runs_allowed_pg"],
                    "home_sp_run_support_pg_prior": home_pitcher["run_support_pg"],
                    "home_sp_total_runs_pg_prior": home_pitcher["total_runs_pg"],
                    "home_sp_rest_days": home_pitcher["rest_days"],
                    "away_sp_starts_prior": away_pitcher["starts_prior"],
                    "away_sp_win_pct_prior": away_pitcher["win_pct"],
                    "away_sp_runs_allowed_pg_prior": away_pitcher["runs_allowed_pg"],
                    "away_sp_run_support_pg_prior": away_pitcher["run_support_pg"],
                    "away_sp_total_runs_pg_prior": away_pitcher["total_runs_pg"],
                    "away_sp_rest_days": away_pitcher["rest_days"],
                    "sp_starts_prior_diff": (
                        home_pitcher["starts_prior"] - away_pitcher["starts_prior"]
                    ),
                    "sp_win_pct_diff": home_pitcher["win_pct"] - away_pitcher["win_pct"],
                    "sp_runs_allowed_pg_diff": (
                        home_pitcher["runs_allowed_pg"] - away_pitcher["runs_allowed_pg"]
                    ),
                    "sp_run_support_pg_diff": (
                        home_pitcher["run_support_pg"] - away_pitcher["run_support_pg"]
                    ),
                    "sp_total_runs_pg_diff": (
                        home_pitcher["total_runs_pg"] - away_pitcher["total_runs_pg"]
                    ),
                    "sp_rest_days_diff": _optional_diff(
                        home_pitcher["rest_days"],
                        away_pitcher["rest_days"],
                    ),
                    "park_games_prior": park["games_prior"],
                    "park_total_runs_pg_prior": park["total_runs_pg"],
                    "park_home_win_pct_prior": park["home_win_pct"],
                    "park_run_factor_total_runs_prior": park["run_factor_total_runs"],
                    "park_altitude_ft": park_static["altitude_ft"],
                    "park_roof_type_code": park_static["roof_type_code"],
                    "park_is_dome": park_static["is_dome"],
                    "park_is_retractable": park_static["is_retractable"],
                    "league_total_runs_pg_prior": park["league_total_runs_pg"],
                    **weather,
                },
            )
        )

    return rows


def _live_weather_features(
    weather: dict[str, Any] | None,
    *,
    roof_type: str,
) -> dict[str, float | int]:
    neutral: dict[str, float | int] = {
        "weather_temperature_2m_f": 70.0,
        "weather_relative_humidity_2m": 50.0,
        "weather_precipitation_in": 0.0,
        "weather_wind_speed_10m_mph": 0.0,
        "weather_wind_direction_10m": 0.0,
        "weather_surface_pressure_hpa": 1013.0,
        "weather_has_precipitation": 0,
        "weather_is_missing": 1,
    }
    if roof_type == "dome":
        return {**neutral, "weather_is_missing": 0}
    if not weather or weather.get("fresh") is not True:
        return neutral

    temperature = _weather_float(weather.get("temperature_2m_f"))
    if temperature is None:
        return neutral
    precipitation = _weather_float(weather.get("precipitation_in")) or 0.0
    return {
        "weather_temperature_2m_f": temperature,
        "weather_relative_humidity_2m": (
            _weather_float(weather.get("relative_humidity_2m")) or 50.0
        ),
        "weather_precipitation_in": precipitation,
        "weather_wind_speed_10m_mph": (
            _weather_float(weather.get("wind_speed_10m_mph")) or 0.0
        ),
        "weather_wind_direction_10m": (
            _weather_float(weather.get("wind_direction_10m")) or 0.0
        ),
        "weather_surface_pressure_hpa": (
            _weather_float(weather.get("surface_pressure_hpa")) or 1013.0
        ),
        "weather_has_precipitation": int(precipitation > 0),
        "weather_is_missing": 0,
    }


def _weather_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fit_models(frame: pd.DataFrame, train_mask: pd.Series):
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    train = frame.loc[train_mask].copy()
    x_train = train[MART_FEATURE_COLUMNS]
    y_moneyline = train["label_home_win"].astype(int)
    y_totals = train["label_total_runs"].astype(float)

    moneyline_linear = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("model", LogisticRegression(C=0.3, max_iter=2000, random_state=42)),
        ]
    )
    moneyline_nonlinear = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            (
                "model",
                HistGradientBoostingClassifier(
                    learning_rate=0.035,
                    max_iter=300,
                    max_leaf_nodes=15,
                    min_samples_leaf=50,
                    l2_regularization=5.0,
                    random_state=42,
                ),
            ),
        ]
    )
    totals_linear = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("model", Ridge(alpha=10.0)),
        ]
    )
    totals_nonlinear = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            (
                "model",
                HistGradientBoostingRegressor(
                    loss="poisson",
                    learning_rate=0.035,
                    max_iter=300,
                    max_leaf_nodes=15,
                    min_samples_leaf=50,
                    l2_regularization=5.0,
                    random_state=42,
                ),
            ),
        ]
    )
    moneyline_linear.fit(x_train, y_moneyline)
    moneyline_nonlinear.fit(x_train, y_moneyline)
    totals_linear.fit(x_train, y_totals)
    totals_nonlinear.fit(x_train, y_totals)
    return (
        BlendedClassifier(moneyline_linear, moneyline_nonlinear),
        BlendedRegressor(totals_linear, totals_nonlinear),
    )


def estimate_total_runs_dispersion(
    actual_totals,
    expected_totals,
    *,
    fallback: float = DEFAULT_TOTAL_RUNS_DISPERSION,
) -> float:
    """Estimate NB2 dispersion where variance = mean + alpha * mean^2."""
    actual = np.asarray(actual_totals, dtype=float)
    expected = np.asarray(expected_totals, dtype=float)
    if not len(actual) or len(actual) != len(expected):
        return fallback
    denominator = float(np.mean(np.square(expected)))
    if denominator <= 0:
        return fallback
    dispersion = (float(np.mean(np.square(actual - expected))) - float(np.mean(expected))) / denominator
    return float(np.clip(dispersion, 0.02, 0.5))


def _predict_frame(frame: pd.DataFrame, moneyline_model, totals_model) -> pd.DataFrame:
    features = frame[MART_FEATURE_COLUMNS]
    home_win_probability = moneyline_model.predict_proba(features)[:, 1]
    expected_total_runs = np.maximum(totals_model.predict(features), 0.0)
    return pd.DataFrame(
        {
            "retrosheet_game_key": frame["retrosheet_game_key"],
            "game_date": frame["game_date"],
            "season": frame["season"],
            "home_team_id": frame["home_team_id"],
            "away_team_id": frame["away_team_id"],
            "label_home_win": frame["label_home_win"].astype(int),
            "label_total_runs": frame["label_total_runs"].astype(float),
            "home_win_probability": home_win_probability,
            "expected_total_runs": expected_total_runs,
        }
    )


def _build_metrics(
    frame: pd.DataFrame,
    predictions: pd.DataFrame,
    split_masks: dict[str, pd.Series],
) -> dict[str, Any]:
    metrics: dict[str, Any] = {
        "model_name": MART_MODEL_NAME,
        "model_version": MART_MODEL_VERSION,
        "target": MART_TARGET,
        "feature_columns": MART_FEATURE_COLUMNS,
        "split": {key: value.isoformat() for key, value in DEFAULT_SPLIT.items()},
        "windows": {},
    }
    for split_name, mask in split_masks.items():
        metrics["windows"][split_name] = _evaluate_window(predictions.loc[mask])
    metrics["calibration"] = {
        split_name: _calibration_bins(predictions.loc[mask])
        for split_name, mask in split_masks.items()
    }
    metrics["dataset"] = {
        "rows": int(len(frame)),
        "date_min": str(frame["game_date"].min()),
        "date_max": str(frame["game_date"].max()),
        "seasons": [int(season) for season in sorted(frame["season"].unique())],
    }
    return metrics


def _evaluate_window(predictions: pd.DataFrame) -> dict[str, float]:
    if predictions.empty:
        return {
            "games": 0,
            "brier_score": 0.0,
            "log_loss": 0.0,
            "moneyline_accuracy": 0.0,
            "total_mae": 0.0,
            "total_rmse": 0.0,
        }
    probabilities = predictions["home_win_probability"].astype(float).tolist()
    outcomes = predictions["label_home_win"].astype(int).tolist()
    expected_totals = predictions["expected_total_runs"].astype(float)
    actual_totals = predictions["label_total_runs"].astype(float)
    total_errors = expected_totals - actual_totals
    return {
        "games": int(len(predictions)),
        "brier_score": round(brier_score(probabilities, outcomes), 4),
        "log_loss": round(log_loss(probabilities, outcomes), 4),
        "moneyline_accuracy": round(
            float(((predictions["home_win_probability"] >= 0.5).astype(int) == outcomes).mean()),
            4,
        ),
        "total_mae": round(mean_absolute_error(expected_totals, actual_totals), 4),
        "total_rmse": round(float(np.sqrt(np.mean(np.square(total_errors)))), 4),
        "avg_home_win_probability": round(float(np.mean(probabilities)), 4),
        "actual_home_win_rate": round(float(np.mean(outcomes)), 4),
        "avg_expected_total_runs": round(float(expected_totals.mean()), 4),
        "avg_actual_total_runs": round(float(actual_totals.mean()), 4),
    }


def _calibration_bins(predictions: pd.DataFrame, bins: int = 10) -> list[dict[str, float]]:
    if predictions.empty:
        return []
    working = predictions.copy()
    working["bucket"] = pd.cut(
        working["home_win_probability"],
        bins=np.linspace(0, 1, bins + 1),
        include_lowest=True,
        labels=False,
    )
    rows: list[dict[str, float]] = []
    for bucket, group in working.groupby("bucket", dropna=True):
        rows.append(
            {
                "bucket": int(bucket),
                "games": int(len(group)),
                "predicted": round(float(group["home_win_probability"].mean()), 4),
                "actual": round(float(group["label_home_win"].mean()), 4),
            }
        )
    return rows


def _load_mart_frame(duckdb_path: Path, table_name: str) -> pd.DataFrame:
    import duckdb

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        return conn.execute(f'SELECT * FROM "{table_name}" ORDER BY game_date').df()


def _split_masks(frame: pd.DataFrame) -> dict[str, pd.Series]:
    game_dates = pd.to_datetime(frame["game_date"]).dt.date
    return {
        "train": (game_dates >= DEFAULT_SPLIT["train_start"])
        & (game_dates <= DEFAULT_SPLIT["train_end"]),
        "validation": (game_dates >= DEFAULT_SPLIT["validation_start"])
        & (game_dates <= DEFAULT_SPLIT["validation_end"]),
        "holdout": (game_dates >= DEFAULT_SPLIT["holdout_start"])
        & (game_dates <= DEFAULT_SPLIT["holdout_end"]),
        "all": (game_dates >= DEFAULT_SPLIT["train_start"])
        & (game_dates <= DEFAULT_SPLIT["holdout_end"]),
    }


def _assert_required_columns(frame: pd.DataFrame) -> None:
    required = set(MART_FEATURE_COLUMNS) | {
        "retrosheet_game_key",
        "game_date",
        "season",
        "home_team_id",
        "away_team_id",
        "label_home_win",
        "label_total_runs",
    }
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError("Backtest mart is missing columns: " + ", ".join(missing))


def _completed_team_history(
    games: list[dict[str, Any]],
    as_of: datetime,
) -> dict[str, list[_TeamGameResult]]:
    history: dict[str, list[_TeamGameResult]] = {}
    for game in sorted(games, key=_game_sort_key):
        if not _is_completed(game):
            continue
        start_time = _parse_datetime(game.get("start_time"))
        if start_time and start_time > as_of:
            continue
        game_day = _parse_game_date(game)
        home_score = int(game["home_score"])
        away_score = int(game["away_score"])
        home_key = _team_key(game, "home")
        away_key = _team_key(game, "away")
        venue_key = _venue_key(game)
        history.setdefault(home_key, []).append(
            _TeamGameResult(
                game_date=game_day,
                season=game_day.year,
                team_key=home_key,
                runs_for=home_score,
                runs_against=away_score,
                win=home_score > away_score,
                starting_pitcher_key=_pitcher_key(game, "home"),
                venue_key=venue_key,
                is_home=True,
            )
        )
        history.setdefault(away_key, []).append(
            _TeamGameResult(
                game_date=game_day,
                season=game_day.year,
                team_key=away_key,
                runs_for=away_score,
                runs_against=home_score,
                win=away_score > home_score,
                starting_pitcher_key=_pitcher_key(game, "away"),
                venue_key=venue_key,
                is_home=False,
            )
        )
    return history


def _team_features(
    history: dict[str, list[_TeamGameResult]],
    team_key: str,
    game_day: date,
    season: int,
    *,
    season_only: bool = False,
    limit: int | None = None,
) -> dict[str, float | int | None]:
    records = [
        record
        for record in history.get(team_key, [])
        if record.game_date < game_day and (not season_only or record.season == season)
    ]
    records = sorted(records, key=lambda record: record.game_date, reverse=True)
    if limit is not None:
        records = records[:limit]
    if not records:
        return {
            "games_prior": 0,
            "win_pct": 0.5,
            "runs_for_pg": 0.0,
            "runs_against_pg": 0.0,
            "run_diff_pg": 0.0,
            "rest_days": None,
        }

    games = len(records)
    wins = sum(1 for record in records if record.win)
    runs_for = sum(record.runs_for for record in records)
    runs_against = sum(record.runs_against for record in records)
    last_game_date = max(record.game_date for record in records)
    return {
        "games_prior": games,
        "win_pct": wins / games,
        "runs_for_pg": runs_for / games,
        "runs_against_pg": runs_against / games,
        "run_diff_pg": (runs_for - runs_against) / games,
        "rest_days": (game_day - last_game_date).days - 1,
    }


def _pitcher_features(
    history: dict[str, list[_TeamGameResult]],
    pitcher_key: str | None,
    game_day: date,
    *,
    limit: int = 8,
) -> dict[str, float | int | None]:
    if not pitcher_key:
        return _empty_pitcher_features()
    records = [
        record
        for team_records in history.values()
        for record in team_records
        if record.starting_pitcher_key == pitcher_key and record.game_date < game_day
    ]
    records = sorted(records, key=lambda record: record.game_date, reverse=True)[:limit]
    if not records:
        return _empty_pitcher_features()

    starts = len(records)
    wins = sum(1 for record in records if record.win)
    runs_allowed = sum(record.runs_against for record in records)
    run_support = sum(record.runs_for for record in records)
    last_game_date = max(record.game_date for record in records)
    return {
        "starts_prior": starts,
        "win_pct": wins / starts,
        "runs_allowed_pg": runs_allowed / starts,
        "run_support_pg": run_support / starts,
        "total_runs_pg": (runs_allowed + run_support) / starts,
        "rest_days": (game_day - last_game_date).days - 1,
    }


def _empty_pitcher_features() -> dict[str, float | int | None]:
    return {
        "starts_prior": 0,
        "win_pct": 0.5,
        "runs_allowed_pg": 4.5,
        "run_support_pg": 4.5,
        "total_runs_pg": 9.0,
        "rest_days": None,
    }


def _park_features(
    history: dict[str, list[_TeamGameResult]],
    venue_key: str | None,
    game_day: date,
) -> dict[str, float | int]:
    home_records = [
        record
        for team_records in history.values()
        for record in team_records
        if record.is_home and record.game_date < game_day
    ]
    league_total = (
        sum(record.runs_for + record.runs_against for record in home_records) / len(home_records)
        if home_records
        else 9.0
    )
    if not venue_key:
        return {
            "games_prior": 0,
            "total_runs_pg": 9.0,
            "home_win_pct": 0.53,
            "run_factor_total_runs": 0.0,
            "league_total_runs_pg": league_total,
        }
    park_records = [
        record
        for record in home_records
        if record.venue_key == venue_key
    ]
    if not park_records:
        return {
            "games_prior": 0,
            "total_runs_pg": 9.0,
            "home_win_pct": 0.53,
            "run_factor_total_runs": 9.0 - league_total,
            "league_total_runs_pg": league_total,
        }
    games = len(park_records)
    total_runs = sum(record.runs_for + record.runs_against for record in park_records)
    home_wins = sum(1 for record in park_records if record.win)
    total_runs_pg = total_runs / games
    return {
        "games_prior": games,
        "total_runs_pg": total_runs_pg,
        "home_win_pct": home_wins / games,
        "run_factor_total_runs": total_runs_pg - league_total,
        "league_total_runs_pg": league_total,
    }


def _ballpark_static_features(game: dict[str, Any]) -> dict[str, int]:
    venue_name = str(game.get("venue_name") or "").strip().lower()
    if not venue_name:
        metadata = game.get("metadata") or {}
        venue = metadata.get("venue") if isinstance(metadata, dict) else None
        venue_name = str(venue.get("name") if isinstance(venue, dict) else "").strip().lower()
    ballpark = next(
        (park for park in BALLPARKS.values() if park.name.lower() == venue_name),
        None,
    )
    if ballpark is None:
        return {"altitude_ft": 0, "roof_type_code": 0, "is_dome": 0, "is_retractable": 0}
    return {
        "altitude_ft": ballpark.altitude_ft,
        "roof_type_code": ballpark.roof_type_code,
        "is_dome": ballpark.is_dome,
        "is_retractable": ballpark.is_retractable,
    }


def _team_key(game: dict[str, Any], side: str) -> str:
    team_id = game.get(f"{side}_team_id")
    if team_id not in (None, ""):
        return str(team_id)
    return str(game[f"{side}_team_name"]).lower()


def _pitcher_key(game: dict[str, Any], side: str) -> str | None:
    value = game.get(f"probable_{side}_pitcher_id")
    if value not in (None, ""):
        return str(value)
    metadata = game.get("metadata") or {}
    try:
        pitcher = (metadata.get("teams") or {}).get(side, {}).get("probablePitcher") or {}
    except AttributeError:
        pitcher = {}
    pitcher_id = pitcher.get("id") if isinstance(pitcher, dict) else None
    return str(pitcher_id) if pitcher_id not in (None, "") else None


def _venue_key(game: dict[str, Any]) -> str | None:
    venue_name = game.get("venue_name")
    if venue_name not in (None, ""):
        return str(venue_name).lower()
    metadata = game.get("metadata") or {}
    venue = metadata.get("venue") if isinstance(metadata, dict) else None
    name = venue.get("name") if isinstance(venue, dict) else None
    return str(name).lower() if name not in (None, "") else None


def _is_completed(game: dict[str, Any]) -> bool:
    return game.get("home_score") is not None and game.get("away_score") is not None


def _game_sort_key(game: dict[str, Any]) -> tuple[str, int]:
    game_time = str(game.get("start_time") or game.get("game_date") or "")
    return (game_time, int(game["mlb_game_pk"]))


def _parse_game_date(game: dict[str, Any]) -> date:
    value = game.get("game_date")
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if value:
        return date.fromisoformat(str(value)[:10])
    start_time = _parse_datetime(game.get("start_time"))
    if start_time:
        return start_time.date()
    raise ValueError(f"Game {game.get('mlb_game_pk')} is missing game_date/start_time")


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _day_night(game: dict[str, Any], start_time: datetime) -> str:
    metadata = game.get("metadata") or {}
    raw = str(metadata.get("dayNight") or metadata.get("day_night") or "").lower()
    if raw in {"day", "d"}:
        return "day"
    if raw in {"night", "n"}:
        return "night"
    return "day" if start_time.hour < 18 else "night"


def _is_doubleheader(game: dict[str, Any]) -> bool:
    metadata = game.get("metadata") or {}
    raw = str(metadata.get("doubleHeader") or "").lower()
    if raw in {"y", "yes", "true", "split"}:
        return True
    try:
        return int(metadata.get("gameNumber") or 1) > 1
    except (TypeError, ValueError):
        return False


def _optional_diff(left: float | int | None, right: float | int | None) -> float | None:
    if left is None or right is None:
        return None
    return float(left) - float(right)


def _moneyline_lean(home_win_probability: float) -> str:
    if home_win_probability >= 0.58:
        return "HOME"
    if home_win_probability <= 0.42:
        return "AWAY"
    return "PASS"


def _total_lean(expected_total_runs: float) -> str:
    if expected_total_runs >= 9.5:
        return "OVER"
    if expected_total_runs <= 7.0:
        return "UNDER"
    return "PASS"
