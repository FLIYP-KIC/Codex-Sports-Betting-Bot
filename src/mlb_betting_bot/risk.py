from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class RiskLimits:
    bankroll: float
    base_unit: float
    straight_max: float
    prop_max: float
    parlay_max: float
    game_exposure_cap: float
    daily_exposure_cap: float
    parlays_allowed: bool
    drawdown_tier: str
    spring_training_limits: bool


@dataclass(frozen=True)
class BankrollPolicy:
    starting_bankroll: float = 1000.0
    base_unit_pct: float = 0.015
    straight_max_pct: float = 0.02
    prop_max_pct: float = 0.0125
    parlay_max_pct: float = 0.0075
    game_exposure_pct: float = 0.06
    daily_exposure_pct: float = 0.05
    spring_ticket_pct: float = 0.005
    spring_daily_pct: float = 0.03

    def limits_for(self, bankroll: float, as_of: date | None = None) -> RiskLimits:
        if bankroll <= 0:
            raise ValueError("Bankroll must be positive")

        drawdown = (bankroll - self.starting_bankroll) / self.starting_bankroll
        base_unit_pct = self.base_unit_pct
        parlays_allowed = True
        drawdown_tier = "NONE"

        if drawdown <= -0.25:
            base_unit_pct *= 0.5
            parlays_allowed = False
            drawdown_tier = "-25%"
        elif drawdown <= -0.15:
            base_unit_pct *= 0.67
            drawdown_tier = "-15%"

        spring = is_spring_training_limited(as_of) if as_of else False
        straight_pct = self.straight_max_pct
        prop_pct = self.prop_max_pct
        parlay_pct = self.parlay_max_pct
        daily_pct = self.daily_exposure_pct
        if spring:
            straight_pct = min(straight_pct, self.spring_ticket_pct)
            prop_pct = min(prop_pct, self.spring_ticket_pct)
            parlay_pct = min(parlay_pct, self.spring_ticket_pct)
            daily_pct = min(daily_pct, self.spring_daily_pct)

        return RiskLimits(
            bankroll=bankroll,
            base_unit=bankroll * base_unit_pct,
            straight_max=bankroll * straight_pct,
            prop_max=bankroll * prop_pct,
            parlay_max=bankroll * parlay_pct,
            game_exposure_cap=bankroll * self.game_exposure_pct,
            daily_exposure_cap=bankroll * daily_pct,
            parlays_allowed=parlays_allowed,
            drawdown_tier=drawdown_tier,
            spring_training_limits=spring,
        )


def is_spring_training_limited(as_of: date) -> bool:
    """Return true for the conservative early-year MLB Spring Training window."""
    return as_of.month == 2 or (as_of.month == 3 and as_of.day <= 4)

