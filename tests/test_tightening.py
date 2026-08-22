from __future__ import annotations

from mlb_betting_bot.tightening import (
    apply_tightening_to_card,
    dedupe_correlated_recommendations,
    enrich_recommendation,
    force_non_actionable_for_operational_failure,
)


def test_dedupe_correlated_recommendations_keeps_best_total_side() -> None:
    recommendations = [
        _rec(selection="Under 12.5", ev_pct=32, line=12.5),
        _rec(selection="Under 13", ev_pct=38, line=13),
        _rec(selection="Over 12.5", ev_pct=12, line=12.5),
    ]

    deduped, summary = dedupe_correlated_recommendations(recommendations)

    assert summary["dropped_correlated_alternates"] == 1
    assert [rec["selection"] for rec in deduped] == ["Under 13", "Over 12.5"]
    assert deduped[0]["correlated_alternates_count"] == 1


def test_enrich_recommendation_shows_uncapped_high_ev_as_non_blocking_diagnostic() -> None:
    rec = enrich_recommendation(
        _rec(ev_pct=44, model_probability=0.54, implied_probability=0.49),
        context={"context_confidence": 0.9},
        clv_trend={"samples": 8, "avg_clv_implied_delta_pct": 0.6},
    )

    assert rec["raw_ev_pct"] == 44
    assert rec["display_ev_pct"] == 44
    assert rec["market_disagreement_pp"] == 5
    assert "high_raw_ev_review" in rec["review_flags"]
    assert "high_disagreement_review" not in rec["review_flags"]
    assert rec["adjusted_selection_status"] == "tracked"


def test_enrich_recommendation_keeps_high_disagreement_as_blocking_review() -> None:
    rec = enrich_recommendation(
        _rec(ev_pct=44, model_probability=0.62, implied_probability=0.48),
        context={"context_confidence": 0.9},
        clv_trend={"samples": 8, "avg_clv_implied_delta_pct": 0.6},
    )

    assert rec["raw_ev_pct"] == 44
    assert rec["display_ev_pct"] == 44
    assert rec["market_disagreement_pp"] == 14
    assert "high_raw_ev_review" in rec["review_flags"]
    assert "high_disagreement_review" in rec["review_flags"]
    assert rec["adjusted_selection_status"] == "watchlist"


def test_apply_tightening_requires_context_and_positive_clv_for_tracked() -> None:
    card = {
        "as_of": "2026-06-09T12:00:00+00:00",
        "recommendations": [_rec(ev_pct=18, selection_status="tracked")],
    }

    tightened = apply_tightening_to_card(card, context_by_game={}, clv_trends={})
    rec = tightened["recommendations"][0]

    assert rec["adjusted_selection_status"] == "watchlist"
    assert "missing_context" in rec["review_flags"]
    assert "clv_no_data" in rec["review_flags"]

    bet_ready = apply_tightening_to_card(
        card,
        context_by_game={123: {"context_confidence": 0.82}},
        clv_trends={"total:under": {"samples": 7, "avg_clv_implied_delta_pct": 0.2}},
    )

    assert bet_ready["recommendations"][0]["adjusted_selection_status"] == "tracked"


def test_refresh_failure_forces_diagnostic_only_card() -> None:
    card = {
        "status": "PRICED_EV",
        "recommendations": [{**_rec(), "stake": 25.0, "stake_units": 0.5}],
    }

    blocked = force_non_actionable_for_operational_failure(
        card,
        reason="pregame_refresh_failed",
    )

    rec = blocked["recommendations"][0]
    assert blocked["status"] == "WATCHLIST"
    assert rec["selection_status"] == "watchlist"
    assert rec["adjusted_selection_status"] == "watchlist"
    assert rec["stake"] == 0
    assert "pregame_refresh_failed" in rec["review_flags"]


def test_runline_is_forced_to_watchlist_zero_stake() -> None:
    card = {
        "status": "PRICED_EV",
        "as_of": "2026-06-09T12:00:00+00:00",
        "recommendations": [
            {
                **_rec(selection_status="tracked"),
                "market": "runline",
                "selection": "Home Club",
                "display_line": "Home Club -1.5",
                "line": -1.5,
                "side": "home",
                "stake": 25.0,
                "stake_units": 1.0,
                "shadow_mode": True,
            }
        ],
    }

    tightened = apply_tightening_to_card(
        card,
        context_by_game={123: {"context_confidence": 0.9}},
        clv_trends={"runline:home": {"samples": 7, "avg_clv_implied_delta_pct": 0.2}},
    )
    rec = tightened["recommendations"][0]

    assert tightened["status"] == "WATCHLIST"
    assert tightened["runline_shadow"]["actionable_candidates"] == 0
    assert rec["selection_status"] == "watchlist"
    assert rec["adjusted_selection_status"] == "watchlist"
    assert rec["stake"] == 0
    assert rec["stake_units"] == 0
    assert rec["actionable"] is False
    assert "runline_shadow_mode" in rec["review_flags"]


def test_side_family_dedupe_prefers_production_moneyline_over_shadow_runline() -> None:
    moneyline = {
        **_rec(ev_pct=5),
        "market": "moneyline",
        "selection": "Home Club",
        "display_line": "Home Club ML",
    }
    runline = {
        **_rec(ev_pct=20),
        "market": "runline",
        "selection": "Home Club",
        "display_line": "Home Club -1.5",
        "line": -1.5,
        "shadow_mode": True,
    }

    deduped, summary = dedupe_correlated_recommendations([runline, moneyline])

    assert [rec["market"] for rec in deduped] == ["moneyline"]
    assert summary["shadow_candidates_dropped"] == 1


def _rec(
    *,
    selection: str = "Under 12.5",
    ev_pct: float = 18,
    line: float = 12.5,
    selection_status: str = "tracked",
    model_probability: float = 0.54,
    implied_probability: float = 0.49,
) -> dict:
    return {
        "mlb_game_pk": 123,
        "market": "total",
        "selection": selection,
        "display_line": f"{selection} runs",
        "line": line,
        "ev_pct": ev_pct,
        "selection_status": selection_status,
        "model_probability": model_probability,
        "implied_probability": implied_probability,
    }
