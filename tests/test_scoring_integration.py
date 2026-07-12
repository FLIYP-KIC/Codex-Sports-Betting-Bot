from datetime import date, datetime, timezone

from mlb_betting_bot.scoring import score_daily_card_with_odds


def test_daily_scoring_only_predicts_games_still_pregame() -> None:
    games = [
        _game(1, "2026-07-12T18:00:00Z", "In Progress"),
        _game(2, "2026-07-12T19:00:00Z", "Scheduled"),
        _game(3, "2026-07-12T22:00:00Z", "Scheduled"),
        _game(4, "2026-07-12T23:00:00Z", "Postponed"),
    ]

    card = score_daily_card_with_odds(
        games,
        date(2026, 7, 12),
        as_of=datetime(2026, 7, 12, 20, tzinfo=timezone.utc),
    )

    assert [row["mlb_game_pk"] for row in card["predictions"]] == [3]


def _game(game_pk: int, start_time: str, status: str) -> dict:
    return {
        "mlb_game_pk": game_pk,
        "game_date": "2026-07-12",
        "start_time": start_time,
        "status": status,
        "home_team_name": f"Home {game_pk}",
        "away_team_name": f"Away {game_pk}",
        "home_score": None,
        "away_score": None,
    }
