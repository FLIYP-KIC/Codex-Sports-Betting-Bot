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


def american_from_decimal(decimal_odds: float) -> int:
    """Convert decimal odds into rounded American odds."""
    if decimal_odds <= 1:
        raise ValueError("Decimal odds must be greater than 1")
    if decimal_odds >= 2:
        return round((decimal_odds - 1) * 100)
    return round(-100 / (decimal_odds - 1))


def american_for_ev_threshold(probability: float, threshold_pct: float) -> int:
    """Return the worst American odds that still clear a target EV threshold."""
    _validate_probability(probability)
    decimal_odds = (1 + threshold_pct / 100) / probability
    return american_from_decimal(decimal_odds)


def american_for_ev_threshold_with_push(
    win_probability: float,
    push_probability: float,
    threshold_pct: float,
) -> int:
    """Return the worst price clearing target EV for a win/loss/push market."""
    _validate_outcome_probabilities(win_probability, push_probability)
    loss_probability = 1 - win_probability - push_probability
    target_return = threshold_pct / 100
    net_odds = (loss_probability + target_return) / win_probability
    return american_from_decimal(1 + net_odds)


def ev_percent(probability: float, american_odds: int) -> float:
    """Expected value percentage for a $1 stake."""
    _validate_probability(probability)
    decimal_odds = decimal_from_american(american_odds)
    ev = probability * (decimal_odds - 1) - (1 - probability)
    return ev * 100


def ev_percent_with_push(
    win_probability: float,
    push_probability: float,
    american_odds: int,
) -> float:
    """Expected value percentage when some outcomes return the original stake."""
    _validate_outcome_probabilities(win_probability, push_probability)
    loss_probability = 1 - win_probability - push_probability
    net_odds = decimal_from_american(american_odds) - 1
    return (win_probability * net_odds - loss_probability) * 100


def fractional_kelly_with_push(
    win_probability: float,
    push_probability: float,
    american_odds: int,
    *,
    fraction: float = 0.25,
) -> float:
    """Return a fractional Kelly bankroll fraction for win/loss/push outcomes."""
    _validate_outcome_probabilities(win_probability, push_probability)
    if not 0 < fraction <= 1:
        raise ValueError("Kelly fraction must be between 0 and 1")
    loss_probability = 1 - win_probability - push_probability
    net_odds = decimal_from_american(american_odds) - 1
    full_kelly = (net_odds * win_probability - loss_probability) / net_odds
    return max(0.0, full_kelly) * fraction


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


def _validate_outcome_probabilities(
    win_probability: float,
    push_probability: float,
) -> None:
    _validate_probability(win_probability)
    if not 0 <= push_probability < 1:
        raise ValueError("Push probability must be between 0 and 1")
    if win_probability + push_probability >= 1:
        raise ValueError("Win and push probabilities must sum below 1")
