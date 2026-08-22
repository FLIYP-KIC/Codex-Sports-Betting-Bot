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
    weather_by_game: dict[int, dict[str, Any]] | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    timestamp = _ensure_aware(as_of or datetime.now(timezone.utc))
    scoring_games = _pregame_scoring_games(games, card_date, timestamp)
    if model_artifact:
        predictions = predict_live_games_with_artifact(
            scoring_games,
            card_date,
            model_artifact,
            as_of=timestamp,
            weather_by_game=weather_by_game,
        )
    else:
        rows = [
            row
            for row in build_game_feature_rows(scoring_games)
            if row.as_of.date() == card_date
        ]
        predictions = BaselineMoneylineTotalsModel().predict(rows)
    card = build_recommendation_card(
        card_date=card_date,
        predictions=predictions,
        as_of=timestamp,
        odds_events=odds_events,
        bankroll=bankroll,
    )
    return card.as_dict()


def _pregame_scoring_games(
    games: list[dict[str, Any]],
    card_date: date,
    as_of: datetime,
) -> list[dict[str, Any]]:
    eligible: list[dict[str, Any]] = []
    for game in games:
        game_day = str(game.get("game_date") or "")
        if game_day != card_date.isoformat():
            eligible.append(game)
            continue
        status = str(game.get("status") or "").lower()
        if any(
            token in status
            for token in (
                "progress",
                "live",
                "final",
                "game over",
                "completed early",
                "postponed",
                "canceled",
                "cancelled",
            )
        ):
            continue
        start_time = _parse_datetime(game.get("start_time"))
        if start_time is not None and start_time <= as_of:
            continue
        eligible.append(game)
    return eligible


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return _ensure_aware(value)
    try:
        return _ensure_aware(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except ValueError:
        return None


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
