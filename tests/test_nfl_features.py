from __future__ import annotations

import pandas as pd
import pytest

from nfl_betting_bot.features import build_feature_frame


def test_nfl_feature_frame_uses_prior_games_only() -> None:
    games = pd.DataFrame(
        [
            _game("2023_01_AAA_BBB", "2023-09-10", 2023, "AAA", "BBB", 10, 20),
            _game("2023_02_BBB_AAA", "2023-09-17", 2023, "BBB", "AAA", 17, 24),
        ]
    )
    plays = pd.DataFrame(
        [
            _team_summary("2023_01_AAA_BBB", "2023-09-10", 2023, "AAA", "BBB", -0.3),
            _team_summary("2023_01_AAA_BBB", "2023-09-10", 2023, "BBB", "AAA", 0.3),
            _team_summary("2023_02_BBB_AAA", "2023-09-17", 2023, "BBB", "AAA", -1.5),
            _team_summary("2023_02_BBB_AAA", "2023-09-17", 2023, "AAA", "BBB", 1.5),
        ]
    )

    frame = build_feature_frame(games, plays)

    first = frame.iloc[0]
    second = frame.iloc[1]
    assert first["home_off_epa_prior"] == 0.0
    assert first["away_off_epa_prior"] == 0.0
    assert second["home_off_epa_prior"] == pytest.approx(-0.3)
    assert second["away_off_epa_prior"] == pytest.approx(0.3)
    assert second["home_off_epa_prior"] != -1.5
    assert second["away_off_epa_prior"] != 1.5
    assert second["home_prior_games"] == 1
    assert second["away_prior_games"] == 1


def _game(
    game_id: str,
    game_date: str,
    season: int,
    away: str,
    home: str,
    away_score: int,
    home_score: int,
) -> dict[str, object]:
    return {
        "nflverse_game_id": game_id,
        "canonical_event_key": f"nfl:nflverse:{game_id}",
        "season": season,
        "season_phase": "REG",
        "week": int(game_id.split("_")[1]),
        "game_date": game_date,
        "kickoff_time_eastern": "13:00",
        "away_team": away,
        "home_team": home,
        "away_score": away_score,
        "home_score": home_score,
        "home_margin": home_score - away_score,
        "total_points": home_score + away_score,
        "overtime": 0,
        "neutral_site": False,
        "away_rest": 7,
        "home_rest": 7,
        "closing_home_favorite_points": 3.0,
        "closing_total_points": 42.5,
        "roof": "outdoors",
        "surface": "grass",
        "stadium_id": "EXAMPLE",
        "stadium": "Example Stadium",
        "source_file": "games.parquet",
    }


def _team_summary(
    game_id: str,
    game_date: str,
    season: int,
    team: str,
    opponent: str,
    epa: float,
) -> dict[str, object]:
    return {
        "nflverse_game_id": game_id,
        "season": season,
        "game_date": game_date,
        "team": team,
        "opponent": opponent,
        "plays": 60.0,
        "drives": 10.0,
        "off_epa": epa,
        "success_rate": 0.5,
        "pass_epa": epa,
        "rush_epa": epa / 2,
        "explosive_rate": 0.1,
        "turnover_rate": 0.02,
        "sack_rate": 0.06,
        "neutral_pass_rate": 0.58,
    }
