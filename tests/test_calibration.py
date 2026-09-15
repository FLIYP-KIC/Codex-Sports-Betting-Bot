from __future__ import annotations

from datetime import datetime, timedelta, timezone

from mlb_betting_bot.calibration import (
    apply_paper_gate_to_card,
    classify_recommendation,
    default_ev_policy,
    ev_policy_from_backtest_metrics,
)


def test_ev_policy_selects_lowest_profitable_market_threshold() -> None:
    metrics = {
        "ev_threshold_sensitivity": [
            {
                "threshold_pct": 30,
                "by_market": {
                    "moneyline": {"bets": 200, "roi_pct": 1.2},
                    "total": {"bets": 200, "roi_pct": -0.4},
                },
            },
            {
                "threshold_pct": 40,
                "by_market": {
                    "moneyline": {"bets": 150, "roi_pct": 2.0},
                    "total": {"bets": 125, "roi_pct": 3.0},
                },
            },
        ]
    }

    policy = ev_policy_from_backtest_metrics(metrics, min_roi_pct=0, min_bets=100)

    assert policy.tracked_thresholds["moneyline"] == 30
    assert policy.tracked_thresholds["total"] == 40


def test_classify_recommendation_tracks_watchlist_and_stale() -> None:
    policy = default_ev_policy()
    as_of = datetime(2026, 6, 9, 14, 0, tzinfo=timezone.utc)

    tracked = classify_recommendation(
        {"market": "moneyline", "ev_pct": 35, "last_update": as_of.isoformat()},
        policy=policy,
        as_of=as_of,
    )
    stale = classify_recommendation(
        {
            "market": "moneyline",
            "ev_pct": 35,
            "last_update": (as_of - timedelta(hours=4)).isoformat(),
        },
        policy=policy,
        as_of=as_of,
    )
    watchlist = classify_recommendation(
        {"market": "moneyline", "ev_pct": 4, "last_update": as_of.isoformat()},
        policy=policy,
        as_of=as_of,
    )

    assert tracked["selection_status"] == "tracked"
    assert stale["selection_status"] == "watchlist"
    assert "stale_odds" in stale["calibration"]["reasons"]
    assert watchlist["selection_status"] == "watchlist"


def test_runline_policy_is_watchlist_only_until_explicit_promotion() -> None:
    as_of = datetime(2026, 6, 9, 14, 0, tzinfo=timezone.utc)

    recommendation = classify_recommendation(
        {
            "market": "runline",
            "ev_pct": 25,
            "last_update": as_of.isoformat(),
        },
        as_of=as_of,
    )

    assert recommendation["selection_status"] == "watchlist"
    assert recommendation["calibration"]["tracked_threshold_pct"] == 999
    assert recommendation["calibration"]["watchlist_threshold_pct"] == 3


def test_policy_rejects_prices_outside_tracked_band_even_with_high_ev() -> None:
    as_of = datetime(2026, 9, 14, 14, 0, tzinfo=timezone.utc)

    accepted = classify_recommendation(
        {
            "market": "moneyline",
            "odds": 125,
            "ev_pct": 8,
            "last_update": as_of.isoformat(),
        },
        as_of=as_of,
    )
    rejected = classify_recommendation(
        {
            "market": "total",
            "odds": 126,
            "ev_pct": 20,
            "last_update": as_of.isoformat(),
        },
        as_of=as_of,
    )

    assert accepted["selection_status"] == "tracked"
    assert rejected["selection_status"] == "do-not-bet"
    heavy_favorite = classify_recommendation(
        {
            "market": "moneyline",
            "odds": -201,
            "ev_pct": 20,
            "last_update": as_of.isoformat(),
        },
        as_of=as_of,
    )

    assert rejected["calibration"]["min_tracked_american_odds"] == -200
    assert rejected["calibration"]["max_tracked_american_odds"] == 125
    assert "odds_outside_tracked_band" in rejected["calibration"]["reasons"]
    assert heavy_favorite["selection_status"] == "do-not-bet"


def test_apply_paper_gate_to_card_adds_policy_summary() -> None:
    card = {
        "as_of": "2026-06-09T14:00:00+00:00",
        "summary": "old",
        "recommendations": [
            {"market": "moneyline", "ev_pct": 31, "last_update": "2026-06-09T13:30:00+00:00"},
            {"market": "total", "ev_pct": 4, "last_update": "2026-06-09T13:30:00+00:00"},
        ],
    }

    updated = apply_paper_gate_to_card(card)

    assert updated["calibration_policy"]["selection_counts"] == {
        "tracked": 1,
        "watchlist": 1,
    }
    assert "calibrated tracked" in updated["summary"]
