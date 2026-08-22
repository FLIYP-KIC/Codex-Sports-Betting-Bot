from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from mlb_betting_bot.paper import LOSS_RESULT, PUSH_RESULT, VOID_RESULT, WIN_RESULT, profit_units


SETTLED_RESULTS = {WIN_RESULT, LOSS_RESULT, PUSH_RESULT}


@dataclass(frozen=True)
class SlateCandidateResult:
    card_date: str
    mlb_game_pk: int
    away_team: str
    home_team: str
    market: str
    selection: str
    display_line: str
    book: str | None
    odds: int | None
    line: float | None
    ev_pct: float | None
    market_disagreement_pp: float | None
    selection_status: str
    adjusted_selection_status: str
    selected_state: str
    review_flags: tuple[str, ...]
    result: str
    profit_units: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "card_date": self.card_date,
            "mlb_game_pk": self.mlb_game_pk,
            "away_team": self.away_team,
            "home_team": self.home_team,
            "market": self.market,
            "selection": self.selection,
            "display_line": self.display_line,
            "book": self.book,
            "odds": self.odds,
            "line": self.line,
            "ev_pct": self.ev_pct,
            "market_disagreement_pp": self.market_disagreement_pp,
            "selection_status": self.selection_status,
            "adjusted_selection_status": self.adjusted_selection_status,
            "selected_state": self.selected_state,
            "review_flags": list(self.review_flags),
            "result": self.result,
            "profit_units": self.profit_units,
        }


def build_slate_performance_report(
    card_rows: list[dict[str, Any]],
    games: list[dict[str, Any]],
) -> dict[str, Any]:
    results = evaluate_slate_candidates(card_rows, games)
    rows = [result.as_dict() for result in results]
    segments = {
        "selected_state": _segment(rows, lambda row: str(row["selected_state"])),
        "market": _segment(rows, lambda row: str(row["market"])),
        "selection_status": _segment(rows, lambda row: str(row["adjusted_selection_status"])),
        "ev_bucket": _segment(rows, lambda row: ev_bucket(row.get("ev_pct"))),
        "disagreement_bucket": _segment(
            rows,
            lambda row: disagreement_bucket(row.get("market_disagreement_pp")),
        ),
        "review_flag": _segment_review_flags(rows),
    }
    return {
        "summary": _summary(rows),
        "segments": segments,
        "recommendations": _recommendations(segments),
        "recent": rows[-50:],
    }


def evaluate_slate_candidates(
    card_rows: list[dict[str, Any]],
    games: list[dict[str, Any]],
) -> list[SlateCandidateResult]:
    games_by_pk = {
        int(game["mlb_game_pk"]): game
        for game in games
        if game.get("mlb_game_pk") is not None
    }
    results: list[SlateCandidateResult] = []
    for row in sorted(card_rows, key=lambda item: str(item.get("card_date") or "")):
        card = row.get("card") or {}
        card_date = str(row.get("card_date") or card.get("card_date") or "")
        selected_keys = {_candidate_key(candidate) for candidate in card.get("recommendations") or []}
        candidates = list(card.get("evaluated_recommendations") or card.get("recommendations") or [])
        for candidate in candidates:
            game_pk = int(_float(candidate.get("mlb_game_pk"), 0))
            game = games_by_pk.get(game_pk)
            result = _settle_candidate(candidate, game)
            odds = _optional_int(candidate.get("odds"))
            results.append(
                SlateCandidateResult(
                    card_date=card_date,
                    mlb_game_pk=game_pk,
                    away_team=str(candidate.get("away_team") or ""),
                    home_team=str(candidate.get("home_team") or ""),
                    market=str(candidate.get("market") or "").lower(),
                    selection=str(candidate.get("selection") or ""),
                    display_line=str(candidate.get("display_line") or candidate.get("selection") or ""),
                    book=_optional_str(candidate.get("book")),
                    odds=odds,
                    line=_optional_float(candidate.get("line")),
                    ev_pct=_optional_float(candidate.get("ev_pct")),
                    market_disagreement_pp=_optional_float(candidate.get("market_disagreement_pp")),
                    selection_status=str(candidate.get("selection_status") or "unknown"),
                    adjusted_selection_status=str(
                        candidate.get("adjusted_selection_status")
                        or candidate.get("selection_status")
                        or "unknown"
                    ),
                    selected_state=_selected_state(candidate, selected_keys),
                    review_flags=tuple(sorted(str(flag) for flag in candidate.get("review_flags") or [])),
                    result=result,
                    profit_units=profit_units(odds, result) if odds is not None else 0.0,
                )
            )
    return results


def ev_bucket(value: Any) -> str:
    ev = _optional_float(value)
    if ev is None:
        return "unknown"
    if ev < 5:
        return "<5"
    if ev < 10:
        return "5-10"
    if ev < 20:
        return "10-20"
    if ev < 30:
        return "20-30"
    if ev < 40:
        return "30-40"
    return "40+"


def disagreement_bucket(value: Any) -> str:
    gap = _optional_float(value)
    if gap is None:
        return "unknown"
    if gap < 5:
        return "<5"
    if gap < 10:
        return "5-10"
    if gap < 15:
        return "10-15"
    return "15+"


def _settle_candidate(candidate: dict[str, Any], game: dict[str, Any] | None) -> str:
    if game is None:
        return "open"
    status = str(game.get("status") or "").lower()
    home_score = _optional_int(game.get("home_score"))
    away_score = _optional_int(game.get("away_score"))
    if _is_void_status(status):
        return VOID_RESULT
    if not _is_final_status(status) or home_score is None or away_score is None:
        return "open"
    market = str(candidate.get("market") or "").lower()
    if market == "moneyline":
        return _settle_moneyline(candidate, game, home_score, away_score)
    if market == "total":
        return _settle_total(candidate, home_score + away_score)
    return VOID_RESULT


def _settle_moneyline(
    candidate: dict[str, Any],
    game: dict[str, Any],
    home_score: int,
    away_score: int,
) -> str:
    selection = _normalize_team(str(candidate.get("selection") or candidate.get("display_line") or ""))
    home = _normalize_team(str(game.get("home_team_name") or candidate.get("home_team") or ""))
    away = _normalize_team(str(game.get("away_team_name") or candidate.get("away_team") or ""))
    if selection == home:
        return WIN_RESULT if home_score > away_score else LOSS_RESULT
    if selection == away:
        return WIN_RESULT if away_score > home_score else LOSS_RESULT
    return VOID_RESULT


def _settle_total(candidate: dict[str, Any], actual_total: int) -> str:
    line = _optional_float(candidate.get("line"))
    if line is None:
        return VOID_RESULT
    selection = str(candidate.get("selection") or candidate.get("display_line") or "").lower()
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


def _selected_state(candidate: dict[str, Any], selected_keys: set[str]) -> str:
    if _candidate_key(candidate) in selected_keys or candidate.get("card_selection_status") == "selected":
        return "selected"
    if candidate.get("selection_cap_reason"):
        return "cap_skipped"
    return "not_selected"


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    selected = [row for row in rows if row["selected_state"] == "selected"]
    cap_skipped = [row for row in rows if row["selected_state"] == "cap_skipped"]
    return {
        "total_evaluated": len(rows),
        "settled": sum(1 for row in rows if row["result"] in SETTLED_RESULTS),
        "open": sum(1 for row in rows if row["result"] == "open"),
        "selected": len(selected),
        "cap_skipped": len(cap_skipped),
        **_metrics(rows),
    }


def _segment(rows: list[dict[str, Any]], key_fn) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = key_fn(row)
        groups.setdefault(key, []).append(row)
    return [
        {"segment": key, **_metrics(group)}
        for key, group in sorted(groups.items())
    ]


def _segment_review_flags(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        flags = row.get("review_flags") or ["none"]
        if not flags:
            flags = ["none"]
        for flag in flags:
            groups.setdefault(str(flag), []).append(row)
    return [
        {"segment": key, **_metrics(group)}
        for key, group in sorted(groups.items())
    ]


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    settled = [row for row in rows if row["result"] in SETTLED_RESULTS]
    wins = sum(1 for row in settled if row["result"] == WIN_RESULT)
    losses = sum(1 for row in settled if row["result"] == LOSS_RESULT)
    pushes = sum(1 for row in settled if row["result"] == PUSH_RESULT)
    net_units = sum(float(row.get("profit_units") or 0) for row in settled)
    stake_units = float(len(settled))
    return {
        "candidates": len(rows),
        "settled": len(settled),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "open": sum(1 for row in rows if row["result"] == "open"),
        "net_units": round(net_units, 4),
        "roi_pct": round((net_units / stake_units) * 100, 2) if stake_units else 0.0,
        "hit_rate": round(wins / (wins + losses), 4) if wins + losses else 0.0,
        "max_drawdown_units": _max_drawdown_units(settled),
    }


def _max_drawdown_units(rows: list[dict[str, Any]]) -> float:
    running = 0.0
    peak = 0.0
    drawdown = 0.0
    for row in sorted(rows, key=lambda item: (str(item.get("card_date") or ""), int(item.get("mlb_game_pk") or 0))):
        running += float(row.get("profit_units") or 0)
        peak = max(peak, running)
        drawdown = max(drawdown, peak - running)
    return round(drawdown, 4)


def _recommendations(segments: dict[str, list[dict[str, Any]]]) -> list[str]:
    notes: list[str] = []
    by_state = {row["segment"]: row for row in segments.get("selected_state", [])}
    selected = by_state.get("selected")
    cap_skipped = by_state.get("cap_skipped")
    if selected and cap_skipped and cap_skipped["settled"] >= 5:
        if cap_skipped["roi_pct"] > selected["roi_pct"]:
            notes.append("Cap-skipped candidates have outperformed selected candidates; review exposure cap expansion.")
        else:
            notes.append("Cap-skipped candidates have not outperformed selected candidates; keep default exposure cap.")
    by_market = {row["segment"]: row for row in segments.get("market", [])}
    moneyline = by_market.get("moneyline")
    total = by_market.get("total")
    if moneyline and total and moneyline["settled"] >= 5 and total["settled"] >= 5:
        stronger = "moneyline" if moneyline["roi_pct"] > total["roi_pct"] else "totals"
        notes.append(f"{stronger.title()} has the stronger evaluated-candidate ROI in this window.")
    if not notes:
        notes.append("Collect more settled evaluated candidates before changing bet volume.")
    return notes


def _candidate_key(candidate: dict[str, Any]) -> str:
    return "|".join(
        [
            str(candidate.get("mlb_game_pk") or ""),
            str(candidate.get("market") or "").lower(),
            str(candidate.get("selection") or candidate.get("display_line") or ""),
            str(candidate.get("line") or ""),
        ]
    )


def _is_final_status(status: str) -> bool:
    return "final" in status or status in {"game over", "completed early"}


def _is_void_status(status: str) -> bool:
    return "postponed" in status or "canceled" in status or "cancelled" in status


def _normalize_team(value: str) -> str:
    cleaned = re.sub(r"\bml\b", "", value.lower())
    return re.sub(r"[^a-z0-9]", "", cleaned)


def _optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_str(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)


def _float(value: Any, default: float) -> float:
    parsed = _optional_float(value)
    return default if parsed is None else parsed
