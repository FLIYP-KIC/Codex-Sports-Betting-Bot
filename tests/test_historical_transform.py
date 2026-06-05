from __future__ import annotations

from datetime import date

import duckdb
import pytest

from mlb_betting_bot.historical_sources import HistoricalSourceError
from mlb_betting_bot.historical_transform import (
    RETROSHEET_GAME_LOG_FIELDS,
    build_mlb_game_backtest_mart,
    stage_retrosheet_game_logs,
)


def test_retrosheet_game_log_field_map_has_161_fields() -> None:
    assert len(RETROSHEET_GAME_LOG_FIELDS) == 161
    assert len(set(RETROSHEET_GAME_LOG_FIELDS)) == 161
    assert RETROSHEET_GAME_LOG_FIELDS[0] == "game_date_raw"
    assert RETROSHEET_GAME_LOG_FIELDS[-1] == "acquisition_info"


def test_stage_retrosheet_game_logs_builds_named_backtest_spine(tmp_path) -> None:
    duckdb_path = tmp_path / "historical.duckdb"
    _create_raw_game_log_table(duckdb_path, 2016)

    result = stage_retrosheet_game_logs(
        duckdb_path,
        start_season=2016,
        end_season=2016,
    )

    assert result["table"] == "stg_retrosheet_game_logs"
    assert result["rows"] == 1
    assert result["date_min"] == "2016-04-03"
    assert result["date_max"] == "2016-04-03"
    assert result["season_rows"] == [{"season": 2016, "rows": 1}]

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        row = conn.execute(
            """
            SELECT
                game_date,
                season,
                retrosheet_game_key,
                away_team_id,
                home_team_id,
                away_score,
                home_score,
                total_runs,
                home_win,
                away_win,
                home_run_differential,
                is_extra_innings,
                is_night_game,
                home_plate_umpire_id,
                away_starting_pitcher_id,
                home_starting_pitcher_id
            FROM stg_retrosheet_game_logs
            """
        ).fetchone()

    assert row == (
        date(2016, 4, 3),
        2016,
        "20160403-NYN-KCA-0",
        "NYN",
        "KCA",
        3,
        4,
        7,
        True,
        False,
        1,
        False,
        True,
        "ump001",
        "away_sp",
        "home_sp",
    )


def test_stage_retrosheet_game_logs_requires_all_seasons_by_default(tmp_path) -> None:
    duckdb_path = tmp_path / "historical.duckdb"
    _create_raw_game_log_table(duckdb_path, 2016)

    with pytest.raises(HistoricalSourceError):
        stage_retrosheet_game_logs(duckdb_path, start_season=2016, end_season=2017)


def test_build_backtest_mart_uses_prior_dates_only(tmp_path) -> None:
    duckdb_path = tmp_path / "historical.duckdb"
    _create_raw_game_log_table(
        duckdb_path,
        2016,
        rows=[
            _game_row("20160403", "1", "NYN", "KCA", 3, 4),
            _game_row("20160403", "2", "NYN", "KCA", 10, 1),
            _game_row("20160404", "0", "NYN", "KCA", 2, 5),
        ],
    )
    stage_retrosheet_game_logs(duckdb_path, start_season=2016, end_season=2016)

    result = build_mlb_game_backtest_mart(
        duckdb_path,
        start_season=2016,
        end_season=2016,
    )

    assert result["table"] == "mart_mlb_game_backtest"
    assert result["rows"] == 3

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        rows = conn.execute(
            """
            SELECT
                game_date,
                game_number,
                home_season_games_prior,
                away_season_games_prior,
                home_season_run_diff_pg_prior,
                away_season_run_diff_pg_prior,
                home_last10_games_prior,
                away_last10_games_prior,
                home_sp_starts_prior,
                away_sp_starts_prior,
                home_lineup_same_starters_prev,
                away_lineup_same_starters_prev,
                park_games_prior,
                park_total_runs_pg_prior,
                park_run_factor_total_runs_prior,
                label_home_win,
                label_total_runs
            FROM mart_mlb_game_backtest
            ORDER BY game_date, game_number
            """
        ).fetchall()

    assert rows[0] == (
        date(2016, 4, 3),
        "1",
        0,
        0,
        0.0,
        0.0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        9.0,
        0.0,
        1,
        7,
    )
    assert rows[1] == (
        date(2016, 4, 3),
        "2",
        0,
        0,
        0.0,
        0.0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        9.0,
        0.0,
        0,
        11,
    )
    assert rows[2] == (
        date(2016, 4, 4),
        "0",
        2,
        2,
        -4.0,
        4.0,
        2,
        2,
        2,
        2,
        9,
        9,
        2,
        9.0,
        0.0,
        1,
        7,
    )


def _create_raw_game_log_table(
    duckdb_path,
    season: int,
    rows: list[list[str | None]] | None = None,
) -> None:
    rows = rows or [_game_row()]
    columns = ", ".join([f"column{index:03d} VARCHAR" for index in range(161)])
    placeholders = ", ".join(["?"] * 162)
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.execute(
            f"""
            CREATE TABLE raw_retrosheet_game_logs_gl{season} (
                {columns},
                filename VARCHAR
            )
            """
        )
        for values in rows:
            conn.execute(
                f"INSERT INTO raw_retrosheet_game_logs_gl{season} VALUES ({placeholders})",
                values + [f"gl{season}.txt"],
            )


def _game_row(
    game_date: str = "20160403",
    game_number: str = "0",
    away_team: str = "NYN",
    home_team: str = "KCA",
    away_score: int = 3,
    home_score: int = 4,
) -> list[str | None]:
    values: list[str | None] = [None] * 161
    values[0] = game_date
    values[1] = game_number
    values[2] = "Sun"
    values[3] = away_team
    values[4] = "NL"
    values[5] = "1"
    values[6] = home_team
    values[7] = "AL"
    values[8] = "1"
    values[9] = str(away_score)
    values[10] = str(home_score)
    values[11] = "51"
    values[12] = "N"
    values[16] = "KAN06"
    values[17] = "40030"
    values[18] = "193"
    values[77] = "ump001"
    values[78] = "Umpire One"
    values[101] = "away_sp"
    values[102] = "Away Starter"
    values[103] = "home_sp"
    values[104] = "Home Starter"
    for spot in range(1, 10):
        away_index = 105 + ((spot - 1) * 3)
        home_index = 132 + ((spot - 1) * 3)
        values[away_index] = f"{away_team.lower()}_{spot}"
        values[away_index + 1] = f"Away Batter {spot}"
        values[away_index + 2] = str(spot)
        values[home_index] = f"{home_team.lower()}_{spot}"
        values[home_index + 1] = f"Home Batter {spot}"
        values[home_index + 2] = str(spot)
    values[160] = "Y"
    return values
