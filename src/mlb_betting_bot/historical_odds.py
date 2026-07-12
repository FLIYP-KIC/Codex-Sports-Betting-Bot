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

STAGED_ODDS_COLUMNS = [
    "source_id",
    "source_file",
    "source_row_id",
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
) -> HistoricalOddsBuildResult:
    frames = _load_historical_odds_frames(data_dir, start_season, end_season)
    if not frames:
        raise ValueError(
            "No historical odds files found. Ingest kaggle_mlb_vegas_odds and/or "
            "sbro_mlb_odds_archive first."
        )

    raw_frame = pd.concat(frames, ignore_index=True)
    raw_frame = raw_frame.reindex(columns=STAGED_ODDS_COLUMNS)
    raw_frame["game_date"] = pd.to_datetime(raw_frame["game_date"]).dt.date
    raw_frame["season"] = raw_frame["season"].astype(int)

    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    import duckdb

    with duckdb.connect(str(duckdb_path)) as conn:
        conn.register("historical_odds_import_frame", raw_frame)
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{raw_table}" AS
            SELECT * FROM historical_odds_import_frame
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
            """
        )
        frame = conn.execute(f'SELECT * FROM "{staged_table}"').df()

    return _stage_result(frame, raw_table, staged_table, start_season, end_season)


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
        common = {
            "source_id": "kaggle_mlb_vegas_odds",
            "source_file": str(path),
            "source_row_id": int(source_row_id),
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
                "unsupported_reason": "unsupported_model_target",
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
    return pd.DataFrame(rows, columns=STAGED_ODDS_COLUMNS)


def parse_sbro_mlb_odds_xlsx(path: Path, season: int) -> pd.DataFrame:
    frame = pd.read_excel(path)
    rows: list[dict[str, Any]] = []
    clean = frame.dropna(subset=["Date", "VH", "Team"]).reset_index(drop=True)
    for index in range(0, len(clean), 2):
        pair = clean.iloc[index : index + 2]
        if len(pair) != 2:
            continue
        away = pair[pair["VH"].astype(str).str.upper() == "V"]
        home = pair[pair["VH"].astype(str).str.upper() == "H"]
        if away.empty or home.empty:
            continue
        for row_index, row in pair.iterrows():
            game_date = _parse_sbro_date(row.get("Date"), season)
            team_id = normalize_team_id(row.get("Team"))
            opponent_row = home.iloc[0] if str(row.get("VH")).upper() == "V" else away.iloc[0]
            opponent_team_id = normalize_team_id(opponent_row.get("Team"))
            if game_date is None or not team_id or not opponent_team_id:
                continue
            common = {
                "source_id": "sbro_mlb_odds_archive",
                "source_file": str(path),
                "source_row_id": int(row_index),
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
                    "line": _optional_float(row.get("RunLine")),
                    "open_price": None,
                    "close_price": _optional_int(row.get("Unnamed: 18")),
                    "unsupported_reason": "unsupported_model_target",
                }
            )
            total_side = "over" if str(row.get("VH")).upper() == "V" else "under"
            rows.append(
                {
                    **common,
                    "market": "total",
                    "selection_team_id": None,
                    "side": total_side,
                    "line": _optional_float(row.get("CloseOU")),
                    "open_price": _optional_int(row.get("Unnamed: 20")),
                    "close_price": _optional_int(row.get("Unnamed: 22")),
                    "unsupported_reason": None,
                }
            )
    return pd.DataFrame(rows, columns=STAGED_ODDS_COLUMNS)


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
        game_key = _game_lookup_key(
            prediction["game_date"],
            str(prediction["home_team_id"]),
            str(prediction["away_team_id"]),
        )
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


def _odds_lookup(odds: pd.DataFrame) -> dict[tuple[date, str, str], pd.DataFrame]:
    lookup: dict[tuple[date, str, str], list[pd.Series]] = {}
    for _, row in odds.iterrows():
        key = _game_lookup_key(row["game_date"], str(row["team_id"]), str(row["opponent_team_id"]))
        lookup.setdefault(key, []).append(row)
    return {key: pd.DataFrame(rows) for key, rows in lookup.items()}


def _game_lookup_key(game_date: date, first_team: str, second_team: str) -> tuple[date, str, str]:
    left, right = sorted([first_team, second_team])
    return game_date, left, right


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
    return pd.DataFrame(columns=STAGED_ODDS_COLUMNS)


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
    "KCR": "KCA",
    "KCA": "KCA",
    "LAA": "ANA",
    "LAD": "LAN",
    "LAN": "LAN",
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
    "SEA": "SEA",
    "SF": "SFN",
    "SFG": "SFN",
    "SFN": "SFN",
    "STL": "SLN",
    "SLN": "SLN",
    "TB": "TBA",
    "TBR": "TBA",
    "TBA": "TBA",
    "TEX": "TEX",
    "TOR": "TOR",
    "WAS": "WAS",
    "WSH": "WAS",
}
