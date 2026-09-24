from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg.errors import RaiseException

from mlb_betting_bot.storage import PostgresStore
from nfl_betting_bot.prospective import build_nfl_prospective_cohort_manifest


MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "infra"
    / "postgres"
    / "migrations"
    / "026_nfl_paper_ledger.sql"
)


def test_nfl_paper_migration_declares_zero_cash_append_only_contract() -> None:
    sql = MIGRATION.read_text()

    for table in (
        "nfl_paper_runs",
        "nfl_paper_predictions",
        "nfl_paper_decisions",
        "nfl_paper_settlements",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
    assert "decision IN ('PAPER_BET', 'PASS', 'UNAVAILABLE')" in sql
    assert "CHECK (cash_stake_usd = 0)" in sql
    assert "CHECK (cash_profit_usd = 0)" in sql
    assert "CHECK (live_action_eligible = false)" in sql
    assert "CHECK (order_submission_enabled = false)" in sql
    assert "NFL paper ledger is immutable" in sql
    assert "nfl-prospective-v0.2.0" in sql
    assert "paper prediction timestamp does not match its cutoff role" in sql


def test_nfl_paper_storage_inserts_are_idempotent_and_serialize_evidence() -> None:
    store = RecordingPaperStore()
    now = datetime(2026, 9, 24, 23, 0, tzinfo=timezone.utc)
    run = _run_record(now)
    prediction = _prediction_record(now)
    decision = _decision_record(now)
    settlement = _settlement_record(now)

    assert store.insert_nfl_paper_run(run) == 1
    assert store.insert_nfl_paper_run(run) == 0
    assert store.insert_nfl_paper_predictions([prediction]) == 1
    assert store.insert_nfl_paper_predictions([prediction]) == 0
    assert store.insert_nfl_paper_decisions([decision]) == 1
    assert store.insert_nfl_paper_decisions([decision]) == 0
    assert store.insert_nfl_paper_settlements([settlement]) == 1
    assert store.insert_nfl_paper_settlements([settlement]) == 0

    assert _insert_params(store, "nfl_paper_runs")["run_manifest"] == (
        '{"market_family": "moneyline"}'
    )
    assert _insert_params(store, "nfl_paper_predictions")["prediction"] == (
        '{"missing": true}'
    )
    assert _insert_params(store, "nfl_paper_decisions")["reasons"] == (
        '["missing_price"]'
    )
    assert _insert_params(store, "nfl_paper_settlements")["raw"] == (
        '{"source": "nflverse", "settlement_policy_sha256": '
        '"dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd", '
        '"outcome_observation_sha256": '
        '"eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", '
        '"settlement_basis_sha256": '
        '"ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"}'
    )

    with pytest.raises(ValueError, match="divergent immutable paper run replay"):
        store.insert_nfl_paper_run({**run, "run_manifest_sha256": "0" * 64})
    with pytest.raises(ValueError, match="divergent immutable paper prediction replay"):
        store.insert_nfl_paper_predictions(
            [{**prediction, "prediction_sha256": "0" * 64}]
        )
    with pytest.raises(ValueError, match="divergent immutable paper decision replay"):
        store.insert_nfl_paper_decisions([{**decision, "decision_sha256": "0" * 64}])
    with pytest.raises(ValueError, match="divergent immutable paper settlement replay"):
        store.insert_nfl_paper_settlements(
            [{**settlement, "settlement_sha256": "0" * 64}]
        )


@pytest.mark.skipif(
    os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
    reason="set RUN_POSTGRES_INTEGRATION=1 for the bounded Postgres release smoke",
)
def test_nfl_paper_lifecycle_is_enforced_by_postgres() -> None:
    database_url = os.getenv("POSTGRES_INTEGRATION_DATABASE_URL")
    assert database_url, (
        "POSTGRES_INTEGRATION_DATABASE_URL must name an isolated disposable database; "
        "release tests must never use the operational DATABASE_URL"
    )
    store = PostgresStore(database_url)
    suffix = uuid4().hex
    now = datetime.now(timezone.utc)
    kickoff = now + timedelta(seconds=8)
    provider_event_id = f"{kickoff.year}_97_SEA_LA"

    store.upsert_canonical_sports_participants(
        [
            {
                "sport_key": "nfl",
                "participant_type": "team",
                "canonical_key": "nfl:team:SEA",
                "display_name": "Seattle Seahawks",
                "metadata": {"release_test": True},
            },
            {
                "sport_key": "nfl",
                "participant_type": "team",
                "canonical_key": "nfl:team:LA",
                "display_name": "Los Angeles Rams",
                "metadata": {"release_test": True},
            },
        ]
    )
    store.upsert_canonical_sports_events(
        [
            {
                "sport_key": "nfl",
                "provider": "nflverse",
                "provider_event_id": provider_event_id,
                "season": kickoff.year,
                "season_phase": "REG",
                "week": 99,
                "event_date": kickoff.date(),
                "scheduled_start": kickoff,
                "home_participant_key": "nfl:team:LA",
                "away_participant_key": "nfl:team:SEA",
                "venue_key": None,
                "neutral_site": False,
                "status": "scheduled",
                "metadata": {"release_test": True},
            }
        ]
    )
    with store._connect() as conn:
        event_id = str(
            conn.execute(
                """
                SELECT id FROM canonical_sports_events
                WHERE sport_key = 'nfl' AND provider = 'nflverse'
                  AND provider_event_id = %s
                """,
                (provider_event_id,),
            ).fetchone()[0]
        )

    dependencies = {
        name: {
            "filename": f"{name}.json",
            "sha256": character * 64,
            "eligible": False,
            "operating_mode": "zero_stake_shadow",
        }
        for name, character in (
            ("phase4_model_card", "a"),
            ("phase5_opportunity_card", "b"),
            ("phase5_coupled_card", "c"),
        )
    }
    source_commit = "d" * 40
    cohort_key = f"paper-release-{suffix}"
    manifest = build_nfl_prospective_cohort_manifest(
        cohort_key=cohort_key,
        season=kickoff.year,
        starts_at=now,
        ends_at=kickoff + timedelta(days=1),
        dependencies=dependencies,
        source_commit=source_commit,
        nflverse_game_ids=(provider_event_id,),
        snapshot_roles=("t90",),
    )
    assert store.insert_nfl_prospective_cohort(manifest) == 1

    run_key = _digest(f"run:{suffix}")
    run = {
        **_run_record(kickoff - timedelta(minutes=90)),
        "run_key": run_key,
        "cohort_key": cohort_key,
        "cohort_manifest_sha256": manifest["manifest_sha256"],
        "source_commit": source_commit,
        "run_manifest": {
            "canonical_event_id": event_id,
            "nflverse_game_id": provider_event_id,
        },
        "run_manifest_sha256": _digest(f"manifest:{suffix}"),
    }
    assert store.insert_nfl_paper_run(run) == 1
    assert store.insert_nfl_paper_run(run) == 0

    prediction_key = _digest(f"prediction:{suffix}")
    prediction = {
        **_prediction_record(kickoff - timedelta(minutes=90)),
        "prediction_key": prediction_key,
        "prediction_sha256": _digest(f"prediction-sha:{suffix}"),
        "run_key": run_key,
        "canonical_event_id": event_id,
        "selection_key": "nfl:team:LA",
    }
    assert store.insert_nfl_paper_predictions([prediction]) == 1
    assert store.insert_nfl_paper_predictions([prediction]) == 0
    paper_prediction_id = store.fetch_nfl_paper_predictions(run_key=run_key)[0]["id"]

    decision_key = _digest(f"decision:{suffix}")
    decision = {
        **_decision_record(kickoff - timedelta(minutes=90)),
        "decision_key": decision_key,
        "decision_sha256": _digest(f"decision-sha:{suffix}"),
        "run_key": run_key,
        "paper_prediction_id": paper_prediction_id,
        "canonical_event_id": event_id,
        "selection_key": "nfl:team:LA",
        "expires_at": kickoff,
    }
    assert store.insert_nfl_paper_decisions([decision]) == 1
    assert store.insert_nfl_paper_decisions([decision]) == 0

    settlement = {
        **_settlement_record(kickoff + timedelta(seconds=1)),
        "settlement_key": _digest(f"settlement:{suffix}"),
        "settlement_sha256": _digest(f"settlement-sha:{suffix}"),
        "decision_key": decision_key,
        "official_result_observed_at": kickoff + timedelta(seconds=1),
    }
    with pytest.raises(RaiseException, match="cannot be created before kickoff"):
        store.insert_nfl_paper_settlements([settlement])

    feature_sha256 = _digest(f"feature:{suffix}")
    feature_manifest_sha256 = _digest(f"feature-manifest:{suffix}")
    assert (
        store.insert_sports_feature_snapshot(
            {
                "sport_key": "nfl",
                "canonical_event_id": event_id,
                "feature_version": "nfl-game-pregame-v0.2.0",
                "cutoff_role": "t90",
                "as_of": kickoff - timedelta(minutes=90),
                "source_cutoff": kickoff - timedelta(minutes=90, seconds=5),
                "features": {"home_rating": 0.1, "away_rating": -0.1},
                "missingness": {},
                "leakage_safe": True,
                "canonical_event_start": kickoff,
                "context_source_cutoff": kickoff - timedelta(minutes=91),
                "market_source_cutoff": kickoff - timedelta(minutes=90, seconds=5),
                "baseline_source_cutoff": kickoff - timedelta(days=1),
                "source_manifest": {
                    "nflverse_schedule_lines_used_as_prices": False,
                    "release_test": True,
                },
                "source_manifest_sha256": feature_manifest_sha256,
                "feature_sha256": feature_sha256,
                "operating_mode": "zero_stake_shadow",
            }
        )
        == 1
    )
    with store._connect() as conn:
        feature_snapshot_id = conn.execute(
            "SELECT id FROM sports_feature_snapshots WHERE feature_sha256 = %s",
            (feature_sha256,),
        ).fetchone()[0]

    raw_payload_id = store.save_raw_payload(
        "polymarket_us",
        "/fixture/nfl-paper",
        {"release_test": True},
        {"release_test": True},
    )
    market_id = f"paper-market-{suffix}"
    side_id = f"paper-side-{suffix}"
    snapshot_sha256 = _digest(f"snapshot:{suffix}")
    quote_observed_at = kickoff - timedelta(minutes=90, seconds=1)
    assert store.upsert_polymarket_data(
        {
            "sport_key": "nfl",
            "markets": [
                {
                    "sport_key": "nfl",
                    "market_id": market_id,
                    "slug": market_id,
                    "question": "Release test moneyline",
                    "event_id": f"paper-event-{suffix}",
                    "event_slug": f"paper-event-{suffix}",
                    "event_title": "Seattle at Los Angeles",
                    "category": "sports",
                    "sports_market_type": "moneyline",
                    "line": None,
                    "game_start_time": kickoff,
                    "start_date": now,
                    "end_date": kickoff,
                    "active": True,
                    "closed": False,
                    "archived": False,
                    "raw": {"release_test": True},
                }
            ],
            "sides": [
                {
                    "side_id": side_id,
                    "market_id": market_id,
                    "identifier": side_id,
                    "description": "Seattle Seahawks",
                    "side_label": "nfl:team:SEA",
                    "long_side": True,
                    "team_id": 1,
                    "team_name": "Seattle Seahawks",
                    "latest_price": 0.48,
                    "raw": {"release_test": True},
                }
            ],
            "snapshots": [
                {
                    "sport_key": "nfl",
                    "canonical_event_id": event_id,
                    "market_id": market_id,
                    "side_id": side_id,
                    "market_slug": market_id,
                    "side_label": "nfl:team:SEA",
                    "price": 0.48,
                    "implied_probability": 0.48,
                    "american_odds": 108,
                    "best_bid": 0.47,
                    "best_ask": 0.48,
                    "current_price": 0.475,
                    "last_trade_price": 0.47,
                    "bid_depth": 2,
                    "ask_depth": 2,
                    "best_bid_quantity": 10,
                    "best_ask_quantity": 12,
                    "book": {"release_test": True},
                    "raw": {"release_test": True},
                    "fetched_at": kickoff - timedelta(minutes=90),
                    "snapshot_role": "t90",
                    "observed_at": quote_observed_at,
                    "requested_snapshot_at": kickoff - timedelta(minutes=90),
                    "canonical_event_start": kickoff,
                    "raw_provider_payload_id": raw_payload_id,
                    "snapshot_sha256": snapshot_sha256,
                }
            ],
            "links": [
                {
                    "sport_key": "nfl",
                    "canonical_event_id": event_id,
                    "market_id": market_id,
                    "side_id": side_id,
                    "market_slug": market_id,
                    "game_date": kickoff.date(),
                    "mlb_game_pk": None,
                    "market_type": "moneyline",
                    "selection": "Seattle Seahawks",
                    "side_label": "nfl:team:SEA",
                    "line": None,
                    "match_status": "matched",
                    "confidence": 0.99,
                    "match_reason": "release fixture",
                    "raw": {"selection_key": "nfl:team:SEA", "release_test": True},
                }
            ],
        }
    )["snapshots"] == 1
    with store._connect() as conn:
        polymarket_snapshot_id = conn.execute(
            "SELECT id FROM polymarket_price_snapshots WHERE snapshot_sha256 = %s",
            (snapshot_sha256,),
        ).fetchone()[0]

    available_prediction_key = _digest(f"available-prediction:{suffix}")
    available_prediction = {
        **_prediction_record(kickoff - timedelta(minutes=90)),
        "prediction_key": available_prediction_key,
        "prediction_sha256": _digest(f"available-prediction-sha:{suffix}"),
        "run_key": run_key,
        "canonical_event_id": event_id,
        "feature_snapshot_id": feature_snapshot_id,
        "model_probability": 0.60,
        "availability_status": "available",
        "missing_reason": None,
        "prediction": {"home_win_probability": 0.60},
    }
    assert store.insert_nfl_paper_predictions([available_prediction]) == 1
    available_prediction_id = next(
        row["id"]
        for row in store.fetch_nfl_paper_predictions(run_key=run_key)
        if row["prediction_key"] == available_prediction_key
    )

    paper_bet_key = _digest(f"paper-bet:{suffix}")
    paper_bet = {
        **_decision_record(kickoff - timedelta(minutes=90) + timedelta(seconds=1)),
        "decision_key": paper_bet_key,
        "decision_sha256": _digest(f"paper-bet-sha:{suffix}"),
        "run_key": run_key,
        "paper_prediction_id": available_prediction_id,
        "canonical_event_id": event_id,
        "polymarket_price_snapshot_id": polymarket_snapshot_id,
        "venue_type": "prediction_market",
        "venue_key": "polymarket",
        "model_probability": 0.60,
        "entry_probability": 0.48,
        "american_odds": 108,
        "decimal_odds": 2.083333,
        "edge_probability": 0.12,
        "decision": "PAPER_BET",
        "reasons": [],
        "rules_verified": True,
        "quote_observed_at": quote_observed_at,
        "expires_at": kickoff,
        "flat_stake_units": 1,
        "policy_stake_units": 0.5,
    }
    assert paper_bet["model_eligible"] is False
    assert paper_bet["prospective_evidence_eligible"] is False
    assert store.insert_nfl_paper_decisions([paper_bet]) == 1

    seconds_until_kickoff = (kickoff - datetime.now(timezone.utc)).total_seconds()
    if seconds_until_kickoff > 0:
        time.sleep(seconds_until_kickoff + 0.1)
    settlement_clock = datetime.now(timezone.utc)
    settlement = {
        **settlement,
        "official_result_observed_at": settlement_clock,
        "settled_at": settlement_clock,
    }
    assert store.insert_nfl_paper_settlements([settlement]) == 1
    assert store.insert_nfl_paper_settlements([settlement]) == 0
    assert store.fetch_nfl_paper_settlements(run_key=run_key)[0]["result"] == "unavailable"

    paper_bet_settlement = {
        **_settlement_record(settlement_clock),
        "settlement_key": _digest(f"paper-bet-settlement:{suffix}"),
        "settlement_sha256": _digest(f"paper-bet-settlement-sha:{suffix}"),
        "decision_key": paper_bet_key,
        "result": "win",
        "outcome_value": 1,
        "official_result_observed_at": settlement_clock,
        "flat_profit_units": 1.083333,
        "policy_profit_units": 0.541667,
    }
    assert store.insert_nfl_paper_settlements([paper_bet_settlement]) == 1
    decisions = store.fetch_nfl_paper_decisions(run_key=run_key)
    assert {row["decision"] for row in decisions} == {"PAPER_BET", "UNAVAILABLE"}
    assert all(row["cash_stake_usd"] == 0 for row in decisions)
    assert all(row["live_action_eligible"] is False for row in decisions)

    past_kickoff = now - timedelta(days=1)
    past_provider_event_id = f"{past_kickoff.year}_96_SEA_LA"
    store.upsert_canonical_sports_events(
        [
            {
                "sport_key": "nfl",
                "provider": "nflverse",
                "provider_event_id": past_provider_event_id,
                "season": past_kickoff.year,
                "season_phase": "REG",
                "week": 98,
                "event_date": past_kickoff.date(),
                "scheduled_start": past_kickoff,
                "home_participant_key": "nfl:team:LA",
                "away_participant_key": "nfl:team:SEA",
                "venue_key": None,
                "neutral_site": False,
                "status": "final",
                "metadata": {"release_test": True},
            }
        ]
    )
    with store._connect() as conn:
        past_event_id = str(
            conn.execute(
                """
                SELECT id FROM canonical_sports_events
                WHERE sport_key = 'nfl' AND provider = 'nflverse'
                  AND provider_event_id = %s
                """,
                (past_provider_event_id,),
            ).fetchone()[0]
        )
    past_cohort_key = f"paper-past-{suffix}"
    past_manifest = build_nfl_prospective_cohort_manifest(
        cohort_key=past_cohort_key,
        season=past_kickoff.year,
        starts_at=past_kickoff - timedelta(days=1),
        ends_at=now + timedelta(minutes=1),
        dependencies=dependencies,
        source_commit=source_commit,
        nflverse_game_ids=(past_provider_event_id,),
        snapshot_roles=("t90",),
    )
    assert store.insert_nfl_prospective_cohort(past_manifest) == 1
    late_run = {
        **_run_record(past_kickoff - timedelta(minutes=90)),
        "run_key": _digest(f"late-run:{suffix}"),
        "cohort_key": past_cohort_key,
        "cohort_manifest_sha256": past_manifest["manifest_sha256"],
        "source_commit": source_commit,
        "run_manifest": {
            "canonical_event_id": past_event_id,
            "nflverse_game_id": past_provider_event_id,
        },
        "run_manifest_sha256": _digest(f"late-run-manifest:{suffix}"),
    }
    with pytest.raises(RaiseException, match="at or after kickoff"):
        store.insert_nfl_paper_run(late_run)

    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "UPDATE nfl_paper_decisions SET reasons = '[]'::jsonb "
                "WHERE decision_key = %s",
                (decision_key,),
            )


class RecordingPaperStore(PostgresStore):
    def __init__(self) -> None:
        self.database_url = "postgresql://example"
        self.connection = RecordingConnection()

    def _connect(self):
        return self.connection


class RecordingConnection:
    def __init__(self) -> None:
        self.hashes: dict[tuple[str, str], str] = {}
        self.calls: list[tuple[str, dict]] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, sql, params):
        self.calls.append((sql, params))
        if "INSERT INTO" in sql:
            table, key_name, hash_name = _ledger_identity(sql)
            identity = (table, str(params[key_name]))
            if identity in self.hashes:
                return RecordingCursor(None)
            self.hashes[identity] = str(params[hash_name])
            return RecordingCursor((params[key_name],))
        table, key_name, _ = _ledger_identity(sql)
        identity = (table, str(params[key_name]))
        value = self.hashes.get(identity)
        return RecordingCursor((value,) if value is not None else None)


class RecordingCursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


def _ledger_identity(sql: str) -> tuple[str, str, str]:
    identities = {
        "nfl_paper_runs": ("run_key", "run_manifest_sha256"),
        "nfl_paper_predictions": ("prediction_key", "prediction_sha256"),
        "nfl_paper_decisions": ("decision_key", "decision_sha256"),
        "nfl_paper_settlements": ("settlement_key", "settlement_sha256"),
    }
    for table, (key_name, hash_name) in identities.items():
        if table in sql:
            return table, key_name, hash_name
    raise AssertionError("unexpected SQL")


def _insert_params(store: RecordingPaperStore, table: str) -> dict:
    return next(params for sql, params in store.connection.calls if f"INSERT INTO {table}" in sql)


def _run_record(scheduled_for: datetime) -> dict:
    return {
        "run_key": "1" * 64,
        "protocol_version": "nfl-paper-v0.1.0",
        "cohort_key": "paper-test",
        "cohort_manifest_sha256": "2" * 64,
        "source_commit": "3" * 40,
        "snapshot_role": "t90",
        "scheduled_for": scheduled_for,
        "policy_version": "nfl-paper-policy-v0.1.0",
        "policy_sha256": "4" * 64,
        "model_version": "nfl-shadow-v0.1.0",
        "model_artifact_sha256": "5" * 64,
        "feature_version": "nfl-game-pregame-v0.2.0",
        "run_manifest": {"market_family": "moneyline"},
        "run_manifest_sha256": "6" * 64,
        "operating_mode": "zero_stake_paper",
        "cash_stakes_enabled": False,
        "order_submission_enabled": False,
    }


def _prediction_record(as_of: datetime) -> dict:
    return {
        "prediction_key": "7" * 64,
        "run_key": "1" * 64,
        "canonical_event_id": "00000000-0000-0000-0000-000000000001",
        "source_prospective_prediction_id": None,
        "feature_snapshot_id": None,
        "snapshot_role": "t90",
        "market_family": "moneyline",
        "market_key": "moneyline",
        "period_key": "full_game",
        "participant_key": None,
        "selection_key": "nfl:team:SEA",
        "line": None,
        "model_probability": None,
        "push_probability": 0,
        "as_of": as_of,
        "availability_status": "unavailable",
        "missing_reason": "missing_price",
        "model_eligible": False,
        "prediction": {"missing": True},
        "prediction_sha256": "8" * 64,
        "operating_mode": "zero_stake_paper",
    }


def _decision_record(decided_at: datetime) -> dict:
    return {
        "decision_key": "9" * 64,
        "run_key": "1" * 64,
        "paper_prediction_id": "00000000-0000-0000-0000-000000000002",
        "canonical_event_id": "00000000-0000-0000-0000-000000000001",
        "sports_market_quote_id": None,
        "polymarket_price_snapshot_id": None,
        "snapshot_role": "t90",
        "market_family": "moneyline",
        "market_key": "moneyline",
        "period_key": "full_game",
        "participant_key": None,
        "selection_key": "nfl:team:SEA",
        "line": None,
        "venue_type": "none",
        "venue_key": None,
        "model_probability": None,
        "entry_probability": None,
        "american_odds": None,
        "decimal_odds": None,
        "edge_probability": None,
        "decision": "UNAVAILABLE",
        "reasons": ["missing_price"],
        "model_eligible": False,
        "prospective_evidence_eligible": False,
        "rules_verified": False,
        "live_action_eligible": False,
        "quote_observed_at": None,
        "decided_at": decided_at,
        "expires_at": decided_at + timedelta(minutes=90),
        "flat_stake_units": 0,
        "policy_stake_units": 0,
        "cash_stake_usd": 0,
        "policy_version": "nfl-paper-policy-v0.1.0",
        "decision_sha256": "a" * 64,
        "operating_mode": "zero_stake_paper",
        "paper_only": True,
        "order_submission_enabled": False,
        "raw": {},
    }


def _settlement_record(settled_at: datetime) -> dict:
    return {
        "settlement_key": "b" * 64,
        "decision_key": "9" * 64,
        "settlement_version": 1,
        "supersedes_settlement_key": None,
        "result": "unavailable",
        "outcome_value": None,
        "official_result_source": "nflverse",
        "official_result_observed_at": settled_at - timedelta(hours=1),
        "rules_version": "nfl-paper-rules-v0.1.0",
        "closing_sports_market_quote_id": None,
        "closing_polymarket_price_snapshot_id": None,
        "closing_probability": None,
        "closing_american_odds": None,
        "clv_probability": None,
        "flat_profit_units": 0,
        "policy_profit_units": 0,
        "cash_profit_usd": 0,
        "settled_at": settled_at,
        "settlement_sha256": "c" * 64,
        "settlement_policy_sha256": "d" * 64,
        "outcome_observation_sha256": "e" * 64,
        "settlement_basis_sha256": "f" * 64,
        "raw": {
            "source": "nflverse",
            "settlement_policy_sha256": "d" * 64,
            "outcome_observation_sha256": "e" * 64,
            "settlement_basis_sha256": "f" * 64,
        },
    }


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()
