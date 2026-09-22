from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from nfl_betting_bot.coupled_simulation import coupled_frame_sha256, coupled_json_sha256
from nfl_betting_bot.features import NFL_GAME_FEATURE_COLUMNS, NFL_FEATURE_VERSION
from nfl_betting_bot.modeling import (
    NFL_MODEL_MODE,
    NFL_MODEL_NAME,
    NFL_MODEL_VERSION,
    evaluate_distribution_predictions,
    predict_game_distributions,
    train_nfl_game_distribution_model,
)


NFL_CALIBRATION_CHALLENGER_VERSION = "nfl-phase4-calibration-challenger-v0.1.0"
NFL_CALIBRATION_CHALLENGER_EVIDENCE_KIND = "retrospective_development_only"


class NFLCalibrationChallengerContractError(ValueError):
    """Raised when the Phase 4 calibration-development contract fails closed."""


@dataclass(frozen=True)
class NFLCalibrationChallengerConfig:
    test_seasons: tuple[int, ...] = (2024, 2025)
    simulation_samples: int = 3000
    raw_probability_weight: float = 0.90
    maximum_moneyline_home_ece: float = 0.08
    maximum_multiclass_brier_regression: float = 0.01
    maximum_log_loss_regression: float = 0.02
    minimum_holdout_games: int = 200

    def __post_init__(self) -> None:
        if (
            not self.test_seasons
            or tuple(sorted(set(self.test_seasons))) != self.test_seasons
        ):
            raise ValueError("test_seasons must be non-empty, unique, and sorted")
        if self.simulation_samples < 250:
            raise ValueError("simulation_samples must be at least 250")
        for name in (
            "raw_probability_weight",
            "maximum_moneyline_home_ece",
            "maximum_multiclass_brier_regression",
            "maximum_log_loss_regression",
        ):
            value = float(getattr(self, name))
            if not 0 <= value <= 1:
                raise ValueError(f"{name} must be between zero and one")
        if self.minimum_holdout_games < 25:
            raise ValueError("minimum_holdout_games must be at least 25")


@dataclass(frozen=True)
class NFLCalibrationChallengerResult:
    predictions: pd.DataFrame
    metrics: dict[str, Any]
    input_manifest: dict[str, Any]
    source_commit: str


@dataclass(frozen=True)
class NFLCalibrationChallengerArtifactFiles:
    output_dir: str
    files: dict[str, str]
    hashes: dict[str, str]


def run_nfl_calibration_challenger(
    frame: pd.DataFrame,
    *,
    config: NFLCalibrationChallengerConfig,
    source_commit: str,
) -> NFLCalibrationChallengerResult:
    """Evaluate one frozen base-rate shrinkage rule on chronological holdouts."""

    if not _is_commit(source_commit):
        raise NFLCalibrationChallengerContractError(
            "source_commit must be a 40-character commit"
        )
    _validate_frame_boundary(frame, config=config)
    ordered = frame.sort_values(["game_date", "nflverse_game_id"]).reset_index(
        drop=True
    )
    fold_rows: list[pd.DataFrame] = []
    fold_metrics: list[dict[str, Any]] = []
    fold_inputs: list[dict[str, Any]] = []
    for holdout_season in config.test_seasons:
        calibration_season = holdout_season - 1
        train_end_season = holdout_season - 2
        trained = train_nfl_game_distribution_model(
            ordered,
            train_end_season=train_end_season,
            calibration_season=calibration_season,
            holdout_season=holdout_season,
            simulation_samples=config.simulation_samples,
        )
        calibration_frame = ordered[ordered["season"] == calibration_season].copy()
        calibration_predictions = predict_game_distributions(
            calibration_frame,
            trained.artifact,
            simulation_samples=config.simulation_samples,
        )
        home_win_base_rate = float(calibration_predictions["label_home_win"].mean())
        holdout = trained.holdout_predictions.copy()
        challenger = apply_nfl_home_probability_shrinkage(
            holdout,
            raw_probability_weight=config.raw_probability_weight,
            calibration_home_win_base_rate=home_win_base_rate,
        )
        raw_metrics = evaluate_distribution_predictions(holdout)
        challenger_metrics = evaluate_distribution_predictions(challenger)
        checks = {
            "minimum_holdout_games": len(holdout) >= config.minimum_holdout_games,
            "moneyline_home_ece": challenger_metrics["moneyline_home_ece"]
            <= config.maximum_moneyline_home_ece,
            "multiclass_brier_noninferiority": (
                challenger_metrics["moneyline_multiclass_brier"]
                - raw_metrics["moneyline_multiclass_brier"]
                <= config.maximum_multiclass_brier_regression
            ),
            "log_loss_noninferiority": (
                challenger_metrics["moneyline_log_loss"]
                - raw_metrics["moneyline_log_loss"]
                <= config.maximum_log_loss_regression
            ),
            "probability_simplex": bool(
                np.allclose(
                    challenger[["p_home_win", "p_away_win", "p_tie"]]
                    .sum(axis=1)
                    .to_numpy(float),
                    1.0,
                )
            ),
            "zero_stake": bool(
                (challenger["operating_mode"] == NFL_MODEL_MODE).all()
                and np.allclose(challenger["stake_units"].to_numpy(float), 0)
            ),
        }
        checks["passes_all"] = all(checks.values())
        fold_metrics.append(
            {
                "holdout_season": holdout_season,
                "train_end_season": train_end_season,
                "calibration_season": calibration_season,
                "train_games": int(trained.metrics["split"]["train_games"]),
                "calibration_games": len(calibration_predictions),
                "holdout_games": len(holdout),
                "calibration_home_win_base_rate": home_win_base_rate,
                "raw": _moneyline_metrics(raw_metrics),
                "challenger": _moneyline_metrics(challenger_metrics),
                "delta": {
                    "moneyline_home_ece": challenger_metrics[
                        "moneyline_home_ece"
                    ]
                    - raw_metrics["moneyline_home_ece"],
                    "moneyline_multiclass_brier": challenger_metrics[
                        "moneyline_multiclass_brier"
                    ]
                    - raw_metrics["moneyline_multiclass_brier"],
                    "moneyline_log_loss": challenger_metrics["moneyline_log_loss"]
                    - raw_metrics["moneyline_log_loss"],
                },
                "gate_results": checks,
            }
        )
        fold_inputs.append(
            {
                "holdout_season": holdout_season,
                "canonical_training_frame_sha256": trained.metrics[
                    "input_provenance"
                ]["canonical_training_frame_sha256"],
                "calibration_predictions_sha256": coupled_frame_sha256(
                    calibration_predictions[
                        [
                            "nflverse_game_id",
                            "season",
                            "p_home_win",
                            "p_away_win",
                            "p_tie",
                            "label_home_win",
                            "label_away_win",
                            "label_tie",
                        ]
                    ]
                ),
            }
        )
        fold_rows.append(
            _prediction_evidence(
                holdout,
                challenger,
                calibration_season=calibration_season,
                calibration_home_win_base_rate=home_win_base_rate,
                raw_probability_weight=config.raw_probability_weight,
            )
        )
    predictions = pd.concat(fold_rows, ignore_index=True).sort_values(
        ["holdout_season", "game_date", "nflverse_game_id"]
    ).reset_index(drop=True)
    retrospective_gates_pass = all(
        fold["gate_results"]["passes_all"] for fold in fold_metrics
    )
    input_manifest = {
        "schema_version": 1,
        "challenger_version": NFL_CALIBRATION_CHALLENGER_VERSION,
        "base_model_name": NFL_MODEL_NAME,
        "base_model_version": NFL_MODEL_VERSION,
        "feature_version": NFL_FEATURE_VERSION,
        "config": asdict(config),
        "fold_inputs": fold_inputs,
        "realized_schedule_lines_used_as_prices": False,
        "sportsbook_prices_used": False,
    }
    metrics = {
        "schema_version": 1,
        "challenger_version": NFL_CALIBRATION_CHALLENGER_VERSION,
        "evidence_kind": NFL_CALIBRATION_CHALLENGER_EVIDENCE_KIND,
        "operating_mode": NFL_MODEL_MODE,
        "stake_units": 0,
        "method": {
            "name": "calibration_season_home_base_rate_shrinkage",
            "raw_probability_weight": config.raw_probability_weight,
            "base_rate_weight": 1 - config.raw_probability_weight,
            "away_tie_ratio_policy": "preserve_raw_conditional_ratio",
            "locked_for_next_prospective_evaluation": True,
        },
        "folds": fold_metrics,
        "retrospective_development_gate": {
            "passes_all": retrospective_gates_pass,
            "decision": "candidate_locked_for_prospective_evaluation"
            if retrospective_gates_pass
            else "candidate_rejected",
            "phase4_qualification_granted": False,
        },
        "phase4_readiness": {
            "eligible": False,
            "decision": "do_not_promote",
            "blockers": [
                "The shrinkage weight was selected during retrospective model development, so 2024-2025 are not untouched confirmation seasons",
                "No real timestamp-matched Phase 3 v0.2 context and sportsbook artifact set exists for these folds",
                "The locked challenger still requires prospective 2026 evaluation",
            ],
        },
        "promotion": {
            "eligible": False,
            "decision": "do_not_promote",
            "stakes_enabled": False,
            "stake_units": 0,
            "automated_wager_placement": False,
        },
        "provider_usage": {
            "provider_requests_made": 0,
            "paid_credits_used": 0,
        },
        "input_provenance": {
            **input_manifest,
            "input_manifest_sha256": coupled_json_sha256(input_manifest),
            "predictions_sha256": coupled_frame_sha256(predictions),
        },
    }
    return NFLCalibrationChallengerResult(
        predictions=predictions,
        metrics=metrics,
        input_manifest=input_manifest,
        source_commit=source_commit,
    )


def save_nfl_calibration_challenger_artifacts(
    result: NFLCalibrationChallengerResult,
    output_dir: Path,
) -> NFLCalibrationChallengerArtifactFiles:
    """Write create-once diagnostic artifacts without serializing a model."""

    try:
        output_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise NFLCalibrationChallengerContractError(
            "calibration challenger artifact directory already exists"
        ) from exc
    paths = {
        "predictions.csv": output_dir / "predictions.csv",
        "metrics.json": output_dir / "metrics.json",
        "input_manifest.json": output_dir / "input_manifest.json",
    }
    result.predictions.to_csv(paths["predictions.csv"], index=False, lineterminator="\n")
    _write_json(paths["metrics.json"], result.metrics)
    _write_json(paths["input_manifest.json"], result.input_manifest)
    hashes = {name: _file_sha256(path) for name, path in paths.items()}
    provenance = {
        "schema_version": 1,
        "challenger_version": NFL_CALIBRATION_CHALLENGER_VERSION,
        "evidence_kind": NFL_CALIBRATION_CHALLENGER_EVIDENCE_KIND,
        "source_commit": result.source_commit,
        "operating_mode": NFL_MODEL_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "sportsbook_prices_used": False,
        "serialized_model_written": False,
        "wager_placement_enabled": False,
        "phase4_qualified": False,
        "files": {name: {"sha256": digest} for name, digest in sorted(hashes.items())},
    }
    provenance_path = output_dir / "provenance.json"
    _write_json(provenance_path, provenance)
    hashes["provenance.json"] = _file_sha256(provenance_path)
    return NFLCalibrationChallengerArtifactFiles(
        output_dir=str(output_dir),
        files={
            **{name: str(path) for name, path in paths.items()},
            "provenance.json": str(provenance_path),
        },
        hashes=dict(sorted(hashes.items())),
    )


def _validate_frame_boundary(
    frame: pd.DataFrame,
    *,
    config: NFLCalibrationChallengerConfig,
) -> None:
    required = {
        "nflverse_game_id",
        "season",
        "game_date",
        "label_home_win",
        "label_away_win",
        "label_tie",
        *NFL_GAME_FEATURE_COLUMNS,
    }
    missing = sorted(required - set(frame.columns))
    if missing:
        raise NFLCalibrationChallengerContractError(
            "calibration input missing columns: " + ", ".join(missing)
        )
    if frame.empty or frame["nflverse_game_id"].duplicated().any():
        raise NFLCalibrationChallengerContractError(
            "calibration input must contain unique game rows"
        )
    seasons = set(pd.to_numeric(frame["season"], errors="coerce").dropna().astype(int))
    for holdout in config.test_seasons:
        if holdout not in seasons or holdout - 1 not in seasons:
            raise NFLCalibrationChallengerContractError(
                f"holdout {holdout} requires calibration season {holdout - 1}"
            )


def apply_nfl_home_probability_shrinkage(
    predictions: pd.DataFrame,
    *,
    raw_probability_weight: float,
    calibration_home_win_base_rate: float,
) -> pd.DataFrame:
    """Apply the locked home-base-rate shrinkage while preserving away/tie ratio."""

    output = predictions.copy()
    raw = output[["p_home_win", "p_away_win", "p_tie"]].to_numpy(float)
    if not np.isfinite(raw).all() or not np.allclose(raw.sum(axis=1), 1.0):
        raise NFLCalibrationChallengerContractError(
            "raw moneyline probabilities must form a finite simplex"
        )
    calibrated_home = (
        raw_probability_weight * raw[:, 0]
        + (1 - raw_probability_weight) * calibration_home_win_base_rate
    )
    other_mass = raw[:, 1:].sum(axis=1)
    away_ratio = np.divide(
        raw[:, 1],
        other_mass,
        out=np.ones(len(raw), dtype=float),
        where=other_mass > 0,
    )
    output["p_home_win"] = calibrated_home
    output["p_away_win"] = (1 - calibrated_home) * away_ratio
    output["p_tie"] = (1 - calibrated_home) * (1 - away_ratio)
    return output


def _prediction_evidence(
    raw: pd.DataFrame,
    challenger: pd.DataFrame,
    *,
    calibration_season: int,
    calibration_home_win_base_rate: float,
    raw_probability_weight: float,
) -> pd.DataFrame:
    columns = [
        "nflverse_game_id",
        "season",
        "game_date",
        "label_home_win",
        "label_away_win",
        "label_tie",
    ]
    output = raw[columns].copy()
    output["holdout_season"] = output["season"].astype(int)
    output["calibration_season"] = calibration_season
    output["calibration_home_win_base_rate"] = calibration_home_win_base_rate
    output["raw_probability_weight"] = raw_probability_weight
    for column in ("p_home_win", "p_away_win", "p_tie"):
        output[f"raw_{column}"] = raw[column].to_numpy(float)
        output[f"challenger_{column}"] = challenger[column].to_numpy(float)
    output["operating_mode"] = NFL_MODEL_MODE
    output["stake_units"] = 0.0
    return output


def _moneyline_metrics(metrics: dict[str, Any]) -> dict[str, float | int]:
    return {
        "games": int(metrics["games"]),
        "moneyline_home_ece": float(metrics["moneyline_home_ece"]),
        "moneyline_multiclass_brier": float(metrics["moneyline_multiclass_brier"]),
        "moneyline_log_loss": float(metrics["moneyline_log_loss"]),
    }


def _is_commit(value: str) -> bool:
    return len(value) == 40 and all(character in "0123456789abcdef" for character in value)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
