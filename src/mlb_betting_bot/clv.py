from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from mlb_betting_bot.ev import implied_probability_from_american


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
    if market != "total" or entry_line is None or closing_line is None:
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
    ]
    if market == "total" and line is not None:
        exact = [snapshot for snapshot in candidates if _optional_float(snapshot.get("line")) == line]
        candidates = exact or candidates
    if not candidates:
        return None
    return sorted(candidates, key=_snapshot_sort_key, reverse=True)[0]


def build_closing_update(bet: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    entry_odds = int(bet.get("odds") or bet.get("entry_odds"))
    closing_odds = int(snapshot["odds"])
    entry_line = _optional_float(bet.get("line") or bet.get("entry_line"))
    closing_line = _optional_float(snapshot.get("line"))
    market = str(bet.get("market") or "").lower()
    selection = str(bet.get("selection") or bet.get("display_line") or "")
    return {
        "id": bet["id"],
        "closing_odds": closing_odds,
        "closing_line": closing_line,
        "closing_book": snapshot.get("book"),
        "closed_at": snapshot.get("fetched_at") or datetime.now(timezone.utc),
        "clv_implied_delta_pct": clv_implied_delta_pct(entry_odds, closing_odds),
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
    bet_home = _normalize(str(bet.get("home_team") or ""))
    bet_away = _normalize(str(bet.get("away_team") or ""))
    snap_home = _normalize(str(snapshot.get("home_team") or ""))
    snap_away = _normalize(str(snapshot.get("away_team") or ""))
    if not (bet_home and bet_away and snap_home and snap_away):
        return True
    return bet_home == snap_home and bet_away == snap_away
