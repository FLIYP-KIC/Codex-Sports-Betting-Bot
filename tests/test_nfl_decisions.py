from __future__ import annotations

from datetime import datetime, timedelta, timezone

from nfl_betting_bot.decisions import (
    NFLBetPassPolicy,
    build_nfl_bet_pass_decision,
    polymarket_taker_fee,
)


NOW = datetime(2026, 9, 14, 18, 0, tzinfo=timezone.utc)


def test_polymarket_taker_fee_uses_symmetric_half_even_formula() -> None:
    assert polymarket_taker_fee(contracts=100, price=0.5) == 1.25
    assert polymarket_taker_fee(contracts=1, price=0.5) == 0.0125


def test_bet_pass_decision_can_issue_policy_capped_manual_bet() -> None:
    decision = build_nfl_bet_pass_decision(
        candidate=_candidate(),
        quote=_quote(),
        policy=_policy(),
        decided_at=NOW,
    )

    assert decision["decision"] == "BET"
    assert decision["reasons"] == []
    assert 0 < decision["recommended_risk_usd"] <= 10
    assert decision["recommended_contracts"] <= 100
    assert decision["executable_price"] == 0.52
    assert decision["executable_price"] <= decision["limit_price_ceiling"]
    assert decision["manual_execution_required"] is True
    assert decision["order_submission_enabled"] is False
    assert decision["operating_mode"] == "decision_support"


def test_bet_pass_decision_fails_closed_when_evidence_is_not_eligible() -> None:
    decision = build_nfl_bet_pass_decision(
        candidate={**_candidate(), "prospective_evidence_eligible": False},
        quote=_quote(),
        policy=_policy(),
        decided_at=NOW,
    )

    assert decision["decision"] == "PASS"
    assert decision["reasons"] == ["prospective_evidence_not_eligible"]
    assert decision["recommended_risk_usd"] == 0
    assert decision["recommended_contracts"] == 0
    assert decision["operating_mode"] == "zero_stake_shadow"


def test_bet_pass_decision_rejects_stale_wide_or_unpriced_quotes() -> None:
    decision = build_nfl_bet_pass_decision(
        candidate=_candidate(),
        quote={
            **_quote(),
            "observed_at": NOW - timedelta(minutes=10),
            "best_bid": 0.40,
            "best_ask": 0.51,
            "best_ask_quantity": None,
        },
        policy=_policy(),
        decided_at=NOW,
    )

    assert decision["decision"] == "PASS"
    assert set(decision["reasons"]) >= {
        "quote_stale",
        "market_spread_too_wide",
        "top_of_book_quantity_missing",
    }


def _candidate() -> dict:
    return {
        "canonical_event_id": "00000000-0000-0000-0000-000000000001",
        "market_key": "moneyline",
        "selection_key": "nfl:team:BUF",
        "line": None,
        "model_probability": 0.60,
        "model_eligible": True,
        "prospective_evidence_eligible": True,
        "rules_verified": True,
        "kickoff": NOW + timedelta(hours=2),
    }


def _quote() -> dict:
    return {
        "market_id": "market-1",
        "side_id": "side-1",
        "market_slug": "nfl-buf-example",
        "match_status": "matched",
        "best_bid": 0.50,
        "best_ask": 0.51,
        "best_ask_quantity": 100.0,
        "observed_at": NOW - timedelta(seconds=30),
    }


def _policy() -> NFLBetPassPolicy:
    return NFLBetPassPolicy(
        bankroll_usd=1000,
        maximum_risk_usd=10,
    )
