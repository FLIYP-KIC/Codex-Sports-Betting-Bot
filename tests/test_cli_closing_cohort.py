from mlb_betting_bot.cli import _events_matching_games


def test_closing_cohort_matches_phoenix_evening_game_on_next_utc_date() -> None:
    games = [
        {
            "mlb_game_pk": 1,
            "game_date": "2026-07-12",
            "start_time": "2026-07-13T02:10:00Z",
            "home_team_name": "Arizona Diamondbacks",
            "away_team_name": "Los Angeles Dodgers",
        }
    ]
    events = [
        {
            "id": "west-coast-game",
            "commence_time": "2026-07-13T02:10:00Z",
            "home_team": "Arizona Diamondbacks",
            "away_team": "Los Angeles Dodgers",
        },
        {
            "id": "different-game",
            "commence_time": "2026-07-13T02:10:00Z",
            "home_team": "San Francisco Giants",
            "away_team": "San Diego Padres",
        },
    ]

    matched = _events_matching_games(events, games)

    assert [event["id"] for event in matched] == ["west-coast-game"]
