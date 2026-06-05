from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from mlb_betting_bot.cards import build_recommendation_card
from mlb_betting_bot.features import build_game_feature_rows
from mlb_betting_bot.mart_model import predict_live_games_with_artifact
from mlb_betting_bot.modeling import BaselineMoneylineTotalsModel


def score_daily_card(games: list[dict[str, Any]], card_date: date) -> dict[str, Any]:
    return score_daily_card_with_odds(games=games, card_date=card_date)


def score_daily_card_with_odds(
    games: list[dict[str, Any]],
    card_date: date,
    odds_events: list[dict[str, Any]] | None = None,
    bankroll: float = 1000.0,
    model_artifact: Path | None = None,
) -> dict[str, Any]:
    if model_artifact:
        predictions = predict_live_games_with_artifact(games, card_date, model_artifact)
    else:
        rows = [
            row
            for row in build_game_feature_rows(games)
            if row.as_of.date() == card_date
        ]
        predictions = BaselineMoneylineTotalsModel().predict(rows)
    card = build_recommendation_card(
        card_date=card_date,
        predictions=predictions,
        as_of=datetime.now(timezone.utc),
        odds_events=odds_events,
        bankroll=bankroll,
    )
    return card.as_dict()
