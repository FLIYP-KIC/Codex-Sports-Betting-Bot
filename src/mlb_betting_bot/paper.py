from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from mlb_betting_bot.runline import settle_runline


OPEN_STATUS = "open"
SETTLED_STATUS = "settled"
VOID_STATUS = "void"

WIN_RESULT = "win"
LOSS_RESULT = "loss"
PUSH_RESULT = "push"
VOID_RESULT = "void"

PAPER_MARKETS = {"moneyline", "runline", "total"}


def attach_paper_tracking(
    card: dict[str, Any],
    *,
    inserted: int | None = None,
) -> dict[str, Any]:
    tracked = dict(card)
    eligible = len(
        build_paper_bet_records(
            recommendation_card_id="preview",
            model_run_id=None,
            card=card,
        )
    )
    runline_shadow_recommendations = sum(
        1
        for recommendation in card.get("recommendations") or []
        if str(recommendation.get("market") or "").lower() == "runline"
        and recommendation.get("shadow_mode")
    )
    paper_tracking = {
        "mode": "paper",
        "eligible_recommendations": eligible,
        "inserted": inserted,
        "stake_units": 1.0,
    }
    if runline_shadow_recommendations:
        paper_tracking.update(
            {
                "runline_shadow_recommendations": runline_shadow_recommendations,
                "runline_shadow_stake_units": 0.0,
            }
        )
    tracked["paper_tracking"] = paper_tracking
    return tracked


def build_paper_bet_records(
    *,
    recommendation_card_id: str,
    model_run_id: str | None,
    runline_model_run_id: str | None = None,
    card: dict[str, Any],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for recommendation in card.get("recommendations") or []:
        market = str(recommendation.get("market", "")).lower()
        is_runline_shadow = market == "runline" and bool(
            recommendation.get("shadow_mode", True)
        )
        if not recommendation.get("passes_threshold"):
            continue
        calibration_reasons = (recommendation.get("calibration") or {}).get("reasons") or []
        if "odds_outside_tracked_band" in calibration_reasons:
            continue
        selection_status = recommendation.get("selection_status")
        if (
            selection_status is not None
            and selection_status != "tracked"
            and not is_runline_shadow
        ):
            continue
        if market not in PAPER_MARKETS:
            continue
        odds = _optional_int(recommendation.get("odds"))
        if odds is None:
            continue

        game_date = _game_date(card, recommendation)
        record = {
            "dedupe_key": paper_bet_dedupe_key(game_date, recommendation),
            "recommendation_card_id": recommendation_card_id,
            "model_run_id": runline_model_run_id if is_runline_shadow else model_run_id,
            "game_date": game_date,
            "mlb_game_pk": int(recommendation["mlb_game_pk"]),
            "commence_time": recommendation.get("commence_time"),
            "home_team": str(recommendation.get("home_team", "")),
            "away_team": str(recommendation.get("away_team", "")),
            "market": market,
            "selection": str(recommendation.get("selection", "")),
            "display_line": str(
                recommendation.get("display_line") or recommendation.get("selection") or ""
            ),
            "side": _side_from_recommendation(recommendation),
            "book": recommendation.get("book"),
            "book_key": recommendation.get("book_key"),
            "odds": odds,
            "line": _optional_float(recommendation.get("line")),
            "model_probability": _optional_float(recommendation.get("model_probability")),
            "implied_probability": _optional_float(
                recommendation.get("selected_book_no_vig_probability")
                if is_runline_shadow
                else recommendation.get("implied_probability")
            ),
            "fair_line": _optional_int(recommendation.get("fair_line")),
            "play_to_odds": _optional_int(recommendation.get("play_to_odds")),
            "ev_pct": _optional_float(recommendation.get("ev_pct")),
            "threshold_pct": _optional_float(recommendation.get("threshold_pct")),
            "stake": 0.0 if is_runline_shadow else float(recommendation.get("stake") or 0),
            "stake_units": (
                0.0
                if is_runline_shadow
                else float(recommendation.get("stake_units", 1.0))
            ),
            "recommendation": recommendation,
        }
        records.append(record)
    return records


def paper_bet_dedupe_key(game_date: str, recommendation: dict[str, Any]) -> str:
    parts = [
        game_date,
        str(recommendation.get("mlb_game_pk", "")),
        str(recommendation.get("market", "")).lower(),
        str(recommendation.get("selection") or recommendation.get("display_line") or ""),
        str(recommendation.get("line") or ""),
    ]
    return "|".join(_normalize_key_part(part) for part in parts)


def settle_paper_bets(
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
        settlement = settle_paper_bet(bet, game, settled_at=timestamp)
        if settlement:
            settlements.append(settlement)
    return settlements


def settle_paper_bet(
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
        return _settlement(bet, VOID_STATUS, VOID_RESULT, game, 0.0, settled_at)
    if not _is_final_status(status) or home_score is None or away_score is None:
        return None

    market = str(bet.get("market") or "").lower()
    if market == "moneyline":
        result = _settle_moneyline(bet, game, home_score, away_score)
    elif market == "total":
        result = _settle_total(bet, home_score + away_score)
    elif market == "runline":
        result = _settle_runline(bet, game, home_score, away_score)
    else:
        result = VOID_RESULT

    status_value = VOID_STATUS if result == VOID_RESULT else SETTLED_STATUS
    profit = profit_units(
        int(bet["odds"]),
        result,
        stake_units=float(bet.get("stake_units", 1.0)),
    )
    return _settlement(bet, status_value, result, game, profit, settled_at)


def summarize_paper_bets(bets: list[dict[str, Any]]) -> dict[str, Any]:
    settled = [
        bet for bet in bets if bet.get("result") in {WIN_RESULT, LOSS_RESULT, PUSH_RESULT}
    ]
    wins = sum(1 for bet in settled if bet.get("result") == WIN_RESULT)
    losses = sum(1 for bet in settled if bet.get("result") == LOSS_RESULT)
    pushes = sum(1 for bet in settled if bet.get("result") == PUSH_RESULT)
    open_count = sum(1 for bet in bets if bet.get("status") == OPEN_STATUS)
    voids = sum(1 for bet in bets if bet.get("result") == VOID_RESULT)
    staked_units = sum(float(bet.get("stake_units") or 0) for bet in settled)
    profit = sum(float(bet.get("profit_units") or 0) for bet in settled)
    decided = wins + losses
    return {
        "open": open_count,
        "settled": len(settled),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "voids": voids,
        "net_units": round(profit, 4),
        "staked_units": round(staked_units, 4),
        "roi_pct": round((profit / staked_units) * 100, 4) if staked_units else 0.0,
        "hit_rate": round(wins / decided, 4) if decided else 0.0,
    }


def profit_units(american_odds: int, result: str, stake_units: float = 1.0) -> float:
    if result == WIN_RESULT:
        if american_odds > 0:
            return round(stake_units * american_odds / 100, 4)
        return round(stake_units * 100 / abs(american_odds), 4)
    if result == LOSS_RESULT:
        return round(-stake_units, 4)
    return 0.0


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
    line = _optional_float(bet.get("line"))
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


def _settle_runline(
    bet: dict[str, Any],
    game: dict[str, Any],
    home_score: int,
    away_score: int,
) -> str:
    line = _optional_float(bet.get("line") or bet.get("entry_line"))
    if line is None or abs(line) != 1.5:
        return VOID_RESULT
    side = str(bet.get("side") or "").lower()
    if side not in {"home", "away"}:
        selection = _normalize_team_selection(
            str(bet.get("selection") or bet.get("display_line") or "")
        )
        home_team = _normalize_team_selection(
            str(game.get("home_team_name") or bet.get("home_team") or "")
        )
        away_team = _normalize_team_selection(
            str(game.get("away_team_name") or bet.get("away_team") or "")
        )
        if selection == home_team:
            side = "home"
        elif selection == away_team:
            side = "away"
        else:
            return VOID_RESULT
    return settle_runline(
        side=side,
        line=line,
        home_score=home_score,
        away_score=away_score,
    )


def _settlement(
    bet: dict[str, Any],
    status: str,
    result: str,
    game: dict[str, Any],
    profit: float,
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
        "settled_at": timestamp,
    }


def _side_from_recommendation(recommendation: dict[str, Any]) -> str | None:
    market = str(recommendation.get("market", "")).lower()
    selection = str(recommendation.get("selection") or recommendation.get("display_line") or "")
    if market == "total":
        lowered = selection.lower()
        if lowered.startswith("over"):
            return "over"
        if lowered.startswith("under"):
            return "under"
    if market == "moneyline":
        selected = _normalize_team_selection(selection)
        if selected == _normalize_team_selection(str(recommendation.get("home_team") or "")):
            return "home"
        if selected == _normalize_team_selection(str(recommendation.get("away_team") or "")):
            return "away"
    if market == "runline":
        explicit_side = str(recommendation.get("side") or "").lower()
        if explicit_side in {"home", "away"}:
            return explicit_side
        selected = _normalize_team_selection(selection)
        if selected == _normalize_team_selection(str(recommendation.get("home_team") or "")):
            return "home"
        if selected == _normalize_team_selection(str(recommendation.get("away_team") or "")):
            return "away"
    return None


def _game_date(card: dict[str, Any], recommendation: dict[str, Any]) -> str:
    return str(card["card_date"])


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


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _normalize_key_part(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def _normalize_team_selection(value: str) -> str:
    normalized = re.sub(r"\bml\b", "", value.lower())
    return re.sub(r"[^a-z0-9]", "", normalized)
