from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from nfl_betting_bot.historical import materialize_nflverse_history


def test_materialize_nflverse_history_builds_canonical_tables(tmp_path: Path) -> None:
    schedules_file = tmp_path / "games.parquet"
    pbp_file = tmp_path / "play_by_play_2025.parquet"
    duckdb_path = tmp_path / "nfl.duckdb"
    schedules = pd.DataFrame(
        [
            {
                "game_id": "2025_01_AAA_BBB",
                "season": 2025,
                "game_type": "REG",
                "week": 1,
                "gameday": "2025-09-07",
                "gametime": "13:00",
                "away_team": "AAA",
                "away_score": 17,
                "home_team": "BBB",
                "home_score": 24,
                "location": "Home",
                "result": 7,
                "total": 41,
                "overtime": 0,
                "away_rest": 7,
                "home_rest": 7,
                "spread_line": 3.0,
                "total_line": 42.5,
                "roof": "outdoors",
                "surface": "grass",
                "stadium_id": "BBB00",
                "stadium": "Example Stadium",
            }
        ]
    )
    pbp = pd.DataFrame(
        [
            {
                "game_id": "2025_01_AAA_BBB",
                "season": 2025,
                "week": 1,
                "season_type": "REG",
                "game_date": "2025-09-07",
                "posteam": "AAA",
                "defteam": "BBB",
                "drive": 1,
                "down": 1,
                "qtr": 1,
                "play_type": "pass",
                "yards_gained": 8,
                "pass_attempt": 1,
                "rush_attempt": 0,
                "sack": 0,
                "interception": 0,
                "fumble_lost": 0,
                "qb_kneel": 0,
                "qb_spike": 0,
                "epa": 0.4,
                "success": 1,
                "score_differential": 0,
            }
        ]
    )
    schedules.to_parquet(schedules_file, index=False)
    pbp.to_parquet(pbp_file, index=False)

    result = materialize_nflverse_history(
        duckdb_path,
        schedules_file=schedules_file,
        pbp_files=[pbp_file],
    )

    assert result.schedules_rows == 1
    assert result.plays_rows == 1
    assert result.seasons == [2025]
    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        game = conn.execute(
            """
            SELECT canonical_event_key, home_margin, closing_home_favorite_points,
                   neutral_site
            FROM stg_nfl_games
            """
        ).fetchone()
    assert game == ("nfl:nflverse:2025_01_AAA_BBB", 7.0, 3.0, False)
