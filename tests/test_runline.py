from __future__ import annotations

import pytest

from mlb_betting_bot.modeling import RunLineProjection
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


def test_runline_projection_derives_coherent_standard_cover_probabilities() -> None:
    projection = RunLineProjection(
        away_2_plus_probability=0.34,
        one_run_probability=0.28,
        home_2_plus_probability=0.38,
        component_weights={"linear": 0.6, "nonlinear": 0.4},
        calibration_method="temperature",
        model_version="test",
        as_of="2026-08-18T12:00:00+00:00",
    )

    assert projection.cover_probability(side="home", line=-1.5) == pytest.approx(0.38)
    assert projection.cover_probability(side="away", line=1.5) == pytest.approx(0.62)
    assert projection.cover_probability(side="away", line=-1.5) == pytest.approx(0.34)
    assert projection.cover_probability(side="home", line=1.5) == pytest.approx(0.66)
    with pytest.raises(ValueError, match="standard"):
        projection.cover_probability(side="home", line=-2.5)


def test_runline_projection_rejects_incoherent_probabilities() -> None:
    with pytest.raises(ValueError, match="sum to one"):
        RunLineProjection(
            away_2_plus_probability=0.4,
            one_run_probability=0.4,
            home_2_plus_probability=0.4,
            component_weights={"linear": 1.0},
            calibration_method="identity",
            model_version="test",
            as_of="2026-08-18T12:00:00+00:00",
        )
