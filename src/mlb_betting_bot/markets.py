from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from mlb_betting_bot.ev import ev_percent, fair_american_from_probability


class MarketType(StrEnum):
    SIDE = "side"
    RUNLINE = "runline"
    TOTAL = "total"
    PROP = "prop"
    PARLAY = "parlay"


@dataclass(frozen=True)
class MarketEvaluation:
    ev_pct: float
    fair_line: int
    threshold_pct: float
    passes_threshold: bool


@dataclass(frozen=True)
class BetCandidate:
    game_id: str
    market_type: MarketType
    market_name: str
    selection: str
    american_odds: int
    model_probability: float
    book: str
    postseason: bool = False

    def evaluate(self) -> MarketEvaluation:
        threshold = minimum_edge_threshold(self.market_type, postseason=self.postseason)
        ev = ev_percent(self.model_probability, self.american_odds)
        return MarketEvaluation(
            ev_pct=ev,
            fair_line=fair_american_from_probability(self.model_probability),
            threshold_pct=threshold,
            passes_threshold=ev >= threshold,
        )


def minimum_edge_threshold(market_type: MarketType, postseason: bool = False) -> float:
    if market_type in (MarketType.SIDE, MarketType.RUNLINE, MarketType.TOTAL):
        return 3.5 if postseason else 3.0
    if market_type == MarketType.PROP:
        return 3.5 if postseason else 3.0
    return 0.0
