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
    assert card["runline_model"] == {
        "target": "full_game_runline_standard_1_5",
        "status": "unavailable",
        "model_enabled": False,
        "projected_games": 0,
        "reason": "no_compatible_artifact",
    }


def test_daily_scoring_fails_closed_for_incompatible_runline_artifact(tmp_path) -> None:
    card = score_daily_card_with_odds(
        [_game(3, "2026-07-12T22:00:00Z", "Scheduled")],
        date(2026, 7, 12),
        runline_model_artifact=tmp_path / "missing.joblib",
        as_of=datetime(2026, 7, 12, 20, tzinfo=timezone.utc),
    )

    assert card["runline_model"]["status"] == "incompatible"
    assert card["runline_model"]["model_enabled"] is False
    assert card["runline_model"]["projected_games"] == 0
    assert card["predictions"][0].get("runline_projection") is None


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
