from __future__ import annotations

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
