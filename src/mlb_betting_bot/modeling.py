from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from mlb_betting_bot.features import GameFeatureRow
from mlb_betting_bot.metrics import brier_score, log_loss, mean_absolute_error


MODEL_NAME = "baseline-moneyline-totals"
MODEL_VERSION = "0.1.0"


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

    def as_dict(self) -> dict[str, Any]:
        return {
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
