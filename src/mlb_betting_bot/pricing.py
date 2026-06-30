from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from mlb_betting_bot.ev import (
    american_for_ev_threshold,
    ev_percent,
    fair_american_from_probability,
    implied_probability_from_american,
)
from mlb_betting_bot.markets import MarketType, minimum_edge_threshold
from mlb_betting_bot.modeling import GamePrediction
from mlb_betting_bot.risk import BankrollPolicy
from mlb_betting_bot.tightening import dedupe_correlated_recommendations


TOTAL_RUNS_PROBABILITY_SCALE = 2.25
MONEYLINE_PRICE_LIMIT = 500
MIN_TOTAL_LINE = 5.0
MAX_TOTAL_LINE = 13.5


@dataclass(frozen=True)
class PricedOutcome:
    odds_event_id: str
    commence_time: str
    home_team: str
    away_team: str
    bookmaker_key: str
    bookmaker_title: str
    market: str
    selection: str
    price: int
    point: float | None
    last_update: str | None


def build_priced_recommendations(
    predictions: list[GamePrediction],
    odds_events: list[dict[str, Any]],
    bankroll: float,
    policy: BankrollPolicy | None = None,
    as_of: datetime | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Create +EV recommendations by matching model predictions to bookmaker odds."""
    limits_policy = policy or BankrollPolicy()
    matched_events = 0
    skipped_started_events = 0
    candidates: list[dict[str, Any]] = []
    as_of_timestamp = _ensure_aware(as_of) if as_of else None

    for prediction in predictions:
        event = match_odds_event(prediction, odds_events)
        if not event:
            continue
        if _has_event_started(event, as_of_timestamp):
            skipped_started_events += 1
            continue
        matched_events += 1
        outcomes = flatten_event_outcomes(event)
        candidates.extend(_moneyline_candidates(prediction, outcomes, bankroll, limits_policy))
        candidates.extend(_total_candidates(prediction, outcomes, bankroll, limits_policy))

    deduped_candidates, dedupe_summary = dedupe_correlated_recommendations(candidates)
    selected, evaluated, selection_policy = _apply_exposure_caps(
        deduped_candidates,
        bankroll,
        limits_policy,
    )
    return selected, {
        "events_available": len(odds_events),
        "predictions": len(predictions),
        "matched_events": matched_events,
        "skipped_started_events": skipped_started_events,
        "raw_candidates": len(candidates),
        "deduped_candidates": len(deduped_candidates),
        "selected_candidates": len(selected),
        "evaluated_candidates": len(evaluated),
        "skipped_by_exposure_cap": selection_policy["skipped_by_exposure_cap"],
        "dedupe": dedupe_summary,
        "selection_policy": selection_policy,
        "evaluated_recommendations": evaluated,
    }


def match_odds_event(
    prediction: GamePrediction,
    odds_events: list[dict[str, Any]],
) -> dict[str, Any] | None:
    prediction_time = _parse_datetime(prediction.as_of)
    prediction_date = prediction_time.date() if prediction_time else None
    home = _normalize_team_name(prediction.home_team)
    away = _normalize_team_name(prediction.away_team)
    matches: list[tuple[float, dict[str, Any]]] = []

    for event in odds_events:
        if _normalize_team_name(str(event.get("home_team", ""))) != home:
            continue
        if _normalize_team_name(str(event.get("away_team", ""))) != away:
            continue
        event_time = _parse_datetime(str(event.get("commence_time", "")))
        if prediction_date and event_time and event_time.date() != prediction_date:
            continue
        delta = (
            abs((event_time - prediction_time).total_seconds())
            if event_time and prediction_time
            else 0
        )
        matches.append((delta, event))

    if not matches:
        return None
    return sorted(matches, key=lambda item: item[0])[0][1]


def flatten_event_outcomes(event: dict[str, Any]) -> list[PricedOutcome]:
    outcomes: list[PricedOutcome] = []
    for bookmaker in event.get("bookmakers", []):
        for market in bookmaker.get("markets", []):
            for outcome in market.get("outcomes", []):
                price = outcome.get("price")
                if price is None:
                    continue
                outcomes.append(
                    PricedOutcome(
                        odds_event_id=str(event.get("id", "")),
                        commence_time=str(event.get("commence_time", "")),
                        home_team=str(event.get("home_team", "")),
                        away_team=str(event.get("away_team", "")),
                        bookmaker_key=str(bookmaker.get("key", "")),
                        bookmaker_title=str(bookmaker.get("title") or bookmaker.get("key") or ""),
                        market=str(market.get("key", "")),
                        selection=str(outcome.get("name", "")),
                        price=int(price),
                        point=_optional_float(outcome.get("point")),
                        last_update=market.get("last_update") or bookmaker.get("last_update"),
                    )
                )
    return outcomes


def _moneyline_candidates(
    prediction: GamePrediction,
    outcomes: list[PricedOutcome],
    bankroll: float,
    policy: BankrollPolicy,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    selections = {
        prediction.home_team: prediction.home_win_probability,
        prediction.away_team: round(1 - prediction.home_win_probability, 4),
    }
    for team_name, probability in selections.items():
        best = _best_outcome(
            [
                outcome
                for outcome in outcomes
                if outcome.market == "h2h"
                and _is_plausible_moneyline_price(outcome.price)
                and _normalize_team_name(outcome.selection) == _normalize_team_name(team_name)
            ]
        )
        if best:
            candidate = _candidate_dict(
                prediction=prediction,
                outcome=best,
                model_probability=probability,
                market_type=MarketType.SIDE,
                market_name="moneyline",
                selection=team_name,
                display_line=f"{team_name} ML",
                bankroll=bankroll,
                policy=policy,
            )
            if candidate["passes_threshold"]:
                candidates.append(candidate)
    return candidates


def _total_candidates(
    prediction: GamePrediction,
    outcomes: list[PricedOutcome],
    bankroll: float,
    policy: BankrollPolicy,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    grouped_outcomes: dict[tuple[str, float], list[PricedOutcome]] = defaultdict(list)
    for outcome in outcomes:
        if outcome.market != "totals" or outcome.point is None:
            continue
        if not _is_plausible_total_line(outcome.point):
            continue
        selection = outcome.selection.title()
        if selection not in {"Over", "Under"}:
            continue
        grouped_outcomes[(selection, outcome.point)].append(outcome)

    for (selection, point), group in grouped_outcomes.items():
        outcome = _best_outcome(group)
        if not outcome:
            continue
        over_probability = total_over_probability(prediction.expected_total_runs, outcome.point)
        probability = over_probability if selection == "Over" else 1 - over_probability
        candidate = _candidate_dict(
            prediction=prediction,
            outcome=outcome,
            model_probability=probability,
            market_type=MarketType.TOTAL,
            market_name="total",
            selection=f"{selection} {point:g}",
            display_line=f"{selection} {point:g} runs",
            bankroll=bankroll,
            policy=policy,
        )
        if candidate["passes_threshold"]:
            candidates.append(candidate)
    return candidates


def total_over_probability(expected_total_runs: float, line: float) -> float:
    logit = (expected_total_runs - line) / total_probability_scale(line)
    probability = 1 / (1 + math.exp(-logit))
    return round(probability, 4)


def total_probability_scale(line: float) -> float:
    """Line-aware shrinkage for totals so extreme lines do not create runaway EV."""
    if line >= 12:
        return 3.35
    if line >= 10.5:
        return 2.85
    if line <= 7:
        return 2.65
    return TOTAL_RUNS_PROBABILITY_SCALE


def _candidate_dict(
    prediction: GamePrediction,
    outcome: PricedOutcome,
    model_probability: float,
    market_type: MarketType,
    market_name: str,
    selection: str,
    display_line: str,
    bankroll: float,
    policy: BankrollPolicy,
) -> dict[str, Any]:
    probability = min(max(model_probability, 0.0001), 0.9999)
    threshold = minimum_edge_threshold(market_type)
    ev_pct = ev_percent(probability, outcome.price)
    fair_line = fair_american_from_probability(probability)
    play_to_odds = american_for_ev_threshold(probability, threshold)
    limits = policy.limits_for(bankroll)
    stake = min(limits.base_unit, limits.straight_max)
    return {
        "mlb_game_pk": prediction.mlb_game_pk,
        "odds_event_id": outcome.odds_event_id,
        "commence_time": outcome.commence_time,
        "home_team": prediction.home_team,
        "away_team": prediction.away_team,
        "market": market_name,
        "selection": selection,
        "display_line": display_line,
        "bet_line": f"{display_line} {format_american_odds(outcome.price)}",
        "book": outcome.bookmaker_title,
        "book_key": outcome.bookmaker_key,
        "odds": outcome.price,
        "current_price": outcome.price,
        "line": outcome.point,
        "model_probability": round(probability, 4),
        "implied_probability": round(implied_probability_from_american(outcome.price), 4),
        "fair_line": fair_line,
        "play_to_odds": play_to_odds,
        "buy_at": f"{outcome.bookmaker_title} {format_american_odds(outcome.price)}",
        "ev_pct": round(ev_pct, 2),
        "ev_score": round(ev_pct, 2),
        "threshold_pct": threshold,
        "passes_threshold": ev_pct >= threshold,
        "stake": round(stake, 2),
        "stake_pct": round(stake / bankroll, 4) if bankroll else 0,
        "last_update": outcome.last_update,
        "rationale": "Priced +EV candidate from model probability versus best available market price.",
    }


def _apply_exposure_caps(
    candidates: list[dict[str, Any]],
    bankroll: float,
    policy: BankrollPolicy,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    limits = policy.limits_for(bankroll)
    selected: list[dict[str, Any]] = []
    evaluated: list[dict[str, Any]] = []
    daily_exposure = 0.0
    game_exposure: dict[int, float] = defaultdict(float)

    for candidate in sorted(candidates, key=lambda row: row["ev_pct"], reverse=True):
        game_pk = int(candidate["mlb_game_pk"])
        stake = float(candidate["stake"])
        reasons: list[str] = []
        if daily_exposure + stake > limits.daily_exposure_cap:
            reasons.append("daily_exposure_cap")
        if game_exposure[game_pk] + stake > limits.game_exposure_cap:
            reasons.append("game_exposure_cap")
        enriched = {
            **candidate,
            "card_selection_status": "not_selected" if reasons else "selected",
            "selection_cap_reason": ", ".join(reasons) if reasons else None,
            "daily_exposure_before": round(daily_exposure, 2),
            "daily_exposure_cap": round(limits.daily_exposure_cap, 2),
            "game_exposure_before": round(game_exposure[game_pk], 2),
            "game_exposure_cap": round(limits.game_exposure_cap, 2),
        }
        evaluated.append(enriched)
        if reasons:
            continue
        selected.append(enriched)
        daily_exposure += stake
        game_exposure[game_pk] += stake

    skipped = len(evaluated) - len(selected)
    return selected, evaluated, {
        "bankroll": round(bankroll, 2),
        "base_unit": round(limits.base_unit, 2),
        "daily_exposure_cap": round(limits.daily_exposure_cap, 2),
        "daily_exposure_pct": round(limits.daily_exposure_cap / bankroll, 4) if bankroll else 0,
        "game_exposure_cap": round(limits.game_exposure_cap, 2),
        "selected_candidates": len(selected),
        "evaluated_candidates": len(evaluated),
        "skipped_by_exposure_cap": skipped,
        "cap_reason": "daily/game exposure cap" if skipped else None,
    }


def _best_outcome(outcomes: list[PricedOutcome]) -> PricedOutcome | None:
    if not outcomes:
        return None
    return max(outcomes, key=lambda outcome: _decimal_return(outcome.price))


def _decimal_return(american_odds: int) -> float:
    if american_odds < 0:
        return 1 + 100 / abs(american_odds)
    return 1 + american_odds / 100


def _normalize_team_name(name: str) -> str:
    normalized = re.sub(r"[^a-z0-9]", "", name.lower())
    aliases = {
        "athletics": "athletics",
        "oaklandathletics": "athletics",
        "sacramentoathletics": "athletics",
        "arizonadiamondbacks": "arizonadiamondbacks",
        "azdiamondbacks": "arizonadiamondbacks",
        "chicagocubs": "chicagocubs",
        "chicagowhitesox": "chicagowhitesox",
        "ladodgers": "losangelesdodgers",
        "losangelesdodgers": "losangelesdodgers",
        "losangelesangels": "losangelesangels",
        "laangels": "losangelesangels",
        "newyorkmets": "newyorkmets",
        "nymets": "newyorkmets",
        "newyorkyankees": "newyorkyankees",
        "nyyankees": "newyorkyankees",
    }
    return aliases.get(normalized, normalized)


def _parse_datetime(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _has_event_started(event: dict[str, Any], as_of: datetime | None) -> bool:
    if as_of is None:
        return False
    event_time = _parse_datetime(str(event.get("commence_time", "")))
    if event_time is None:
        return False
    return _ensure_aware(event_time) <= as_of


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _is_plausible_moneyline_price(price: int) -> bool:
    return -MONEYLINE_PRICE_LIMIT <= price <= MONEYLINE_PRICE_LIMIT and price != 0


def _is_plausible_total_line(point: float) -> bool:
    return MIN_TOTAL_LINE <= point <= MAX_TOTAL_LINE


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def format_american_odds(odds: int | None) -> str:
    if odds is None:
        return "-"
    return f"+{odds}" if odds > 0 else str(odds)
