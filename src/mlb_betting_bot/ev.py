from __future__ import annotations


def implied_probability_from_american(odds: int) -> float:
    """Return sportsbook implied probability from American odds."""
    if odds == 0:
        raise ValueError("American odds cannot be zero")
    if odds < 0:
        price = abs(odds)
        return price / (price + 100)
    return 100 / (odds + 100)


def decimal_from_american(odds: int) -> float:
    """Convert American odds to decimal odds."""
    if odds == 0:
        raise ValueError("American odds cannot be zero")
    if odds < 0:
        return 1 + 100 / abs(odds)
    return 1 + odds / 100


def fair_american_from_probability(probability: float) -> int:
    """Convert a fair win probability into a rounded American fair line."""
    _validate_probability(probability)
    if probability > 0.5:
        return round(-100 * probability / (1 - probability))
    return round(100 * (1 - probability) / probability)


def ev_percent(probability: float, american_odds: int) -> float:
    """Expected value percentage for a $1 stake."""
    _validate_probability(probability)
    decimal_odds = decimal_from_american(american_odds)
    ev = probability * (decimal_odds - 1) - (1 - probability)
    return ev * 100


def no_vig_probabilities(two_way_odds: tuple[int, int]) -> tuple[float, float]:
    """Remove vig from a two-way market using proportional normalization."""
    first = implied_probability_from_american(two_way_odds[0])
    second = implied_probability_from_american(two_way_odds[1])
    total = first + second
    if total <= 0:
        raise ValueError("Market probabilities must sum above zero")
    return first / total, second / total


def _validate_probability(probability: float) -> None:
    if not 0 < probability < 1:
        raise ValueError("Probability must be between 0 and 1")

