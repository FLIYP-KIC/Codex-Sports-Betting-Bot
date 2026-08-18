from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from mlb_betting_bot.backtesting import DEFAULT_SPLIT
from mlb_betting_bot.ev import (
    decimal_from_american,
    ev_percent_with_push,
    no_vig_probabilities,
)
from mlb_betting_bot.historical_identity import (
    HISTORICAL_ODDS_IDENTITY_VERSION,
    IDENTITY_ASSIGNMENT_COLUMNS,
    identity_audit_metrics,
    reconcile_historical_odds_events,
)
from mlb_betting_bot.markets import MarketType, minimum_edge_threshold
from mlb_betting_bot.mart_model import (
    DEFAULT_TOTAL_RUNS_DISPERSION,
    MART_FEATURE_COLUMNS,
    MART_MODEL_VERSION,
    _fit_models,
)
from mlb_betting_bot.pricing import (
    MONEYLINE_MODEL_WEIGHT,
    TOTALS_MODEL_WEIGHT,
    total_outcome_probabilities,
)


HISTORICAL_ODDS_BACKTEST_NAME = "historical_odds_closing_line"
ODDS_DATA_GAP_NOTE = (
    "Verified free historical odds sources cover MLB closing odds through 2021. "
    "Full 2022-2025 closing-line coverage requires a paid historical odds provider "
    "or self-collected daily snapshots going forward."
)

SOURCE_ODDS_COLUMNS = [
    "source_id",
    "source_file",
    "source_row_id",
    "source_event_key",
    "source_game_number",
    "source_team_role",
    "source_home_team_id",
    "source_away_team_id",
    "source_rotation_number",
    "source_starting_pitcher",
    "source_enrichment_method",
    "game_date",
    "season",
    "team_id",
    "opponent_team_id",
    "market",
    "selection_team_id",
    "side",
    "line",
    "open_price",
    "close_price",
    "actual_runs_for",
    "actual_runs_against",
    "actual_total_runs",
    "source_game_key",
    "unsupported_reason",
]

STAGED_ODDS_COLUMNS = [*SOURCE_ODDS_COLUMNS, *IDENTITY_ASSIGNMENT_COLUMNS]


@dataclass(frozen=True)
class HistoricalOddsBuildResult:
    raw_table: str
    staged_table: str
    rows: int
    source_counts: dict[str, int]
    season_counts: dict[int, int]
    market_counts: dict[str, int]
    date_min: str | None
    date_max: str | None
    data_gaps: list[str]
    mapping_table: str
    quarantine_table: str
    audit_table: str
    identity_version: int
    audit_metrics: dict[str, int]


@dataclass(frozen=True)
class HistoricalOddsBacktestResult:
    mart_table: str
    artifact_dir: Path
    bets_artifact: Path
    summary_artifact: Path
    metrics: dict[str, Any]


def build_historical_odds_stage(
    duckdb_path: Path,
    data_dir: Path,
    *,
    start_season: int = 2016,
    end_season: int = 2025,
    raw_table: str = "raw_historical_odds_import",
    staged_table: str = "stg_mlb_historical_odds",
    mart_table: str = "mart_mlb_game_backtest",
    mapping_table: str = "map_mlb_historical_odds_games",
    quarantine_table: str = "quarantine_mlb_historical_odds_games",
    audit_table: str = "audit_mlb_historical_odds_identity",
) -> HistoricalOddsBuildResult:
    frames = _load_historical_odds_frames(data_dir, start_season, end_season)
    if not frames:
        raise ValueError(
            "No historical odds files found. Ingest kaggle_mlb_vegas_odds and/or "
            "sbro_mlb_odds_archive first."
        )

    source_frame = pd.concat(frames, ignore_index=True)
    source_frame = source_frame.reindex(columns=SOURCE_ODDS_COLUMNS)
    source_frame["source_row_id"] = source_frame["source_row_id"].astype(int)
    source_frame["source_event_key"] = source_frame["source_event_key"].astype(str)
    source_frame["game_date"] = pd.to_datetime(source_frame["game_date"]).dt.date
    source_frame["season"] = source_frame["season"].astype(int)

    import duckdb

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        if mart_table not in {str(row[0]) for row in conn.execute("SHOW TABLES").fetchall()}:
            raise ValueError(
                f"DuckDB table '{mart_table}' is required for canonical historical odds identity"
            )
        mart = conn.execute(f'SELECT * FROM "{mart_table}"').df()

    in_scope = source_frame[
        source_frame["season"].between(int(start_season), int(end_season))
    ].copy()
    out_of_scope = source_frame[
        ~source_frame["season"].between(int(start_season), int(end_season))
    ].copy()
    mapped_in_scope, mapping_frame = reconcile_historical_odds_events(in_scope, mart)
    for column in IDENTITY_ASSIGNMENT_COLUMNS:
        out_of_scope[column] = None
    out_of_scope["mapping_status"] = "out_of_scope"
    out_of_scope["match_method"] = "season_out_of_scope"
    out_of_scope["candidate_count"] = 0
    out_of_scope["audit_details"] = json.dumps(
        {"requested_seasons": [int(start_season), int(end_season)]},
        sort_keys=True,
    )
    out_of_scope["historical_odds_identity_version"] = HISTORICAL_ODDS_IDENTITY_VERSION
    raw_frame = pd.concat([mapped_in_scope, out_of_scope], ignore_index=True)
    raw_frame = raw_frame.reindex(columns=STAGED_ODDS_COLUMNS)
    raw_frame["game_date"] = pd.to_datetime(raw_frame["game_date"]).dt.date
    raw_frame["season"] = raw_frame["season"].astype(int)

    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(duckdb_path)) as conn:
        _preserve_identity_v1_table(conn, raw_table)
        _preserve_identity_v1_table(conn, staged_table)
        conn.register("historical_odds_import_frame", raw_frame)
        conn.register("historical_odds_mapping_frame", mapping_frame)
        quarantine_frame = mapping_frame[mapping_frame["mapping_status"] != "matched"].copy()
        conn.register("historical_odds_quarantine_frame", quarantine_frame)
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{raw_table}" AS
            SELECT * FROM historical_odds_import_frame
            """
        )
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{mapping_table}" AS
            SELECT * FROM historical_odds_mapping_frame
            """
        )
        conn.execute(
            f"""
            CREATE UNIQUE INDEX IF NOT EXISTS "{mapping_table}_source_event_uq"
            ON "{mapping_table}" (source_id, source_file, source_event_key)
            """
        )
        conn.execute(
            f"""
            CREATE UNIQUE INDEX IF NOT EXISTS "{mapping_table}_canonical_event_uq"
            ON "{mapping_table}" (source_id, source_file, retrosheet_game_key)
            """
        )
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{quarantine_table}" AS
            SELECT * FROM historical_odds_quarantine_frame
            """
        )
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{staged_table}" AS
            SELECT *
            FROM "{raw_table}"
            WHERE game_date IS NOT NULL
              AND season BETWEEN {int(start_season)} AND {int(end_season)}
              AND team_id IS NOT NULL
              AND opponent_team_id IS NOT NULL
              AND market IS NOT NULL
              AND close_price IS NOT NULL
              AND abs(close_price) BETWEEN 100 AND 500
              AND mapping_status = 'matched'
              AND retrosheet_game_key IS NOT NULL
              AND historical_odds_identity_version = {HISTORICAL_ODDS_IDENTITY_VERSION}
            """
        )
        frame = conn.execute(f'SELECT * FROM "{staged_table}"').df()
        frame["game_date"] = pd.to_datetime(frame["game_date"]).dt.date

        audit_metrics = identity_audit_metrics(mapping_frame, len(frame))
        audit_frame = pd.DataFrame(
            [
                {
                    "historical_odds_identity_version": HISTORICAL_ODDS_IDENTITY_VERSION,
                    "built_at": datetime.now(timezone.utc),
                    "raw_rows": int(len(raw_frame)),
                    **audit_metrics,
                }
            ]
        )
        conn.register("historical_odds_audit_frame", audit_frame)
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{audit_table}" AS
            SELECT * FROM historical_odds_audit_frame
            """
        )

    return _stage_result(
        frame,
        raw_table,
        staged_table,
        start_season,
        end_season,
        mapping_table=mapping_table,
        quarantine_table=quarantine_table,
        audit_table=audit_table,
        audit_metrics=audit_metrics,
    )


def run_historical_odds_backtest(
    duckdb_path: Path,
    *,
    odds_table: str = "stg_mlb_historical_odds",
    mart_table: str = "mart_mlb_game_backtest",
    output_table: str = "mart_mlb_priced_backtest",
    artifact_root: Path = Path("data/artifacts/backtests"),
) -> HistoricalOddsBacktestResult:
    import duckdb

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        mart = conn.execute(f'SELECT * FROM "{mart_table}" ORDER BY game_date').df()
        odds = conn.execute(f'SELECT * FROM "{odds_table}" ORDER BY game_date').df()

    if mart.empty:
        raise ValueError(f"DuckDB table '{mart_table}' has no rows")
    if odds.empty:
        raise ValueError(f"DuckDB table '{odds_table}' has no rows")
    if "historical_odds_identity_version" not in odds.columns:
        raise ValueError(
            f"DuckDB table '{odds_table}' predates canonical historical odds identity v2"
        )
    identity_versions = set(
        odds["historical_odds_identity_version"].dropna().astype(int).unique()
    )
    if identity_versions != {HISTORICAL_ODDS_IDENTITY_VERSION}:
        raise ValueError(
            "Historical odds backtests cannot mix identity versions; "
            f"expected {HISTORICAL_ODDS_IDENTITY_VERSION}, found {sorted(identity_versions)}"
        )

    predictions = _walk_forward_predictions(mart)
    evaluated = _evaluate_priced_candidates(predictions, odds)
    metrics = _build_backtest_metrics(evaluated, odds, predictions)

    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.register("priced_backtest_frame", evaluated)
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{output_table}" AS
            SELECT * FROM priced_backtest_frame
            """
        )

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    artifact_dir = artifact_root / HISTORICAL_ODDS_BACKTEST_NAME / timestamp
    artifact_dir.mkdir(parents=True, exist_ok=True)
    bets_artifact = artifact_dir / "priced_bets.csv"
    summary_artifact = artifact_dir / "summary.json"
    evaluated.to_csv(bets_artifact, index=False)
    summary_artifact.write_text(json.dumps(metrics, indent=2, sort_keys=True))

    return HistoricalOddsBacktestResult(
        mart_table=output_table,
        artifact_dir=artifact_dir,
        bets_artifact=bets_artifact,
        summary_artifact=summary_artifact,
        metrics=metrics,
    )


def parse_kaggle_mlb_vegas_odds_csv(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    if not {"date", "team", "opponent", "moneyLine"}.issubset(frame.columns):
        return _empty_odds_frame()

    source_metadata = _kaggle_source_metadata(frame, path)

    rows: list[dict[str, Any]] = []
    for source_row_id, row in frame.iterrows():
        game_date = _parse_date(row.get("date"))
        if game_date is None:
            continue
        season = _optional_int(row.get("season")) or game_date.year
        team_id = normalize_team_id(row.get("team"))
        opponent_team_id = normalize_team_id(row.get("opponent"))
        if not team_id or not opponent_team_id:
            continue
        metadata = source_metadata.get(int(source_row_id), {})
        common = {
            "source_id": "kaggle_mlb_vegas_odds",
            "source_file": str(path),
            "source_row_id": int(source_row_id),
            "source_event_key": metadata.get("source_event_key"),
            "source_game_number": metadata.get("source_game_number"),
            "source_team_role": metadata.get("source_team_role"),
            "source_home_team_id": metadata.get("source_home_team_id"),
            "source_away_team_id": metadata.get("source_away_team_id"),
            "source_rotation_number": None,
            "source_starting_pitcher": None,
            "source_enrichment_method": metadata.get("source_enrichment_method"),
            "game_date": game_date,
            "season": season,
            "team_id": team_id,
            "opponent_team_id": opponent_team_id,
            "actual_runs_for": _optional_float(row.get("runs")),
            "actual_runs_against": _optional_float(row.get("oppRuns")),
            "actual_total_runs": _optional_float(row.get("totalRuns")),
            "source_game_key": _source_game_key(game_date, team_id, opponent_team_id),
        }
        rows.append(
            {
                **common,
                "market": "moneyline",
                "selection_team_id": team_id,
                "side": "team",
                "line": None,
                "open_price": None,
                "close_price": _optional_int(row.get("moneyLine")),
                "unsupported_reason": None,
            }
        )
        rows.append(
            {
                **common,
                "market": "runline",
                "selection_team_id": team_id,
                "side": "team",
                "line": _optional_float(row.get("runLine")),
                "open_price": None,
                "close_price": _optional_int(row.get("runLineOdds")),
                "unsupported_reason": None,
            }
        )
        for side, price_column in (("over", "overOdds"), ("under", "underOdds")):
            rows.append(
                {
                    **common,
                    "market": "total",
                    "selection_team_id": None,
                    "side": side,
                    "line": _optional_float(row.get("total")),
                    "open_price": None,
                    "close_price": _optional_int(row.get(price_column)),
                    "unsupported_reason": None,
                }
            )
    return pd.DataFrame(rows, columns=SOURCE_ODDS_COLUMNS)


def _kaggle_source_metadata(frame: pd.DataFrame, path: Path) -> dict[int, dict[str, Any]]:
    prepared = frame.copy()
    prepared["_game_date"] = prepared["date"].map(_parse_date)
    prepared["_team_id"] = prepared["team"].map(normalize_team_id)
    prepared["_opponent_team_id"] = prepared["opponent"].map(normalize_team_id)
    metadata: dict[int, dict[str, Any]] = {}
    summary_groups = _frame_index_groups(
        prepared,
        ("_game_date", "_team_id", "_opponent_team_id"),
    )

    companion_path = path.with_name("oddsData.csv")
    companion = pd.DataFrame()
    if companion_path.exists():
        candidate = pd.read_csv(companion_path)
        if {"date", "at", "team", "gameNumber", "line"}.issubset(candidate.columns):
            companion = candidate.copy()
            companion["_game_date"] = companion["date"].map(_parse_date)
            companion["_team_id"] = companion["team"].map(normalize_team_id)

    if not companion.empty:
        companion_groups = _frame_index_groups(companion, ("_game_date", "_team_id"))
        for source_row_id, row in prepared.iterrows():
            if not _valid_kaggle_metadata_row(row):
                continue
            candidate_indexes = companion_groups.get(
                (row["_game_date"], row["_team_id"]),
                [],
            )
            candidates = companion.loc[candidate_indexes]
            exact = [
                candidate
                for _, candidate in candidates.iterrows()
                if _kaggle_companion_row_matches(row, candidate)
            ]
            if len(exact) == 1:
                metadata[int(source_row_id)] = _kaggle_companion_metadata(
                    row,
                    exact[0],
                    "companion_exact_prices",
                )

        # One provider row has historically shipped with inverted signs. Resolve only
        # through a uniquely identified reciprocal team row, never by closest price.
        for source_row_id, row in prepared.iterrows():
            if int(source_row_id) in metadata:
                continue
            if not _valid_kaggle_metadata_row(row):
                continue
            reciprocal_indexes = summary_groups.get(
                (row["_game_date"], row["_opponent_team_id"], row["_team_id"]),
                [],
            )
            reciprocals = prepared.loc[reciprocal_indexes]
            reciprocals = reciprocals[
                reciprocals.apply(lambda other: _reciprocal_scores(row, other), axis=1)
            ]
            resolved = [
                metadata[int(index)]
                for index in reciprocals.index
                if int(index) in metadata
            ]
            event_numbers = {
                item.get("source_game_number")
                for item in resolved
                if item.get("source_game_number") is not None
            }
            if len(event_numbers) != 1:
                continue
            reciprocal = next(
                item
                for item in resolved
                if item.get("source_game_number") in event_numbers
            )
            role = {"away": "home", "home": "away"}.get(
                reciprocal.get("source_team_role")
            )
            metadata[int(source_row_id)] = _kaggle_metadata(
                row,
                source_game_number=next(iter(event_numbers)),
                source_team_role=role,
                method="companion_reciprocal",
            )

        for source_row_id, row in prepared.iterrows():
            if int(source_row_id) in metadata:
                continue
            if not _valid_kaggle_metadata_row(row):
                continue
            candidate_indexes = companion_groups.get(
                (row["_game_date"], row["_team_id"]),
                [],
            )
            candidates = companion.loc[candidate_indexes]
            if len(candidates) == 1:
                metadata[int(source_row_id)] = _kaggle_companion_metadata(
                    row,
                    candidates.iloc[0],
                    "companion_unique_team_date",
                )

    fallback_pairs = _kaggle_fallback_pairs(prepared, set(metadata), summary_groups)
    for source_row_id, row in prepared.iterrows():
        source_row_id = int(source_row_id)
        if not _valid_kaggle_metadata_row(row):
            continue
        item = metadata.get(source_row_id)
        if item is None:
            item = _kaggle_metadata(
                row,
                source_game_number=None,
                source_team_role=None,
                method="summary_reciprocal_pair"
                if len(fallback_pairs[source_row_id]) == 2
                else "summary_row_only",
            )
            pair_token = "-".join(str(value) for value in fallback_pairs[source_row_id])
            item["source_event_key"] = (
                f"{_source_game_key(row['_game_date'], row['_team_id'], row['_opponent_team_id'])}"
                f"-summary-{pair_token}"
            )
        metadata[source_row_id] = item
    return metadata


def _kaggle_companion_row_matches(summary: pd.Series, companion: pd.Series) -> bool:
    comparisons = (
        ("moneyLine", "line"),
        ("runLine", "runLine"),
        ("runLineOdds", "runLineOdds"),
        ("total", "total"),
        ("overOdds", "overOdds"),
        ("underOdds", "underOdds"),
    )
    comparable = 0
    for summary_column, companion_column in comparisons:
        left = summary.get(summary_column)
        right = companion.get(companion_column)
        if _is_missing(left) or _is_missing(right):
            continue
        comparable += 1
        if not _numeric_equal(left, right):
            return False
    return comparable > 0


def _kaggle_companion_metadata(
    summary: pd.Series,
    companion: pd.Series,
    method: str,
) -> dict[str, Any]:
    role = {"V": "away", "H": "home"}.get(str(companion.get("at")).upper())
    return _kaggle_metadata(
        summary,
        source_game_number=_optional_int(companion.get("gameNumber")),
        source_team_role=role,
        method=method,
    )


def _kaggle_metadata(
    row: pd.Series,
    *,
    source_game_number: int | None,
    source_team_role: str | None,
    method: str,
) -> dict[str, Any]:
    team_id = str(row["_team_id"])
    opponent_team_id = str(row["_opponent_team_id"])
    source_away_team_id = team_id if source_team_role == "away" else opponent_team_id
    source_home_team_id = team_id if source_team_role == "home" else opponent_team_id
    if source_team_role not in {"away", "home"}:
        source_away_team_id = None
        source_home_team_id = None
    if source_away_team_id and source_home_team_id:
        matchup = f"{source_away_team_id}-{source_home_team_id}"
    else:
        matchup = "-".join(sorted([team_id, opponent_team_id]))
    game_number = f"g{source_game_number}" if source_game_number is not None else "g-unknown"
    return {
        "source_event_key": f"{row['_game_date'].isoformat()}-{matchup}-{game_number}",
        "source_game_number": source_game_number,
        "source_team_role": source_team_role,
        "source_home_team_id": source_home_team_id,
        "source_away_team_id": source_away_team_id,
        "source_enrichment_method": method,
    }


def _kaggle_fallback_pairs(
    frame: pd.DataFrame,
    already_matched: set[int],
    summary_groups: dict[tuple[Any, ...], list[int]],
) -> dict[int, tuple[int, ...]]:
    result: dict[int, tuple[int, ...]] = {}
    for source_row_id, row in frame.iterrows():
        source_row_id = int(source_row_id)
        if source_row_id in already_matched or source_row_id in result:
            continue
        if not _valid_kaggle_metadata_row(row):
            result[source_row_id] = (source_row_id,)
            continue
        reciprocal_indexes = summary_groups.get(
            (row["_game_date"], row["_opponent_team_id"], row["_team_id"]),
            [],
        )
        reciprocals = frame.loc[reciprocal_indexes]
        reciprocals = reciprocals[
            reciprocals.apply(lambda other: _reciprocal_scores(row, other), axis=1)
        ]
        reciprocal_ids = [
            int(index)
            for index in reciprocals.index
            if int(index) not in already_matched and int(index) not in result
        ]
        pair = tuple(sorted([source_row_id, reciprocal_ids[0]])) if len(reciprocal_ids) == 1 else (source_row_id,)
        for index in pair:
            result[index] = pair
    for source_row_id in frame.index:
        result.setdefault(int(source_row_id), (int(source_row_id),))
    return result


def _frame_index_groups(
    frame: pd.DataFrame,
    columns: tuple[str, ...],
) -> dict[tuple[Any, ...], list[int]]:
    result: dict[tuple[Any, ...], list[int]] = {}
    for index, row in frame.iterrows():
        key = tuple(row[column] for column in columns)
        if any(_is_missing(value) for value in key):
            continue
        result.setdefault(key, []).append(int(index))
    return result


def _valid_kaggle_metadata_row(row: pd.Series) -> bool:
    return not any(
        _is_missing(row.get(column))
        for column in ("_game_date", "_team_id", "_opponent_team_id")
    )


def _reciprocal_scores(left: pd.Series, right: pd.Series) -> bool:
    return _numeric_equal(left.get("runs"), right.get("oppRuns")) and _numeric_equal(
        left.get("oppRuns"), right.get("runs")
    )


def parse_sbro_mlb_odds_xlsx(path: Path, season: int) -> pd.DataFrame:
    frame = pd.read_excel(path)
    rows: list[dict[str, Any]] = []
    clean = frame.dropna(subset=["Date", "VH", "Team"]).copy()
    clean["_source_row_id"] = clean.index.astype(int)
    clean = clean.reset_index(drop=True)
    for index in range(0, len(clean), 2):
        pair = clean.iloc[index : index + 2]
        if len(pair) != 2:
            continue
        away = pair[pair["VH"].astype(str).str.upper() == "V"]
        home = pair[pair["VH"].astype(str).str.upper() == "H"]
        first = pair.iloc[0]
        second = pair.iloc[1]
        pair_date = _parse_sbro_date(first.get("Date"), season)
        pair_teams = [normalize_team_id(first.get("Team")), normalize_team_id(second.get("Team"))]
        if pair_date is None or any(team is None for team in pair_teams):
            continue
        source_home_team_id = normalize_team_id(home.iloc[0].get("Team")) if len(home) == 1 else None
        source_away_team_id = normalize_team_id(away.iloc[0].get("Team")) if len(away) == 1 else None
        rotations = sorted(
            value
            for value in (_optional_int(first.get("Rot")), _optional_int(second.get("Rot")))
            if value is not None
        )
        rotation_key = "-".join(str(value) for value in rotations) or f"rows-{index}-{index + 1}"
        ordered_teams = sorted(str(team) for team in pair_teams if team is not None)
        source_event_key = (
            f"{pair_date.isoformat()}-{'-'.join(ordered_teams)}-rot-{rotation_key}"
        )
        for row_index, row in pair.iterrows():
            game_date = _parse_sbro_date(row.get("Date"), season)
            team_id = normalize_team_id(row.get("Team"))
            opponent_row = pair.iloc[1] if row_index == pair.index[0] else pair.iloc[0]
            opponent_team_id = normalize_team_id(opponent_row.get("Team"))
            if game_date is None or not team_id or not opponent_team_id:
                continue
            raw_role = str(row.get("VH")).upper()
            source_team_role = {"V": "away", "H": "home"}.get(raw_role, "neutral")
            common = {
                "source_id": "sbro_mlb_odds_archive",
                "source_file": str(path),
                "source_row_id": int(row.get("_source_row_id")),
                "source_event_key": source_event_key,
                "source_game_number": None,
                "source_team_role": source_team_role,
                "source_home_team_id": source_home_team_id,
                "source_away_team_id": source_away_team_id,
                "source_rotation_number": _optional_int(row.get("Rot")),
                "source_starting_pitcher": _optional_text(row.get("Pitcher")),
                "source_enrichment_method": "paired_rotation_rows",
                "game_date": game_date,
                "season": season,
                "team_id": team_id,
                "opponent_team_id": opponent_team_id,
                "actual_runs_for": _optional_float(row.get("Final")),
                "actual_runs_against": _optional_float(opponent_row.get("Final")),
                "actual_total_runs": _safe_sum(row.get("Final"), opponent_row.get("Final")),
                "source_game_key": _source_game_key(game_date, team_id, opponent_team_id),
            }
            rows.append(
                {
                    **common,
                    "market": "moneyline",
                    "selection_team_id": team_id,
                    "side": "team",
                    "line": None,
                    "open_price": _optional_int(row.get("Open")),
                    "close_price": _optional_int(row.get("Close")),
                    "unsupported_reason": None,
                }
            )
            rows.append(
                {
                    **common,
                    "market": "runline",
                    "selection_team_id": team_id,
                    "side": "team",
                    "line": _optional_float(_first_present(row, "RunLine", "Run Line")),
                    "open_price": None,
                    "close_price": _optional_int(row.get("Unnamed: 18")),
                    "unsupported_reason": None,
                }
            )
            total_side = "over" if source_team_role in {"away", "neutral"} and row_index == pair.index[0] else "under"
            if source_team_role == "away":
                total_side = "over"
            elif source_team_role == "home":
                total_side = "under"
            rows.append(
                {
                    **common,
                    "market": "total",
                    "selection_team_id": None,
                    "side": total_side,
                    "line": _optional_float(_first_present(row, "CloseOU", "Close OU")),
                    "open_price": _optional_int(row.get("Unnamed: 20")),
                    "close_price": _optional_int(row.get("Unnamed: 22")),
                    "unsupported_reason": None,
                }
            )
    return pd.DataFrame(rows, columns=SOURCE_ODDS_COLUMNS)


def normalize_team_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text or text == "NAN":
        return None
    return TEAM_ID_ALIASES.get(text, text)


def _load_historical_odds_frames(
    data_dir: Path,
    start_season: int,
    end_season: int,
) -> list[pd.DataFrame]:
    frames: list[pd.DataFrame] = []
    kaggle_root = data_dir / "historical" / "kaggle" / "mlb_vegas_odds"
    for path in sorted(kaggle_root.rglob("oddsDataMLB.csv")):
        parsed = parse_kaggle_mlb_vegas_odds_csv(path)
        if not parsed.empty:
            frames.append(parsed)

    sbro_root = data_dir / "historical" / "sportsbook_reviews_online" / "mlb_odds_archive"
    for path in sorted(sbro_root.rglob("mlb-odds-*.xlsx")):
        season = _season_from_sbro_filename(path)
        if season is None or not start_season <= season <= end_season:
            continue
        parsed = parse_sbro_mlb_odds_xlsx(path, season)
        if not parsed.empty:
            frames.append(parsed)
    return frames


def _walk_forward_predictions(mart: pd.DataFrame) -> pd.DataFrame:
    frame = mart.copy()
    frame["game_date"] = pd.to_datetime(frame["game_date"]).dt.date
    predictions: list[pd.DataFrame] = []
    for season in sorted(frame["season"].astype(int).unique()):
        train = frame[frame["season"].astype(int) < season]
        target = frame[frame["season"].astype(int) == season]
        if train.empty or target.empty:
            continue
        train_mask = frame.index.isin(train.index)
        moneyline_model, totals_model = _fit_models(frame, pd.Series(train_mask, index=frame.index))
        prediction = target[
            [
                "retrosheet_game_key",
                "game_date",
                "season",
                "home_team_id",
                "away_team_id",
                "home_score",
                "away_score",
                "label_home_win",
                "label_total_runs",
            ]
        ].copy()
        prediction["home_win_probability"] = moneyline_model.predict_proba(
            target[MART_FEATURE_COLUMNS]
        )[:, 1]
        prediction["expected_total_runs"] = np.maximum(
            totals_model.predict(target[MART_FEATURE_COLUMNS]),
            0.0,
        )
        prediction["total_runs_dispersion"] = DEFAULT_TOTAL_RUNS_DISPERSION
        prediction["prediction_mode"] = "walk_forward_hybrid_ensemble_prior_seasons"
        predictions.append(prediction)
    if not predictions:
        return pd.DataFrame()
    return pd.concat(predictions, ignore_index=True)


def _evaluate_priced_candidates(predictions: pd.DataFrame, odds: pd.DataFrame) -> pd.DataFrame:
    odds = odds.copy()
    odds["game_date"] = pd.to_datetime(odds["game_date"]).dt.date
    rows: list[dict[str, Any]] = []
    odds_lookup = _odds_lookup(odds)

    for _, prediction in predictions.iterrows():
        game_key = str(prediction["retrosheet_game_key"])
        game_odds = odds_lookup.get(game_key)
        if game_odds is None or game_odds.empty:
            continue
        rows.extend(_moneyline_candidate_rows(prediction, game_odds))
        rows.extend(_total_candidate_rows(prediction, game_odds))

    if not rows:
        return pd.DataFrame(columns=_priced_backtest_columns())
    frame = pd.DataFrame(rows)
    return frame.reindex(columns=_priced_backtest_columns())


def _moneyline_candidate_rows(prediction: pd.Series, game_odds: pd.DataFrame) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    home_odds = _best_source_row(
        game_odds[
            (game_odds["market"] == "moneyline")
            & (game_odds["selection_team_id"] == str(prediction["home_team_id"]))
        ]
    )
    away_odds = _best_source_row(
        game_odds[
            (game_odds["market"] == "moneyline")
            & (game_odds["selection_team_id"] == str(prediction["away_team_id"]))
        ]
    )
    consensus_home_probability = None
    if home_odds is not None and away_odds is not None:
        consensus_home_probability, _ = no_vig_probabilities(
            (int(home_odds["close_price"]), int(away_odds["close_price"]))
        )
    selections = [
        (
            str(prediction["home_team_id"]),
            float(prediction["home_win_probability"]),
            consensus_home_probability,
            "home",
        ),
        (
            str(prediction["away_team_id"]),
            1 - float(prediction["home_win_probability"]),
            1 - consensus_home_probability if consensus_home_probability is not None else None,
            "away",
        ),
    ]
    for team_id, raw_probability, market_probability, side in selections:
        odds = _best_source_row(
            game_odds[
                (game_odds["market"] == "moneyline")
                & (game_odds["selection_team_id"] == team_id)
            ]
        )
        if odds is None:
            continue
        outcome = int(prediction["label_home_win"]) if side == "home" else 1 - int(
            prediction["label_home_win"]
        )
        probability = _market_anchored_probability(
            raw_probability,
            market_probability,
            MONEYLINE_MODEL_WEIGHT,
        )
        rows.append(
            _candidate_row(
                prediction=prediction,
                odds=odds,
                market="moneyline",
                selection=f"{team_id} ML",
                model_probability=probability,
                raw_model_probability=raw_probability,
                market_consensus_probability=market_probability,
                push_probability=0.0,
                actual_outcome="win" if outcome else "loss",
            )
        )
    return rows


def _total_candidate_rows(prediction: pd.Series, game_odds: pd.DataFrame) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    totals = game_odds[game_odds["market"] == "total"]
    for (side, line), group in totals.groupby(["side", "line"], dropna=True):
        odds = _best_source_row(group)
        if odds is None:
            continue
        over_probability, under_probability, push_probability = total_outcome_probabilities(
            float(prediction["expected_total_runs"]),
            float(line),
            dispersion=float(
                prediction.get("total_runs_dispersion", DEFAULT_TOTAL_RUNS_DISPERSION)
            ),
        )
        raw_probability = over_probability if side == "over" else under_probability
        opposite_side = "under" if side == "over" else "over"
        opposite_odds = _best_source_row(
            totals[(totals["side"] == opposite_side) & (totals["line"] == line)]
        )
        market_probability = None
        if opposite_odds is not None:
            market_probability, _ = no_vig_probabilities(
                (int(odds["close_price"]), int(opposite_odds["close_price"]))
            )
        non_push_probability = 1 - push_probability
        conditional_probability = _market_anchored_probability(
            raw_probability / non_push_probability,
            market_probability,
            TOTALS_MODEL_WEIGHT,
        )
        probability = non_push_probability * conditional_probability
        actual_total = float(prediction["label_total_runs"])
        if actual_total == float(line):
            actual_outcome = "push"
        elif (side == "over" and actual_total > float(line)) or (
            side == "under" and actual_total < float(line)
        ):
            actual_outcome = "win"
        else:
            actual_outcome = "loss"
        rows.append(
            _candidate_row(
                prediction=prediction,
                odds=odds,
                market="total",
                selection=f"{str(side).title()} {float(line):g}",
                model_probability=probability,
                raw_model_probability=raw_probability,
                market_consensus_probability=market_probability,
                push_probability=push_probability,
                actual_outcome=actual_outcome,
            )
        )
    return rows


def _candidate_row(
    *,
    prediction: pd.Series,
    odds: pd.Series,
    market: str,
    selection: str,
    model_probability: float,
    raw_model_probability: float,
    market_consensus_probability: float | None,
    push_probability: float,
    actual_outcome: str,
) -> dict[str, Any]:
    close_price = int(odds["close_price"])
    threshold = minimum_edge_threshold(
        MarketType.SIDE if market == "moneyline" else MarketType.TOTAL
    )
    ev_pct = ev_percent_with_push(model_probability, push_probability, close_price)
    passes_threshold = ev_pct >= threshold
    profit_units = _profit_units(close_price, actual_outcome) if passes_threshold else 0.0
    open_ev_pct = (
        ev_percent_with_push(model_probability, push_probability, int(odds["open_price"]))
        if not pd.isna(odds.get("open_price"))
        else None
    )
    return {
        "retrosheet_game_key": prediction["retrosheet_game_key"],
        "game_date": prediction["game_date"],
        "season": int(prediction["season"]),
        "home_team_id": prediction["home_team_id"],
        "away_team_id": prediction["away_team_id"],
        "market": market,
        "selection": selection,
        "source_id": odds["source_id"],
        "source_file": odds["source_file"],
        "line": _none_if_nan(odds.get("line")),
        "open_price": _none_if_nan(odds.get("open_price")),
        "close_price": close_price,
        "model_probability": round(float(model_probability), 4),
        "raw_model_probability": round(float(raw_model_probability), 4),
        "market_consensus_probability": (
            round(float(market_consensus_probability), 4)
            if market_consensus_probability is not None
            else None
        ),
        "push_probability": round(float(push_probability), 4),
        "expected_total_runs": round(float(prediction["expected_total_runs"]), 4),
        "actual_total_runs": float(prediction["label_total_runs"]),
        "ev_pct": round(float(ev_pct), 4),
        "open_ev_pct": round(float(open_ev_pct), 4) if open_ev_pct is not None else None,
        "threshold_pct": threshold,
        "passes_threshold": bool(passes_threshold),
        "simulated": bool(passes_threshold),
        "actual_outcome": actual_outcome,
        "stake_units": 1.0 if passes_threshold else 0.0,
        "profit_units": round(float(profit_units), 4),
        "pass_reason": None if passes_threshold else "below_ev_threshold",
        "prediction_mode": prediction["prediction_mode"],
    }


def _build_backtest_metrics(
    evaluated: pd.DataFrame,
    odds: pd.DataFrame,
    predictions: pd.DataFrame,
) -> dict[str, Any]:
    selected = evaluated[evaluated["simulated"].astype(bool)] if not evaluated.empty else evaluated
    metrics = {
        "name": HISTORICAL_ODDS_BACKTEST_NAME,
        "model_version": MART_MODEL_VERSION,
        "historical_odds_identity_version": HISTORICAL_ODDS_IDENTITY_VERSION,
        "entry_price": "closing_price",
        "stake_units": 1.0,
        "markets_simulated": ["moneyline", "total"],
        "markets_ingested_not_simulated": ["runline"],
        "prediction_mode": "walk_forward_hybrid_ensemble_prior_seasons",
        "windows": {
            "all": _summary_metrics(selected),
            "validation": _summary_metrics(
                selected[
                    (pd.to_datetime(selected["game_date"]).dt.date >= DEFAULT_SPLIT["validation_start"])
                    & (
                        pd.to_datetime(selected["game_date"]).dt.date
                        <= DEFAULT_SPLIT["validation_end"]
                    )
                ]
                if not selected.empty
                else selected
            ),
            "holdout": _summary_metrics(
                selected[
                    (pd.to_datetime(selected["game_date"]).dt.date >= DEFAULT_SPLIT["holdout_start"])
                    & (pd.to_datetime(selected["game_date"]).dt.date <= DEFAULT_SPLIT["holdout_end"])
                ]
                if not selected.empty
                else selected
            ),
        },
        "by_market": {
            market: _summary_metrics(group)
            for market, group in selected.groupby("market")
        }
        if not selected.empty
        else {},
        "ev_buckets": _ev_bucket_metrics(selected),
        "ev_threshold_sensitivity": _ev_threshold_sensitivity(evaluated),
        "pass_counts": {
            "predicted_games": int(len(predictions)),
            "odds_rows": int(len(odds)),
            "evaluated_candidates": int(len(evaluated)),
            "selected_bets": int(len(selected)),
            "below_threshold": int((~evaluated["passes_threshold"].astype(bool)).sum())
            if not evaluated.empty
            else 0,
            "unsupported_runline_rows": int((odds["market"] == "runline").sum()),
        },
        "clv_style": {
            "true_clv_available": False,
            "reason": "closing price is the simulated entry price for this benchmark",
            "avg_open_to_close_ev_delta_pct": _avg_open_to_close_delta(selected),
        },
        "data_gaps": [ODDS_DATA_GAP_NOTE],
    }
    return metrics


def _summary_metrics(frame: pd.DataFrame) -> dict[str, float | int]:
    if frame.empty:
        return {
            "bets": 0,
            "wins": 0,
            "losses": 0,
            "pushes": 0,
            "hit_rate": 0.0,
            "profit_units": 0.0,
            "staked_units": 0.0,
            "roi_pct": 0.0,
            "avg_ev_pct": 0.0,
        }
    wins = int((frame["actual_outcome"] == "win").sum())
    losses = int((frame["actual_outcome"] == "loss").sum())
    pushes = int((frame["actual_outcome"] == "push").sum())
    settled = wins + losses
    staked = float(frame["stake_units"].sum())
    profit = float(frame["profit_units"].sum())
    return {
        "bets": int(len(frame)),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "hit_rate": round(wins / settled, 4) if settled else 0.0,
        "profit_units": round(profit, 4),
        "staked_units": round(staked, 4),
        "roi_pct": round((profit / staked) * 100, 4) if staked else 0.0,
        "avg_ev_pct": round(float(frame["ev_pct"].mean()), 4),
    }


def _ev_bucket_metrics(frame: pd.DataFrame) -> list[dict[str, Any]]:
    if frame.empty:
        return []
    working = frame.copy()
    working["ev_bucket"] = pd.cut(
        working["ev_pct"],
        bins=[-999, 0, 2, 5, 10, 999],
        labels=["<=0", "0-2", "2-5", "5-10", "10+"],
    )
    return [
        {"bucket": str(bucket), **_summary_metrics(group)}
        for bucket, group in working.groupby("ev_bucket", observed=True)
    ]


def _ev_threshold_sensitivity(frame: pd.DataFrame) -> list[dict[str, Any]]:
    if frame.empty:
        return []
    rows: list[dict[str, Any]] = []
    for threshold in [0, 1.5, 2, 3, 5, 7.5, 10, 15, 20, 25, 30, 40, 50]:
        subset = frame[frame["ev_pct"].astype(float) >= threshold].copy()
        if subset.empty:
            continue
        subset["stake_units"] = 1.0
        subset["profit_units"] = subset.apply(
            lambda row: _profit_units(int(row["close_price"]), str(row["actual_outcome"])),
            axis=1,
        )
        rows.append(
            {
                "threshold_pct": threshold,
                "all": _summary_metrics(subset),
                "by_market": {
                    market: _summary_metrics(group)
                    for market, group in subset.groupby("market")
                },
            }
        )
    return rows


def _stage_result(
    frame: pd.DataFrame,
    raw_table: str,
    staged_table: str,
    start_season: int,
    end_season: int,
    *,
    mapping_table: str,
    quarantine_table: str,
    audit_table: str,
    audit_metrics: dict[str, int],
) -> HistoricalOddsBuildResult:
    source_counts = frame["source_id"].value_counts().to_dict() if not frame.empty else {}
    market_counts = frame["market"].value_counts().to_dict() if not frame.empty else {}
    season_counts = frame["season"].value_counts().sort_index().to_dict() if not frame.empty else {}
    return HistoricalOddsBuildResult(
        raw_table=raw_table,
        staged_table=staged_table,
        rows=int(len(frame)),
        source_counts={str(key): int(value) for key, value in source_counts.items()},
        season_counts={int(key): int(value) for key, value in season_counts.items()},
        market_counts={str(key): int(value) for key, value in market_counts.items()},
        date_min=str(frame["game_date"].min()) if not frame.empty else None,
        date_max=str(frame["game_date"].max()) if not frame.empty else None,
        data_gaps=_coverage_gaps(frame, start_season, end_season),
        mapping_table=mapping_table,
        quarantine_table=quarantine_table,
        audit_table=audit_table,
        identity_version=HISTORICAL_ODDS_IDENTITY_VERSION,
        audit_metrics=audit_metrics,
    )


def _coverage_gaps(frame: pd.DataFrame, start_season: int, end_season: int) -> list[str]:
    seasons = set(frame["season"].astype(int).unique()) if not frame.empty else set()
    missing = [season for season in range(start_season, end_season + 1) if season not in seasons]
    gaps = []
    if missing:
        gaps.append("Missing historical odds seasons: " + ", ".join(str(season) for season in missing))
    if any(season >= 2022 for season in range(start_season, end_season + 1)):
        gaps.append(ODDS_DATA_GAP_NOTE)
    return gaps


def _odds_lookup(odds: pd.DataFrame) -> dict[str, pd.DataFrame]:
    if "retrosheet_game_key" not in odds.columns:
        raise ValueError(
            "Historical odds must be reconciled to retrosheet_game_key before backtesting"
        )
    lookup: dict[str, list[pd.Series]] = {}
    for _, row in odds.iterrows():
        if pd.isna(row["retrosheet_game_key"]):
            continue
        key = str(row["retrosheet_game_key"])
        lookup.setdefault(key, []).append(row)
    return {key: pd.DataFrame(rows) for key, rows in lookup.items()}


def _market_anchored_probability(
    model_probability: float,
    market_probability: float | None,
    model_weight: float,
) -> float:
    if market_probability is None:
        return model_probability
    return model_weight * model_probability + (1 - model_weight) * market_probability


def _best_source_row(frame: pd.DataFrame) -> pd.Series | None:
    if frame.empty:
        return None
    working = frame.copy()
    working["source_priority"] = working["source_id"].map(SOURCE_PRIORITY).fillna(99)
    working = working.sort_values(["source_priority", "source_row_id"])
    return working.iloc[0]


def _profit_units(american_odds: int, outcome: str) -> float:
    if outcome == "push":
        return 0.0
    if outcome == "loss":
        return -1.0
    return decimal_from_american(american_odds) - 1


def _avg_open_to_close_delta(frame: pd.DataFrame) -> float | None:
    if frame.empty or "open_ev_pct" not in frame:
        return None
    subset = frame.dropna(subset=["open_ev_pct"])
    if subset.empty:
        return None
    return round(float((subset["ev_pct"] - subset["open_ev_pct"]).mean()), 4)


def _priced_backtest_columns() -> list[str]:
    return [
        "retrosheet_game_key",
        "game_date",
        "season",
        "home_team_id",
        "away_team_id",
        "market",
        "selection",
        "source_id",
        "source_file",
        "line",
        "open_price",
        "close_price",
        "model_probability",
        "raw_model_probability",
        "market_consensus_probability",
        "push_probability",
        "expected_total_runs",
        "actual_total_runs",
        "ev_pct",
        "open_ev_pct",
        "threshold_pct",
        "passes_threshold",
        "simulated",
        "actual_outcome",
        "stake_units",
        "profit_units",
        "pass_reason",
        "prediction_mode",
    ]


def _empty_odds_frame() -> pd.DataFrame:
    return pd.DataFrame(columns=SOURCE_ODDS_COLUMNS)


def _preserve_identity_v1_table(conn: Any, table_name: str) -> None:
    tables = {str(row[0]) for row in conn.execute("SHOW TABLES").fetchall()}
    if table_name not in tables:
        return
    columns = {
        str(row[0])
        for row in conn.execute(f'DESCRIBE "{table_name}"').fetchall()
    }
    if "historical_odds_identity_version" in columns:
        return
    legacy_table = f"{table_name}_identity_v1"
    if legacy_table in tables:
        return
    conn.execute(
        f'CREATE TABLE "{legacy_table}" AS SELECT * FROM "{table_name}"'
    )


def _first_present(row: pd.Series, *columns: str) -> Any:
    for column in columns:
        value = row.get(column)
        if not _is_missing(value):
            return value
    return None


def _season_from_sbro_filename(path: Path) -> int | None:
    stem = path.stem
    try:
        return int(stem.rsplit("-", 1)[-1])
    except ValueError:
        return None


def _parse_date(value: Any) -> date | None:
    if value is None or pd.isna(value):
        return None
    return pd.to_datetime(value).date()


def _parse_sbro_date(value: Any, season: int) -> date | None:
    number = _optional_int(value)
    if number is None:
        return None
    month = number // 100
    day = number % 100
    return date(season, month, day)


def _source_game_key(game_date: date, team_id: str, opponent_team_id: str) -> str:
    left, right = sorted([team_id, opponent_team_id])
    return f"{game_date.isoformat()}-{left}-{right}"


def _safe_sum(left: Any, right: Any) -> float | None:
    left_value = _optional_float(left)
    right_value = _optional_float(right)
    if left_value is None or right_value is None:
        return None
    return left_value + right_value


def _optional_float(value: Any) -> float | None:
    if value in (None, "") or pd.isna(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_int(value: Any) -> int | None:
    if value in (None, "") or pd.isna(value):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _optional_text(value: Any) -> str | None:
    if _is_missing(value):
        return None
    text = str(value).strip()
    return text or None


def _numeric_equal(left: Any, right: Any) -> bool:
    if _is_missing(left) or _is_missing(right):
        return False
    try:
        return abs(float(left) - float(right)) < 1e-9
    except (TypeError, ValueError):
        return False


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _none_if_nan(value: Any) -> Any:
    if value is None or pd.isna(value):
        return None
    return value


SOURCE_PRIORITY = {
    "kaggle_mlb_vegas_odds": 1,
    "sbro_mlb_odds_archive": 2,
}


TEAM_ID_ALIASES = {
    "ANA": "ANA",
    "ARI": "ARI",
    "ARZ": "ARI",
    "ATL": "ATL",
    "BAL": "BAL",
    "BOS": "BOS",
    "BRS": "BOS",
    "CHC": "CHN",
    "CUB": "CHN",
    "CHN": "CHN",
    "CHW": "CHA",
    "CWS": "CHA",
    "CHA": "CHA",
    "CIN": "CIN",
    "CLE": "CLE",
    "CLV": "CLE",
    "COL": "COL",
    "DET": "DET",
    "HOU": "HOU",
    "KC": "KCA",
    "KAN": "KCA",
    "KCR": "KCA",
    "KCA": "KCA",
    "LAA": "ANA",
    "LAD": "LAN",
    "LAN": "LAN",
    "LOS": "LAN",
    "MIA": "MIA",
    "MIL": "MIL",
    "MIN": "MIN",
    "NYM": "NYN",
    "NYN": "NYN",
    "NYY": "NYA",
    "NYA": "NYA",
    "OAK": "OAK",
    "ATH": "ATH",
    "PHI": "PHI",
    "PIT": "PIT",
    "SD": "SDN",
    "SDP": "SDN",
    "SDN": "SDN",
    "SDG": "SDN",
    "SEA": "SEA",
    "SF": "SFN",
    "SFG": "SFN",
    "SFN": "SFN",
    "SFO": "SFN",
    "STL": "SLN",
    "SLN": "SLN",
    "TB": "TBA",
    "TBR": "TBA",
    "TBA": "TBA",
    "TAM": "TBA",
    "TEX": "TEX",
    "TOR": "TOR",
    "WAS": "WAS",
    "WSH": "WAS",
}
