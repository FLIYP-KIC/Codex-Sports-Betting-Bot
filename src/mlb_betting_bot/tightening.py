from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from mlb_betting_bot.clv import clv_status_from_trend


HIGH_RAW_EV_REVIEW_PCT = 25.0
HIGH_MARKET_DISAGREEMENT_PP = 10.0
MIN_CONTEXT_CONFIDENCE = 0.7
NON_BLOCKING_REVIEW_FLAGS = {"high_raw_ev_review"}


def dedupe_correlated_recommendations(
    recommendations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    passthrough: list[dict[str, Any]] = []
    for rec in recommendations:
        key = correlation_group(rec)
        updated = dict(rec)
        updated["correlation_group"] = key
        if key:
            grouped[key].append(updated)
        else:
            passthrough.append(updated)

    selected: list[dict[str, Any]] = [*passthrough]
    dropped = 0
    duplicate_groups = 0
    shadow_candidates_dropped = 0
    for key, group in grouped.items():
        ordered = sorted(
            group,
            key=lambda row: (
                not bool(row.get("shadow_mode")),
                float(row.get("ev_pct") or 0),
            ),
            reverse=True,
        )
        winner = dict(ordered[0])
        alternates = len(ordered) - 1
        if alternates:
            duplicate_groups += 1
            dropped += alternates
            shadow_candidates_dropped += sum(
                1 for alternate in ordered[1:] if alternate.get("shadow_mode")
            )
            winner["correlated_alternates_count"] = alternates
        else:
            winner["correlated_alternates_count"] = 0
        winner["correlation_group"] = key
        selected.append(winner)

    selected = sorted(selected, key=lambda row: float(row.get("ev_pct") or 0), reverse=True)
    return selected, {
        "input_recommendations": len(recommendations),
        "output_recommendations": len(selected),
        "dropped_correlated_alternates": dropped,
        "duplicate_correlation_groups": duplicate_groups,
        "shadow_candidates_dropped": shadow_candidates_dropped,
    }


def apply_tightening_to_card(
    card: dict[str, Any],
    *,
    context_by_game: dict[int, dict[str, Any]] | None = None,
    clv_trends: dict[str, dict[str, Any]] | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    timestamp = _ensure_aware(as_of or _parse_datetime(card.get("as_of")) or datetime.now(timezone.utc))
    deduped, summary = dedupe_correlated_recommendations(
        [dict(rec) for rec in card.get("recommendations") or []]
    )
    context_lookup = context_by_game or {}
    trend_lookup = clv_trends or {}
    recommendations = [
        enrich_recommendation(
            rec,
            context=context_lookup.get(int(rec.get("mlb_game_pk") or 0)),
            clv_trend=trend_lookup.get(_trend_key(rec)),
            as_of=timestamp,
        )
        for rec in deduped
    ]
    evaluated_source = list(card.get("evaluated_recommendations") or [])
    evaluated_recommendations = [
        enrich_recommendation(
            dict(rec),
            context=context_lookup.get(int(rec.get("mlb_game_pk") or 0)),
            clv_trend=trend_lookup.get(_trend_key(rec)),
            as_of=timestamp,
        )
        for rec in evaluated_source
    ]
    counts = _adjusted_counts(recommendations)
    runline_shadow_count = sum(
        1
        for recommendation in recommendations
        if str(recommendation.get("market") or "").lower() == "runline"
        and recommendation.get("shadow_mode")
    )
    updated = dict(card)
    updated["recommendations"] = recommendations
    if "evaluated_recommendations" in card:
        updated["evaluated_recommendations"] = evaluated_recommendations
    updated["tightening"] = {
        "version": "0.2.0-model-tightening",
        "applied_at": timestamp.isoformat(),
        "display_ev_policy": "uncapped_raw_ev",
        "high_raw_ev_review_pct": HIGH_RAW_EV_REVIEW_PCT,
        "high_market_disagreement_pp": HIGH_MARKET_DISAGREEMENT_PP,
        "min_context_confidence": MIN_CONTEXT_CONFIDENCE,
        "dedupe": summary,
        "adjusted_selection_counts": counts,
        "evaluated_adjusted_selection_counts": _adjusted_counts(evaluated_recommendations),
        "runline_shadow": {
            "enabled": True,
            "candidates": runline_shadow_count,
            "actionable_candidates": 0,
            "stake_units": 0.0,
            "promotion_required": True,
        },
    }
    updated["runline_shadow"] = updated["tightening"]["runline_shadow"]
    if runline_shadow_count and runline_shadow_count == len(recommendations):
        updated["status"] = "WATCHLIST"
        updated["summary"] = (
            f"{runline_shadow_count} full-game run-line shadow candidate(s); "
            "zero stake and no wager placement."
        )
    return updated


def force_non_actionable_for_operational_failure(
    card: dict[str, Any],
    *,
    reason: str,
) -> dict[str, Any]:
    """Keep diagnostics visible while preventing a failed refresh from issuing bets."""

    def blocked(rec: dict[str, Any]) -> dict[str, Any]:
        updated = dict(rec)
        flags = {*updated.get("review_flags", []), reason}
        if str(updated.get("selection_status") or "") != "do-not-bet":
            updated["selection_status"] = "watchlist"
            updated["adjusted_selection_status"] = "watchlist"
        updated["stake"] = 0.0
        updated["stake_units"] = 0.0
        updated["review_flags"] = sorted(flags)
        updated["tightening_rationale"] = (
            "Pregame refresh failed; recommendations are diagnostic-only until context is restored."
        )
        return updated

    updated = dict(card)
    updated["recommendations"] = [blocked(rec) for rec in card.get("recommendations") or []]
    if "evaluated_recommendations" in card:
        updated["evaluated_recommendations"] = [
            blocked(rec) for rec in card.get("evaluated_recommendations") or []
        ]
    updated["status"] = "WATCHLIST"
    updated["operational_block"] = {"active": True, "reason": reason}
    return updated


def enrich_recommendation(
    rec: dict[str, Any],
    *,
    context: dict[str, Any] | None = None,
    clv_trend: dict[str, Any] | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    updated = dict(rec)
    raw_ev = _optional_float(updated.get("raw_ev_pct"))
    if raw_ev is None:
        raw_ev = _optional_float(updated.get("ev_pct"))
    model_probability = _optional_float(updated.get("model_probability"))
    implied_probability = _optional_float(updated.get("market_consensus_probability"))
    if implied_probability is None:
        implied_probability = _optional_float(updated.get("implied_probability"))
    disagreement_pp = (
        abs(model_probability - implied_probability) * 100
        if model_probability is not None and implied_probability is not None
        else None
    )
    context_confidence = _optional_float(
        (context or {}).get("context_confidence") if context else updated.get("context_confidence")
    )
    clv_status = clv_status_from_trend(clv_trend)
    flags: list[str] = list(updated.get("review_flags") or [])

    if raw_ev is not None and raw_ev > HIGH_RAW_EV_REVIEW_PCT:
        flags.append("high_raw_ev_review")
    if disagreement_pp is not None and disagreement_pp > HIGH_MARKET_DISAGREEMENT_PP:
        flags.append("high_disagreement_review")
    if context_confidence is None:
        flags.append("missing_context")
    elif context_confidence < MIN_CONTEXT_CONFIDENCE:
        flags.append("low_context_confidence")
    weather_review_reason = str((context or {}).get("weather_review_reason") or "")
    if weather_review_reason:
        flags.append(weather_review_reason)
    if clv_status != "positive":
        flags.append(f"clv_{clv_status}")
    if int(updated.get("correlated_alternates_count") or 0) > 0:
        flags.append("correlated_alternate_market")

    base_status = str(updated.get("selection_status") or "watchlist")
    is_runline_shadow = (
        str(updated.get("market") or "").lower() == "runline"
        and bool(updated.get("shadow_mode", True))
    )
    if is_runline_shadow:
        flags.extend(["market_blend_not_promoted", "runline_shadow_mode"])
        if base_status != "do-not-bet":
            base_status = "watchlist"
            updated["selection_status"] = "watchlist"
        updated["stake"] = 0.0
        updated["stake_units"] = 0.0
        updated["actionable"] = False
        updated["shadow_mode"] = True
    adjusted_status = base_status
    blocking_flags = [flag for flag in flags if flag not in NON_BLOCKING_REVIEW_FLAGS]
    if base_status == "tracked" and blocking_flags:
        adjusted_status = "watchlist"
    if base_status == "do-not-bet":
        adjusted_status = "do-not-bet"

    updated["raw_ev_pct"] = round(raw_ev, 2) if raw_ev is not None else None
    updated["display_ev_pct"] = _display_ev(raw_ev)
    updated["market_disagreement_pp"] = (
        round(disagreement_pp, 2) if disagreement_pp is not None else None
    )
    updated["context_confidence"] = context_confidence
    updated["context_status"] = {
        "fetched_at": (context or {}).get("fetched_at"),
        "pitcher_confirmed": (context or {}).get("pitcher_confirmed"),
        "lineup_confirmed": (context or {}).get("lineup_confirmed"),
        "injury_fresh": (context or {}).get("injury_fresh"),
        "weather_fresh": (context or {}).get("weather_fresh"),
    }
    updated["clv_status"] = clv_status
    updated["clv_trend"] = clv_trend
    updated["review_flags"] = sorted(set(flags))
    updated["adjusted_selection_status"] = adjusted_status
    updated["tightening_rationale"] = _tightening_rationale(updated)
    return updated


def correlation_group(rec: dict[str, Any]) -> str | None:
    market = str(rec.get("market") or "").lower()
    game_pk = rec.get("mlb_game_pk")
    if not game_pk:
        return None
    if market == "total":
        side = _total_side(rec)
        return f"{game_pk}:total:{side}" if side else f"{game_pk}:total"
    if market in {"moneyline", "runline"}:
        return f"{game_pk}:side_family"
    return None


def _trend_key(rec: dict[str, Any]) -> str:
    market = str(rec.get("market") or "").lower()
    if market == "total":
        side = _total_side(rec)
    elif market == "runline":
        side = str(rec.get("side") or "runline").lower()
    else:
        side = "moneyline"
    return f"{market}:{side}"


def _total_side(rec: dict[str, Any]) -> str | None:
    selection = str(rec.get("selection") or rec.get("display_line") or "").lower()
    if selection.startswith("over"):
        return "over"
    if selection.startswith("under"):
        return "under"
    return None


def _display_ev(raw_ev: float | None) -> float | None:
    if raw_ev is None:
        return None
    return round(raw_ev, 2)


def _tightening_rationale(rec: dict[str, Any]) -> str:
    flags = rec.get("review_flags") or []
    if not flags and rec.get("adjusted_selection_status") == "tracked":
        return "Passes EV, freshness, context, duplicate, and CLV guardrails."
    if "runline_shadow_mode" in flags:
        return "Full-game run line is shadow-only with zero stake until promotion gates pass."
    if "clv_no_data" in flags:
        return "Watchlist until closing-line trend is available and positive."
    if "high_disagreement_review" in flags:
        return "High model-vs-market disagreement; review before treating as actionable."
    if "high_raw_ev_review" in flags:
        return "Unusually high EV remains visible as a model-quality diagnostic."
    if "low_context_confidence" in flags or "missing_context" in flags:
        return "Needs fresher pitcher, lineup, injury, bullpen, or weather context."
    if "retractable_roof_unknown" in flags:
        return "Retractable-roof status is unknown; outdoor weather impact requires review."
    if "correlated_alternate_market" in flags:
        return "Selected from correlated alternate lines; review market shape."
    return "Guardrails require review before action."


def _adjusted_counts(recommendations: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for rec in recommendations:
        status = str(rec.get("adjusted_selection_status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    return counts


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
