from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import duckdb


PBP_REQUIRED_COLUMNS = frozenset(
    {
        "game_id",
        "season",
        "week",
        "season_type",
        "game_date",
        "posteam",
        "defteam",
        "drive",
        "down",
        "qtr",
        "play_type",
        "yards_gained",
        "pass_attempt",
        "rush_attempt",
        "sack",
        "interception",
        "fumble_lost",
        "qb_kneel",
        "qb_spike",
        "epa",
        "success",
        "score_differential",
    }
)

SCHEDULE_REQUIRED_COLUMNS = frozenset(
    {
        "game_id",
        "season",
        "game_type",
        "week",
        "gameday",
        "gametime",
        "away_team",
        "away_score",
        "home_team",
        "home_score",
        "location",
        "result",
        "total",
        "overtime",
        "away_rest",
        "home_rest",
        "spread_line",
        "total_line",
        "roof",
        "surface",
        "stadium_id",
        "stadium",
    }
)


@dataclass(frozen=True)
class NFLverseMaterializationResult:
    duckdb_path: str
    schedules_rows: int
    plays_rows: int
    seasons: list[int]
    schedule_source: str
    pbp_sources: list[str]


def materialize_nflverse_history(
    duckdb_path: Path,
    *,
    schedules_file: Path,
    pbp_files: list[Path],
) -> NFLverseMaterializationResult:
    """Create bounded canonical NFL schedule and play tables from local nflverse assets."""
    if not pbp_files:
        raise ValueError("at least one nflverse play-by-play file is required")
    _require_parquet(schedules_file)
    for path in pbp_files:
        _require_parquet(path)
    duckdb_path.parent.mkdir(parents=True, exist_ok=True)

    schedule_sql = _sql_path(schedules_file)
    pbp_sql = ", ".join(_sql_literal(str(path.resolve())) for path in pbp_files)
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE raw_nflverse_schedules AS
            SELECT * FROM read_parquet({schedule_sql}, filename = true)
            """
        )
        _assert_columns(conn, "raw_nflverse_schedules", SCHEDULE_REQUIRED_COLUMNS)
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE raw_nflverse_pbp AS
            SELECT
                CAST(game_id AS VARCHAR) AS game_id,
                CAST(season AS INTEGER) AS season,
                CAST(week AS INTEGER) AS week,
                CAST(season_type AS VARCHAR) AS season_type,
                CAST(game_date AS DATE) AS game_date,
                CAST(posteam AS VARCHAR) AS posteam,
                CAST(defteam AS VARCHAR) AS defteam,
                CAST(drive AS DOUBLE) AS drive,
                CAST(down AS DOUBLE) AS down,
                CAST(qtr AS DOUBLE) AS qtr,
                CAST(play_type AS VARCHAR) AS play_type,
                CAST(yards_gained AS DOUBLE) AS yards_gained,
                CAST(pass_attempt AS DOUBLE) AS pass_attempt,
                CAST(rush_attempt AS DOUBLE) AS rush_attempt,
                CAST(sack AS DOUBLE) AS sack,
                CAST(interception AS DOUBLE) AS interception,
                CAST(fumble_lost AS DOUBLE) AS fumble_lost,
                CAST(qb_kneel AS DOUBLE) AS qb_kneel,
                CAST(qb_spike AS DOUBLE) AS qb_spike,
                CAST(epa AS DOUBLE) AS epa,
                CAST(success AS DOUBLE) AS success,
                CAST(score_differential AS DOUBLE) AS score_differential,
                filename AS source_file
            FROM read_parquet([{pbp_sql}], union_by_name = true, filename = true)
            """
        )
        _assert_columns(conn, "raw_nflverse_pbp", PBP_REQUIRED_COLUMNS)
        conn.execute(
            """
            CREATE OR REPLACE TABLE stg_nfl_games AS
            SELECT
                CAST(game_id AS VARCHAR) AS nflverse_game_id,
                'nfl:nflverse:' || CAST(game_id AS VARCHAR) AS canonical_event_key,
                CAST(season AS INTEGER) AS season,
                CAST(game_type AS VARCHAR) AS season_phase,
                CAST(week AS INTEGER) AS week,
                CAST(gameday AS DATE) AS game_date,
                CAST(gametime AS VARCHAR) AS kickoff_time_eastern,
                CAST(away_team AS VARCHAR) AS away_team,
                CAST(home_team AS VARCHAR) AS home_team,
                CAST(away_score AS INTEGER) AS away_score,
                CAST(home_score AS INTEGER) AS home_score,
                CAST(result AS DOUBLE) AS home_margin,
                CAST(total AS DOUBLE) AS total_points,
                COALESCE(CAST(overtime AS INTEGER), 0) AS overtime,
                lower(COALESCE(CAST(location AS VARCHAR), 'home')) = 'neutral'
                    AS neutral_site,
                CAST(away_rest AS DOUBLE) AS away_rest,
                CAST(home_rest AS DOUBLE) AS home_rest,
                CAST(spread_line AS DOUBLE) AS closing_home_favorite_points,
                CAST(total_line AS DOUBLE) AS closing_total_points,
                CAST(roof AS VARCHAR) AS roof,
                CAST(surface AS VARCHAR) AS surface,
                CAST(stadium_id AS VARCHAR) AS stadium_id,
                CAST(stadium AS VARCHAR) AS stadium,
                filename AS source_file
            FROM raw_nflverse_schedules
            WHERE game_type IN ('REG', 'WC', 'DIV', 'CON', 'SB')
            """
        )
        schedules_rows = int(conn.execute("SELECT count(*) FROM stg_nfl_games").fetchone()[0])
        plays_rows = int(conn.execute("SELECT count(*) FROM raw_nflverse_pbp").fetchone()[0])
        seasons = [
            int(row[0])
            for row in conn.execute(
                "SELECT DISTINCT season FROM raw_nflverse_pbp ORDER BY season"
            ).fetchall()
        ]
    return NFLverseMaterializationResult(
        duckdb_path=str(duckdb_path),
        schedules_rows=schedules_rows,
        plays_rows=plays_rows,
        seasons=seasons,
        schedule_source=str(schedules_file),
        pbp_sources=[str(path) for path in pbp_files],
    )


def materialization_payload(result: NFLverseMaterializationResult) -> dict[str, object]:
    return asdict(result)


def _require_parquet(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() != ".parquet":
        raise ValueError(f"expected a parquet nflverse asset: {path}")


def _assert_columns(conn: duckdb.DuckDBPyConnection, table: str, required: set[str]) -> None:
    columns = {str(row[1]) for row in conn.execute(f"PRAGMA table_info('{table}')").fetchall()}
    missing = sorted(required - columns)
    if missing:
        raise ValueError(f"{table} is missing required nflverse columns: {', '.join(missing)}")


def _sql_path(path: Path) -> str:
    return _sql_literal(str(path.resolve()))


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"
