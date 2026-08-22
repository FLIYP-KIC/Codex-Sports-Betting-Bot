from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import median
from typing import Any

from mlb_betting_bot.ev import (
    american_for_ev_threshold_with_push,
    ev_percent_with_push,
    fair_american_from_probability,
    fractional_kelly_with_push,
    implied_probability_from_american,
    no_vig_probabilities,
)
from mlb_betting_bot.markets import MarketType, minimum_edge_threshold
from mlb_betting_bot.modeling import GamePrediction
from mlb_betting_bot.risk import BankrollPolicy
from mlb_betting_bot.tightening import dedupe_correlated_recommendations


TOTAL_RUNS_PROBABILITY_SCALE = 2.25
DEFAULT_TOTAL_RUNS_DISPERSION = 0.13
MONEYLINE_MODEL_WEIGHT = 0.20
TOTALS_MODEL_WEIGHT = 0.30
FRACTIONAL_KELLY = 0.25
MONEYLINE_PRICE_LIMIT = 500
MIN_TOTAL_LINE = 5.0
MAX_TOTAL_LINE = 13.5
STANDARD_RUNLINE_POINT = 1.5
RUNLINE_CONSENSUS_METHOD = "median_leave_one_book_out_no_vig"
LIVE_EVENT_MATCH_TOLERANCE_SECONDS = 90 * 60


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


@dataclass(frozen=True)
class RunlineBookPair:
    home: PricedOutcome
    away: PricedOutcome
    home_no_vig_probability: float
    away_no_vig_probability: float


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
    runline_summary: dict[str, Any] = {
        "mode": "shadow",
        "standard_point": STANDARD_RUNLINE_POINT,
        "market_blend_enabled": False,
        "consensus_method": RUNLINE_CONSENSUS_METHOD,
        "projections_available": 0,
        "valid_book_pairs": 0,
        "rejected_books": 0,
        "non_standard_outcomes": 0,
        "invalid_price_outcomes": 0,
        "priced_candidates": 0,
        "actionable_candidates": 0,
    }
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
        runline_candidates, runline_diagnostics = _runline_candidates(
            prediction,
            outcomes,
            bankroll,
            limits_policy,
        )
        candidates.extend(runline_candidates)
        for key in (
            "projections_available",
            "valid_book_pairs",
            "rejected_books",
            "non_standard_outcomes",
            "invalid_price_outcomes",
            "priced_candidates",
        ):
            runline_summary[key] += int(runline_diagnostics.get(key) or 0)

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
        "runline": runline_summary,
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
    canonical_matches: list[dict[str, Any]] = []

    for event in odds_events:
        if _normalize_team_name(str(event.get("home_team", ""))) != home:
            continue
        if _normalize_team_name(str(event.get("away_team", ""))) != away:
            continue
        event_game_pk = _optional_int(event.get("mlb_game_pk"))
        if event_game_pk is not None:
            if event_game_pk == prediction.mlb_game_pk:
                canonical_matches.append(event)
            continue
        event_time = _parse_datetime(str(event.get("commence_time", "")))
        if prediction_date and event_time and event_time.date() != prediction_date:
            continue
        if event_time is None or prediction_time is None:
            continue
        delta = abs((event_time - prediction_time).total_seconds())
        if delta > LIVE_EVENT_MATCH_TOLERANCE_SECONDS:
            continue
        matches.append((delta, event))

    if len(canonical_matches) == 1:
        return canonical_matches[0]
    if len(canonical_matches) > 1 or len(matches) != 1:
        return None
    return matches[0][1]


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
    consensus = _moneyline_consensus_probabilities(
        outcomes,
        prediction.home_team,
        prediction.away_team,
    )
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
            market_probability = consensus.get(_normalize_team_name(team_name))
            decision_probability = _market_anchored_probability(
                probability,
                market_probability,
                model_weight=MONEYLINE_MODEL_WEIGHT,
            )
            candidate = _candidate_dict(
                prediction=prediction,
                outcome=best,
                model_probability=decision_probability,
                raw_model_probability=probability,
                market_consensus_probability=market_probability,
                push_probability=0.0,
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
        if not _is_plausible_american_odds(outcome.price):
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
        over_probability, under_probability, push_probability = total_outcome_probabilities(
            prediction.expected_total_runs,
            outcome.point,
            dispersion=prediction.total_runs_dispersion,
        )
        raw_probability = over_probability if selection == "Over" else under_probability
        market_over_probability = _total_consensus_over_probability(outcomes, point)
        market_probability = (
            market_over_probability
            if selection == "Over"
            else (1 - market_over_probability if market_over_probability is not None else None)
        )
        non_push_probability = 1 - push_probability
        raw_conditional_probability = raw_probability / non_push_probability
        conditional_probability = _market_anchored_probability(
            raw_conditional_probability,
            market_probability,
            model_weight=TOTALS_MODEL_WEIGHT,
        )
        probability = non_push_probability * conditional_probability
        candidate = _candidate_dict(
            prediction=prediction,
            outcome=outcome,
            model_probability=probability,
            raw_model_probability=raw_probability,
            market_consensus_probability=market_probability,
            push_probability=push_probability,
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


def _runline_candidates(
    prediction: GamePrediction,
    outcomes: list[PricedOutcome],
    bankroll: float,
    policy: BankrollPolicy,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    pairs, diagnostics = _standard_runline_book_pairs(
        outcomes,
        prediction.home_team,
        prediction.away_team,
    )
    projection = getattr(prediction, "runline_projection", None)
    if projection is None:
        return [], diagnostics

    diagnostics["projections_available"] = 1
    candidates: list[dict[str, Any]] = []
    for side, team_name in (
        ("home", prediction.home_team),
        ("away", prediction.away_team),
    ):
        pairs_by_signed_line: dict[float, dict[str, RunlineBookPair]] = defaultdict(dict)
        for book_key, pair in pairs.items():
            outcome = pair.home if side == "home" else pair.away
            if outcome.point is not None:
                pairs_by_signed_line[float(outcome.point)][book_key] = pair

        for signed_line, comparable_pairs in pairs_by_signed_line.items():
            side_outcomes = [
                pair.home if side == "home" else pair.away
                for pair in comparable_pairs.values()
            ]
            best = _best_outcome(side_outcomes)
            if best is None:
                continue

            selected_book_key = _book_pair_key(best)
            selected_pair = comparable_pairs[selected_book_key]
            selected_book_probability = (
                selected_pair.home_no_vig_probability
                if side == "home"
                else selected_pair.away_no_vig_probability
            )
            consensus_probabilities = [
                pair.home_no_vig_probability
                if side == "home"
                else pair.away_no_vig_probability
                for book_key, pair in comparable_pairs.items()
                if book_key != selected_book_key
            ]
            market_probability = (
                float(median(consensus_probabilities))
                if consensus_probabilities
                else None
            )
            calibrated_probability = float(
                projection.cover_probability(side=side, line=signed_line)
            )
            base_probability = float(
                projection.base_cover_probability(side=side, line=signed_line)
            )
            display_line = f"{team_name} {signed_line:+g}"
            candidate = _candidate_dict(
                prediction=prediction,
                outcome=best,
                model_probability=calibrated_probability,
                raw_model_probability=base_probability,
                market_consensus_probability=market_probability,
                push_probability=0.0,
                market_type=MarketType.RUNLINE,
                market_name="runline",
                selection=team_name,
                display_line=display_line,
                bankroll=bankroll,
                policy=policy,
            )
            candidate.update(
                {
                    "side": side,
                    "base_model_probability": round(base_probability, 4),
                    "calibrated_model_probability": round(calibrated_probability, 4),
                    "decision_probability": round(calibrated_probability, 4),
                    "model_probability": round(calibrated_probability, 4),
                    "raw_model_probability": round(base_probability, 4),
                    "selected_book_no_vig_probability": round(
                        selected_book_probability, 4
                    ),
                    "market_consensus_probability": (
                        round(market_probability, 4)
                        if market_probability is not None
                        else None
                    ),
                    "market_consensus_books": len(consensus_probabilities),
                    "market_consensus_method": RUNLINE_CONSENSUS_METHOD,
                    "probability_source": "calibrated_runline_model_shadow",
                    "model_weight": 1.0,
                    "market_blend_enabled": False,
                    "shadow_mode": True,
                    "actionable": False,
                    "shadow_reason": "runline_shadow_mode",
                    "stake": 0.0,
                    "stake_pct": 0.0,
                    "stake_units": 0.0,
                    "kelly_fraction": 0.0,
                    "diagnostic_kelly_fraction": candidate["kelly_fraction"],
                    "review_flags": [
                        "market_blend_not_promoted",
                        "runline_shadow_mode",
                    ],
                    "runline_projection": projection.as_dict(),
                    "rationale": (
                        "Standard ±1.5 run-line model edge is shown in shadow mode. "
                        "It cannot become actionable or displace a real wager."
                    ),
                }
            )
            if candidate["passes_threshold"]:
                candidates.append(candidate)

    diagnostics["priced_candidates"] = len(candidates)
    return candidates, diagnostics


def _standard_runline_book_pairs(
    outcomes: list[PricedOutcome],
    home_team: str,
    away_team: str,
) -> tuple[dict[str, RunlineBookPair], dict[str, int]]:
    diagnostics = {
        "projections_available": 0,
        "valid_book_pairs": 0,
        "rejected_books": 0,
        "non_standard_outcomes": 0,
        "invalid_price_outcomes": 0,
        "priced_candidates": 0,
    }
    home_key = _normalize_team_name(home_team)
    away_key = _normalize_team_name(away_team)
    books_seen: set[str] = set()
    grouped: dict[str, dict[str, list[PricedOutcome]]] = defaultdict(
        lambda: {"home": [], "away": []}
    )

    for outcome in outcomes:
        if outcome.market != "spreads":
            continue
        book_key = _book_pair_key(outcome)
        books_seen.add(book_key)
        if not _is_plausible_american_odds(outcome.price):
            diagnostics["invalid_price_outcomes"] += 1
            continue
        if outcome.point is None or not math.isclose(
            abs(outcome.point),
            STANDARD_RUNLINE_POINT,
            abs_tol=1e-9,
        ):
            diagnostics["non_standard_outcomes"] += 1
            continue
        selection_key = _normalize_team_name(outcome.selection)
        if selection_key == home_key:
            grouped[book_key]["home"].append(outcome)
        elif selection_key == away_key:
            grouped[book_key]["away"].append(outcome)

    pairs: dict[str, RunlineBookPair] = {}
    for book_key, sides in grouped.items():
        if len(sides["home"]) != 1 or len(sides["away"]) != 1:
            continue
        home = sides["home"][0]
        away = sides["away"][0]
        if home.point is None or away.point is None or not math.isclose(
            home.point,
            -away.point,
            abs_tol=1e-9,
        ):
            continue
        home_probability, away_probability = no_vig_probabilities((home.price, away.price))
        pairs[book_key] = RunlineBookPair(
            home=home,
            away=away,
            home_no_vig_probability=home_probability,
            away_no_vig_probability=away_probability,
        )

    diagnostics["valid_book_pairs"] = len(pairs)
    diagnostics["rejected_books"] = len(books_seen - set(pairs))
    return pairs, diagnostics


def _book_pair_key(outcome: PricedOutcome) -> str:
    return outcome.bookmaker_key or outcome.bookmaker_title


def total_over_probability(
    expected_total_runs: float,
    line: float,
    dispersion: float = DEFAULT_TOTAL_RUNS_DISPERSION,
) -> float:
    over, _under, _push = total_outcome_probabilities(
        expected_total_runs,
        line,
        dispersion=dispersion,
    )
    return over


def total_outcome_probabilities(
    expected_total_runs: float,
    line: float,
    *,
    dispersion: float = DEFAULT_TOTAL_RUNS_DISPERSION,
    max_runs: int = 60,
) -> tuple[float, float, float]:
    """Price over, under, and push from a learned negative-binomial run model."""
    if expected_total_runs <= 0:
        raise ValueError("Expected total runs must be positive")
    if dispersion <= 0:
        raise ValueError("Total-runs dispersion must be positive")
    size = 1 / dispersion
    success_probability = size / (size + expected_total_runs)
    probabilities = [
        math.exp(
            math.lgamma(runs + size)
            - math.lgamma(size)
            - math.lgamma(runs + 1)
            + size * math.log(success_probability)
            + runs * math.log1p(-success_probability)
        )
        for runs in range(max_runs + 1)
    ]
    under = sum(probability for runs, probability in enumerate(probabilities) if runs < line)
    over = sum(probability for runs, probability in enumerate(probabilities) if runs > line)
    push = sum(probability for runs, probability in enumerate(probabilities) if runs == line)
    total = over + under + push
    return tuple(round(value / total, 6) for value in (over, under, push))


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
    raw_model_probability: float,
    market_consensus_probability: float | None,
    push_probability: float,
    market_type: MarketType,
    market_name: str,
    selection: str,
    display_line: str,
    bankroll: float,
    policy: BankrollPolicy,
) -> dict[str, Any]:
    probability = min(max(model_probability, 0.0001), 0.9999)
    push_probability = min(max(push_probability, 0.0), 1 - probability - 0.0001)
    threshold = minimum_edge_threshold(market_type)
    ev_pct = ev_percent_with_push(probability, push_probability, outcome.price)
    conditional_probability = probability / (1 - push_probability)
    fair_line = fair_american_from_probability(conditional_probability)
    play_to_odds = american_for_ev_threshold_with_push(
        probability,
        push_probability,
        threshold,
    )
    limits = policy.limits_for(bankroll)
    kelly_fraction = fractional_kelly_with_push(
        probability,
        push_probability,
        outcome.price,
        fraction=FRACTIONAL_KELLY,
    )
    stake = min(bankroll * kelly_fraction, limits.straight_max)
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
        "base_model_probability": round(float(raw_model_probability), 4),
        "calibrated_model_probability": round(float(raw_model_probability), 4),
        "decision_probability": round(probability, 4),
        "raw_model_probability": round(float(raw_model_probability), 4),
        "market_consensus_probability": (
            round(float(market_consensus_probability), 4)
            if market_consensus_probability is not None
            else None
        ),
        "push_probability": round(push_probability, 4),
        "probability_source": (
            "market_anchored_hybrid"
            if market_consensus_probability is not None
            else "standalone_model_fallback"
        ),
        "model_weight": (
            MONEYLINE_MODEL_WEIGHT
            if market_type == MarketType.SIDE
            else TOTALS_MODEL_WEIGHT
            if market_type == MarketType.TOTAL
            else 1.0
        )
        if market_consensus_probability is not None
        else 1.0,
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
        "kelly_fraction": round(kelly_fraction, 6),
        "kelly_multiplier": FRACTIONAL_KELLY,
        "last_update": outcome.last_update,
        "rationale": (
            "Market-anchored model edge versus the best available price; "
            "stake uses quarter Kelly with hard exposure caps."
        ),
    }


def _market_anchored_probability(
    model_probability: float,
    market_probability: float | None,
    *,
    model_weight: float,
) -> float:
    if market_probability is None:
        return model_probability
    return model_weight * model_probability + (1 - model_weight) * market_probability


def _moneyline_consensus_probabilities(
    outcomes: list[PricedOutcome],
    home_team: str,
    away_team: str,
) -> dict[str, float]:
    home_key = _normalize_team_name(home_team)
    away_key = _normalize_team_name(away_team)
    by_book: dict[str, dict[str, int]] = defaultdict(dict)
    for outcome in outcomes:
        if outcome.market != "h2h" or not _is_plausible_moneyline_price(outcome.price):
            continue
        selection = _normalize_team_name(outcome.selection)
        if selection in {home_key, away_key}:
            by_book[outcome.bookmaker_key][selection] = outcome.price
    home_probabilities: list[float] = []
    for prices in by_book.values():
        if home_key not in prices or away_key not in prices:
            continue
        home_probability, _away_probability = no_vig_probabilities(
            (prices[home_key], prices[away_key])
        )
        home_probabilities.append(home_probability)
    if not home_probabilities:
        return {}
    home_probability = float(median(home_probabilities))
    return {home_key: home_probability, away_key: 1 - home_probability}


def _total_consensus_over_probability(
    outcomes: list[PricedOutcome],
    line: float,
) -> float | None:
    by_book: dict[str, dict[str, int]] = defaultdict(dict)
    for outcome in outcomes:
        if outcome.market != "totals" or outcome.point != line:
            continue
        selection = outcome.selection.title()
        if selection in {"Over", "Under"}:
            by_book[outcome.bookmaker_key][selection] = outcome.price
    probabilities: list[float] = []
    for prices in by_book.values():
        if "Over" not in prices or "Under" not in prices:
            continue
        over_probability, _under_probability = no_vig_probabilities(
            (prices["Over"], prices["Under"])
        )
        probabilities.append(over_probability)
    return float(median(probabilities)) if probabilities else None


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
    return _is_plausible_american_odds(price)


def _is_plausible_american_odds(price: int) -> bool:
    return 100 <= abs(price) <= MONEYLINE_PRICE_LIMIT


def _is_plausible_total_line(point: float) -> bool:
    return MIN_TOTAL_LINE <= point <= MAX_TOTAL_LINE


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def _optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def format_american_odds(odds: int | None) -> str:
    if odds is None:
        return "-"
    return f"+{odds}" if odds > 0 else str(odds)
