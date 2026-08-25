from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd


NFL_FEATURE_VERSION = "nfl-game-pregame-v0.1.0"
ROLLING_SPAN_GAMES = 8
HOME_FIELD_ELO_POINTS = 48.0

TEAM_ROLLING_COLUMNS = (
    "off_epa",
    "def_epa_allowed",
    "success_rate",
    "def_success_allowed",
    "pass_epa",
    "rush_epa",
    "explosive_rate",
    "turnover_rate",
    "sack_rate",
    "neutral_pass_rate",
    "plays",
    "drives",
    "points_for",
    "points_against",
)

NFL_GAME_FEATURE_COLUMNS = (
    "elo_diff",
    "neutral_site",
    "rest_diff",
    "home_prior_games",
    "away_prior_games",
    "home_off_epa_prior",
    "away_off_epa_prior",
    "home_def_epa_allowed_prior",
    "away_def_epa_allowed_prior",
    "home_success_rate_prior",
    "away_success_rate_prior",
    "home_def_success_allowed_prior",
    "away_def_success_allowed_prior",
    "home_pass_epa_prior",
    "away_pass_epa_prior",
    "home_rush_epa_prior",
    "away_rush_epa_prior",
    "home_explosive_rate_prior",
    "away_explosive_rate_prior",
    "home_turnover_rate_prior",
    "away_turnover_rate_prior",
    "home_sack_rate_prior",
    "away_sack_rate_prior",
    "home_neutral_pass_rate_prior",
    "away_neutral_pass_rate_prior",
    "home_plays_prior",
    "away_plays_prior",
    "home_drives_prior",
    "away_drives_prior",
    "home_points_for_prior",
    "away_points_for_prior",
    "home_points_against_prior",
    "away_points_against_prior",
    "roof_outdoors",
    "surface_grass",
)

NEUTRAL_DEFAULTS = {
    "off_epa": 0.0,
    "def_epa_allowed": 0.0,
    "success_rate": 0.45,
    "def_success_allowed": 0.45,
    "pass_epa": 0.0,
    "rush_epa": 0.0,
    "explosive_rate": 0.10,
    "turnover_rate": 0.02,
    "sack_rate": 0.065,
    "neutral_pass_rate": 0.58,
    "plays": 62.0,
    "drives": 11.0,
    "points_for": 22.0,
    "points_against": 22.0,
}


@dataclass(frozen=True)
class NFLFeatureMartResult:
    table: str
    rows: int
    start_season: int
    end_season: int
    date_min: str | None
    date_max: str | None
    feature_version: str
    cutoff_rule: str
    feature_columns: list[str]


def build_nfl_game_feature_mart(
    duckdb_path: Path,
    *,
    start_season: int = 2016,
    end_season: int = 2025,
    table_name: str = "mart_nfl_game_backtest",
) -> NFLFeatureMartResult:
    if end_season < start_season:
        raise ValueError("end_season must be greater than or equal to start_season")
    with duckdb.connect(str(duckdb_path)) as conn:
        _require_tables(conn, {"stg_nfl_games", "raw_nflverse_pbp"})
        games = conn.execute(
            """
            SELECT *
            FROM stg_nfl_games
            WHERE season BETWEEN ? AND ?
              AND season_phase = 'REG'
              AND home_score IS NOT NULL
              AND away_score IS NOT NULL
            ORDER BY game_date, nflverse_game_id
            """,
            [start_season, end_season],
        ).fetchdf()
        play_summary = conn.execute(
            """
            WITH valid_plays AS (
                SELECT *
                FROM raw_nflverse_pbp
                WHERE season BETWEEN ? AND ?
                  AND season_type = 'REG'
                  AND posteam IS NOT NULL
                  AND defteam IS NOT NULL
                  AND COALESCE(qb_kneel, 0) = 0
                  AND COALESCE(qb_spike, 0) = 0
                  AND (COALESCE(pass_attempt, 0) = 1
                       OR COALESCE(rush_attempt, 0) = 1
                       OR COALESCE(sack, 0) = 1)
                  AND epa IS NOT NULL
            )
            SELECT
                game_id AS nflverse_game_id,
                season,
                game_date,
                posteam AS team,
                any_value(defteam) AS opponent,
                count(*)::DOUBLE AS plays,
                count(DISTINCT drive)::DOUBLE AS drives,
                avg(epa) AS off_epa,
                avg(success) AS success_rate,
                avg(epa) FILTER (WHERE COALESCE(pass_attempt, 0) = 1
                                 OR COALESCE(sack, 0) = 1) AS pass_epa,
                avg(epa) FILTER (WHERE COALESCE(rush_attempt, 0) = 1) AS rush_epa,
                avg(CASE
                    WHEN COALESCE(pass_attempt, 0) = 1 AND yards_gained >= 20 THEN 1.0
                    WHEN COALESCE(rush_attempt, 0) = 1 AND yards_gained >= 10 THEN 1.0
                    ELSE 0.0 END) AS explosive_rate,
                avg(CASE WHEN COALESCE(interception, 0) = 1
                              OR COALESCE(fumble_lost, 0) = 1
                         THEN 1.0 ELSE 0.0 END) AS turnover_rate,
                avg(CASE WHEN COALESCE(sack, 0) = 1 THEN 1.0 ELSE 0.0 END)
                    FILTER (WHERE COALESCE(pass_attempt, 0) = 1
                                  OR COALESCE(sack, 0) = 1) AS sack_rate,
                avg(CASE WHEN COALESCE(pass_attempt, 0) = 1
                              OR COALESCE(sack, 0) = 1
                         THEN 1.0 ELSE 0.0 END)
                    FILTER (WHERE qtr <= 3 AND abs(COALESCE(score_differential, 0)) <= 7)
                    AS neutral_pass_rate
            FROM valid_plays
            GROUP BY game_id, season, game_date, posteam
            """,
            [start_season, end_season],
        ).fetchdf()

        mart = build_feature_frame(games, play_summary)
        conn.register("nfl_feature_mart_frame", mart)
        conn.execute(
            f"CREATE OR REPLACE TABLE {_safe_identifier(table_name)} AS "
            "SELECT * FROM nfl_feature_mart_frame"
        )
        conn.unregister("nfl_feature_mart_frame")

    return NFLFeatureMartResult(
        table=table_name,
        rows=len(mart),
        start_season=start_season,
        end_season=end_season,
        date_min=_date_text(mart["game_date"].min()) if not mart.empty else None,
        date_max=_date_text(mart["game_date"].max()) if not mart.empty else None,
        feature_version=NFL_FEATURE_VERSION,
        cutoff_rule="team state uses completed games with game_date strictly before target game_date",
        feature_columns=list(NFL_GAME_FEATURE_COLUMNS),
    )


def build_feature_frame(games: pd.DataFrame, play_summary: pd.DataFrame) -> pd.DataFrame:
    """Build a point-in-time pregame feature frame from finalized game-level inputs."""
    if games.empty:
        raise ValueError("no completed regular-season NFL games were available")
    games = games.copy()
    games["game_date"] = pd.to_datetime(games["game_date"]).dt.date
    play_summary = play_summary.copy()
    if not play_summary.empty:
        play_summary["game_date"] = pd.to_datetime(play_summary["game_date"]).dt.date

    metric_columns = [
        "nflverse_game_id",
        "team",
        "opponent",
        "plays",
        "drives",
        "off_epa",
        "success_rate",
        "pass_epa",
        "rush_epa",
        "explosive_rate",
        "turnover_rate",
        "sack_rate",
        "neutral_pass_rate",
    ]
    offense = play_summary[metric_columns].copy()
    defense = play_summary[
        ["nflverse_game_id", "team", "off_epa", "success_rate"]
    ].rename(
        columns={
            "team": "opponent",
            "off_epa": "def_epa_allowed",
            "success_rate": "def_success_allowed",
        }
    )
    team_metrics = offense.merge(defense, on=["nflverse_game_id", "opponent"], how="left")

    home = games.assign(
        team=games["home_team"],
        opponent=games["away_team"],
        is_home=1,
        points_for=games["home_score"].astype(float),
        points_against=games["away_score"].astype(float),
    )
    away = games.assign(
        team=games["away_team"],
        opponent=games["home_team"],
        is_home=0,
        points_for=games["away_score"].astype(float),
        points_against=games["home_score"].astype(float),
    )
    team_games = pd.concat([home, away], ignore_index=True)
    team_games = team_games.merge(
        team_metrics,
        on=["nflverse_game_id", "team", "opponent"],
        how="left",
    )
    team_games = team_games.sort_values(["team", "game_date", "nflverse_game_id"])
    team_games["prior_games"] = team_games.groupby("team").cumcount().astype(float)
    for column in TEAM_ROLLING_COLUMNS:
        values = pd.to_numeric(team_games[column], errors="coerce")
        team_games[f"{column}_prior"] = values.groupby(team_games["team"]).transform(
            lambda series: series.shift(1).ewm(
                span=ROLLING_SPAN_GAMES,
                min_periods=1,
                adjust=False,
            ).mean()
        )
        team_games[f"{column}_prior"] = team_games[f"{column}_prior"].fillna(
            NEUTRAL_DEFAULTS[column]
        )

    prior_columns = ["prior_games"] + [f"{column}_prior" for column in TEAM_ROLLING_COLUMNS]
    home_prior = team_games[team_games["is_home"] == 1][
        ["nflverse_game_id"] + prior_columns
    ].rename(columns={column: f"home_{column}" for column in prior_columns})
    away_prior = team_games[team_games["is_home"] == 0][
        ["nflverse_game_id"] + prior_columns
    ].rename(columns={column: f"away_{column}" for column in prior_columns})

    frame = games.merge(home_prior, on="nflverse_game_id", how="left").merge(
        away_prior,
        on="nflverse_game_id",
        how="left",
    )
    elo = build_pregame_elo_features(games)
    frame = frame.merge(elo, on="nflverse_game_id", how="left")
    frame["elo_diff"] = frame["home_elo_pre"] - frame["away_elo_pre"]
    frame["rest_diff"] = frame["home_rest"].fillna(7) - frame["away_rest"].fillna(7)
    frame["neutral_site"] = frame["neutral_site"].astype(float)
    frame["roof_outdoors"] = frame["roof"].fillna("").str.lower().eq("outdoors").astype(float)
    frame["surface_grass"] = (
        frame["surface"].fillna("").str.lower().str.contains("grass").astype(float)
    )
    frame["label_home_win"] = (frame["home_margin"] > 0).astype(int)
    frame["label_away_win"] = (frame["home_margin"] < 0).astype(int)
    frame["label_tie"] = (frame["home_margin"] == 0).astype(int)
    frame["feature_version"] = NFL_FEATURE_VERSION
    frame["feature_source_cutoff"] = frame["game_date"].astype(str)

    required = list(NFL_GAME_FEATURE_COLUMNS)
    missing = [column for column in required if column not in frame]
    if missing:
        raise ValueError(f"NFL feature frame is missing columns: {', '.join(missing)}")
    frame[required] = frame[required].replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return frame.sort_values(["game_date", "nflverse_game_id"]).reset_index(drop=True)


def build_pregame_elo_features(games: pd.DataFrame) -> pd.DataFrame:
    ratings: dict[str, float] = {}
    last_season: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    ordered = games.sort_values(["game_date", "nflverse_game_id"])
    for game in ordered.to_dict("records"):
        season = int(game["season"])
        home = str(game["home_team"])
        away = str(game["away_team"])
        for team in (home, away):
            if team not in ratings:
                ratings[team] = 1500.0
            elif last_season.get(team) != season:
                ratings[team] = 1500.0 + 0.67 * (ratings[team] - 1500.0)
            last_season[team] = season
        home_pre = ratings[home]
        away_pre = ratings[away]
        neutral = bool(game.get("neutral_site", False))
        home_advantage = 0.0 if neutral else HOME_FIELD_ELO_POINTS
        expected_home = 1 / (1 + 10 ** (-(home_pre + home_advantage - away_pre) / 400))
        margin = float(game["home_margin"])
        actual_home = 1.0 if margin > 0 else 0.0 if margin < 0 else 0.5
        multiplier = np.log1p(abs(margin)) * 1.4 if margin else 1.0
        change = 20.0 * multiplier * (actual_home - expected_home)
        rows.append(
            {
                "nflverse_game_id": game["nflverse_game_id"],
                "home_elo_pre": home_pre,
                "away_elo_pre": away_pre,
            }
        )
        ratings[home] += change
        ratings[away] -= change
    return pd.DataFrame(rows)


def feature_mart_payload(result: NFLFeatureMartResult) -> dict[str, object]:
    return asdict(result)


def _require_tables(conn: duckdb.DuckDBPyConnection, required: set[str]) -> None:
    existing = {str(row[0]) for row in conn.execute("SHOW TABLES").fetchall()}
    missing = sorted(required - existing)
    if missing:
        raise ValueError(f"DuckDB is missing required tables: {', '.join(missing)}")


def _safe_identifier(value: str) -> str:
    if not value.replace("_", "").isalnum() or value[0].isdigit():
        raise ValueError(f"unsafe DuckDB identifier: {value}")
    return value


def _date_text(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)
