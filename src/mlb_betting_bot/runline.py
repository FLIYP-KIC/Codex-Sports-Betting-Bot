from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from mlb_betting_bot.ev import decimal_from_american


@dataclass(frozen=True)
class RunlineBacktestResult:
    artifact_dir: Path
    summary_artifact: Path
    metrics: dict[str, Any]


def settle_runline(
    *,
    side: str,
    line: float,
    home_score: int,
    away_score: int,
) -> str:
    margin = home_score - away_score if side == "home" else away_score - home_score
    adjusted = margin + float(line)
    if adjusted > 0:
        return "win"
    if adjusted < 0:
        return "loss"
    return "push"


def runline_profit_units(american_odds: int, result: str, stake_units: float = 1.0) -> float:
    if result == "push":
        return 0.0
    if result == "loss":
        return -float(stake_units)
    return round((decimal_from_american(american_odds) - 1) * float(stake_units), 4)


def build_runline_backtest_diagnostics(
    duckdb_path: Path,
    *,
    odds_table: str = "stg_mlb_historical_odds",
    artifact_root: Path = Path("data/artifacts/backtests"),
) -> RunlineBacktestResult:
    import duckdb

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        odds = conn.execute(
            f"""
            SELECT game_date, season, team_id, opponent_team_id, side, line,
                   close_price, actual_runs_for, actual_runs_against, source_id
            FROM "{odds_table}"
            WHERE market = 'runline'
              AND close_price IS NOT NULL
              AND line IS NOT NULL
            ORDER BY game_date
            """
        ).df()

    if odds.empty:
        metrics = {
            "market": "runline",
            "rows": 0,
            "model_enabled": False,
            "reason": "No staged runline odds rows were available.",
        }
    else:
        evaluated = odds.copy()
        evaluated["result"] = evaluated.apply(_settle_row, axis=1)
        evaluated["profit_units"] = evaluated.apply(
            lambda row: runline_profit_units(int(row["close_price"]), str(row["result"])),
            axis=1,
        )
        metrics = {
            "market": "runline",
            "rows": int(len(evaluated)),
            "model_enabled": False,
            "reason": "Coverage diagnostic only; runline needs a dedicated run-margin model before card use.",
            "by_source": {
                str(source): _summary(group)
                for source, group in evaluated.groupby("source_id")
            },
            "all": _summary(evaluated),
        }

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    artifact_dir = artifact_root / "runline_diagnostics" / timestamp
    artifact_dir.mkdir(parents=True, exist_ok=True)
    summary_artifact = artifact_dir / "summary.json"
    summary_artifact.write_text(json.dumps(metrics, indent=2, sort_keys=True))
    return RunlineBacktestResult(artifact_dir=artifact_dir, summary_artifact=summary_artifact, metrics=metrics)


def _settle_row(row: pd.Series) -> str:
    runs_for = float(row["actual_runs_for"])
    runs_against = float(row["actual_runs_against"])
    adjusted = (runs_for - runs_against) + float(row["line"])
    if adjusted > 0:
        return "win"
    if adjusted < 0:
        return "loss"
    return "push"


def _summary(frame: pd.DataFrame) -> dict[str, Any]:
    wins = int((frame["result"] == "win").sum())
    losses = int((frame["result"] == "loss").sum())
    pushes = int((frame["result"] == "push").sum())
    stake = float(len(frame))
    profit = float(frame["profit_units"].sum())
    settled = wins + losses
    return {
        "bets": int(len(frame)),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "hit_rate": round(wins / settled, 4) if settled else 0.0,
        "profit_units": round(profit, 4),
        "staked_units": round(stake, 4),
        "roi_pct": round((profit / stake) * 100, 4) if stake else 0.0,
    }
