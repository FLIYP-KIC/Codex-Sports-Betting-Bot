from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from mlb_betting_bot.ballparks import BALLPARKS
from mlb_betting_bot.historical_sources import HistoricalSourceError


def _team_stat_fields(prefix: str) -> list[str]:
    return [
        f"{prefix}_at_bats",
        f"{prefix}_hits",
        f"{prefix}_doubles",
        f"{prefix}_triples",
        f"{prefix}_home_runs",
        f"{prefix}_rbi",
        f"{prefix}_sacrifice_hits",
        f"{prefix}_sacrifice_flies",
        f"{prefix}_hit_by_pitch",
        f"{prefix}_walks",
        f"{prefix}_intentional_walks",
        f"{prefix}_strikeouts",
        f"{prefix}_stolen_bases",
        f"{prefix}_caught_stealing",
        f"{prefix}_grounded_into_double_plays",
        f"{prefix}_catcher_interference",
        f"{prefix}_left_on_base",
        f"{prefix}_pitchers_used",
        f"{prefix}_individual_earned_runs",
        f"{prefix}_team_earned_runs",
        f"{prefix}_wild_pitches",
        f"{prefix}_balks",
        f"{prefix}_putouts",
        f"{prefix}_assists",
        f"{prefix}_errors",
        f"{prefix}_passed_balls",
        f"{prefix}_double_plays",
        f"{prefix}_triple_plays",
    ]


def _starting_player_fields(prefix: str) -> list[str]:
    fields: list[str] = []
    for spot in range(1, 10):
        fields.extend(
            [
                f"{prefix}_starter_{spot}_player_id",
                f"{prefix}_starter_{spot}_player_name",
                f"{prefix}_starter_{spot}_defensive_position",
            ]
        )
    return fields


RETROSHEET_GAME_LOG_FIELDS = tuple(
    [
        "game_date_raw",
        "game_number",
        "day_of_week",
        "away_team_id",
        "away_league",
        "away_team_game_number",
        "home_team_id",
        "home_league",
        "home_team_game_number",
        "away_score",
        "home_score",
        "length_outs",
        "day_night",
        "completion_info",
        "forfeit_info",
        "protest_info",
        "park_id",
        "attendance",
        "game_minutes",
        "away_line_score",
        "home_line_score",
        *_team_stat_fields("away"),
        *_team_stat_fields("home"),
        "home_plate_umpire_id",
        "home_plate_umpire_name",
        "first_base_umpire_id",
        "first_base_umpire_name",
        "second_base_umpire_id",
        "second_base_umpire_name",
        "third_base_umpire_id",
        "third_base_umpire_name",
        "left_field_umpire_id",
        "left_field_umpire_name",
        "right_field_umpire_id",
        "right_field_umpire_name",
        "away_manager_id",
        "away_manager_name",
        "home_manager_id",
        "home_manager_name",
        "winning_pitcher_id",
        "winning_pitcher_name",
        "losing_pitcher_id",
        "losing_pitcher_name",
        "saving_pitcher_id",
        "saving_pitcher_name",
        "game_winning_rbi_batter_id",
        "game_winning_rbi_batter_name",
        "away_starting_pitcher_id",
        "away_starting_pitcher_name",
        "home_starting_pitcher_id",
        "home_starting_pitcher_name",
        *_starting_player_fields("away"),
        *_starting_player_fields("home"),
        "additional_info",
        "acquisition_info",
    ]
)


def stage_retrosheet_game_logs(
    duckdb_path: Path,
    *,
    start_season: int = 2016,
    end_season: int = 2025,
    table_name: str = "stg_retrosheet_game_logs",
    allow_missing: bool = False,
) -> dict[str, Any]:
    if len(RETROSHEET_GAME_LOG_FIELDS) != 161:
        raise HistoricalSourceError("Retrosheet game-log field map must contain 161 fields")

    try:
        import duckdb
    except ImportError as exc:
        raise HistoricalSourceError("duckdb is required to stage Retrosheet game logs") from exc

    with duckdb.connect(str(duckdb_path)) as conn:
        raw_tables = _find_game_log_tables(conn, start_season, end_season)
        expected_seasons = set(range(start_season, end_season + 1))
        available_seasons = {season for season, _table in raw_tables}
        missing_seasons = sorted(expected_seasons - available_seasons)
        if missing_seasons and not allow_missing:
            raise HistoricalSourceError(
                "Missing Retrosheet game-log raw tables for seasons: "
                + ", ".join(str(season) for season in missing_seasons)
            )
        if not raw_tables:
            raise HistoricalSourceError("No Retrosheet game-log raw tables found")

        union_sql = "\nUNION ALL\n".join(
            _staging_select_sql(table) for _season, table in raw_tables
        )
        conn.execute(f'CREATE OR REPLACE TABLE "{table_name}" AS {union_sql}')
        row_count = conn.execute(f'SELECT count(*) FROM "{table_name}"').fetchone()[0]
        season_rows = conn.execute(
            f"""
            SELECT season, count(*) AS rows
            FROM "{table_name}"
            GROUP BY season
            ORDER BY season
            """
        ).fetchall()
        date_range = conn.execute(
            f'SELECT min(game_date), max(game_date) FROM "{table_name}"'
        ).fetchone()

    return {
        "table": table_name,
        "rows": int(row_count),
        "start_season": start_season,
        "end_season": end_season,
        "available_seasons": sorted(available_seasons),
        "missing_seasons": missing_seasons,
        "date_min": date_range[0].isoformat() if date_range and date_range[0] else None,
        "date_max": date_range[1].isoformat() if date_range and date_range[1] else None,
        "season_rows": [
            {"season": int(season), "rows": int(rows)} for season, rows in season_rows
        ],
    }


def build_mlb_game_backtest_mart(
    duckdb_path: Path,
    *,
    start_season: int = 2016,
    end_season: int = 2025,
    source_table: str = "stg_retrosheet_game_logs",
    table_name: str = "mart_mlb_game_backtest",
    weather_table: str = "stg_open_meteo_game_weather",
) -> dict[str, Any]:
    """Build a leakage-safe game-level modeling table from staged Retrosheet logs."""
    source_table = _safe_identifier(source_table)
    table_name = _safe_identifier(table_name)
    weather_table = _safe_identifier(weather_table)

    try:
        import duckdb
    except ImportError as exc:
        raise HistoricalSourceError("duckdb is required to build the backtest mart") from exc

    with duckdb.connect(str(duckdb_path)) as conn:
        _assert_table_exists(conn, source_table)
        weather_table_name = weather_table if _table_exists(conn, weather_table) else None
        conn.execute(
            _backtest_mart_sql(
                source_table,
                table_name,
                start_season,
                end_season,
                weather_table_name=weather_table_name,
            )
        )
        row_count = conn.execute(f'SELECT count(*) FROM "{table_name}"').fetchone()[0]
        date_range = conn.execute(
            f'SELECT min(game_date), max(game_date) FROM "{table_name}"'
        ).fetchone()
        season_rows = conn.execute(
            f"""
            SELECT season, count(*) AS rows
            FROM "{table_name}"
            GROUP BY season
            ORDER BY season
            """
        ).fetchall()
        feature_nulls = conn.execute(
            f"""
            SELECT
              sum(CASE WHEN home_season_games_prior = 0 THEN 1 ELSE 0 END) AS home_openers,
              sum(CASE WHEN away_season_games_prior = 0 THEN 1 ELSE 0 END) AS away_openers,
              sum(CASE WHEN home_last10_games_prior = 0 THEN 1 ELSE 0 END) AS no_home_last10,
              sum(CASE WHEN away_last10_games_prior = 0 THEN 1 ELSE 0 END) AS no_away_last10
            FROM "{table_name}"
            """
        ).fetchone()

    return {
        "table": table_name,
        "source_table": source_table,
        "rows": int(row_count),
        "start_season": start_season,
        "end_season": end_season,
        "date_min": date_range[0].isoformat() if date_range and date_range[0] else None,
        "date_max": date_range[1].isoformat() if date_range and date_range[1] else None,
        "season_rows": [
            {"season": int(season), "rows": int(rows)} for season, rows in season_rows
        ],
        "feature_null_summary": {
            "home_season_openers": int(feature_nulls[0] or 0),
            "away_season_openers": int(feature_nulls[1] or 0),
            "home_no_last10": int(feature_nulls[2] or 0),
            "away_no_last10": int(feature_nulls[3] or 0),
        },
        "weather_table_used": weather_table_name,
    }


def _find_game_log_tables(conn, start_season: int, end_season: int) -> list[tuple[int, str]]:
    rows = conn.execute("SHOW TABLES").fetchall()
    tables: list[tuple[int, str]] = []
    for (table_name,) in rows:
        match = re.fullmatch(r"raw_retrosheet_game_logs_gl(\d{4})", table_name)
        if match:
            season = int(match.group(1))
            if start_season <= season <= end_season:
                tables.append((season, table_name))
    return sorted(tables)


def _backtest_mart_sql(
    source_table: str,
    table_name: str,
    start_season: int,
    end_season: int,
    *,
    weather_table_name: str | None = None,
) -> str:
    weather_join = (
        f'LEFT JOIN "{weather_table_name}" w ON w.retrosheet_game_key = b.retrosheet_game_key'
        if weather_table_name
        else ""
    )
    return f"""
    CREATE OR REPLACE TABLE "{table_name}" AS
    WITH park_static AS (
        {_park_static_sql()}
    ),
    base_games AS (
        SELECT *
        FROM "{source_table}"
        WHERE season BETWEEN {start_season} AND {end_season}
          AND away_score IS NOT NULL
          AND home_score IS NOT NULL
    ),
    team_games AS (
        SELECT
            retrosheet_game_key,
            game_date,
            season,
            away_team_id AS team_id,
            home_team_id AS opponent_team_id,
            false AS is_home,
            away_score AS runs_for,
            home_score AS runs_against,
            away_win AS win,
            total_runs,
            home_plate_umpire_id,
            away_starting_pitcher_id AS starting_pitcher_id,
            park_id,
            away_starter_1_player_id AS starter_1_player_id,
            away_starter_2_player_id AS starter_2_player_id,
            away_starter_3_player_id AS starter_3_player_id,
            away_starter_4_player_id AS starter_4_player_id,
            away_starter_5_player_id AS starter_5_player_id,
            away_starter_6_player_id AS starter_6_player_id,
            away_starter_7_player_id AS starter_7_player_id,
            away_starter_8_player_id AS starter_8_player_id,
            away_starter_9_player_id AS starter_9_player_id
        FROM base_games
        UNION ALL
        SELECT
            retrosheet_game_key,
            game_date,
            season,
            home_team_id AS team_id,
            away_team_id AS opponent_team_id,
            true AS is_home,
            home_score AS runs_for,
            away_score AS runs_against,
            home_win AS win,
            total_runs,
            home_plate_umpire_id,
            home_starting_pitcher_id AS starting_pitcher_id,
            park_id,
            home_starter_1_player_id AS starter_1_player_id,
            home_starter_2_player_id AS starter_2_player_id,
            home_starter_3_player_id AS starter_3_player_id,
            home_starter_4_player_id AS starter_4_player_id,
            home_starter_5_player_id AS starter_5_player_id,
            home_starter_6_player_id AS starter_6_player_id,
            home_starter_7_player_id AS starter_7_player_id,
            home_starter_8_player_id AS starter_8_player_id,
            home_starter_9_player_id AS starter_9_player_id
        FROM base_games
    )
    SELECT
        b.retrosheet_game_key,
        b.game_date,
        b.season,
        b.game_number,
        b.day_of_week,
        b.away_team_id,
        b.home_team_id,
        b.away_league,
        b.home_league,
        b.park_id,
        b.day_night,
        b.is_day_game,
        b.is_night_game,
        b.is_doubleheader_game,
        b.home_plate_umpire_id,
        b.home_plate_umpire_name,
        b.away_starting_pitcher_id,
        b.away_starting_pitcher_name,
        b.home_starting_pitcher_id,
        b.home_starting_pitcher_name,
        b.away_score,
        b.home_score,
        b.total_runs,
        b.home_run_differential,
        CAST(b.home_win AS integer) AS label_home_win,
        CAST(b.away_win AS integer) AS label_away_win,
        b.total_runs AS label_total_runs,
        hs.games_prior AS home_season_games_prior,
        hs.win_pct AS home_season_win_pct_prior,
        hs.runs_for_pg AS home_season_runs_for_pg_prior,
        hs.runs_against_pg AS home_season_runs_against_pg_prior,
        hs.run_diff_pg AS home_season_run_diff_pg_prior,
        hs.rest_days AS home_rest_days,
        al.games_prior AS away_season_games_prior,
        al.win_pct AS away_season_win_pct_prior,
        al.runs_for_pg AS away_season_runs_for_pg_prior,
        al.runs_against_pg AS away_season_runs_against_pg_prior,
        al.run_diff_pg AS away_season_run_diff_pg_prior,
        al.rest_days AS away_rest_days,
        h10.games_prior AS home_last10_games_prior,
        h10.win_pct AS home_last10_win_pct_prior,
        h10.runs_for_pg AS home_last10_runs_for_pg_prior,
        h10.runs_against_pg AS home_last10_runs_against_pg_prior,
        h10.run_diff_pg AS home_last10_run_diff_pg_prior,
        a10.games_prior AS away_last10_games_prior,
        a10.win_pct AS away_last10_win_pct_prior,
        a10.runs_for_pg AS away_last10_runs_for_pg_prior,
        a10.runs_against_pg AS away_last10_runs_against_pg_prior,
        a10.run_diff_pg AS away_last10_run_diff_pg_prior,
        h30.games_prior AS home_last30_games_prior,
        h30.win_pct AS home_last30_win_pct_prior,
        h30.runs_for_pg AS home_last30_runs_for_pg_prior,
        h30.runs_against_pg AS home_last30_runs_against_pg_prior,
        h30.run_diff_pg AS home_last30_run_diff_pg_prior,
        a30.games_prior AS away_last30_games_prior,
        a30.win_pct AS away_last30_win_pct_prior,
        a30.runs_for_pg AS away_last30_runs_for_pg_prior,
        a30.runs_against_pg AS away_last30_runs_against_pg_prior,
        a30.run_diff_pg AS away_last30_run_diff_pg_prior,
        hs.games_prior - al.games_prior AS season_games_prior_diff,
        hs.win_pct - al.win_pct AS season_win_pct_diff,
        hs.runs_for_pg - al.runs_for_pg AS season_runs_for_pg_diff,
        hs.runs_against_pg - al.runs_against_pg AS season_runs_against_pg_diff,
        hs.run_diff_pg - al.run_diff_pg AS season_run_diff_pg_diff,
        h10.win_pct - a10.win_pct AS last10_win_pct_diff,
        h10.run_diff_pg - a10.run_diff_pg AS last10_run_diff_pg_diff,
        h30.win_pct - a30.win_pct AS last30_win_pct_diff,
        h30.run_diff_pg - a30.run_diff_pg AS last30_run_diff_pg_diff,
        hs.rest_days - al.rest_days AS rest_days_diff,
        hsp.starts_prior AS home_sp_starts_prior,
        hsp.win_pct AS home_sp_win_pct_prior,
        hsp.runs_allowed_pg AS home_sp_runs_allowed_pg_prior,
        hsp.run_support_pg AS home_sp_run_support_pg_prior,
        hsp.total_runs_pg AS home_sp_total_runs_pg_prior,
        hsp.rest_days AS home_sp_rest_days,
        asp.starts_prior AS away_sp_starts_prior,
        asp.win_pct AS away_sp_win_pct_prior,
        asp.runs_allowed_pg AS away_sp_runs_allowed_pg_prior,
        asp.run_support_pg AS away_sp_run_support_pg_prior,
        asp.total_runs_pg AS away_sp_total_runs_pg_prior,
        asp.rest_days AS away_sp_rest_days,
        hsp.starts_prior - asp.starts_prior AS sp_starts_prior_diff,
        hsp.win_pct - asp.win_pct AS sp_win_pct_diff,
        hsp.runs_allowed_pg - asp.runs_allowed_pg AS sp_runs_allowed_pg_diff,
        hsp.run_support_pg - asp.run_support_pg AS sp_run_support_pg_diff,
        hsp.total_runs_pg - asp.total_runs_pg AS sp_total_runs_pg_diff,
        hsp.rest_days - asp.rest_days AS sp_rest_days_diff,
        {_lineup_overlap_sql("home")} AS home_lineup_same_starters_prev,
        {_lineup_overlap_sql("away")} AS away_lineup_same_starters_prev,
        {_lineup_overlap_sql("home")} - {_lineup_overlap_sql("away")}
            AS lineup_same_starters_prev_diff,
        pc.games_prior AS park_games_prior,
        pc.total_runs_pg AS park_total_runs_pg_prior,
        pc.home_win_pct AS park_home_win_pct_prior,
        pc.total_runs_pg - lc.total_runs_pg AS park_run_factor_total_runs_prior,
        coalesce(ps.altitude_ft, 0) AS park_altitude_ft,
        coalesce(ps.roof_type_code, 0) AS park_roof_type_code,
        coalesce(ps.is_dome, 0) AS park_is_dome,
        coalesce(ps.is_retractable, 0) AS park_is_retractable,
        lc.total_runs_pg AS league_total_runs_pg_prior,
        {_weather_feature_sql(weather_table_name)},
        b.source_file
    FROM base_games b
    LEFT JOIN park_static ps ON ps.park_id = b.park_id
    LEFT JOIN LATERAL (
        {_team_feature_sql("b.home_team_id", "b.game_date", "b.season", season_only=True)}
    ) hs ON true
    LEFT JOIN LATERAL (
        {_team_feature_sql("b.away_team_id", "b.game_date", "b.season", season_only=True)}
    ) al ON true
    LEFT JOIN LATERAL (
        {_team_feature_sql("b.home_team_id", "b.game_date", "b.season", limit=10)}
    ) h10 ON true
    LEFT JOIN LATERAL (
        {_team_feature_sql("b.away_team_id", "b.game_date", "b.season", limit=10)}
    ) a10 ON true
    LEFT JOIN LATERAL (
        {_team_feature_sql("b.home_team_id", "b.game_date", "b.season", limit=30)}
    ) h30 ON true
    LEFT JOIN LATERAL (
        {_team_feature_sql("b.away_team_id", "b.game_date", "b.season", limit=30)}
    ) a30 ON true
    LEFT JOIN LATERAL (
        {_pitcher_feature_sql("b.home_starting_pitcher_id", "b.game_date")}
    ) hsp ON true
    LEFT JOIN LATERAL (
        {_pitcher_feature_sql("b.away_starting_pitcher_id", "b.game_date")}
    ) asp ON true
    LEFT JOIN LATERAL (
        {_previous_lineup_sql("b.home_team_id", "b.game_date")}
    ) hp ON true
    LEFT JOIN LATERAL (
        {_previous_lineup_sql("b.away_team_id", "b.game_date")}
    ) ap ON true
    LEFT JOIN LATERAL (
        {_park_feature_sql("b.park_id", "b.game_date")}
    ) pc ON true
    LEFT JOIN LATERAL (
        {_league_feature_sql("b.game_date")}
    ) lc ON true
    {weather_join}
    ORDER BY b.game_date, b.retrosheet_game_key
    """


def _team_feature_sql(
    team_expression: str,
    game_date_expression: str,
    season_expression: str,
    *,
    season_only: bool = False,
    limit: int | None = None,
) -> str:
    season_filter = f"AND p.season = {season_expression}" if season_only else ""
    inner_limit = f"LIMIT {limit}" if limit is not None else ""
    return f"""
        SELECT
            coalesce(count(*), 0)::integer AS games_prior,
            coalesce(avg(CASE WHEN win THEN 1.0 ELSE 0.0 END), 0.5) AS win_pct,
            coalesce(avg(runs_for), 0.0) AS runs_for_pg,
            coalesce(avg(runs_against), 0.0) AS runs_against_pg,
            coalesce(avg(runs_for - runs_against), 0.0) AS run_diff_pg,
            CASE
                WHEN max(game_date) IS NULL THEN NULL
                ELSE date_diff('day', max(game_date), {game_date_expression}) - 1
            END AS rest_days
        FROM (
            SELECT *
            FROM team_games p
            WHERE p.team_id = {team_expression}
              AND p.game_date < {game_date_expression}
              {season_filter}
            ORDER BY p.game_date DESC, p.retrosheet_game_key DESC
            {inner_limit}
        ) p
    """


def _pitcher_feature_sql(
    pitcher_expression: str,
    game_date_expression: str,
    *,
    limit: int = 8,
) -> str:
    return f"""
        SELECT
            coalesce(count(*), 0)::integer AS starts_prior,
            coalesce(avg(CASE WHEN win THEN 1.0 ELSE 0.0 END), 0.5) AS win_pct,
            coalesce(avg(runs_against), 4.5) AS runs_allowed_pg,
            coalesce(avg(runs_for), 4.5) AS run_support_pg,
            coalesce(avg(total_runs), 9.0) AS total_runs_pg,
            CASE
                WHEN max(game_date) IS NULL THEN NULL
                ELSE date_diff('day', max(game_date), {game_date_expression}) - 1
            END AS rest_days
        FROM (
            SELECT *
            FROM team_games p
            WHERE p.starting_pitcher_id = {pitcher_expression}
              AND p.starting_pitcher_id IS NOT NULL
              AND p.starting_pitcher_id <> ''
              AND p.game_date < {game_date_expression}
            ORDER BY p.game_date DESC, p.retrosheet_game_key DESC
            LIMIT {limit}
        ) p
    """


def _previous_lineup_sql(team_expression: str, game_date_expression: str) -> str:
    starter_columns = ",\n            ".join(
        f"p.starter_{spot}_player_id" for spot in range(1, 10)
    )
    return f"""
        SELECT
            {starter_columns}
        FROM team_games p
        WHERE p.team_id = {team_expression}
          AND p.game_date < {game_date_expression}
        ORDER BY p.game_date DESC, p.retrosheet_game_key DESC
        LIMIT 1
    """


def _lineup_overlap_sql(side: str) -> str:
    if side not in {"home", "away"}:
        raise HistoricalSourceError(f"Unsupported lineup side: {side}")
    previous_alias = "hp" if side == "home" else "ap"
    pieces = []
    previous_values = ", ".join(
        f"{previous_alias}.starter_{spot}_player_id" for spot in range(1, 10)
    )
    for spot in range(1, 10):
        current = f"b.{side}_starter_{spot}_player_id"
        pieces.append(
            f"""
            CASE
                WHEN {current} IS NOT NULL
                 AND {current} <> ''
                 AND {current} IN ({previous_values})
                THEN 1 ELSE 0
            END
            """
        )
    return "(" + " + ".join(pieces) + ")"


def _park_feature_sql(park_expression: str, game_date_expression: str) -> str:
    return f"""
        SELECT
            coalesce(count(*), 0)::integer AS games_prior,
            coalesce(avg(total_runs), 9.0) AS total_runs_pg,
            coalesce(avg(CASE WHEN home_win THEN 1.0 ELSE 0.0 END), 0.53) AS home_win_pct
        FROM base_games p
        WHERE p.park_id = {park_expression}
          AND p.game_date < {game_date_expression}
    """


def _league_feature_sql(game_date_expression: str) -> str:
    return f"""
        SELECT
            coalesce(avg(total_runs), 9.0) AS total_runs_pg
        FROM base_games p
        WHERE p.game_date < {game_date_expression}
    """


def _park_static_sql() -> str:
    rows = [
        (
            park.park_id,
            park.latitude,
            park.longitude,
            park.roof_type_code,
            park.is_dome,
            park.is_retractable,
            park.altitude_ft,
        )
        for park in sorted(BALLPARKS.values(), key=lambda item: item.park_id)
    ]
    values = ",\n        ".join(
        (
            f"('{park_id}', {latitude}, {longitude}, {roof_type_code}, "
            f"{is_dome}, {is_retractable}, {altitude_ft})"
        )
        for (
            park_id,
            latitude,
            longitude,
            roof_type_code,
            is_dome,
            is_retractable,
            altitude_ft,
        ) in rows
    )
    return f"""
        SELECT *
        FROM (
            VALUES
            {values}
        ) AS p(
            park_id,
            latitude,
            longitude,
            roof_type_code,
            is_dome,
            is_retractable,
            altitude_ft
        )
    """


def _weather_feature_sql(weather_table_name: str | None) -> str:
    if not weather_table_name:
        return """
        70.0 AS weather_temperature_2m_f,
        50.0 AS weather_relative_humidity_2m,
        0.0 AS weather_precipitation_in,
        0.0 AS weather_wind_speed_10m_mph,
        0.0 AS weather_wind_direction_10m,
        1013.0 AS weather_surface_pressure_hpa,
        0 AS weather_has_precipitation,
        1 AS weather_is_missing
        """
    return """
        coalesce(w.temperature_2m_f, 70.0) AS weather_temperature_2m_f,
        coalesce(w.relative_humidity_2m, 50.0) AS weather_relative_humidity_2m,
        coalesce(w.precipitation_in, 0.0) AS weather_precipitation_in,
        coalesce(w.wind_speed_10m_mph, 0.0) AS weather_wind_speed_10m_mph,
        coalesce(w.wind_direction_10m, 0.0) AS weather_wind_direction_10m,
        coalesce(w.surface_pressure_hpa, 1013.0) AS weather_surface_pressure_hpa,
        CASE WHEN coalesce(w.precipitation_in, 0.0) > 0.001 THEN 1 ELSE 0 END
            AS weather_has_precipitation,
        CASE WHEN w.retrosheet_game_key IS NULL THEN 1 ELSE 0 END AS weather_is_missing
        """


def _assert_table_exists(conn, table_name: str) -> None:
    exists = conn.execute(
        """
        SELECT count(*)
        FROM information_schema.tables
        WHERE table_name = ?
        """,
        [table_name],
    ).fetchone()[0]
    if not exists:
        raise HistoricalSourceError(f"DuckDB table '{table_name}' does not exist")


def _table_exists(conn, table_name: str) -> bool:
    exists = conn.execute(
        """
        SELECT count(*)
        FROM information_schema.tables
        WHERE table_name = ?
        """,
        [table_name],
    ).fetchone()[0]
    return bool(exists)


def _safe_identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise HistoricalSourceError(f"Unsafe DuckDB identifier: {value}")
    return value


def _staging_select_sql(table_name: str) -> str:
    away_score = _to_int_sql('"column009"')
    home_score = _to_int_sql('"column010"')
    length_outs = _to_int_sql('"column011"')
    season = _to_int_sql('substr("column000", 1, 4)')
    select_sql = ",\n        ".join(
        [
            "CAST(try_strptime(\"column000\", '%Y%m%d') AS DATE) AS game_date",
            f"{season} AS season",
            (
                "\"column000\" || '-' || \"column003\" || '-' || \"column006\" || '-' "
                "|| coalesce(\"column001\", '0') AS retrosheet_game_key"
            ),
            f"{away_score} + {home_score} AS total_runs",
            f"{home_score} > {away_score} AS home_win",
            f"{away_score} > {home_score} AS away_win",
            f"{home_score} - {away_score} AS home_run_differential",
            f"{length_outs} > 54 AS is_extra_innings",
            "\"column001\" NOT IN ('0', '') AS is_doubleheader_game",
            "\"column012\" = 'D' AS is_day_game",
            "\"column012\" = 'N' AS is_night_game",
            "\"filename\" AS source_file",
            *[
                f"{_field_expression(index, field_name)} AS \"{field_name}\""
                for index, field_name in enumerate(RETROSHEET_GAME_LOG_FIELDS)
            ],
        ]
    )
    return f"""
    SELECT
        {select_sql}
    FROM "{table_name}"
    """


def _field_expression(index: int, field_name: str) -> str:
    column = f'"column{index:03d}"'
    if field_name in _INTEGER_FIELDS:
        return _to_int_sql(column)
    return f"nullif({column}, '')"


def _to_int_sql(expression: str) -> str:
    return f"try_cast(nullif({expression}, '') AS integer)"


_INTEGER_FIELDS = {
    "away_team_game_number",
    "home_team_game_number",
    "away_score",
    "home_score",
    "length_outs",
    "attendance",
    "game_minutes",
    *[
        field
        for prefix in ("away", "home")
        for field in _team_stat_fields(prefix)
        if not field.endswith("_name") and not field.endswith("_id")
    ],
    *[
        f"{prefix}_starter_{spot}_defensive_position"
        for prefix in ("away", "home")
        for spot in range(1, 10)
    ],
}
