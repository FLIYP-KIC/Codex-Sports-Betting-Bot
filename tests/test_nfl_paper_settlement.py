from __future__ import annotations

import hashlib
import inspect
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from typer.testing import CliRunner

import nfl_betting_bot.cli as nfl_cli
import nfl_betting_bot.paper_settlement as paper_settlement
from nfl_betting_bot.cli import app
from nfl_betting_bot.defensive_labels import NFL_DEFENSIVE_MARKETS
from nfl_betting_bot.kicking_props import NFL_KICKING_PROP_MARKETS
from nfl_betting_bot.paper_settlement import (
    NFL_DERIVED_PLAYER_PROP_MARKETS,
    NFL_PLAYER_PROP_STAT_COLUMNS,
    NFLPaperOfficialOutcome,
    NFLPaperSettlementContractError,
    build_nfl_moneyline_paper_settlements,
    evaluate_nfl_paper_settlements,
    grade_nfl_player_prop,
    latest_nflverse_moneyline_outcomes,
    load_nfl_paper_settlement_policy,
    load_nflverse_moneyline_outcomes,
    load_nflverse_player_stat_observations,
    save_nfl_paper_evaluation_report,
)
from nfl_betting_bot.passing_props import NFL_PASSING_PROP_MARKETS
from nfl_betting_bot.receiving_props import NFL_RECEIVING_PROP_MARKETS
from nfl_betting_bot.rushing_props import NFL_RUSHING_PROP_MARKETS
from nfl_betting_bot.touchdown_props import NFL_TOUCHDOWN_PROP_MARKETS


ROOT = Path(__file__).resolve().parents[1]
POLICY_FILE = ROOT / "docs/model-policies/nfl-paper-settlement-v0.1.0.json"
MIGRATION = ROOT / "infra/postgres/migrations/029_nfl_paper_settlement_contract.sql"
EVENT_ID = "00000000-0000-0000-0000-000000000123"
KICKOFF = datetime(2026, 9, 27, 20, 5, tzinfo=timezone.utc)
OBSERVED = KICKOFF + timedelta(hours=4)


def test_official_outcome_loader_uses_complete_hashed_nflverse_evidence(
    tmp_path: Path,
) -> None:
    policy = load_nfl_paper_settlement_policy(POLICY_FILE)
    report = _write_report(tmp_path / "postgame.json")

    outcomes = load_nflverse_moneyline_outcomes([report], policy=policy)

    assert len(outcomes) == 1
    outcome = outcomes[0]
    assert outcome.nflverse_game_id == "2026_03_MIA_BUF"
    assert (outcome.home_score, outcome.away_score) == (24, 17)
    assert outcome.source == f"nflverse:schedules:{'a' * 64}"
    assert len(outcome.observation_sha256) == 64
    assert outcome.raw["pbp_checks"]["final_score_matches_schedule"] is True
    assert latest_nflverse_moneyline_outcomes(outcomes)[outcome.nflverse_game_id] == outcome

    incomplete = json.loads(report.read_text())
    incomplete["games"][0]["feed_complete"]["pbp"] = False
    incomplete_path = tmp_path / "incomplete.json"
    incomplete_path.write_text(json.dumps(incomplete))
    assert load_nflverse_moneyline_outcomes(
        [incomplete_path], policy=policy
    ) == ()


def test_moneyline_settlement_prices_win_loss_clv_and_unavailable() -> None:
    policy = load_nfl_paper_settlement_policy(POLICY_FILE)
    decisions = _decisions()
    batch = build_nfl_moneyline_paper_settlements(
        run=_run(policy),
        event=_event(),
        predictions=_predictions(),
        decisions=decisions,
        existing_settlements=[],
        closing_quote_candidates=_closing_quotes(),
        outcome=_outcome(),
        policy=policy,
        settled_at=OBSERVED + timedelta(minutes=1),
    )

    home = next(row for row in batch.settlements if row["decision_key"] == "home-key")
    away = next(row for row in batch.settlements if row["decision_key"] == "away-key")
    assert home["result"] == "win"
    assert home["outcome_value"] == 1
    assert home["flat_profit_units"] > 1
    assert home["policy_profit_units"] > 0
    assert home["clv_probability"] == pytest.approx(0.07)
    assert home["cash_profit_usd"] == 0
    assert away["result"] == "loss"
    assert away["flat_profit_units"] == 0
    assert away["policy_profit_units"] == 0
    assert away["clv_probability"] == pytest.approx(-0.07)
    assert batch.summary["closing_quote_count"] == 2
    assert batch.summary["provider_requests_made"] == 0
    assert all(row["settlement_version"] == 1 for row in batch.settlements)

    unavailable = [{**row} for row in decisions]
    unavailable[1] = {
        **unavailable[1],
        "decision": "UNAVAILABLE",
        "selection_key": "nfl:team:MIA",
        "venue_type": "none",
        "venue_key": None,
        "model_probability": None,
        "entry_probability": None,
        "flat_stake_units": 0.0,
        "policy_stake_units": 0.0,
        "raw": {},
    }
    unavailable_batch = build_nfl_moneyline_paper_settlements(
        run=_run(policy),
        event=_event(),
        predictions=_predictions(),
        decisions=unavailable,
        existing_settlements=[],
        closing_quote_candidates=_closing_quotes(),
        outcome=_outcome(),
        policy=policy,
        settled_at=OBSERVED + timedelta(minutes=1),
    )
    away_unavailable = next(
        row for row in unavailable_batch.settlements if row["decision_key"] == "away-key"
    )
    assert away_unavailable["result"] == "unavailable"
    assert away_unavailable["outcome_value"] is None
    assert away_unavailable["closing_probability"] is None


def test_polymarket_tie_is_a_half_payout_not_a_push() -> None:
    policy = load_nfl_paper_settlement_policy(POLICY_FILE)
    tie = _outcome(home_score=20, away_score=20)

    batch = build_nfl_moneyline_paper_settlements(
        run=_run(policy),
        event=_event(),
        predictions=_predictions(),
        decisions=_decisions(),
        existing_settlements=[],
        closing_quote_candidates=_closing_quotes(),
        outcome=tie,
        policy=policy,
        settled_at=OBSERVED + timedelta(minutes=1),
    )

    home = next(row for row in batch.settlements if row["decision_key"] == "home-key")
    assert home["result"] == "tie"
    assert home["outcome_value"] == 0.5
    assert home["flat_profit_units"] != 0


def test_explicit_official_void_refunds_paper_stakes() -> None:
    policy = load_nfl_paper_settlement_policy(POLICY_FILE)
    void_raw = {
        **_outcome().raw,
        "status": "void",
        "home_score": None,
        "away_score": None,
    }
    void = replace(
        _outcome(),
        status="void",
        home_score=None,
        away_score=None,
        observation_sha256=hashlib.sha256(
            json.dumps(void_raw, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        raw=void_raw,
    )

    batch = build_nfl_moneyline_paper_settlements(
        run=_run(policy),
        event=_event(),
        predictions=_predictions(),
        decisions=_decisions(),
        existing_settlements=[],
        closing_quote_candidates=_closing_quotes(),
        outcome=void,
        policy=policy,
        settled_at=OBSERVED + timedelta(minutes=1),
    )

    assert {row["result"] for row in batch.settlements} == {"void"}
    assert all(row["outcome_value"] is None for row in batch.settlements)
    assert all(row["flat_profit_units"] == 0 for row in batch.settlements)
    assert all(row["policy_profit_units"] == 0 for row in batch.settlements)


def test_thursday_score_correction_appends_and_same_result_is_idempotent() -> None:
    policy = load_nfl_paper_settlement_policy(POLICY_FILE)
    first = build_nfl_moneyline_paper_settlements(
        run=_run(policy),
        event=_event(),
        predictions=_predictions(),
        decisions=_decisions(),
        existing_settlements=[],
        closing_quote_candidates=_closing_quotes(),
        outcome=_outcome(),
        policy=policy,
        settled_at=OBSERVED + timedelta(minutes=1),
    )
    same = build_nfl_moneyline_paper_settlements(
        run=_run(policy),
        event=_event(),
        predictions=_predictions(),
        decisions=_decisions(),
        existing_settlements=first.settlements,
        closing_quote_candidates=_closing_quotes(),
        outcome=replace(_outcome(), report_sha256="f" * 64),
        policy=policy,
        settled_at=OBSERVED + timedelta(days=3),
    )
    assert same.settlements == ()
    assert len(same.unchanged_decision_keys) == 2

    corrected = _outcome(home_score=17, away_score=24, role="thursday_correction")
    second = build_nfl_moneyline_paper_settlements(
        run=_run(policy),
        event=_event(),
        predictions=_predictions(),
        decisions=_decisions(),
        existing_settlements=first.settlements,
        closing_quote_candidates=_closing_quotes(),
        outcome=corrected,
        policy=policy,
        settled_at=OBSERVED + timedelta(days=3),
    )
    assert all(row["settlement_version"] == 2 for row in second.settlements)
    assert all(row["supersedes_settlement_key"] for row in second.settlements)
    home = next(row for row in second.settlements if row["decision_key"] == "home-key")
    assert home["result"] == "loss"
    assert second.summary["correction_count"] == 2


def test_evaluation_reports_scoring_clv_availability_subgroups_and_drawdown(
    tmp_path: Path,
) -> None:
    policy = load_nfl_paper_settlement_policy(POLICY_FILE)
    batch = build_nfl_moneyline_paper_settlements(
        run=_run(policy),
        event=_event(),
        predictions=_predictions(),
        decisions=_decisions(),
        existing_settlements=[],
        closing_quote_candidates=_closing_quotes(),
        outcome=_outcome(),
        policy=policy,
        settled_at=OBSERVED + timedelta(minutes=1),
    )

    report = evaluate_nfl_paper_settlements(
        decisions=_decisions(),
        settlements=batch.settlements,
        policy=policy,
        evaluated_at=OBSERVED + timedelta(days=1),
        cohort_key="cohort-1",
    )

    assert report["overall"]["planned_observations"] == 2
    assert report["overall"]["settlement_coverage"] == 1
    assert report["overall"]["contract_brier"] is not None
    assert report["overall"]["contract_log_loss"] is not None
    assert report["overall"]["closing_line"]["coverage"] == 1
    assert report["overall"]["flat_returns"]["bets"] == 1
    assert report["overall"]["flat_returns"]["maximum_drawdown_units"] == 0
    assert {row["value"] for row in report["subgroups"]["side"]} == {"home", "away"}
    assert sum(row["count"] for row in report["calibration"]) == 2
    output = tmp_path / "evaluation.json"
    assert len(save_nfl_paper_evaluation_report(report, output)) == 64
    with pytest.raises(NFLPaperSettlementContractError, match="already exists"):
        save_nfl_paper_evaluation_report(report, output)


def test_player_stat_loader_and_prop_grader_use_exact_hashed_asset(tmp_path: Path) -> None:
    policy = load_nfl_paper_settlement_policy(POLICY_FILE)
    stats_path = tmp_path / "stats.parquet"
    row = {
        "game_id": "2026_03_MIA_BUF",
        "player_id": "00-001",
        "team": "BUF",
        "attempts": 37,
        "completions": 25,
        "passing_yards": 301,
        "passing_tds": 2,
        "passing_interceptions": 1,
        "carries": 4,
        "rushing_yards": 22,
        "receptions": 0,
        "receiving_yards": 0,
        "fg_made": 0,
        "pat_made": 0,
        "receiving_tds": 0,
        "rushing_tds": 1,
        "def_interceptions": 0,
        "def_sacks": 0,
        "def_tackles_solo": 0,
        "def_tackle_assists": 0,
    }
    pd.DataFrame([row]).to_parquet(stats_path, index=False)
    stats_sha = hashlib.sha256(stats_path.read_bytes()).hexdigest()
    report = _write_report(
        tmp_path / "player-report.json",
        extra_downloads=[
            {
                "dataset": "player_stats",
                "source_url": "https://github.com/nflverse/nflverse-data/releases/download/stats_player/stats_player_week_2026.parquet",
                "local_path": str(stats_path),
                "sha256": stats_sha,
                "fetched_at": OBSERVED.isoformat(),
            }
        ],
    )

    observations = load_nflverse_player_stat_observations(report, policy=policy)

    assert len(observations) == 1
    assert observations[0]["statistics"]["player_pass_yds"] == 301
    assert observations[0]["statistics"]["player_rush_reception_tds"] == 1
    assert grade_nfl_player_prop(
        market_key="player_pass_yds",
        selection_key="over",
        line=299.5,
        observation=observations[0],
    ) == ("win", 301.0)
    assert grade_nfl_player_prop(
        market_key="player_pass_attempts",
        selection_key="under",
        line=37,
        observation=observations[0],
    ) == ("push", 37.0)
    negative_yards = {
        **observations[0],
        "statistics": {
            **observations[0]["statistics"],
            "player_rush_yds": -2.0,
        },
    }
    assert grade_nfl_player_prop(
        market_key="player_rush_yds",
        selection_key="under",
        line=0.5,
        observation=negative_yards,
    ) == ("win", -2.0)

    stats_path.write_bytes(b"drift")
    with pytest.raises(NFLPaperSettlementContractError, match="no longer matches"):
        load_nflverse_player_stat_observations(report, policy=policy)


def test_player_stat_grader_covers_every_declared_prop_family_market() -> None:
    declared = set().union(
        NFL_PASSING_PROP_MARKETS,
        NFL_RUSHING_PROP_MARKETS,
        NFL_RECEIVING_PROP_MARKETS,
        NFL_KICKING_PROP_MARKETS,
        NFL_TOUCHDOWN_PROP_MARKETS,
        NFL_DEFENSIVE_MARKETS,
    )
    gradeable = set(NFL_PLAYER_PROP_STAT_COLUMNS) | set(
        NFL_DERIVED_PLAYER_PROP_MARKETS
    )

    assert gradeable == declared


def test_phase4_migration_and_module_preserve_paper_only_boundary() -> None:
    sql = MIGRATION.read_text()
    source = inspect.getsource(paper_settlement)

    assert "'tie'" in sql
    assert "new paper settlements cannot be created before kickoff" in sql
    assert "paper settlement requires Phase 4 evidence hashes" in sql
    assert "paper settlement must append to the latest version" in sql
    assert "requested_snapshot_at" in sql
    assert "statement_timestamp()" in sql
    assert "PolymarketUSClient" not in source
    assert "submit_order" not in source


def test_settlement_cli_is_dry_run_first_and_provider_free(
    tmp_path: Path, monkeypatch
) -> None:
    policy = load_nfl_paper_settlement_policy(POLICY_FILE)
    store = _Store(policy)
    report = _write_report(tmp_path / "postgame.json")
    monkeypatch.setattr(
        nfl_cli,
        "load_settings",
        lambda: SimpleNamespace(database_url="postgresql://fixture"),
    )
    monkeypatch.setattr(nfl_cli, "PostgresStore", lambda _database_url: store)

    result = CliRunner().invoke(
        app,
        [
            "paper-settlement",
            "--run-key",
            "run-1",
            "--refresh-report",
            str(report),
            "--settled-at",
            (OBSERVED + timedelta(minutes=1)).isoformat(),
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["mode"] == "dry_run"
    assert payload["summary"]["new_settlement_count"] == 2
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert payload["order_submission_enabled"] is False
    assert store.insert_calls == 0


def _write_report(
    path: Path,
    *,
    home_score: int = 24,
    away_score: int = 17,
    role: str = "postgame",
    extra_downloads: list[dict] | None = None,
) -> Path:
    report = {
        "schema_version": 1,
        "refresh_version": "nflverse-current-season-refresh-v0.1.0",
        "season": 2026,
        "as_of": OBSERVED.isoformat(),
        "job": {
            "run_key": f"nflverse:2026:{role}:{OBSERVED.isoformat()}",
            "role": role,
            "scheduled_for": OBSERVED.isoformat(),
            "expires_at": (OBSERVED + timedelta(days=1)).isoformat(),
            "game_ids": ["2026_03_MIA_BUF"],
        },
        "downloads": [
            {
                "dataset": "schedules",
                "source_url": "https://github.com/nflverse/nflverse-data/releases/download/schedules/games.parquet",
                "local_path": "/fixture/games.parquet",
                "sha256": "a" * 64,
                "fetched_at": OBSERVED.isoformat(),
            },
            {
                "dataset": "pbp",
                "source_url": "https://github.com/nflverse/nflverse-data/releases/download/pbp/play_by_play_2026.parquet",
                "local_path": "/fixture/play_by_play_2026.parquet",
                "sha256": "9" * 64,
                "fetched_at": OBSERVED.isoformat(),
            },
            *(extra_downloads or []),
        ],
        "games": [
            {
                "game_id": "2026_03_MIA_BUF",
                "season": 2026,
                "week": 3,
                "game_type": "REG",
                "kickoff": KICKOFF.isoformat(),
                "home_team": "BUF",
                "away_team": "MIA",
                "home_score": home_score,
                "away_score": away_score,
                "status": "complete",
                "feed_complete": {
                    "pbp": True,
                    "player_stats": True,
                    "snap_counts": True,
                },
                "pbp": {
                    "rows": 140,
                    "checks": {
                        "minimum_rows": True,
                        "teams_match_schedule": True,
                        "final_score_matches_schedule": True,
                        "final_clock_present": True,
                    },
                },
            }
        ],
        "stakes_enabled": False,
        "stake_units": 0,
        "sportsbook_provider_requests_made": 0,
        "paid_credits_used": 0,
    }
    path.write_text(json.dumps(report, sort_keys=True))
    return path


def _outcome(
    *,
    home_score: int = 24,
    away_score: int = 17,
    role: str = "postgame",
) -> NFLPaperOfficialOutcome:
    semantic = {
        "provider": "nflverse",
        "nflverse_game_id": "2026_03_MIA_BUF",
        "season": 2026,
        "week": 3,
        "kickoff": KICKOFF.isoformat(),
        "status": "final",
        "home_team": "BUF",
        "away_team": "MIA",
        "home_score": home_score,
        "away_score": away_score,
    }
    observation_sha = hashlib.sha256(
        json.dumps(semantic, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return NFLPaperOfficialOutcome(
        nflverse_game_id="2026_03_MIA_BUF",
        season=2026,
        week=3,
        kickoff=KICKOFF,
        home_team="BUF",
        away_team="MIA",
        home_score=home_score,
        away_score=away_score,
        status="final",
        observed_at=OBSERVED if role != "thursday_correction" else OBSERVED + timedelta(days=3),
        source="nflverse:schedules:" + "a" * 64,
        observation_sha256=observation_sha,
        report_path="/fixture/report.json",
        report_sha256="b" * 64,
        refresh_role=role,
        schedule_asset_sha256="a" * 64,
        pbp_asset_sha256="9" * 64,
        feed_complete={"pbp": True, "player_stats": True, "snap_counts": True},
        raw=semantic,
    )


def _run(policy) -> dict:
    return {
        "run_key": "run-1",
        "scheduled_for": KICKOFF - timedelta(minutes=90),
        "policy_version": "nfl-paper-moneyline-v0.1.0",
        "policy_sha256": "c" * 64,
        "run_manifest": {
            "canonical_event_id": EVENT_ID,
            "nflverse_game_id": "2026_03_MIA_BUF",
        },
        "operating_mode": "zero_stake_paper",
        "cash_stakes_enabled": False,
        "order_submission_enabled": False,
    }


def _event() -> dict:
    return {
        "id": EVENT_ID,
        "provider": "nflverse",
        "provider_event_id": "2026_03_MIA_BUF",
        "scheduled_start": KICKOFF,
        "home_participant_key": "nfl:team:BUF",
        "away_participant_key": "nfl:team:MIA",
    }


def _predictions() -> list[dict]:
    return [
        {
            "id": "prediction-home",
            "prediction": {"side": "home"},
        },
        {
            "id": "prediction-away",
            "prediction": {"side": "away"},
        },
    ]


def _decisions() -> list[dict]:
    common = {
        "run_key": "run-1",
        "canonical_event_id": EVENT_ID,
        "market_family": "moneyline",
        "market_key": "moneyline",
        "period_key": "full_game",
        "participant_key": None,
        "line": None,
        "venue_type": "prediction_market",
        "venue_key": "polymarket",
        "cash_stake_usd": 0.0,
        "operating_mode": "zero_stake_paper",
        "paper_only": True,
        "order_submission_enabled": False,
    }
    return [
        {
            **common,
            "decision_key": "home-key",
            "decision_sha256": "d" * 64,
            "paper_prediction_id": "prediction-home",
            "selection_key": "nfl:team:BUF",
            "model_probability": 0.62,
            "entry_probability": 0.45,
            "decision": "PAPER_BET",
            "flat_stake_units": 1.0,
            "policy_stake_units": 0.5,
            "raw": {
                "effective_entry_probability": 0.46,
                "fee_per_contract": 0.01242,
                "venue_fair_probability": 0.63,
            },
        },
        {
            **common,
            "decision_key": "away-key",
            "decision_sha256": "e" * 64,
            "paper_prediction_id": "prediction-away",
            "selection_key": "nfl:team:MIA",
            "model_probability": 0.36,
            "entry_probability": 0.55,
            "decision": "PASS",
            "flat_stake_units": 0.0,
            "policy_stake_units": 0.0,
            "raw": {
                "effective_entry_probability": 0.56,
                "fee_per_contract": 0.01232,
                "venue_fair_probability": 0.37,
            },
        },
    ]


def _closing_quotes() -> list[dict]:
    common = {
        "canonical_event_id": EVENT_ID,
        "sport_key": "nfl",
        "market_id": "market-1",
        "entry_market_id": "market-1",
        "snapshot_role": "close",
        "requested_snapshot_at": KICKOFF - timedelta(minutes=1),
        "observed_at": KICKOFF - timedelta(seconds=75),
        "fetched_at": KICKOFF - timedelta(seconds=55),
        "raw_payload_fetched_at": KICKOFF - timedelta(seconds=54),
        "best_bid": 0.47,
        "american_odds": None,
    }
    return [
        {
            **common,
            "id": 101,
            "decision_key": "home-key",
            "side_id": "home-side",
            "entry_side_id": "home-side",
            "best_ask": 0.52,
            "snapshot_sha256": "1" * 64,
        },
        {
            **common,
            "id": 102,
            "decision_key": "away-key",
            "side_id": "away-side",
            "entry_side_id": "away-side",
            "best_ask": 0.48,
            "snapshot_sha256": "2" * 64,
        },
    ]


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

    def fetch_canonical_sports_events(self, **_kwargs):
        return [_event()]

    def fetch_nfl_paper_predictions(self, *, run_key):
        assert run_key == "run-1"
        return _predictions()

    def fetch_nfl_paper_decisions(self, *, run_key, **_kwargs):
        assert run_key == "run-1"
        return _decisions()

    def fetch_nfl_paper_settlements(self, *, run_key, **_kwargs):
        assert run_key == "run-1"
        return []

    def fetch_nfl_paper_closing_quote_candidates(self, *, run_key):
        assert run_key == "run-1"
        return _closing_quotes()

    def insert_nfl_paper_settlements(self, records):
        self.insert_calls += 1
        return len(tuple(records))
