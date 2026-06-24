from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any

from mlb_betting_bot.ev import implied_probability_from_american
from mlb_betting_bot.polymarket import polymarket_profit_amount, polymarket_profit_units


OPEN_STATUS = "open"
SETTLED_STATUS = "settled"
VOID_STATUS = "void"

WIN_RESULT = "win"
LOSS_RESULT = "loss"
PUSH_RESULT = "push"
VOID_RESULT = "void"

ACTUAL_MARKETS = {"moneyline", "total"}
DEFAULT_STAKE_AMOUNT = 15.0
DEFAULT_STAKE_UNITS = 1.0

JUNE_5_2026_ACTUALS = [
    {
        "mlb_game_pk": 823455,
        "market": "moneyline",
        "selection": "Chicago White Sox",
        "display_line": "Chicago White Sox ML",
        "entry_odds": 164,
        "entry_line": None,
        "book": "BetOnline.ag",
        "book_key": "betonlineag",
        "notes": "Backfilled from user-stated June 5 actual card: White Sox ML.",
    },
    {
        "mlb_game_pk": 824350,
        "market": "total",
        "selection": "Under 12 runs",
        "display_line": "Under 12 runs",
        "entry_odds": -105,
        "entry_line": 12.0,
        "book": "BetOnline.ag",
        "book_key": "betonlineag",
        "notes": "Backfilled from user-stated June 5 actual card: Brewers/Rockies Under 12.",
    },
    {
        "mlb_game_pk": 824186,
        "market": "moneyline",
        "selection": "Houston Astros",
        "display_line": "Houston Astros ML",
        "entry_odds": -104,
        "entry_line": None,
        "book": "BetUS",
        "book_key": "betus",
        "notes": "Backfilled from user-stated June 5 actual card: Astros ML.",
    },
]


def build_actual_bet_records_from_card(
    *,
    source_card_id: str,
    model_run_id: str | None,
    card: dict[str, Any],
    source_type: str = "card_recommendation",
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for recommendation in card.get("recommendations") or []:
        record = build_actual_bet_record_from_recommendation(
            source_card_id=source_card_id,
            model_run_id=model_run_id,
            card=card,
            recommendation=recommendation,
            source_type=source_type,
        )
        if record:
            records.append(record)
    return records


def build_actual_bet_record_from_recommendation(
    *,
    source_card_id: str | None,
    model_run_id: str | None,
    card: dict[str, Any],
    recommendation: dict[str, Any],
    source_type: str = "card_recommendation",
) -> dict[str, Any] | None:
    if not recommendation.get("passes_threshold"):
        return None
    market = str(recommendation.get("market", "")).lower()
    if market not in ACTUAL_MARKETS:
        return None
    odds = _optional_int(recommendation.get("odds"))
    if odds is None:
        return None

    game_date = str(card["card_date"])
    selection = str(recommendation.get("selection", ""))
    display_line = str(recommendation.get("display_line") or selection)
    entry_line = _optional_float(recommendation.get("line"))
    book_key = recommendation.get("book_key")
    book = recommendation.get("book")
    stake = _optional_float(recommendation.get("stake")) or DEFAULT_STAKE_AMOUNT
    record = {
        "dedupe_key": actual_bet_dedupe_key(
            game_date=game_date,
            mlb_game_pk=int(recommendation["mlb_game_pk"]),
            market=market,
            selection=selection or display_line,
            entry_line=entry_line,
            entry_odds=odds,
            book_key=str(book_key or book or ""),
        ),
        "source_type": source_type,
        "source_card_id": source_card_id,
        "source_paper_bet_id": None,
        "model_run_id": model_run_id,
        "game_date": game_date,
        "mlb_game_pk": int(recommendation["mlb_game_pk"]),
        "commence_time": recommendation.get("commence_time"),
        "home_team": str(recommendation.get("home_team", "")),
        "away_team": str(recommendation.get("away_team", "")),
        "market": market,
        "selection": selection,
        "display_line": display_line,
        "side": _side_from_market_selection(
            market,
            selection or display_line,
            str(recommendation.get("home_team") or ""),
            str(recommendation.get("away_team") or ""),
        ),
        "book": book,
        "book_key": book_key,
        "entry_odds": odds,
        "entry_line": entry_line,
        "model_probability": _optional_float(recommendation.get("model_probability")),
        "implied_probability": _optional_float(recommendation.get("implied_probability")),
        "fair_line": _optional_int(recommendation.get("fair_line")),
        "play_to_odds": _optional_int(recommendation.get("play_to_odds")),
        "ev_pct": _optional_float(recommendation.get("ev_pct")),
        "threshold_pct": _optional_float(recommendation.get("threshold_pct")),
        "stake": stake,
        "stake_units": DEFAULT_STAKE_UNITS,
        "closing_odds": None,
        "closing_line": None,
        "closing_book": None,
        "closed_at": None,
        "clv_implied_delta_pct": None,
        "line_clv": None,
        "notes": None,
        "metadata": {"recommendation": recommendation},
    }
    return record


def build_manual_actual_bet_record(
    *,
    game_date: str | date,
    game: dict[str, Any],
    market: str,
    selection: str,
    entry_odds: int,
    entry_line: float | None = None,
    display_line: str | None = None,
    book: str | None = None,
    book_key: str | None = None,
    stake: float = DEFAULT_STAKE_AMOUNT,
    stake_units: float = DEFAULT_STAKE_UNITS,
    source_type: str = "manual",
    notes: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    market_value = market.lower()
    if market_value not in ACTUAL_MARKETS:
        raise ValueError(f"Unsupported actual bet market: {market}")
    date_value = game_date.isoformat() if hasattr(game_date, "isoformat") else str(game_date)
    home_team = str(game.get("home_team_name") or game.get("home_team") or "")
    away_team = str(game.get("away_team_name") or game.get("away_team") or "")
    line_label = display_line or _display_line(market_value, selection, entry_line)
    source_metadata = metadata or {}
    record = {
        "dedupe_key": actual_bet_dedupe_key(
            game_date=date_value,
            mlb_game_pk=int(game["mlb_game_pk"]),
            market=market_value,
            selection=selection or line_label,
            entry_line=entry_line,
            entry_odds=entry_odds,
            book_key=str(book_key or book or ""),
        ),
        "source_type": source_type,
        "source_card_id": None,
        "source_paper_bet_id": None,
        "model_run_id": None,
        "game_date": date_value,
        "mlb_game_pk": int(game["mlb_game_pk"]),
        "commence_time": game.get("start_time") or game.get("commence_time"),
        "home_team": home_team,
        "away_team": away_team,
        "market": market_value,
        "selection": selection,
        "display_line": line_label,
        "side": _side_from_market_selection(market_value, selection, home_team, away_team),
        "book": book,
        "book_key": book_key,
        "entry_odds": entry_odds,
        "entry_line": entry_line,
        "model_probability": None,
        "implied_probability": implied_probability_from_american(entry_odds),
        "fair_line": None,
        "play_to_odds": None,
        "ev_pct": None,
        "threshold_pct": None,
        "stake": stake,
        "stake_units": stake_units,
        "closing_odds": None,
        "closing_line": None,
        "closing_book": None,
        "closed_at": None,
        "clv_implied_delta_pct": None,
        "line_clv": None,
        "notes": notes,
        "metadata": source_metadata,
    }
    return record


def build_june_5_2026_actual_backfill_records(games: list[dict[str, Any]]) -> list[dict[str, Any]]:
    games_by_pk = {int(game["mlb_game_pk"]): game for game in games if game.get("mlb_game_pk")}
    records: list[dict[str, Any]] = []
    missing: list[int] = []
    for actual in JUNE_5_2026_ACTUALS:
        game = games_by_pk.get(int(actual["mlb_game_pk"]))
        if game is None:
            missing.append(int(actual["mlb_game_pk"]))
            continue
        records.append(
            build_manual_actual_bet_record(
                game_date="2026-06-05",
                game=game,
                market=str(actual["market"]),
                selection=str(actual["selection"]),
                display_line=str(actual["display_line"]),
                entry_odds=int(actual["entry_odds"]),
                entry_line=_optional_float(actual.get("entry_line")),
                book=str(actual["book"]),
                book_key=str(actual["book_key"]),
                source_type="manual_backfill",
                notes=str(actual["notes"]),
                metadata={"backfill_rule": "user_stated_2026_06_05_actuals"},
            )
        )
    if missing:
        raise ValueError(f"Missing MLB games for June 5 actual backfill: {missing}")
    return records


def select_latest_priced_cards(
    card_rows: list[dict[str, Any]],
    *,
    latest_card_only: bool = True,
) -> list[dict[str, Any]]:
    priced_rows = [row for row in card_rows if build_actual_bet_records_from_card_row(row)]
    if not latest_card_only:
        return sorted(priced_rows, key=_card_sort_key)

    selected_by_date: dict[str, dict[str, Any]] = {}
    for row in sorted(priced_rows, key=_card_sort_key, reverse=True):
        card_date = _row_card_date(row)
        if card_date not in selected_by_date:
            selected_by_date[card_date] = row
    return sorted(selected_by_date.values(), key=_card_sort_key)


def build_actual_bet_records_from_card_row(
    row: dict[str, Any],
    *,
    source_type: str = "card_recommendation",
) -> list[dict[str, Any]]:
    card = row.get("card") or {}
    return build_actual_bet_records_from_card(
        source_card_id=str(row.get("id") or ""),
        model_run_id=row.get("model_run_id"),
        card=card,
        source_type=source_type,
    )


def actual_bet_dedupe_key(
    *,
    game_date: str,
    mlb_game_pk: int,
    market: str,
    selection: str,
    entry_line: float | None,
    entry_odds: int,
    book_key: str,
) -> str:
    parts = [
        game_date,
        str(mlb_game_pk),
        market.lower(),
        selection,
        "" if entry_line is None else f"{entry_line:g}",
        str(entry_odds),
        book_key,
    ]
    return "|".join(_normalize_key_part(part) for part in parts)


def settle_actual_bets(
    bets: list[dict[str, Any]],
    games: list[dict[str, Any]],
    *,
    settled_at: datetime | None = None,
) -> list[dict[str, Any]]:
    games_by_pk = {int(game["mlb_game_pk"]): game for game in games if game.get("mlb_game_pk")}
    timestamp = settled_at or datetime.now(timezone.utc)
    settlements: list[dict[str, Any]] = []
    for bet in bets:
        game = games_by_pk.get(int(bet["mlb_game_pk"]))
        settlement = settle_actual_bet(bet, game, settled_at=timestamp)
        if settlement:
            settlements.append(settlement)
    return settlements


def settle_actual_bet(
    bet: dict[str, Any],
    game: dict[str, Any] | None,
    *,
    settled_at: datetime | None = None,
) -> dict[str, Any] | None:
    if game is None:
        return None

    status = str(game.get("status") or "").lower()
    home_score = _optional_int(game.get("home_score"))
    away_score = _optional_int(game.get("away_score"))
    if _is_void_status(status):
        return _settlement(bet, VOID_STATUS, VOID_RESULT, game, 0.0, 0.0, settled_at)
    if not _is_final_status(status) or home_score is None or away_score is None:
        return None

    market = str(bet.get("market") or "").lower()
    if market == "moneyline":
        result = _settle_moneyline(bet, game, home_score, away_score)
    elif market == "total":
        result = _settle_total(bet, home_score + away_score)
    else:
        result = VOID_RESULT

    status_value = VOID_STATUS if result == VOID_RESULT else SETTLED_STATUS
    if _is_polymarket_bet(bet):
        amount = _polymarket_amount_for_result(bet, result)
        units = _polymarket_units_for_amount(bet, amount)
    else:
        units = profit_units(
            int(bet.get("entry_odds") or bet.get("odds")),
            result,
            stake_units=float(bet.get("stake_units") or DEFAULT_STAKE_UNITS),
        )
        amount = profit_amount(
            int(bet.get("entry_odds") or bet.get("odds")),
            result,
            stake=float(bet.get("stake") or DEFAULT_STAKE_AMOUNT),
        )
    return _settlement(bet, status_value, result, game, units, amount, settled_at)


def summarize_actual_bets(bets: list[dict[str, Any]]) -> dict[str, Any]:
    settled = [
        bet for bet in bets if bet.get("result") in {WIN_RESULT, LOSS_RESULT, PUSH_RESULT}
    ]
    wins = sum(1 for bet in settled if bet.get("result") == WIN_RESULT)
    losses = sum(1 for bet in settled if bet.get("result") == LOSS_RESULT)
    pushes = sum(1 for bet in settled if bet.get("result") == PUSH_RESULT)
    open_count = sum(1 for bet in bets if bet.get("status") == OPEN_STATUS)
    voids = sum(1 for bet in bets if bet.get("result") == VOID_RESULT)
    pending_closing_lines = sum(1 for bet in bets if bet.get("closing_odds") is None)
    staked_units = sum(float(bet.get("stake_units") or 0) for bet in settled)
    staked_amount = sum(float(bet.get("stake") or 0) for bet in settled)
    net_units = sum(float(bet.get("profit_units") or 0) for bet in settled)
    net_amount = sum(float(bet.get("profit_amount") or 0) for bet in settled)
    decided = wins + losses
    return {
        "open": open_count,
        "settled": len(settled),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "voids": voids,
        "pending_closing_lines": pending_closing_lines,
        "net_units": round(net_units, 4),
        "staked_units": round(staked_units, 4),
        "net_amount": round(net_amount, 2),
        "staked_amount": round(staked_amount, 2),
        "roi_pct": round((net_units / staked_units) * 100, 4) if staked_units else 0.0,
        "hit_rate": round(wins / decided, 4) if decided else 0.0,
    }


def profit_units(american_odds: int, result: str, *, stake_units: float = 1.0) -> float:
    if result == WIN_RESULT:
        if american_odds > 0:
            return round(stake_units * american_odds / 100, 4)
        return round(stake_units * 100 / abs(american_odds), 4)
    if result == LOSS_RESULT:
        return round(-stake_units, 4)
    return 0.0


def profit_amount(american_odds: int, result: str, *, stake: float) -> float:
    if result == WIN_RESULT:
        if american_odds > 0:
            return round(stake * american_odds / 100, 2)
        return round(stake * 100 / abs(american_odds), 2)
    if result == LOSS_RESULT:
        return round(-stake, 2)
    return 0.0


def _is_polymarket_bet(bet: dict[str, Any]) -> bool:
    metadata = bet.get("metadata") if isinstance(bet.get("metadata"), dict) else {}
    polymarket = metadata.get("polymarket") if isinstance(metadata.get("polymarket"), dict) else {}
    return (
        str(bet.get("book_key") or "").lower() == "polymarket_us"
        or str(bet.get("book") or "").lower() == "polymarket us"
        or bool(polymarket)
    )


def _polymarket_amount_for_result(bet: dict[str, Any], result: str) -> float:
    metadata = bet.get("metadata") if isinstance(bet.get("metadata"), dict) else {}
    polymarket = metadata.get("polymarket") if isinstance(metadata.get("polymarket"), dict) else {}
    amount = polymarket_profit_amount(
        fill_price=_optional_float(polymarket.get("fill_price")),
        contracts=_optional_float(polymarket.get("contracts")),
        fees=_optional_float(polymarket.get("fees")) or 0.0,
        result=result,
    )
    if amount is None:
        return profit_amount(
            int(bet.get("entry_odds") or bet.get("odds")),
            result,
            stake=float(bet.get("stake") or DEFAULT_STAKE_AMOUNT),
        )
    return amount


def _polymarket_units_for_amount(bet: dict[str, Any], amount: float) -> float:
    units = polymarket_profit_units(
        profit_amount=amount,
        stake=float(bet.get("stake") or DEFAULT_STAKE_AMOUNT),
        stake_units=float(bet.get("stake_units") or DEFAULT_STAKE_UNITS),
    )
    return 0.0 if units is None else units


def clv_implied_delta_pct(entry_odds: int, closing_odds: int | None) -> float | None:
    if closing_odds is None:
        return None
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
    if market.lower() != "total" or entry_line is None or closing_line is None:
        return None
    lowered = selection.lower()
    if lowered.startswith("over"):
        return round(closing_line - entry_line, 4)
    if lowered.startswith("under"):
        return round(entry_line - closing_line, 4)
    return None


def calculate_clv_fields(bet: dict[str, Any]) -> dict[str, float | None]:
    entry_odds = _optional_int(bet.get("entry_odds"))
    closing_odds = _optional_int(bet.get("closing_odds"))
    entry_line = _optional_float(bet.get("entry_line"))
    closing_line = _optional_float(bet.get("closing_line"))
    return {
        "clv_implied_delta_pct": None
        if entry_odds is None
        else clv_implied_delta_pct(entry_odds, closing_odds),
        "line_clv": directional_line_clv(
            market=str(bet.get("market") or ""),
            selection=str(bet.get("selection") or bet.get("display_line") or ""),
            entry_line=entry_line,
            closing_line=closing_line,
        ),
    }


def _settle_moneyline(
    bet: dict[str, Any],
    game: dict[str, Any],
    home_score: int,
    away_score: int,
) -> str:
    selection = _normalize_team_selection(str(bet.get("selection") or bet.get("display_line") or ""))
    home_team = _normalize_team_selection(str(game.get("home_team_name") or bet.get("home_team") or ""))
    away_team = _normalize_team_selection(str(game.get("away_team_name") or bet.get("away_team") or ""))

    if selection == home_team:
        return WIN_RESULT if home_score > away_score else LOSS_RESULT
    if selection == away_team:
        return WIN_RESULT if away_score > home_score else LOSS_RESULT
    return VOID_RESULT


def _settle_total(bet: dict[str, Any], actual_total: int) -> str:
    line = _optional_float(bet.get("entry_line") if "entry_line" in bet else bet.get("line"))
    if line is None:
        return VOID_RESULT

    selection = str(bet.get("selection") or bet.get("display_line") or "").lower()
    if selection.startswith("over"):
        if actual_total > line:
            return WIN_RESULT
        if actual_total < line:
            return LOSS_RESULT
        return PUSH_RESULT
    if selection.startswith("under"):
        if actual_total < line:
            return WIN_RESULT
        if actual_total > line:
            return LOSS_RESULT
        return PUSH_RESULT
    return VOID_RESULT


def _settlement(
    bet: dict[str, Any],
    status: str,
    result: str,
    game: dict[str, Any],
    profit: float,
    amount: float,
    settled_at: datetime | None,
) -> dict[str, Any]:
    home_score = _optional_int(game.get("home_score"))
    away_score = _optional_int(game.get("away_score"))
    actual_total = None if home_score is None or away_score is None else home_score + away_score
    timestamp = settled_at or datetime.now(timezone.utc)
    return {
        "id": bet["id"],
        "status": status,
        "result": result,
        "actual_home_score": home_score,
        "actual_away_score": away_score,
        "actual_total_runs": actual_total,
        "profit_units": round(profit, 4),
        "profit_amount": round(amount, 2),
        "settled_at": timestamp,
    }


def _side_from_market_selection(
    market: str,
    selection: str,
    home_team: str,
    away_team: str,
) -> str | None:
    if market == "total":
        lowered = selection.lower()
        if lowered.startswith("over"):
            return "over"
        if lowered.startswith("under"):
            return "under"
    if market == "moneyline":
        selected = _normalize_team_selection(selection)
        if selected == _normalize_team_selection(home_team):
            return "home"
        if selected == _normalize_team_selection(away_team):
            return "away"
    return None


def _display_line(market: str, selection: str, line: float | None) -> str:
    if market == "moneyline":
        return f"{selection} ML"
    if market == "total" and line is not None:
        return f"{selection} {line:g} runs"
    return selection


def _card_sort_key(row: dict[str, Any]) -> tuple[str, str]:
    return (_row_card_date(row), str(row.get("as_of") or row.get("created_at") or ""))


def _row_card_date(row: dict[str, Any]) -> str:
    card_date = row.get("card_date")
    if card_date:
        return card_date.isoformat() if hasattr(card_date, "isoformat") else str(card_date)
    card = row.get("card") or {}
    return str(card.get("card_date") or "")


def _is_final_status(status: str) -> bool:
    return "final" in status or status in {"game over", "completed early"}


def _is_void_status(status: str) -> bool:
    return any(token in status for token in ("postponed", "canceled", "cancelled"))


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_key_part(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def _normalize_team_selection(value: str) -> str:
    normalized = re.sub(r"\bml\b", "", value.lower())
    return re.sub(r"[^a-z0-9]", "", normalized)
