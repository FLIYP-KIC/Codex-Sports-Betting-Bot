from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from mlb_betting_bot.ev import (
    decimal_from_american,
    ev_percent,
    no_vig_probabilities,
)
from mlb_betting_bot.markets import MarketType, minimum_edge_threshold


STANDARD_RUNLINE = 1.5
RUNLINE_BOOTSTRAP_SEED = 20260818
RUNLINE_BOOTSTRAP_SAMPLES = 2000
RUNLINE_PROBABILITY_COLUMNS = (
    "probability_away_2_plus",
    "probability_one_run_game",
    "probability_home_2_plus",
)


@dataclass(frozen=True)
class PricedRunlineBacktest:
    evaluated: pd.DataFrame
    metrics: dict[str, Any]


def evaluate_priced_runline_shadow(
    predictions: pd.DataFrame,
    odds: pd.DataFrame,
    *,
    threshold_pct: float | None = None,
    bootstrap_samples: int = RUNLINE_BOOTSTRAP_SAMPLES,
    bootstrap_seed: int = RUNLINE_BOOTSTRAP_SEED,
) -> PricedRunlineBacktest:
    """Evaluate one best model-only standard run-line side per canonical game."""
    threshold = (
        minimum_edge_threshold(MarketType.RUNLINE)
        if threshold_pct is None
        else float(threshold_pct)
    )
    _validate_predictions(predictions)
    _validate_odds(odds)
    if bootstrap_samples <= 0:
        raise ValueError("Run-line bootstrap samples must be positive")

    prediction_rows = predictions.copy()
    prediction_rows["game_date"] = pd.to_datetime(prediction_rows["game_date"]).dt.date
    if prediction_rows["retrosheet_game_key"].duplicated().any():
        raise ValueError("Run-line priced predictions contain duplicate canonical game keys")
    prediction_lookup = prediction_rows.set_index("retrosheet_game_key", drop=False)

    working_odds = odds.copy()
    working_odds["game_date"] = pd.to_datetime(working_odds["game_date"]).dt.date
    working_odds["line"] = pd.to_numeric(working_odds["line"], errors="coerce")
    runline_rows = working_odds[
        (working_odds["market"].astype(str).str.lower() == "runline")
        & (working_odds["mapping_status"] == "matched")
        & (working_odds["historical_odds_identity_version"].astype(int) == 2)
    ].copy()
    working_odds = working_odds[
        (working_odds["market"].astype(str).str.lower() == "runline")
        & (working_odds["mapping_status"] == "matched")
        & (working_odds["historical_odds_identity_version"].astype(int) == 2)
        & np.isclose(working_odds["line"].abs(), STANDARD_RUNLINE)
    ].copy()

    candidate_rows: list[dict[str, Any]] = []
    pair_audit = {
        "source_events_seen": 0,
        "exact_complementary_pairs": 0,
        "rejected_not_two_sided": 0,
        "rejected_team_mismatch": 0,
        "rejected_noncomplementary_lines": 0,
        "rejected_invalid_price": 0,
        "rejected_date_mismatch": 0,
        "alternate_or_invalid_line_rows": int(
            (~np.isclose(runline_rows["line"].abs(), STANDARD_RUNLINE)).sum()
        ),
        "events_without_prediction": 0,
    }
    event_columns = ["source_id", "source_file", "source_event_key"]
    for (_source_id, _source_file, _source_event_key), event in working_odds.groupby(
        event_columns,
        sort=False,
        dropna=False,
    ):
        pair_audit["source_events_seen"] += 1
        event = event.drop_duplicates(
            subset=["retrosheet_game_key", "selection_team_id", "line", "close_price"]
        )
        if len(event) != 2 or event["selection_team_id"].nunique() != 2:
            pair_audit["rejected_not_two_sided"] += 1
            continue
        game_keys = event["retrosheet_game_key"].dropna().astype(str).unique()
        if len(game_keys) != 1 or game_keys[0] not in prediction_lookup.index:
            pair_audit["events_without_prediction"] += 1
            continue
        prediction = prediction_lookup.loc[game_keys[0]]
        event_dates = event["game_date"].dropna().unique()
        if len(event_dates) != 1 or event_dates[0] != prediction["game_date"]:
            pair_audit["rejected_date_mismatch"] += 1
            continue
        expected_teams = {
            str(prediction["home_team_id"]),
            str(prediction["away_team_id"]),
        }
        if set(event["selection_team_id"].astype(str)) != expected_teams:
            pair_audit["rejected_team_mismatch"] += 1
            continue
        lines = sorted(event["line"].astype(float).tolist())
        if not np.allclose(lines, [-STANDARD_RUNLINE, STANDARD_RUNLINE]):
            pair_audit["rejected_noncomplementary_lines"] += 1
            continue
        prices = pd.to_numeric(event["close_price"], errors="coerce")
        if prices.isna().any() or (prices.abs() < 100).any() or (prices.abs() > 500).any():
            pair_audit["rejected_invalid_price"] += 1
            continue

        pair_audit["exact_complementary_pairs"] += 1
        ordered_pair = event.sort_values(["selection_team_id", "line"]).iloc[:2]
        first_row = ordered_pair.iloc[0]
        second_row = ordered_pair.iloc[1]
        first_market_probability, second_market_probability = no_vig_probabilities(
            (int(first_row["close_price"]), int(second_row["close_price"]))
        )
        for odds_row, market_probability in (
            (first_row, first_market_probability),
            (second_row, second_market_probability),
        ):
            candidate_rows.append(
                _candidate_row(
                    prediction,
                    odds_row,
                    market_probability=market_probability,
                    threshold_pct=threshold,
                )
            )

    candidates = pd.DataFrame(candidate_rows, columns=_candidate_columns())
    evaluated = _best_candidate_per_game(candidates)
    metrics = _backtest_metrics(
        prediction_rows,
        evaluated,
        pair_audit=pair_audit,
        threshold_pct=threshold,
        bootstrap_samples=bootstrap_samples,
        bootstrap_seed=bootstrap_seed,
    )
    return PricedRunlineBacktest(evaluated=evaluated, metrics=metrics)


def game_date_block_bootstrap_interval(
    selected: pd.DataFrame,
    *,
    samples: int = RUNLINE_BOOTSTRAP_SAMPLES,
    seed: int = RUNLINE_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    if samples <= 0:
        raise ValueError("Run-line bootstrap samples must be positive")
    if selected.empty:
        return {
            "method": "game_date_block_bootstrap",
            "confidence_level": 0.95,
            "samples": int(samples),
            "seed": int(seed),
            "game_date_blocks": 0,
            "roi_pct_low": None,
            "roi_pct_high": None,
        }
    daily = (
        selected.groupby("game_date", sort=True)
        .agg(profit_units=("profit_units", "sum"), stake_units=("stake_units", "sum"))
        .reset_index(drop=True)
    )
    profits = daily["profit_units"].to_numpy(dtype=float)
    stakes = daily["stake_units"].to_numpy(dtype=float)
    rng = np.random.default_rng(seed)
    values = np.empty(samples, dtype=float)
    for sample_index in range(samples):
        indexes = rng.integers(0, len(daily), size=len(daily))
        sampled_stake = float(stakes[indexes].sum())
        values[sample_index] = (
            float(profits[indexes].sum()) / sampled_stake * 100 if sampled_stake > 0 else 0.0
        )
    low, high = np.quantile(values, [0.025, 0.975])
    return {
        "method": "game_date_block_bootstrap",
        "confidence_level": 0.95,
        "samples": int(samples),
        "seed": int(seed),
        "game_date_blocks": int(len(daily)),
        "roi_pct_low": round(float(low), 4),
        "roi_pct_high": round(float(high), 4),
    }


def _candidate_row(
    prediction: pd.Series,
    odds: pd.Series,
    *,
    market_probability: float,
    threshold_pct: float,
) -> dict[str, Any]:
    team_id = str(odds["selection_team_id"])
    home_team_id = str(prediction["home_team_id"])
    away_team_id = str(prediction["away_team_id"])
    line = float(odds["line"])
    probabilities = prediction[list(RUNLINE_PROBABILITY_COLUMNS)].to_numpy(dtype=float)
    if team_id == home_team_id and line == -STANDARD_RUNLINE:
        model_probability = float(probabilities[2])
        selection_role = "home"
    elif team_id == home_team_id and line == STANDARD_RUNLINE:
        model_probability = 1 - float(probabilities[0])
        selection_role = "home"
    elif team_id == away_team_id and line == -STANDARD_RUNLINE:
        model_probability = float(probabilities[0])
        selection_role = "away"
    elif team_id == away_team_id and line == STANDARD_RUNLINE:
        model_probability = 1 - float(probabilities[2])
        selection_role = "away"
    else:
        raise ValueError("Exact run-line pair contains an invalid team/line combination")

    price = int(odds["close_price"])
    ev_pct = ev_percent(model_probability, price)
    outcome = _settle_selection(
        selection_role,
        line,
        home_score=int(prediction["home_score"]),
        away_score=int(prediction["away_score"]),
    )
    return {
        "retrosheet_game_key": str(prediction["retrosheet_game_key"]),
        "game_date": prediction["game_date"],
        "season": int(prediction["season"]),
        "split": str(prediction["split"]),
        "home_team_id": home_team_id,
        "away_team_id": away_team_id,
        "selection_team_id": team_id,
        "selection_role": selection_role,
        "line": line,
        "close_price": price,
        "source_id": str(odds["source_id"]),
        "source_file": str(odds["source_file"]),
        "source_event_key": str(odds["source_event_key"]),
        "model_probability": round(model_probability, 8),
        "market_no_vig_probability": round(float(market_probability), 8),
        "decision_probability_source": "model_only",
        "ev_pct": round(float(ev_pct), 6),
        "threshold_pct": float(threshold_pct),
        "passes_threshold": bool(ev_pct >= threshold_pct),
        "actual_outcome": outcome,
    }


def _best_candidate_per_game(candidates: pd.DataFrame) -> pd.DataFrame:
    if candidates.empty:
        return pd.DataFrame(columns=_evaluated_columns())
    ordered = candidates.sort_values(
        [
            "retrosheet_game_key",
            "ev_pct",
            "close_price",
            "source_id",
            "source_file",
            "source_event_key",
            "selection_team_id",
            "line",
        ],
        ascending=[True, False, False, True, True, True, True, True],
        kind="stable",
    )
    evaluated = ordered.groupby("retrosheet_game_key", sort=False).head(1).copy()
    evaluated["simulated"] = evaluated["passes_threshold"].astype(bool)
    evaluated["stake_units"] = evaluated["simulated"].astype(float)
    evaluated["profit_units"] = evaluated.apply(_profit_units, axis=1)
    return (
        evaluated.reindex(columns=_evaluated_columns())
        .sort_values(["game_date", "retrosheet_game_key"])
        .reset_index(drop=True)
    )


def _backtest_metrics(
    predictions: pd.DataFrame,
    evaluated: pd.DataFrame,
    *,
    pair_audit: dict[str, int],
    threshold_pct: float,
    bootstrap_samples: int,
    bootstrap_seed: int,
) -> dict[str, Any]:
    windows: dict[str, Any] = {}
    split_names = list(dict.fromkeys(predictions["split"].astype(str).tolist()))
    for split in split_names:
        prediction_count = int((predictions["split"].astype(str) == split).sum())
        subset = evaluated[evaluated["split"] == split] if not evaluated.empty else evaluated
        windows[split] = _summary(
            subset,
            prediction_games=prediction_count,
            bootstrap_samples=bootstrap_samples,
            bootstrap_seed=bootstrap_seed,
        )
    selected = evaluated[evaluated["simulated"].astype(bool)] if not evaluated.empty else evaluated
    return {
        "status": "available",
        "market": "full_game_runline_standard_1_5",
        "mode": "model_only_shadow",
        "wagering_enabled": False,
        "simulated_flat_stake_units": 1.0,
        "yield_definition": "net_profit_units_divided_by_staked_units",
        "roi_definition": "net_profit_units_divided_by_staked_units",
        "selection_rule": "highest_model_ev_per_canonical_game_then_minimum_edge",
        "minimum_edge_threshold_pct": float(threshold_pct),
        "probability_source": "leakage_safe_model_only",
        "pair_audit": pair_audit,
        "all": _summary(
            evaluated,
            prediction_games=int(len(predictions)),
            bootstrap_samples=bootstrap_samples,
            bootstrap_seed=bootstrap_seed,
        ),
        "windows": windows,
        "selected_sides": int(len(selected)),
        "market_blend": {
            "enabled": False,
            "decision_probability_source": "model_only",
            "timestamp_aligned_rows": 0,
            "beats_model_only": None,
            "beats_market_only": None,
            "reason": (
                "Historical closing rows have no prediction-aligned snapshot timestamp; "
                "a blend cannot be promoted until it beats both standalone baselines."
            ),
        },
    }


def _summary(
    evaluated: pd.DataFrame,
    *,
    prediction_games: int,
    bootstrap_samples: int,
    bootstrap_seed: int,
) -> dict[str, Any]:
    selected = evaluated[evaluated["simulated"].astype(bool)] if not evaluated.empty else evaluated
    wins = int((selected["actual_outcome"] == "win").sum()) if not selected.empty else 0
    losses = int((selected["actual_outcome"] == "loss").sum()) if not selected.empty else 0
    stake = float(selected["stake_units"].sum()) if not selected.empty else 0.0
    profit = float(selected["profit_units"].sum()) if not selected.empty else 0.0
    roi = profit / stake * 100 if stake else 0.0
    return {
        "prediction_games": int(prediction_games),
        "priced_games": int(len(evaluated)),
        "closing_line_coverage_pct": round(
            len(evaluated) / prediction_games * 100,
            4,
        )
        if prediction_games
        else 0.0,
        "selected_bets": int(len(selected)),
        "wins": wins,
        "losses": losses,
        "hit_rate": round(wins / (wins + losses), 4) if wins + losses else 0.0,
        "selection_rate_pct": round(len(selected) / len(evaluated) * 100, 4)
        if len(evaluated)
        else 0.0,
        "staked_units": round(stake, 4),
        "profit_units": round(profit, 4),
        "yield_pct": round(roi, 4),
        "roi_pct": round(roi, 4),
        "max_drawdown_units": _max_daily_drawdown(selected),
        "roi_pct_95_interval": game_date_block_bootstrap_interval(
            selected,
            samples=bootstrap_samples,
            seed=bootstrap_seed,
        ),
    }


def _max_daily_drawdown(selected: pd.DataFrame) -> float:
    if selected.empty:
        return 0.0
    daily_profit = selected.groupby("game_date", sort=True)["profit_units"].sum()
    cumulative = daily_profit.cumsum().to_numpy(dtype=float)
    peaks = np.maximum.accumulate(np.concatenate([[0.0], cumulative]))
    drawdowns = peaks[1:] - cumulative
    return round(float(np.max(drawdowns, initial=0.0)), 4)


def _settle_selection(
    selection_role: str,
    line: float,
    *,
    home_score: int,
    away_score: int,
) -> str:
    margin = home_score - away_score if selection_role == "home" else away_score - home_score
    return "win" if margin + line > 0 else "loss"


def _profit_units(row: pd.Series) -> float:
    if not bool(row["simulated"]):
        return 0.0
    if row["actual_outcome"] == "loss":
        return -1.0
    return round(decimal_from_american(int(row["close_price"])) - 1, 6)


def _validate_predictions(predictions: pd.DataFrame) -> None:
    required = {
        "retrosheet_game_key",
        "game_date",
        "season",
        "split",
        "home_team_id",
        "away_team_id",
        "home_score",
        "away_score",
        *RUNLINE_PROBABILITY_COLUMNS,
    }
    missing = sorted(required - set(predictions.columns))
    if missing:
        raise ValueError("Run-line priced predictions are missing: " + ", ".join(missing))
    probabilities = predictions[list(RUNLINE_PROBABILITY_COLUMNS)].to_numpy(dtype=float)
    if not np.isfinite(probabilities).all() or (probabilities < 0).any():
        raise ValueError("Run-line priced predictions contain invalid probabilities")
    if not np.allclose(probabilities.sum(axis=1), 1.0, atol=1e-6):
        raise ValueError("Run-line priced prediction probabilities must sum to one")
    home_scores = pd.to_numeric(predictions["home_score"], errors="coerce")
    away_scores = pd.to_numeric(predictions["away_score"], errors="coerce")
    if home_scores.isna().any() or away_scores.isna().any():
        raise ValueError("Run-line priced predictions require completed final scores")
    if (home_scores == away_scores).any():
        raise ValueError("Run-line priced predictions cannot contain tied final scores")


def _validate_odds(odds: pd.DataFrame) -> None:
    required = {
        "source_id",
        "source_file",
        "source_event_key",
        "game_date",
        "retrosheet_game_key",
        "mapping_status",
        "historical_odds_identity_version",
        "market",
        "selection_team_id",
        "line",
        "close_price",
    }
    missing = sorted(required - set(odds.columns))
    if missing:
        raise ValueError("Identity-v2 run-line odds are missing: " + ", ".join(missing))
    versions_numeric = pd.to_numeric(odds["historical_odds_identity_version"], errors="coerce")
    versions = set(versions_numeric.dropna().astype(int).unique())
    if versions_numeric.isna().any():
        raise ValueError("Run-line priced backtest contains a missing identity version")
    if versions != {2}:
        raise ValueError(f"Run-line priced backtest requires identity version 2, found {versions}")
    identity_columns = [
        "source_id",
        "source_file",
        "source_event_key",
        "retrosheet_game_key",
    ]
    if odds[identity_columns].isna().any().any():
        raise ValueError("Run-line priced backtest contains incomplete event identities")


def _candidate_columns() -> list[str]:
    return [
        "retrosheet_game_key",
        "game_date",
        "season",
        "split",
        "home_team_id",
        "away_team_id",
        "selection_team_id",
        "selection_role",
        "line",
        "close_price",
        "source_id",
        "source_file",
        "source_event_key",
        "model_probability",
        "market_no_vig_probability",
        "decision_probability_source",
        "ev_pct",
        "threshold_pct",
        "passes_threshold",
        "actual_outcome",
    ]


def _evaluated_columns() -> list[str]:
    return [
        *_candidate_columns(),
        "simulated",
        "stake_units",
        "profit_units",
    ]
