from datetime import date

from mlb_betting_bot.risk import BankrollPolicy


def test_default_limits() -> None:
    limits = BankrollPolicy().limits_for(1000)
    assert limits.base_unit == 15
    assert limits.straight_max == 20
    assert limits.daily_exposure_cap == 50
    assert limits.parlays_allowed


def test_drawdown_limits_suspend_parlays() -> None:
    limits = BankrollPolicy().limits_for(740)
    assert limits.drawdown_tier == "-25%"
    assert not limits.parlays_allowed
    assert limits.base_unit == 5.55


def test_spring_training_limits() -> None:
    limits = BankrollPolicy().limits_for(1000, as_of=date(2027, 3, 4))
    assert limits.spring_training_limits
    assert limits.straight_max == 5
    assert limits.daily_exposure_cap == 30

