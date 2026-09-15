from __future__ import annotations

import json
from pathlib import Path


def test_sports_platform_migration_is_additive_and_cross_sport() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "postgres"
        / "migrations"
        / "015_sports_platform_foundation.sql"
    )
    sql = path.read_text().lower()
    assert "add column if not exists sport_key" in sql
    assert "create table if not exists canonical_sports_events" in sql
    assert "create table if not exists sports_market_quotes" in sql
    assert "create table if not exists sports_feature_snapshots" in sql
    assert "create table if not exists sports_predictions" in sql
    assert "check (source_cutoff <= as_of)" in sql
    assert "check (american_odds <> 0)" in sql
    assert "base_model_probability between" in sql
    assert "drop table" not in sql
    assert "nflverse" in sql


def test_nfl_snapshot_migration_is_immutable_role_aware_and_leakage_safe() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "postgres"
        / "migrations"
        / "017_nfl_odds_snapshots.sql"
    )
    sql = path.read_text().lower()
    assert "provider_snapshot_at" in sql
    assert "provider_sport_key" in sql
    assert "provider_sport_key = 'americanfootball_nfl'" in sql
    assert "provider_participant_name" in sql
    assert "^[0-9a-f]{64}$" in sql
    assert "requested_snapshot_at" in sql
    assert "provider_market_updated_at" in sql
    assert "provider_credit_event_id" in sql
    assert "raw_provider_payload_id" in sql
    assert "snapshot_role, observed_at" in sql
    assert "provider_snapshot_at < provider_event_start" in sql
    assert "observed_at <= provider_snapshot_at" in sql
    assert "provider_snapshot_at <= requested_snapshot_at" in sql
    assert "missed_snapshot_cutoff" in sql
    assert "where sport_key <> 'nfl'" in sql
    assert "where sport_key = 'nfl'" in sql
    assert "sports_market_ingest_quarantine" in sql
    assert "ambiguous_event" in sql
    assert "ambiguous_player" in sql
    assert "reject_nfl_market_snapshot_mutation" in sql
    assert "add column if not exists requested_snapshot_at" in sql
    assert "requested_snapshot_at_backfilled_from_provider_snapshot_at" in sql
    assert "drop table" not in sql


def test_nfl_context_migration_is_immutable_temporal_and_source_governed() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "postgres"
        / "migrations"
        / "018_nfl_context_snapshots.sql"
    )
    sql = path.read_text().lower()
    assert "create table if not exists nfl_context_snapshots" in sql
    assert "create table if not exists nfl_context_ingest_quarantine" in sql
    assert "create table if not exists nfl_context_identity_overrides" in sql
    assert "published_at <= observed_at" in sql
    assert "observed_at <= fetched_at" in sql
    assert "canonical_event_start" in sql
    assert "raw_provider_payload_id" in sql
    assert "raw_record_sha256" in sql
    assert "fixture_only_in_tests" in sql
    assert 'automated_acquisition":false' in sql
    assert "validate_nfl_context_snapshot_insert" in sql
    assert "reject_nfl_context_mutation" in sql
    assert "drop table" not in sql


def test_sportradar_inactive_migration_is_licensed_and_scraping_disabled() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "postgres"
        / "migrations"
        / "025_nfl_sportradar_inactives.sql"
    )
    sql = path.read_text().lower()
    assert "'sportradar_nfl_official'" in sql
    assert "'licensed_api'" in sql
    assert "production license required" in sql
    assert '"automated_acquisition":true' in sql
    assert '"production_access_only":true' in sql
    assert "scraping_allowed" in sql
    assert "drop table" not in sql


def test_committed_sportradar_inactive_readiness_is_fail_closed() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "docs"
        / "model-cards"
        / "nfl-official-inactives-v0.1.0-readiness.json"
    )
    card = json.loads(path.read_text())
    assert card["implementation_evidence"]["status"] == "accepted"
    assert card["implementation_evidence"]["provider_requests_made_during_readiness"] == 0
    assert card["source_contract"]["firecrawl_used"] is False
    assert card["live_activation"]["status"] == "blocked_external_credential"
    assert card["live_activation"]["week1_sunday_automated_captures"] == 0
    assert card["live_activation"]["week2_scheduler_ready"] is True
    assert card["promotion"]["stakes_enabled"] is False


def test_nfl_pregame_feature_migration_is_role_exact_and_immutable() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "postgres"
        / "migrations"
        / "019_nfl_pregame_feature_snapshots.sql"
    )
    sql = path.read_text().lower()
    assert "nfl-game-pregame-v0.2.0" in sql
    assert "canonical_event_start" in sql
    assert "context_source_cutoff" in sql
    assert "market_source_cutoff" in sql
    assert "baseline_source_cutoff" in sql
    assert "source_manifest_sha256" in sql
    assert "feature_sha256" in sql
    assert "source_manifest_sha256 is not null" in sql
    assert "feature_sha256 is not null" in sql
    assert "operating_mode = 'zero_stake_shadow'" in sql
    assert "nflverse_schedule_lines_used_as_prices" in sql
    assert "source_cutoff >= baseline_source_cutoff" in sql
    assert "source_cutoff >= context_source_cutoff" in sql
    assert "source_cutoff >= market_source_cutoff" in sql
    assert "when 't72' then as_of = canonical_event_start - interval '72 hours'" in sql
    assert "when 't24' then as_of = canonical_event_start - interval '24 hours'" in sql
    assert "when 't90' then as_of = canonical_event_start - interval '90 minutes'" in sql
    assert "when 't30' then as_of = canonical_event_start - interval '30 minutes'" in sql
    assert "when 't5' then as_of = canonical_event_start - interval '5 minutes'" in sql
    assert "validate_nfl_feature_snapshot_insert" in sql
    assert "reject_nfl_feature_snapshot_mutation" in sql
    assert "drop table" not in sql


def test_nfl_polymarket_migration_is_read_only_append_only_and_bet_pass_scoped() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "postgres"
        / "migrations"
        / "025_nfl_polymarket_decisions.sql"
    )
    sql = path.read_text().lower()
    assert "add column if not exists sport_key" in sql
    assert "add column if not exists canonical_event_id" in sql
    assert "raw_provider_payload_id" in sql
    assert "snapshot_sha256" in sql
    assert "create table if not exists nfl_bet_pass_decisions" in sql
    assert "decision in ('bet', 'pass')" in sql
    assert "manual_execution_required" in sql
    assert "order_submission_enabled" in sql
    assert "reject_nfl_polymarket_evidence_mutation" in sql
    assert "drop table" not in sql
