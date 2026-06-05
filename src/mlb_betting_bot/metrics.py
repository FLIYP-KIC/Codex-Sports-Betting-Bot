from __future__ import annotations

import math
from collections.abc import Iterable


def brier_score(probabilities: Iterable[float], outcomes: Iterable[int]) -> float:
    pairs = list(zip(probabilities, outcomes, strict=True))
    if not pairs:
        raise ValueError("At least one prediction is required")
    return sum((prob - outcome) ** 2 for prob, outcome in pairs) / len(pairs)


def log_loss(probabilities: Iterable[float], outcomes: Iterable[int], eps: float = 1e-15) -> float:
    pairs = list(zip(probabilities, outcomes, strict=True))
    if not pairs:
        raise ValueError("At least one prediction is required")
    total = 0.0
    for probability, outcome in pairs:
        clipped = min(max(probability, eps), 1 - eps)
        total += outcome * math.log(clipped) + (1 - outcome) * math.log(1 - clipped)
    return -total / len(pairs)


def mean_absolute_error(predictions: Iterable[float], actuals: Iterable[float]) -> float:
    pairs = list(zip(predictions, actuals, strict=True))
    if not pairs:
        raise ValueError("At least one prediction is required")
    return sum(abs(prediction - actual) for prediction, actual in pairs) / len(pairs)

