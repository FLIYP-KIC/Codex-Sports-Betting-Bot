from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from mlb_betting_bot.ev import implied_probability_from_american, no_vig_probabilities


def clv_implied_delta_pct(entry_odds: int, closing_odds: int) -> float:
    return round(
        (implied_probability_from_american(closing_odds) - implied_probability_from_american(entry_odds))
        * 100,
        4,
    )


def directional_line_clv(
    *,
    market: str,
    selection: str,
    entry_line: float | None,
    closing_line: float | None,
) -> float | None:
    if entry_line is None or closing_line is None:
        return None
    if market in {"runline", "run_line", "spread", "spreads"}:
        # A selected-team spread is better when the bettor receives more runs.
        # Example: entering -1.5 before the market closes -2.0 is +0.5 runs CLV.
        return round(float(entry_line) - float(closing_line), 4)
    if market != "total":
        return None
    selection_value = selection.lower()
    if selection_value.startswith("over"):
        return round(float(closing_line) - float(entry_line), 4)
    if selection_value.startswith("under"):
        return round(float(entry_line) - float(closing_line), 4)
    return None


def recommendation_clv_key(value: dict[str, Any]) -> str:
    market = str(value.get("market") or "").lower()
    game_pk = str(value.get("mlb_game_pk") or "")
    side = _side(value)
    line = value.get("line")
    line_part = "" if line in (None, "") else f"{float(line):g}"
    return "|".join([game_pk, market, side, line_part])


def closing_snapshot_for_bet(
    bet: dict[str, Any],
    snapshots: list[dict[str, Any]],
) -> dict[str, Any] | None:
    market = str(bet.get("market") or "").lower()
    side = _side(bet)
    line = _optional_float(bet.get("line") or bet.get("entry_line"))
    candidates = [
        snapshot
        for snapshot in snapshots
        if str(snapshot.get("market") or "").lower() in _provider_markets(market)
        and _side(snapshot) == side
        and _same_game(bet, snapshot)
        and str(snapshot.get("mapping_status") or "matched").lower() == "matched"
    ]
    closing_role = [
        snapshot
        for snapshot in candidates
        if str(snapshot.get("snapshot_role") or "").lower() in {"closing", "t_minus_5"}
    ]
    if closing_role:
        candidates = closing_role
    if market == "total" and line is not None:
        exact = [snapshot for snapshot in candidates if _optional_float(snapshot.get("line")) == line]
        candidates = exact or candidates
    if market in {"runline", "run_line", "spread", "spreads"} and line is not None:
        candidates = [
            snapshot for snapshot in candidates if _optional_float(snapshot.get("line")) == line
        ]
    if not candidates:
        return None
    selected = sorted(candidates, key=_snapshot_sort_key, reverse=True)[0]
    return _with_no_vig_probability(selected, snapshots)


def build_closing_update(bet: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    entry_odds = int(bet.get("odds") or bet.get("entry_odds"))
    closing_odds = int(snapshot["odds"])
    entry_line = _optional_float(bet.get("line") or bet.get("entry_line"))
    closing_line = _optional_float(snapshot.get("line"))
    market = str(bet.get("market") or "").lower()
    selection = str(bet.get("selection") or bet.get("display_line") or "")
    entry_no_vig_probability = _entry_no_vig_probability(bet)
    closing_no_vig_probability = _optional_float(snapshot.get("no_vig_probability"))
    implied_delta = (
        round((closing_no_vig_probability - entry_no_vig_probability) * 100, 4)
        if entry_no_vig_probability is not None and closing_no_vig_probability is not None
        else clv_implied_delta_pct(entry_odds, closing_odds)
    )
    return {
        "id": bet["id"],
        "closing_odds": closing_odds,
        "closing_line": closing_line,
        "closing_book": snapshot.get("book"),
        "closed_at": snapshot.get("fetched_at") or datetime.now(timezone.utc),
        "clv_implied_delta_pct": implied_delta,
        "line_clv": directional_line_clv(
            market=market,
            selection=selection,
            entry_line=entry_line,
            closing_line=closing_line,
        ),
    }


def clv_status_from_trend(trend: dict[str, Any] | None) -> str:
    if not trend or int(trend.get("samples") or 0) < 5:
        return "no_data"
    if float(trend.get("avg_clv_implied_delta_pct") or 0) > 0:
        return "positive"
    return "negative"


def _provider_markets(market: str) -> set[str]:
    if market == "moneyline":
        return {"h2h", "moneyline"}
    if market == "total":
        return {"totals", "total"}
    if market in {"runline", "run_line", "spread", "spreads"}:
        return {"runline", "run_line", "spread", "spreads"}
    return {market}


def _side(value: dict[str, Any]) -> str:
    market = str(value.get("market") or "").lower()
    raw_side = str(value.get("side") or "").lower()
    selection = str(value.get("selection") or value.get("display_line") or "").lower()
    if market in {"total", "totals"}:
        if raw_side in {"over", "under"}:
            return raw_side
        if selection.startswith("over"):
            return "over"
        if selection.startswith("under"):
            return "under"
    if market in {"runline", "run_line", "spread", "spreads"}:
        if raw_side in {"home", "away"}:
            return raw_side
        selected = _normalize(selection)
        home = _normalize(str(value.get("home_team") or ""))
        away = _normalize(str(value.get("away_team") or ""))
        if selected and selected == home:
            return "home"
        if selected and selected == away:
            return "away"
    if raw_side:
        return _normalize(raw_side)
    return _normalize(re.sub(r"\bml\b", "", selection).strip())


def _snapshot_sort_key(snapshot: dict[str, Any]) -> tuple[str, float]:
    return (
        str(snapshot.get("fetched_at") or ""),
        _decimal_return(int(snapshot.get("odds") or 0)),
    )


def _decimal_return(american_odds: int) -> float:
    if american_odds < 0:
        return 1 + 100 / abs(american_odds)
    return 1 + american_odds / 100


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _same_game(bet: dict[str, Any], snapshot: dict[str, Any]) -> bool:
    bet_game_pk = _optional_int(bet.get("mlb_game_pk"))
    snapshot_game_pk = _optional_int(snapshot.get("mlb_game_pk"))
    if bet_game_pk is not None:
        return snapshot_game_pk is not None and bet_game_pk == snapshot_game_pk
    bet_home = _normalize(str(bet.get("home_team") or ""))
    bet_away = _normalize(str(bet.get("away_team") or ""))
    snap_home = _normalize(str(snapshot.get("home_team") or ""))
    snap_away = _normalize(str(snapshot.get("away_team") or ""))
    if not (bet_home and bet_away and snap_home and snap_away):
        return True
    return bet_home == snap_home and bet_away == snap_away


def _with_no_vig_probability(
    selected: dict[str, Any],
    snapshots: list[dict[str, Any]],
) -> dict[str, Any]:
    market = str(selected.get("market") or "").lower()
    if market not in {"runline", "run_line", "spread", "spreads"}:
        return selected
    selected_line = _optional_float(selected.get("line"))
    if selected_line is None:
        return selected
    selected_side = _side(selected)
    counterpart_candidates = [
        snapshot
        for snapshot in snapshots
        if snapshot is not selected
        and str(snapshot.get("market") or "").lower() in _provider_markets(market)
        and _same_game(selected, snapshot)
        and str(snapshot.get("mapping_status") or "matched").lower() == "matched"
        and _side(snapshot) in {"home", "away"}
        and _side(snapshot) != selected_side
        and _optional_float(snapshot.get("line")) == -selected_line
        and str(snapshot.get("book_key") or snapshot.get("book") or "")
        == str(selected.get("book_key") or selected.get("book") or "")
        and str(snapshot.get("provider") or "") == str(selected.get("provider") or "")
        and str(snapshot.get("provider_event_id") or "")
        == str(selected.get("provider_event_id") or "")
        and str(snapshot.get("snapshot_role") or "")
        == str(selected.get("snapshot_role") or "")
        and _snapshot_observation_key(snapshot) == _snapshot_observation_key(selected)
    ]
    if not counterpart_candidates:
        return selected
    counterpart = sorted(counterpart_candidates, key=_snapshot_sort_key, reverse=True)[0]
    selected_probability, _ = no_vig_probabilities(
        (int(selected["odds"]), int(counterpart["odds"]))
    )
    return {**selected, "no_vig_probability": round(selected_probability, 8)}


def _snapshot_observation_key(snapshot: dict[str, Any]) -> str:
    return str(
        snapshot.get("provider_snapshot_at")
        or snapshot.get("last_update")
        or snapshot.get("fetched_at")
        or ""
    )


def _entry_no_vig_probability(bet: dict[str, Any]) -> float | None:
    direct = _optional_float(bet.get("selected_book_no_vig_probability"))
    if direct is not None:
        return direct
    recommendation = bet.get("recommendation")
    if isinstance(recommendation, dict):
        return _optional_float(recommendation.get("selected_book_no_vig_probability"))
    return None


def _optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
