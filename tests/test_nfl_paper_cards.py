from __future__ import annotations

import inspect
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

import nfl_betting_bot.cli as nfl_cli
import nfl_betting_bot.paper_cards as paper_cards
from nfl_betting_bot.cli import app
from nfl_betting_bot.paper_cards import (
    NFLPaperCardContractError,
    build_nfl_paper_card,
    load_nfl_paper_card_policy,
)


ROOT = Path(__file__).resolve().parents[1]
POLICY_FILE = ROOT / "docs/model-policies/nfl-paper-moneyline-v0.1.0.json"
MIGRATION = ROOT / "infra/postgres/migrations/028_nfl_paper_card_contract.sql"
LEDGER_MIGRATION = ROOT / "infra/postgres/migrations/026_nfl_paper_ledger.sql"
CUTOFF = datetime(2026, 9, 27, 18, 30, tzinfo=timezone.utc)
KICKOFF = CUTOFF + timedelta(minutes=90)


def test_card_builds_one_bet_and_one_pass_from_exact_immutable_quotes() -> None:
    policy = load_nfl_paper_card_policy(POLICY_FILE)
    batch = build_nfl_paper_card(
        run=_run(policy),
        predictions=_predictions(),
        quote_candidates=[_quote("home", ask=0.50), _quote("away", ask=0.50)],
        policy=policy,
        evaluated_at=CUTOFF + timedelta(seconds=45),
    )

    assert batch.pending_prediction_ids == ()
    assert batch.summary["decision_counts"] == {
        "PAPER_BET": 1,
        "PASS": 1,
        "UNAVAILABLE": 0,
    }
    home = next(row for row in batch.decisions if row["selection_key"].endswith("BUF"))
    away = next(row for row in batch.decisions if row["selection_key"].endswith("MIA"))
    assert home["decision"] == "PAPER_BET"
    assert home["model_eligible"] is False
    assert home["prospective_evidence_eligible"] is False
    assert home["rules_verified"] is True
    assert home["flat_stake_units"] == 1
    assert 0 < home["policy_stake_units"] <= 1
    assert home["cash_stake_usd"] == 0
    assert home["order_submission_enabled"] is False
    assert home["raw"]["venue_fair_probability"] == pytest.approx(0.63)
    assert home["raw"]["fee_per_contract"] == 0.0125
    assert away["decision"] == "PASS"
    assert away["reasons"] == ["net_edge_below_policy_minimum"]
    assert away["flat_stake_units"] == 0
    assert away["policy_stake_units"] == 0


def test_missing_quote_waits_for_grace_then_terminalizes_every_selection() -> None:
    policy = load_nfl_paper_card_policy(POLICY_FILE)
    before_grace = build_nfl_paper_card(
        run=_run(policy),
        predictions=_predictions(),
        quote_candidates=[],
        policy=policy,
        evaluated_at=CUTOFF + timedelta(minutes=4),
    )
    after_grace = build_nfl_paper_card(
        run=_run(policy),
        predictions=_predictions(),
        quote_candidates=[],
        policy=policy,
        evaluated_at=CUTOFF + timedelta(minutes=6),
    )

    assert before_grace.decisions == ()
    assert len(before_grace.pending_prediction_ids) == 2
    assert after_grace.pending_prediction_ids == ()
    assert len(after_grace.decisions) == 2
    assert {row["decision"] for row in after_grace.decisions} == {"UNAVAILABLE"}
    assert all(row["model_probability"] is None for row in after_grace.decisions)
    assert all(row["reasons"] == ["polymarket_t90_quote_missing"] for row in after_grace.decisions)


def test_unavailable_predictions_preserve_denominator_without_waiting_for_price() -> None:
    policy = load_nfl_paper_card_policy(POLICY_FILE)
    predictions = [
        {
            **row,
            "model_probability": None,
            "push_probability": 0.0,
            "availability_status": "unavailable",
            "missing_reason": "model_artifact_missing",
            "prediction": {"missing_reasons": ["model_artifact_missing"]},
        }
        for row in _predictions()
    ]
    batch = build_nfl_paper_card(
        run=_run(policy),
        predictions=predictions,
        quote_candidates=[],
        policy=policy,
        evaluated_at=CUTOFF,
    )

    assert len(batch.decisions) == 2
    assert all(row["decision"] == "UNAVAILABLE" for row in batch.decisions)
    assert all(row["reasons"] == ["model_artifact_missing"] for row in batch.decisions)


def test_rule_spread_liquidity_and_freshness_gates_fail_closed() -> None:
    policy = load_nfl_paper_card_policy(POLICY_FILE)
    home = _quote(
        "home",
        ask=0.50,
        observed_at=CUTOFF - timedelta(minutes=4),
        bid=0.40,
        quantity=1.0,
        market_raw={"sportsMarketType": "football_team_full_game_winner"},
    )
    batch = build_nfl_paper_card(
        run=_run(policy),
        predictions=_predictions(),
        quote_candidates=[home, _quote("away", ask=0.50)],
        policy=policy,
        evaluated_at=CUTOFF + timedelta(seconds=45),
    )

    decision = next(row for row in batch.decisions if row["selection_key"].endswith("BUF"))
    assert decision["decision"] == "PASS"
    assert set(decision["reasons"]) >= {
        "quote_stale",
        "market_spread_too_wide",
        "top_of_book_quantity_too_small",
        "market_rules_not_verified",
    }


def test_quote_selection_is_earliest_valid_not_most_favorable() -> None:
    policy = load_nfl_paper_card_policy(POLICY_FILE)
    earlier = _quote("home", ask=0.54, snapshot_id=11, fetched_seconds=5)
    later = _quote("home", ask=0.40, snapshot_id=12, fetched_seconds=15)
    batch = build_nfl_paper_card(
        run=_run(policy),
        predictions=_predictions(),
        quote_candidates=[later, earlier, _quote("away", ask=0.50)],
        policy=policy,
        evaluated_at=CUTOFF + timedelta(seconds=45),
    )

    home = next(row for row in batch.decisions if row["selection_key"].endswith("BUF"))
    assert home["polymarket_price_snapshot_id"] == 11
    assert home["entry_probability"] == 0.54


def test_existing_terminal_identity_is_not_rederived() -> None:
    policy = load_nfl_paper_card_policy(POLICY_FILE)
    batch = build_nfl_paper_card(
        run=_run(policy),
        predictions=_predictions(),
        quote_candidates=[_quote("away", ask=0.50)],
        policy=policy,
        evaluated_at=CUTOFF + timedelta(minutes=6),
        terminal_prediction_ids=("prediction-home",),
    )

    assert len(batch.decisions) == 1
    assert batch.decisions[0]["paper_prediction_id"] == "prediction-away"
    assert batch.summary["already_terminal_count"] == 1


def test_card_rejects_cross_run_prediction_and_never_imports_an_order_client() -> None:
    policy = load_nfl_paper_card_policy(POLICY_FILE)
    predictions = _predictions()
    predictions[0] = {**predictions[0], "run_key": "wrong-run"}

    with pytest.raises(NFLPaperCardContractError, match="outside the moneyline run"):
        build_nfl_paper_card(
            run=_run(policy),
            predictions=predictions,
            quote_candidates=[],
            policy=policy,
            evaluated_at=CUTOFF,
        )
    source = inspect.getsource(paper_cards)
    assert "PolymarketUSClient" not in source
    assert "submit_order" not in source


def test_card_rejects_an_inconsistent_two_selection_probability_simplex() -> None:
    policy = load_nfl_paper_card_policy(POLICY_FILE)
    predictions = _predictions()
    predictions[1] = {**predictions[1], "model_probability": 0.50}

    with pytest.raises(NFLPaperCardContractError, match="not a simplex"):
        build_nfl_paper_card(
            run=_run(policy),
            predictions=predictions,
            quote_candidates=[],
            policy=policy,
            evaluated_at=CUTOFF,
        )


def test_card_migration_allows_missing_quote_terminal_and_blocks_backfill() -> None:
    sql = MIGRATION.read_text()
    ledger_sql = LEDGER_MIGRATION.read_text()

    assert "NEW.decision <> 'UNAVAILABLE'" in sql
    assert "unavailable paper decision requires an unavailable prediction" not in sql
    assert "requested_snapshot_at <> prediction_record.as_of" in sql
    assert "polymarket_record.fetched_at > NEW.decided_at" in sql
    assert "validate_nfl_paper_decision_creation_clock" in sql
    assert "new paper decisions cannot be created at or after kickoff" in sql
    assert "WHERE decision_key = NEW.decision_key" in sql
    assert "polymarket_record.snapshot_role <> 'close'" in ledger_sql
    assert "polymarket_record.market_id <> entry_polymarket_record.market_id" in ledger_sql
    assert "polymarket_record.side_id <> entry_polymarket_record.side_id" in ledger_sql


def test_paper_card_cli_is_dry_run_first_and_cycle_is_provider_free(monkeypatch) -> None:
    policy = load_nfl_paper_card_policy(POLICY_FILE)
    store = _Store(policy)
    monkeypatch.setattr(
        nfl_cli,
        "load_settings",
        lambda: SimpleNamespace(database_url="postgresql://fixture"),
    )
    monkeypatch.setattr(nfl_cli, "PostgresStore", lambda _database_url: store)
    runner = CliRunner()

    single = runner.invoke(
        app,
        [
            "paper-card",
            "--run-key",
            "run-1",
            "--evaluated-at",
            (CUTOFF + timedelta(seconds=45)).isoformat(),
        ],
    )
    cycle = runner.invoke(
        app,
        [
            "paper-card-cycle",
            "--cohort-key",
            "cohort-1",
            "--as-of",
            (CUTOFF + timedelta(seconds=45)).isoformat(),
        ],
    )

    assert single.exit_code == 0, single.output
    assert cycle.exit_code == 0, cycle.output
    single_payload = json.loads(single.output)
    cycle_payload = json.loads(cycle.output)
    assert single_payload["mode"] == "dry_run"
    assert single_payload["summary"]["terminal_decision_count"] == 2
    assert cycle_payload["mode"] == "dry_run"
    assert cycle_payload["provider_requests_made"] == 0
    assert cycle_payload["order_submission_enabled"] is False
    assert store.insert_calls == 0


def _run(policy) -> dict:
    return {
        "run_key": "run-1",
        "snapshot_role": "t90",
        "scheduled_for": CUTOFF,
        "policy_version": policy.prediction_policy.policy_version,
        "policy_sha256": policy.prediction_policy.policy_sha256,
        "run_manifest": {
            "market_scope": {
                "selection_keys": ["nfl:team:BUF", "nfl:team:MIA"],
            }
        },
        "operating_mode": "zero_stake_paper",
        "cash_stakes_enabled": False,
        "order_submission_enabled": False,
    }


def _predictions() -> list[dict]:
    common = {
        "run_key": "run-1",
        "canonical_event_id": "00000000-0000-0000-0000-000000000001",
        "snapshot_role": "t90",
        "market_family": "moneyline",
        "market_key": "moneyline",
        "period_key": "full_game",
        "participant_key": None,
        "line": None,
        "push_probability": 0.02,
        "as_of": CUTOFF,
        "availability_status": "available",
        "missing_reason": None,
        "model_eligible": False,
        "prediction": {"missing_reasons": []},
        "operating_mode": "zero_stake_paper",
        "created_at": CUTOFF + timedelta(seconds=20),
    }
    return [
        {
            **common,
            "id": "prediction-home",
            "selection_key": "nfl:team:BUF",
            "model_probability": 0.62,
        },
        {
            **common,
            "id": "prediction-away",
            "selection_key": "nfl:team:MIA",
            "model_probability": 0.36,
        },
    ]


def _quote(
    side: str,
    *,
    ask: float,
    bid: float | None = None,
    quantity: float | None = 20.0,
    snapshot_id: int | None = None,
    fetched_seconds: int = 10,
    observed_at: datetime | None = None,
    market_raw: dict | None = None,
) -> dict:
    home = side == "home"
    rules = (
        "This market will settle to the winner of the NFL game. Overtime is included if "
        "played. If the game ends in a tie, the market will settle to $0.50."
    )
    return {
        "paper_prediction_id": f"prediction-{side}",
        "id": snapshot_id or (1 if home else 2),
        "sport_key": "nfl",
        "canonical_event_id": "00000000-0000-0000-0000-000000000001",
        "market_id": "market-1",
        "side_id": f"side-{side}",
        "market_slug": "nfl-buf-mia-moneyline",
        "snapshot_role": "t90",
        "observed_at": observed_at or CUTOFF - timedelta(seconds=30),
        "requested_snapshot_at": CUTOFF,
        "fetched_at": CUTOFF + timedelta(seconds=fetched_seconds),
        "best_bid": ask - 0.02 if bid is None else bid,
        "best_ask": ask,
        "best_bid_quantity": 20.0,
        "best_ask_quantity": quantity,
        "american_odds": 100,
        "snapshot_sha256": str(snapshot_id or (1 if home else 2)) * 64,
        "market_type": "moneyline",
        "linked_selection_key": "nfl:team:BUF" if home else "nfl:team:MIA",
        "line": None,
        "match_status": "matched",
        "confidence": 0.99,
        "game_link_raw": {},
        "market_active": True,
        "market_closed": False,
        "market_archived": False,
        "market_raw": market_raw
        if market_raw is not None
        else {
            "sportsMarketType": "football_team_full_game_winner",
            "rules": rules,
        },
    }


class _Store:
    def __init__(self, policy) -> None:
        self.run = {**_run(policy), "cohort_key": "cohort-1"}
        self.insert_calls = 0

    def fetch_nfl_paper_runs(self, *, run_key=None, cohort_key=None, limit=100):
        if run_key is not None and run_key != self.run["run_key"]:
            return []
        if cohort_key is not None and cohort_key != self.run["cohort_key"]:
            return []
        return [self.run]

    def fetch_nfl_paper_predictions(self, *, run_key):
        assert run_key == self.run["run_key"]
        return _predictions()

    def fetch_nfl_paper_decisions(self, *, run_key, **_kwargs):
        assert run_key == self.run["run_key"]
        return []

    def fetch_nfl_paper_polymarket_quote_candidates(self, *, run_key):
        assert run_key == self.run["run_key"]
        return [_quote("home", ask=0.50), _quote("away", ask=0.50)]

    def insert_nfl_paper_decisions(self, records):
        self.insert_calls += 1
        return len(tuple(records))
