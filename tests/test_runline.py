from __future__ import annotations

from mlb_betting_bot.runline import runline_profit_units, settle_runline


def test_settle_runline_home_and_away_cover_push() -> None:
    assert settle_runline(side="home", line=-1.5, home_score=5, away_score=3) == "win"
    assert settle_runline(side="away", line=1.5, home_score=5, away_score=3) == "loss"
    assert settle_runline(side="away", line=2.0, home_score=5, away_score=3) == "push"


def test_runline_profit_units_uses_american_odds() -> None:
    assert runline_profit_units(150, "win") == 1.5
    assert runline_profit_units(-120, "win") == 0.8333
    assert runline_profit_units(-120, "loss") == -1
    assert runline_profit_units(-120, "push") == 0
