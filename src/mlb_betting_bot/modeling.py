from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from mlb_betting_bot.features import GameFeatureRow
from mlb_betting_bot.metrics import brier_score, log_loss, mean_absolute_error


MODEL_NAME = "baseline-moneyline-totals"
MODEL_VERSION = "0.1.0"


@dataclass(frozen=True)
class RunLineProjection:
    """Coherent full-game standard-run-line probabilities.

    The three probabilities describe mutually exclusive final-margin buckets.
    Keeping that distribution intact prevents separately trained home and away
    cover probabilities from disagreeing with one another.
    """

    away_2_plus_probability: float
    one_run_probability: float
    home_2_plus_probability: float
    component_weights: dict[str, float]
    calibration_method: str
    model_version: str
    as_of: str
    base_away_2_plus_probability: float | None = None
    base_one_run_probability: float | None = None
    base_home_2_plus_probability: float | None = None

    def __post_init__(self) -> None:
        probabilities = self.probabilities
        if any(not math.isfinite(value) or value < 0 or value > 1 for value in probabilities):
            raise ValueError("Run-line probabilities must be finite and within [0, 1]")
        if not math.isclose(sum(probabilities), 1.0, abs_tol=1e-6):
            raise ValueError("Run-line probabilities must sum to one")
        base_values = (
            self.base_away_2_plus_probability,
            self.base_one_run_probability,
            self.base_home_2_plus_probability,
        )
        if any(value is not None for value in base_values):
            if any(value is None for value in base_values):
                raise ValueError("Run-line base probabilities must be supplied together")
            base_probabilities = tuple(float(value) for value in base_values if value is not None)
            if any(
                not math.isfinite(value) or value < 0 or value > 1
                for value in base_probabilities
            ):
                raise ValueError("Run-line base probabilities must be finite and within [0, 1]")
            if not math.isclose(sum(base_probabilities), 1.0, abs_tol=1e-6):
                raise ValueError("Run-line base probabilities must sum to one")
        weights = list(self.component_weights.values())
        if weights and (
            any(not math.isfinite(value) or value < 0 or value > 1 for value in weights)
            or not math.isclose(sum(weights), 1.0, abs_tol=1e-6)
        ):
            raise ValueError("Run-line component weights must be nonnegative and sum to one")

    @property
    def probabilities(self) -> tuple[float, float, float]:
        return (
            float(self.away_2_plus_probability),
            float(self.one_run_probability),
            float(self.home_2_plus_probability),
        )

    @property
    def base_probabilities(self) -> tuple[float, float, float]:
        """Return the pre-calibration distribution, or calibrated values for old payloads."""
        if self.base_away_2_plus_probability is None:
            return self.probabilities
        return (
            float(self.base_away_2_plus_probability),
            float(self.base_one_run_probability),
            float(self.base_home_2_plus_probability),
        )

    def cover_probability(self, *, side: str, line: float) -> float:
        return self._cover_probability(self.probabilities, side=side, line=line)

    def base_cover_probability(self, *, side: str, line: float) -> float:
        return self._cover_probability(self.base_probabilities, side=side, line=line)

    @staticmethod
    def _cover_probability(
        probabilities: tuple[float, float, float],
        *,
        side: str,
        line: float,
    ) -> float:
        normalized_side = side.strip().lower()
        if normalized_side not in {"home", "away"}:
            raise ValueError("Run-line side must be 'home' or 'away'")
        if not math.isclose(abs(float(line)), 1.5, abs_tol=1e-9):
            raise ValueError("Only standard +/-1.5 full-game run lines are supported")
        if normalized_side == "home" and line < 0:
            return probabilities[2]
        if normalized_side == "away" and line < 0:
            return probabilities[0]
        if normalized_side == "home":
            return 1.0 - probabilities[0]
        return 1.0 - probabilities[2]

    def as_dict(self) -> dict[str, Any]:
        return {
            "away_2_plus_probability": self.away_2_plus_probability,
            "one_run_probability": self.one_run_probability,
            "home_2_plus_probability": self.home_2_plus_probability,
            "base_away_2_plus_probability": self.base_probabilities[0],
            "base_one_run_probability": self.base_probabilities[1],
            "base_home_2_plus_probability": self.base_probabilities[2],
            "component_weights": dict(self.component_weights),
            "calibration_method": self.calibration_method,
            "model_version": self.model_version,
            "as_of": self.as_of,
        }


@dataclass(frozen=True)
class GamePrediction:
    mlb_game_pk: int
    home_team: str
    away_team: str
    home_win_probability: float
    expected_total_runs: float
    moneyline_lean: str
    total_lean: str
    as_of: str
    total_runs_dispersion: float = 0.13
    runline_projection: RunLineProjection | None = None

    def as_dict(self) -> dict[str, Any]:
        payload = {
            "mlb_game_pk": self.mlb_game_pk,
            "home_team": self.home_team,
            "away_team": self.away_team,
            "home_win_probability": self.home_win_probability,
            "expected_total_runs": self.expected_total_runs,
            "moneyline_lean": self.moneyline_lean,
            "total_lean": self.total_lean,
            "as_of": self.as_of,
            "total_runs_dispersion": self.total_runs_dispersion,
        }
        if self.runline_projection is not None:
            payload["runline_projection"] = self.runline_projection.as_dict()
        return payload


class BaselineMoneylineTotalsModel:
    """A transparent baseline model for early validation before paid odds feeds."""

    def predict_row(self, row: GameFeatureRow) -> GamePrediction:
        features = row.features
        win_delta = float(features["home_prior_win_pct"]) - float(features["away_prior_win_pct"])
        run_delta = float(features["home_run_diff_per_game"]) - float(features["away_run_diff_per_game"])
        home_games = int(features["home_games_played"])
        away_games = int(features["away_games_played"])
        sample_weight = min((home_games + away_games) / 80, 1.0)

        logit = 0.18 + (1.55 * win_delta + 0.16 * run_delta) * sample_weight
        probability = 1 / (1 + math.exp(-logit))
        expected_total = float(features["expected_total_runs"])

        return GamePrediction(
            mlb_game_pk=row.mlb_game_pk,
            home_team=str(features["home_team"]),
            away_team=str(features["away_team"]),
            home_win_probability=round(probability, 4),
            expected_total_runs=round(expected_total, 2),
            moneyline_lean=_moneyline_lean(probability),
            total_lean=_total_lean(expected_total),
            as_of=row.as_of.isoformat(),
        )

    def predict(self, rows: list[GameFeatureRow]) -> list[GamePrediction]:
        return [self.predict_row(row) for row in rows]


def evaluate_predictions(rows: list[GameFeatureRow], predictions: list[GamePrediction]) -> dict[str, float]:
    completed = [
        (row, prediction)
        for row, prediction in zip(rows, predictions, strict=True)
        if row.outcome is not None
    ]
    if not completed:
        return {
            "games": 0,
            "brier_score": 0.0,
            "log_loss": 0.0,
            "total_mae": 0.0,
        }

    probabilities = [prediction.home_win_probability for _, prediction in completed]
    home_wins = [int(row.outcome["home_win"]) for row, _ in completed if row.outcome]
    expected_totals = [prediction.expected_total_runs for _, prediction in completed]
    actual_totals = [float(row.outcome["total_runs"]) for row, _ in completed if row.outcome]

    return {
        "games": len(completed),
        "brier_score": round(brier_score(probabilities, home_wins), 4),
        "log_loss": round(log_loss(probabilities, home_wins), 4),
        "total_mae": round(mean_absolute_error(expected_totals, actual_totals), 4),
    }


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
