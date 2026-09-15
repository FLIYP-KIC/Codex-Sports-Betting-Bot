from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from mlb_betting_bot.markets import MarketType, minimum_edge_threshold


DEFAULT_POLICY_VERSION = "0.3.0-market-anchored-gate"
DEFAULT_TRACKED_THRESHOLDS = {"moneyline": 5.0, "total": 7.5, "runline": 999.0}
DEFAULT_WATCHLIST_THRESHOLDS = {
    "moneyline": minimum_edge_threshold(MarketType.SIDE),
    "total": minimum_edge_threshold(MarketType.TOTAL),
    "runline": minimum_edge_threshold(MarketType.RUNLINE),
}
DEFAULT_MIN_SAMPLE = 100
DEFAULT_MAX_ODDS_AGE_MINUTES = 120
DEFAULT_MIN_TRACKED_AMERICAN_ODDS = -200
DEFAULT_MAX_TRACKED_AMERICAN_ODDS = 125


@dataclass(frozen=True)
class EVPolicy:
    version: str
    tracked_thresholds: dict[str, float]
    watchlist_thresholds: dict[str, float]
    min_sample: int = DEFAULT_MIN_SAMPLE
    max_odds_age_minutes: int = DEFAULT_MAX_ODDS_AGE_MINUTES
    min_tracked_american_odds: int = DEFAULT_MIN_TRACKED_AMERICAN_ODDS
    max_tracked_american_odds: int = DEFAULT_MAX_TRACKED_AMERICAN_ODDS
    source: str = "default"

    def threshold_for(self, market: str) -> float:
        normalized = _normalize_market(market)
        return float(
            self.tracked_thresholds.get(
                normalized,
                DEFAULT_TRACKED_THRESHOLDS.get(normalized, 999.0),
            )
        )

    def watchlist_for(self, market: str) -> float:
        normalized = _normalize_market(market)
        return float(
            self.watchlist_thresholds.get(
                normalized,
                DEFAULT_WATCHLIST_THRESHOLDS.get(normalized, 999.0),
            )
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "tracked_thresholds": self.tracked_thresholds,
            "watchlist_thresholds": self.watchlist_thresholds,
            "min_sample": self.min_sample,
            "max_odds_age_minutes": self.max_odds_age_minutes,
            "min_tracked_american_odds": self.min_tracked_american_odds,
            "max_tracked_american_odds": self.max_tracked_american_odds,
            "source": self.source,
        }


def default_ev_policy() -> EVPolicy:
    return EVPolicy(
        version=DEFAULT_POLICY_VERSION,
        tracked_thresholds=dict(DEFAULT_TRACKED_THRESHOLDS),
        watchlist_thresholds=dict(DEFAULT_WATCHLIST_THRESHOLDS),
        source="market_anchored_walk_forward_validation",
    )


def ev_policy_from_store_row(row: dict[str, Any] | None) -> EVPolicy:
    if not row:
        return default_ev_policy()
    thresholds = row.get("thresholds") if isinstance(row.get("thresholds"), dict) else {}
    config = row.get("config") if isinstance(row.get("config"), dict) else {}
    tracked = {
        **DEFAULT_TRACKED_THRESHOLDS,
        **dict(thresholds.get("tracked_thresholds") or thresholds),
    }
    watchlist = {
        **DEFAULT_WATCHLIST_THRESHOLDS,
        **dict(thresholds.get("watchlist_thresholds") or {}),
    }
    return EVPolicy(
        version=str(row.get("policy_version") or DEFAULT_POLICY_VERSION),
        tracked_thresholds={str(key): float(value) for key, value in tracked.items()},
        watchlist_thresholds={str(key): float(value) for key, value in watchlist.items()},
        min_sample=int(config.get("min_sample") or DEFAULT_MIN_SAMPLE),
        max_odds_age_minutes=int(
            config.get("max_odds_age_minutes") or DEFAULT_MAX_ODDS_AGE_MINUTES
        ),
        min_tracked_american_odds=int(
            config.get("min_tracked_american_odds")
            or DEFAULT_MIN_TRACKED_AMERICAN_ODDS
        ),
        max_tracked_american_odds=int(
            config.get("max_tracked_american_odds")
            or DEFAULT_MAX_TRACKED_AMERICAN_ODDS
        ),
        source=str(config.get("source") or "postgres"),
    )


def ev_policy_from_backtest_metrics(
    metrics: dict[str, Any],
    *,
    min_roi_pct: float = 0.0,
    min_bets: int = DEFAULT_MIN_SAMPLE,
    fallback: EVPolicy | None = None,
) -> EVPolicy:
    base = fallback or default_ev_policy()
    thresholds: dict[str, float] = {}
    samples: dict[str, dict[str, Any]] = {}
    for market in ("moneyline", "total"):
        selected = _select_threshold_for_market(
            metrics.get("ev_threshold_sensitivity") or [],
            market=market,
            min_roi_pct=min_roi_pct,
            min_bets=min_bets,
            min_threshold_pct=base.threshold_for(market),
        )
        if selected:
            threshold, sample = selected
            thresholds[market] = threshold
            samples[market] = sample
        else:
            thresholds[market] = base.threshold_for(market)

    return EVPolicy(
        version=(
            f"{metrics.get('model_version')}-calibrated-market-anchored-gate"
            if metrics.get("model_version")
            else DEFAULT_POLICY_VERSION
        ),
        tracked_thresholds=thresholds,
        watchlist_thresholds=base.watchlist_thresholds,
        min_sample=min_bets,
        max_odds_age_minutes=base.max_odds_age_minutes,
        min_tracked_american_odds=base.min_tracked_american_odds,
        max_tracked_american_odds=base.max_tracked_american_odds,
        source="historical_odds_backtest",
    )


def build_ev_policy_metrics(metrics: dict[str, Any], policy: EVPolicy) -> dict[str, Any]:
    return {
        "baseline": {
            "window": (metrics.get("windows") or {}).get("all"),
            "by_market": metrics.get("by_market") or {},
        },
        "threshold_sensitivity": metrics.get("ev_threshold_sensitivity") or [],
        "selected_policy": policy.as_dict(),
        "data_gaps": metrics.get("data_gaps") or [],
    }


def apply_paper_gate_to_card(
    card: dict[str, Any],
    *,
    policy: EVPolicy | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    active_policy = policy or default_ev_policy()
    timestamp = _ensure_aware(as_of or _parse_datetime(card.get("as_of")) or datetime.now(timezone.utc))
    updated = dict(card)
    recommendations = [
        classify_recommendation(rec, policy=active_policy, as_of=timestamp)
        for rec in list(card.get("recommendations") or [])
    ]
    evaluated_recommendations = [
        classify_recommendation(rec, policy=active_policy, as_of=timestamp)
        for rec in list(card.get("evaluated_recommendations") or [])
    ]
    counts = _selection_counts(recommendations)
    updated["recommendations"] = recommendations
    if "evaluated_recommendations" in card:
        updated["evaluated_recommendations"] = evaluated_recommendations
    updated["calibration_policy"] = {
        **active_policy.as_dict(),
        "selection_counts": counts,
        "evaluated_selection_counts": _selection_counts(evaluated_recommendations),
        "applied_at": timestamp.isoformat(),
    }
    updated["summary"] = _summary_with_gate(card, counts)
    return updated


def classify_recommendation(
    recommendation: dict[str, Any],
    *,
    policy: EVPolicy | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    active_policy = policy or default_ev_policy()
    timestamp = _ensure_aware(as_of or datetime.now(timezone.utc))
    market = _normalize_market(recommendation.get("market"))
    ev_pct = _optional_float(recommendation.get("ev_pct"))
    odds = _optional_float(recommendation.get("odds"))
    last_update = _parse_datetime(recommendation.get("last_update"))
    odds_age = _age_minutes(last_update, timestamp)
    stale = odds_age is not None and odds_age > active_policy.max_odds_age_minutes
    tracked_threshold = active_policy.threshold_for(market)
    watchlist_threshold = active_policy.watchlist_for(market)
    reasons: list[str] = []

    if odds is not None and not (
        active_policy.min_tracked_american_odds
        <= odds
        <= active_policy.max_tracked_american_odds
    ):
        status = "do-not-bet"
        reasons.append("odds_outside_tracked_band")
    elif ev_pct is None:
        status = "do-not-bet"
        reasons.append("missing_ev")
    elif stale:
        status = "watchlist" if ev_pct >= tracked_threshold else "do-not-bet"
        reasons.append("stale_odds")
    elif ev_pct >= tracked_threshold:
        status = "tracked"
        reasons.append("calibrated_ev_pass")
    elif ev_pct >= watchlist_threshold:
        status = "watchlist"
        reasons.append("loose_ev_pass_only")
    else:
        status = "do-not-bet"
        reasons.append("below_watchlist_threshold")

    updated = dict(recommendation)
    updated["selection_status"] = status
    updated["calibration"] = {
        "policy_version": active_policy.version,
        "market": market,
        "ev_pct": ev_pct,
        "tracked_threshold_pct": tracked_threshold,
        "watchlist_threshold_pct": watchlist_threshold,
        "odds_age_minutes": odds_age,
        "max_odds_age_minutes": active_policy.max_odds_age_minutes,
        "min_tracked_american_odds": active_policy.min_tracked_american_odds,
        "max_tracked_american_odds": active_policy.max_tracked_american_odds,
        "reasons": reasons,
    }
    return updated


def build_calibration_tables(priced_bets_path: Path) -> dict[str, list[dict[str, Any]]]:
    frame = pd.read_csv(priced_bets_path)
    if frame.empty:
        return {"ev_buckets": [], "odds_bands": [], "monthly": [], "market_source": []}
    selected = frame[frame["simulated"].astype(bool)].copy()
    if selected.empty:
        return {"ev_buckets": [], "odds_bands": [], "monthly": [], "market_source": []}
    selected["game_date"] = pd.to_datetime(selected["game_date"])
    selected["month"] = selected["game_date"].dt.strftime("%Y-%m")
    selected["ev_bucket"] = pd.cut(
        selected["ev_pct"].astype(float),
        bins=[-999, 0, 2, 5, 10, 20, 30, 40, 50, 999],
        labels=["<=0", "0-2", "2-5", "5-10", "10-20", "20-30", "30-40", "40-50", "50+"],
    )
    selected["odds_band"] = selected["close_price"].map(odds_band)
    selected["favorite_underdog"] = selected["close_price"].map(
        lambda value: "favorite" if float(value) < 0 else "underdog"
    )
    total_lines = selected[selected["market"] == "total"].copy()
    if not total_lines.empty:
        total_lines["total_line_band"] = total_lines["line"].map(total_line_band)

    return {
        "ev_buckets": _group_metrics(selected, ["market", "ev_bucket"]),
        "odds_bands": _group_metrics(selected, ["market", "odds_band", "favorite_underdog"]),
        "monthly": _group_metrics(selected, ["month", "market"]),
        "market_source": _group_metrics(selected, ["market", "source_id"]),
        "total_line_bands": _group_metrics(total_lines, ["total_line_band"]) if not total_lines.empty else [],
    }


def odds_band(american_odds: Any) -> str:
    value = float(american_odds)
    if value <= -200:
        return "<=-200"
    if value < -120:
        return "-199 to -121"
    if value <= 120:
        return "-120 to +120"
    if value <= 200:
        return "+121 to +200"
    return ">+200"


def total_line_band(line: Any) -> str:
    value = float(line)
    if value < 7.5:
        return "<7.5"
    if value <= 8.5:
        return "7.5-8.5"
    if value <= 9.5:
        return "9-9.5"
    return "10+"


def _select_threshold_for_market(
    sensitivity: list[dict[str, Any]],
    *,
    market: str,
    min_roi_pct: float,
    min_bets: int,
    min_threshold_pct: float = 0.0,
) -> tuple[float, dict[str, Any]] | None:
    candidates: list[tuple[float, dict[str, Any]]] = []
    for row in sensitivity:
        threshold = _optional_float(row.get("threshold_pct"))
        market_metrics = (row.get("by_market") or {}).get(market) or {}
        if threshold is None or threshold < min_threshold_pct:
            continue
        bets = int(market_metrics.get("bets") or 0)
        roi = float(market_metrics.get("roi_pct") or 0)
        if bets >= min_bets and roi >= min_roi_pct:
            candidates.append((threshold, market_metrics))
    return sorted(candidates, key=lambda item: item[0])[0] if candidates else None


def _group_metrics(frame: pd.DataFrame, columns: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for keys, group in frame.groupby(columns, dropna=False, observed=True):
        key_values = keys if isinstance(keys, tuple) else (keys,)
        row = {column: str(value) for column, value in zip(columns, key_values)}
        row.update(_summary(group))
        rows.append(row)
    return rows


def _summary(frame: pd.DataFrame) -> dict[str, Any]:
    wins = int((frame["actual_outcome"] == "win").sum())
    losses = int((frame["actual_outcome"] == "loss").sum())
    pushes = int((frame["actual_outcome"] == "push").sum())
    stake = float(frame["stake_units"].sum())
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
        "avg_ev_pct": round(float(frame["ev_pct"].mean()), 4),
    }


def _summary_with_gate(card: dict[str, Any], counts: dict[str, int]) -> str:
    if not counts:
        return str(card.get("summary") or "")
    tracked = counts.get("tracked", 0)
    watchlist = counts.get("watchlist", 0)
    blocked = counts.get("do-not-bet", 0)
    if tracked:
        return f"{tracked} calibrated tracked pick(s), {watchlist} watchlist, {blocked} blocked by data/EV gates."
    if watchlist:
        return f"0 calibrated tracked picks; {watchlist} watchlist candidate(s), {blocked} blocked by data/EV gates."
    return "PASS: no recommendation cleared calibrated paper-gate policy."


def _selection_counts(recommendations: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for rec in recommendations:
        status = str(rec.get("selection_status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    return counts


def _normalize_market(value: Any) -> str:
    market = str(value or "").lower()
    if market in {"side", "h2h", "ml"}:
        return "moneyline"
    if market in {"totals"}:
        return "total"
    if market in {"spread", "spreads", "run_line"}:
        return "runline"
    return market


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return _ensure_aware(value)
    try:
        return _ensure_aware(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except ValueError:
        return None


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _age_minutes(observed_at: datetime | None, as_of: datetime) -> float | None:
    if observed_at is None:
        return None
    age = _ensure_aware(as_of) - _ensure_aware(observed_at)
    return round(max(age, timedelta()).total_seconds() / 60, 2)
