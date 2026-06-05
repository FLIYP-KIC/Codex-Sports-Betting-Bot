from __future__ import annotations

from datetime import date
from typing import Any

from mlb_betting_bot.features import build_game_feature_rows
from mlb_betting_bot.modeling import (
    MODEL_NAME,
    MODEL_VERSION,
    BaselineMoneylineTotalsModel,
    evaluate_predictions,
)


DEFAULT_SPLIT = {
    "train_start": date(2016, 1, 1),
    "train_end": date(2023, 12, 31),
    "validation_start": date(2024, 1, 1),
    "validation_end": date(2024, 12, 31),
    "holdout_start": date(2025, 1, 1),
    "holdout_end": date(2025, 12, 31),
}


def run_baseline_backtest(games: list[dict[str, Any]]) -> dict[str, Any]:
    rows = build_game_feature_rows(games)
    model = BaselineMoneylineTotalsModel()
    predictions = model.predict(rows)
    by_window = {
        "all": evaluate_predictions(rows, predictions),
        "train": _evaluate_window(
            rows,
            predictions,
            DEFAULT_SPLIT["train_start"],
            DEFAULT_SPLIT["train_end"],
        ),
        "validation": _evaluate_window(
            rows,
            predictions,
            DEFAULT_SPLIT["validation_start"],
            DEFAULT_SPLIT["validation_end"],
        ),
        "holdout": _evaluate_window(
            rows,
            predictions,
            DEFAULT_SPLIT["holdout_start"],
            DEFAULT_SPLIT["holdout_end"],
        ),
    }
    return {
        "model_name": MODEL_NAME,
        "model_version": MODEL_VERSION,
        "target": "moneyline_and_totals",
        "split": {key: value.isoformat() for key, value in DEFAULT_SPLIT.items()},
        "metrics": by_window,
        "predictions": [prediction.as_dict() for prediction in predictions],
    }


def _evaluate_window(rows, predictions, start: date, end: date) -> dict[str, float]:
    selected_rows = []
    selected_predictions = []
    for row, prediction in zip(rows, predictions, strict=True):
        row_date = row.as_of.date()
        if start <= row_date <= end:
            selected_rows.append(row)
            selected_predictions.append(prediction)
    return evaluate_predictions(selected_rows, selected_predictions)
