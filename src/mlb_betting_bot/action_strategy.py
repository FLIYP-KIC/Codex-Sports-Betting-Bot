from __future__ import annotations

from collections import defaultdict
from typing import Any


DEFAULT_CAP_LEVELS = (0.05, 0.08, 0.10, 0.12)


def build_action_cap_diagnostics(
    card_rows: list[dict[str, Any]],
    paper_bets: list[dict[str, Any]],
    *,
    cap_levels: tuple[float, ...] = DEFAULT_CAP_LEVELS,
    default_bankroll: float = 1000.0,
) -> dict[str, Any]:
    paper_lookup = {_bet_key(bet): bet for bet in paper_bets}
    scenarios = []
    for cap_level in cap_levels:
        selected_candidates: list[dict[str, Any]] = []
        current_selected = 0
        cards_with_evaluated = 0
        for row in card_rows:
            card = row.get("card") or {}
            card_date = str(row.get("card_date") or card.get("card_date") or "")
            current_selected += len(card.get("recommendations") or [])
            candidates = list(card.get("evaluated_recommendations") or card.get("recommendations") or [])
            if card.get("evaluated_recommendations"):
                cards_with_evaluated += 1
            selected_candidates.extend(
                _select_candidates_for_cap(card, candidates, card_date, cap_level, default_bankroll)
            )
        observed = [_observed_candidate(candidate, paper_lookup) for candidate in selected_candidates]
        observed = [item for item in observed if item]
        scenarios.append(
            {
                "daily_exposure_pct": round(cap_level * 100, 2),
                "selected_candidates": len(selected_candidates),
                "current_selected_candidates": current_selected,
                "estimated_extra_bets": max(0, len(selected_candidates) - current_selected),
                "market_split": _market_split(selected_candidates),
                "observed": _observed_summary(observed),
            }
        )

    return {
        "cards": len(card_rows),
        "cards_with_evaluated_recommendations": cards_with_evaluated,
        "paper_bets": len(paper_bets),
        "cap_scenarios": scenarios,
    }


def _select_candidates_for_cap(
    card: dict[str, Any],
    candidates: list[dict[str, Any]],
    card_date: str,
    cap_level: float,
    default_bankroll: float,
) -> list[dict[str, Any]]:
    policy = card.get("selection_policy") or {}
    bankroll = _float(policy.get("bankroll"), default_bankroll)
    base_unit = _float(policy.get("base_unit"), bankroll * 0.015)
    daily_cap = bankroll * cap_level
    game_cap = _float(policy.get("game_exposure_cap"), bankroll * 0.06)
    daily_exposure = 0.0
    game_exposure: dict[int, float] = defaultdict(float)
    selected: list[dict[str, Any]] = []
    for candidate in sorted(candidates, key=lambda row: _float(row.get("ev_pct"), 0), reverse=True):
        game_pk = int(_float(candidate.get("mlb_game_pk"), 0))
        stake = _float(candidate.get("stake"), base_unit)
        if daily_exposure + stake > daily_cap:
            continue
        if game_exposure[game_pk] + stake > game_cap:
            continue
        selected.append({**candidate, "card_date": card_date, "simulated_cap_pct": cap_level * 100})
        daily_exposure += stake
        game_exposure[game_pk] += stake
    return selected


def _observed_candidate(
    candidate: dict[str, Any],
    paper_lookup: dict[tuple[str, int, str, str], dict[str, Any]],
) -> dict[str, Any] | None:
    bet = paper_lookup.get(_candidate_key(candidate))
    if not bet or str(bet.get("status") or "") == "open":
        return None
    return {
        "game_date": str(bet.get("game_date") or candidate.get("card_date") or ""),
        "market": bet.get("market") or candidate.get("market"),
        "result": bet.get("result"),
        "stake_units": _float(bet.get("stake_units"), 0),
        "profit_units": _float(bet.get("profit_units"), 0),
        "clv_implied_delta_pct": bet.get("clv_implied_delta_pct"),
    }


def _observed_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(1 for item in items if item.get("result") == "win")
    losses = sum(1 for item in items if item.get("result") == "loss")
    pushes = sum(1 for item in items if item.get("result") == "push")
    stake = sum(_float(item.get("stake_units"), 0) for item in items)
    profit = sum(_float(item.get("profit_units"), 0) for item in items)
    clv_values = [
        _float(item.get("clv_implied_delta_pct"), 0)
        for item in items
        if item.get("clv_implied_delta_pct") is not None
    ]
    return {
        "settled_matches": len(items),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "net_units": round(profit, 4),
        "roi_pct": round((profit / stake) * 100, 2) if stake else 0.0,
        "avg_clv_pct": round(sum(clv_values) / len(clv_values), 4) if clv_values else None,
        "max_drawdown_units": _max_drawdown_units(items),
    }


def _max_drawdown_units(items: list[dict[str, Any]]) -> float:
    running = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for item in sorted(items, key=lambda row: str(row.get("game_date") or "")):
        running += _float(item.get("profit_units"), 0)
        peak = max(peak, running)
        max_drawdown = max(max_drawdown, peak - running)
    return round(max_drawdown, 4)


def _market_split(candidates: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for candidate in candidates:
        market = str(candidate.get("market") or "unknown")
        counts[market] = counts.get(market, 0) + 1
    return counts


def _candidate_key(candidate: dict[str, Any]) -> tuple[str, int, str, str]:
    return (
        str(candidate.get("card_date") or ""),
        int(_float(candidate.get("mlb_game_pk"), 0)),
        str(candidate.get("market") or "").lower(),
        _display_line(candidate),
    )


def _bet_key(bet: dict[str, Any]) -> tuple[str, int, str, str]:
    return (
        str(bet.get("game_date") or ""),
        int(_float(bet.get("mlb_game_pk"), 0)),
        str(bet.get("market") or "").lower(),
        _display_line(bet),
    )


def _display_line(row: dict[str, Any]) -> str:
    return str(row.get("display_line") or row.get("selection") or "").strip().lower()


def _float(value: Any, default: float) -> float:
    if value in (None, ""):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
