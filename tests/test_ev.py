from mlb_betting_bot.ev import (
    american_for_ev_threshold,
    american_from_decimal,
    decimal_from_american,
    ev_percent,
    fair_american_from_probability,
    implied_probability_from_american,
    no_vig_probabilities,
)


def test_implied_probability_from_american() -> None:
    assert round(implied_probability_from_american(-150), 4) == 0.6000
    assert round(implied_probability_from_american(120), 4) == 0.4545


def test_decimal_from_american() -> None:
    assert round(decimal_from_american(-150), 4) == 1.6667
    assert decimal_from_american(120) == 2.2


def test_fair_american_from_probability() -> None:
    assert fair_american_from_probability(0.6) == -150
    assert fair_american_from_probability(0.45) == 122


def test_american_from_decimal() -> None:
    assert american_from_decimal(1.5) == -200
    assert american_from_decimal(2.2) == 120


def test_american_for_ev_threshold() -> None:
    assert american_for_ev_threshold(0.6, 0.0) == -150
    assert american_for_ev_threshold(0.6, 1.5) == -145


def test_ev_percent() -> None:
    assert round(ev_percent(0.55, 110), 2) == 15.5
    assert round(ev_percent(0.60, -150), 2) == 0.0


def test_no_vig_probabilities() -> None:
    first, second = no_vig_probabilities((-110, -110))
    assert round(first, 4) == 0.5
    assert round(second, 4) == 0.5
