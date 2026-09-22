from __future__ import annotations

import hashlib
import os
from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from psycopg.errors import CheckViolation, RaiseException

from mlb_betting_bot.storage import PostgresStore
from nfl_betting_bot.prospective import (
    build_nfl_prospective_cohort_manifest,
    build_nfl_prospective_credit_authorization,
    build_nfl_prospective_prediction_record,
)


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
    reason="set RUN_POSTGRES_INTEGRATION=1 for the bounded Postgres release smoke",
)


def _store() -> PostgresStore:
    database_url = os.getenv("POSTGRES_INTEGRATION_DATABASE_URL")
    assert database_url, (
        "POSTGRES_INTEGRATION_DATABASE_URL must name an isolated disposable database; "
        "release tests must never use the operational DATABASE_URL"
    )
    return PostgresStore(database_url)


def _claim(store: PostgresStore, run_key: str, *, lease_seconds: int = 3600):
    return store.claim_scheduled_run(
        source="release_test",
        task_id="scheduler_release_test",
        run_key=run_key,
        scheduled_for=datetime.now(timezone.utc),
        request={"release_test": True},
        lease_seconds=lease_seconds,
        max_attempts=3,
    )


def test_claim_retry_lease_and_max_attempt_semantics() -> None:
    store = _store()
    retry_key = f"release-test:retry:{uuid4()}"
    stale_key = f"release-test:stale:{uuid4()}"
    try:
        first = _claim(store, retry_key)
        assert first and first["attempt"] == 1
        assert _claim(store, retry_key) is None
        store.finish_scheduled_run(
            first["id"], status="error", error="retry", retry_delay_seconds=3600
        )
        assert _claim(store, retry_key) is None

        with store._connect() as conn:
            conn.execute(
                "UPDATE automation_runs SET next_retry_at = now() - interval '1 second' WHERE run_key = %s",
                (retry_key,),
            )
        second = _claim(store, retry_key)
        assert second and second["attempt"] == 2
        store.finish_scheduled_run(second["id"], status="error", retry_delay_seconds=0)
        third = _claim(store, retry_key)
        assert third and third["attempt"] == 3
        store.finish_scheduled_run(third["id"], status="error", retry_delay_seconds=0)
        assert _claim(store, retry_key) is None

        stale_first = _claim(store, stale_key, lease_seconds=60)
        assert stale_first
        with store._connect() as conn:
            conn.execute(
                "UPDATE automation_runs SET heartbeat_at = now() - interval '2 minutes' WHERE run_key = %s",
                (stale_key,),
            )
        stale_second = _claim(store, stale_key, lease_seconds=60)
        assert stale_second and stale_second["attempt"] == 2
        store.finish_scheduled_run(stale_second["id"], status="success")
        assert _claim(store, stale_key, lease_seconds=60) is None
    finally:
        with store._connect() as conn:
            conn.execute(
                "DELETE FROM automation_runs WHERE run_key IN (%s, %s)",
                (retry_key, stale_key),
            )


def test_scheduled_notification_claim_is_at_most_once_for_all_terminal_states() -> None:
    store = _store()
    sent_key = f"release-test:telegram:sent:{uuid4()}"
    error_key = f"release-test:telegram:error:{uuid4()}"
    try:
        sent_id = store.claim_telegram_notification(
            chat_id="release-test",
            message_type="daily_card",
            text="sent",
            notification_key=sent_key,
        )
        assert sent_id
        store.finish_telegram_notification(sent_id, status="sent", telegram_message_id="1")
        assert store.claim_telegram_notification(
            chat_id="release-test",
            message_type="daily_card",
            text="duplicate",
            notification_key=sent_key,
        ) is None

        error_id = store.claim_telegram_notification(
            chat_id="release-test",
            message_type="daily_card",
            text="error",
            notification_key=error_key,
        )
        assert error_id
        store.finish_telegram_notification(error_id, status="error", error="uncertain")
        assert store.claim_telegram_notification(
            chat_id="release-test",
            message_type="daily_card",
            text="duplicate",
            notification_key=error_key,
        ) is None
    finally:
        with store._connect() as conn:
            conn.execute(
                "DELETE FROM telegram_messages WHERE notification_key IN (%s, %s)",
                (sent_key, error_key),
            )


def test_nfl_market_snapshot_is_database_idempotent_and_immutable() -> None:
    store = _store()
    suffix = uuid4().hex
    provider_event_id = f"release-nfl-{suffix}"
    canonical_key = f"nfl:nflverse:{provider_event_id}"
    kickoff = datetime.now(timezone.utc) + timedelta(days=7)
    observed_at = kickoff - timedelta(hours=24, minutes=2)
    captured_at = kickoff - timedelta(hours=24)
    credit_event_id = str(uuid4())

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
                "week": 1,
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
    raw_payload_id = store.save_raw_payload(
        "the_odds_api",
        "/fixture/nfl",
        {"regions": "us"},
        {"events": [], "release_test": True},
    )
    with store._connect() as conn:
        event_id = conn.execute(
            """
            SELECT id FROM canonical_sports_events
            WHERE sport_key = 'nfl' AND provider = 'nflverse' AND provider_event_id = %s
            """,
            (provider_event_id,),
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO provider_credit_events (
                id, provider, consumer_id, category, endpoint, markets, regions,
                expected_credits, monthly_limit, daily_limit, protected_reserve,
                billing_period, status, requested_at, finished_at
            )
            VALUES (
                %s, 'the_odds_api', 'release-test', 'nfl_t24', '/fixture/nfl',
                ARRAY['spreads'], 'us', 1, 500, 20, 5, %s, 'success', %s, %s
            )
            """,
            (credit_event_id, date.today().replace(day=1), captured_at, captured_at),
        )

    record = {
        "sport_key": "nfl",
        "canonical_event_id": str(event_id),
        "provider": "the_odds_api",
        "provider_event_id": f"odds-{provider_event_id}",
        "provider_sport_key": "americanfootball_nfl",
        "bookmaker": "fixturebook",
        "bookmaker_title": "Fixture Book",
        "market_key": "spread",
        "provider_market_key": "spreads",
        "period_key": "full_game",
        "participant_key": "nfl:team:LA",
        "selection_key": "home",
        "provider_selection_name": "Los Angeles Rams",
        "provider_participant_id": "losangelesrams",
        "provider_participant_name": "Los Angeles Rams",
        "line": -2.5,
        "american_odds": -110,
        "snapshot_role": "t24",
        "observed_at": observed_at,
        "provider_event_start": kickoff,
        "provider_snapshot_at": captured_at,
        "requested_snapshot_at": kickoff - timedelta(hours=24),
        "provider_bookmaker_updated_at": observed_at,
        "provider_market_updated_at": observed_at,
        "provider_credit_event_id": credit_event_id,
        "provider_credit_cost": 1,
        "raw_provider_payload_id": raw_payload_id,
        "raw_outcome_sha256": "a" * 64,
        "raw": {"release_test": True, "canonical_key": canonical_key},
    }

    assert store.insert_sports_market_quotes([record]) == 1
    assert store.insert_sports_market_quotes([record]) == 0
    with store._connect() as conn:
        persisted = conn.execute(
            """
            SELECT provider_sport_key, provider_event_id, participant_key,
                   provider_participant_name, bookmaker, provider_selection_name,
                   line, american_odds, snapshot_role, observed_at,
                   provider_snapshot_at, requested_snapshot_at,
                   raw_provider_payload_id, provider_credit_event_id,
                   provider_credit_cost, raw_outcome_sha256
            FROM sports_market_quotes
            WHERE canonical_event_id = %s
            """,
            (event_id,),
        ).fetchone()
    assert persisted == (
        "americanfootball_nfl",
        f"odds-{provider_event_id}",
        "nfl:team:LA",
        "Los Angeles Rams",
        "fixturebook",
        "Los Angeles Rams",
        -2.5,
        -110,
        "t24",
        observed_at,
        captured_at,
        kickoff - timedelta(hours=24),
        raw_payload_id,
        UUID(credit_event_id),
        1,
        "a" * 64,
    )
    with pytest.raises(CheckViolation, match="sports_market_quotes_nfl_pregame_check"):
        store.insert_sports_market_quotes(
            [
                {
                    **record,
                    "snapshot_role": "close",
                    "observed_at": kickoff,
                    "provider_snapshot_at": kickoff,
                    "requested_snapshot_at": kickoff,
                    "provider_bookmaker_updated_at": kickoff,
                    "provider_market_updated_at": kickoff,
                }
            ]
        )
    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "UPDATE sports_market_quotes SET american_odds = -105 WHERE canonical_event_id = %s",
                (event_id,),
            )
    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "DELETE FROM sports_market_quotes WHERE canonical_event_id = %s",
                (event_id,),
            )


def test_nfl_context_snapshot_is_cutoff_queryable_idempotent_and_immutable() -> None:
    store = _store()
    suffix = uuid4().hex
    provider_event_id = f"release-context-{suffix}"
    kickoff = datetime.now(timezone.utc) + timedelta(days=7)
    published_at = kickoff - timedelta(hours=25)
    observed_at = kickoff - timedelta(hours=24, minutes=59)
    fetched_at = kickoff - timedelta(hours=24, minutes=58)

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
                "week": 1,
                "event_date": kickoff.date(),
                "scheduled_start": kickoff,
                "home_participant_key": "nfl:team:LA",
                "away_participant_key": "nfl:team:SEA",
                "venue_key": "release-venue",
                "neutral_site": False,
                "status": "scheduled",
                "metadata": {"release_test": True},
            }
        ]
    )
    with store._connect() as conn:
        event_id = conn.execute(
            """
            SELECT id FROM canonical_sports_events
            WHERE sport_key = 'nfl' AND provider = 'nflverse'
              AND provider_event_id = %s
            """,
            (provider_event_id,),
        ).fetchone()[0]
    raw_payload_id = store.save_raw_payload(
        "nfl_official_reports",
        "/fixtures/release-context.json",
        {"transport": "injected"},
        {"release_test": True},
    )
    override = {
        "source_key": "nfl_official_reports",
        "entity_type": "player",
        "provider_id": f"official-release-player-{suffix}",
        "canonical_key": "nfl:player:release-test",
        "mapping_status": "matched",
        "valid_from": published_at,
        "valid_to": kickoff + timedelta(hours=1),
        "published_at": published_at,
        "observed_at": observed_at,
        "fetched_at": fetched_at,
        "evidence": {"release_test": True, "reviewer": "fixture"},
        "raw_provider_payload_id": raw_payload_id,
    }
    assert store.append_nfl_context_identity_overrides([override]) == 1
    assert store.append_nfl_context_identity_overrides([override]) == 0
    overrides = store.fetch_nfl_context_identity_overrides(
        source_key="nfl_official_reports",
        entity_type="player",
        provider_id=f"official-release-player-{suffix}",
        observed_at=fetched_at,
    )
    assert overrides[0]["canonical_key"] == "nfl:player:release-test"
    record = {
        "sport_key": "nfl",
        "source_key": "nfl_official_reports",
        "context_family": "injury",
        "provider_record_id": f"injury-{suffix}",
        "canonical_event_id": str(event_id),
        "provider_event_id": f"official-{provider_event_id}",
        "provider_event_start": kickoff,
        "canonical_event_start": kickoff,
        "team_key": "nfl:team:LA",
        "participant_key": "nfl:player:release-test",
        "venue_key": None,
        "provider_team_id": "LAR",
        "provider_team_name": "Los Angeles Rams",
        "provider_participant_id": f"official-release-player-{suffix}",
        "provider_participant_name": "Release Player",
        "provider_venue_id": None,
        "provider_venue_name": None,
        "published_at": published_at,
        "observed_at": observed_at,
        "fetched_at": fetched_at,
        "provider_updated_at": published_at,
        "valid_from": published_at,
        "valid_to": kickoff + timedelta(hours=1),
        "source_confidence": None,
        "raw_provider_payload_id": raw_payload_id,
        "raw_record_sha256": "b" * 64,
        "facts": {"game_status": "questionable", "body_area": "fixture"},
    }

    assert store.insert_nfl_context_snapshots([record]) == 1
    assert store.insert_nfl_context_snapshots([record]) == 0
    assert (
        store.fetch_nfl_context_snapshots_as_of(
            canonical_event_id=str(event_id),
            as_of=fetched_at,
            valid_at=kickoff,
        )[0]["provider_record_id"]
        == f"injury-{suffix}"
    )
    assert (
        store.fetch_nfl_context_snapshots_as_of(
            canonical_event_id=str(event_id),
            as_of=published_at - timedelta(seconds=1),
            valid_at=kickoff,
        )
        == []
    )

    with pytest.raises(RaiseException, match="precede kickoff"):
        store.insert_nfl_context_snapshots(
            [
                {
                    **record,
                    "provider_record_id": f"post-kickoff-{suffix}",
                    "published_at": kickoff,
                    "observed_at": kickoff,
                    "fetched_at": kickoff,
                    "provider_updated_at": kickoff,
                    "raw_record_sha256": "c" * 64,
                }
            ]
        )
    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "UPDATE nfl_context_snapshots SET source_confidence = 0.5 WHERE id = ("
                "SELECT id FROM nfl_context_snapshots WHERE provider_record_id = %s)",
                (f"injury-{suffix}",),
            )
    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "DELETE FROM nfl_context_snapshots WHERE provider_record_id = %s",
                (f"injury-{suffix}",),
            )
    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "UPDATE nfl_context_identity_overrides SET mapping_status = 'rejected' "
                "WHERE provider_id = %s",
                (f"official-release-player-{suffix}",),
            )


def test_nfl_feature_snapshot_is_exact_idempotent_and_immutable() -> None:
    store = _store()
    suffix = uuid4().hex
    provider_event_id = f"release-feature-{suffix}"
    kickoff = datetime.now(timezone.utc) + timedelta(days=7)
    cutoff = kickoff - timedelta(hours=24)
    baseline_cutoff = cutoff - timedelta(days=1)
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
                "week": 1,
                "event_date": kickoff.date(),
                "scheduled_start": kickoff,
                "home_participant_key": "nfl:team:LA",
                "away_participant_key": "nfl:team:SEA",
                "venue_key": "release-venue",
                "neutral_site": False,
                "status": "scheduled",
                "metadata": {"release_test": True},
            }
        ]
    )
    with store._connect() as conn:
        event_id = conn.execute(
            """
            SELECT id FROM canonical_sports_events
            WHERE sport_key = 'nfl' AND provider = 'nflverse'
              AND provider_event_id = %s
            """,
            (provider_event_id,),
        ).fetchone()[0]
    record = {
        "sport_key": "nfl",
        "canonical_event_id": str(event_id),
        "feature_version": "nfl-game-pregame-v0.2.0",
        "cutoff_role": "t24",
        "as_of": cutoff,
        "source_cutoff": baseline_cutoff,
        "features": {"market_home_win_probability": 0.5},
        "missingness": {"market_moneyline": True},
        "leakage_safe": True,
        "canonical_event_start": kickoff,
        "context_source_cutoff": None,
        "market_source_cutoff": None,
        "baseline_source_cutoff": baseline_cutoff,
        "source_manifest": {
            "release_test": True,
            "nflverse_schedule_lines_used_as_prices": False,
        },
        "source_manifest_sha256": "d" * 64,
        "feature_sha256": "e" * 64,
        "operating_mode": "zero_stake_shadow",
    }

    assert store.insert_sports_feature_snapshot(record) == 1
    assert store.insert_sports_feature_snapshot(record) == 0
    persisted = store.fetch_sports_feature_snapshot(
        canonical_event_id=str(event_id),
        feature_version="nfl-game-pregame-v0.2.0",
        cutoff_role="t24",
        as_of=cutoff,
    )
    assert persisted and persisted["feature_sha256"] == "e" * 64
    evidence_rows = store.fetch_nfl_walk_forward_feature_snapshots(
        start_season=kickoff.year,
        end_season=kickoff.year,
        include_release_test=True,
    )
    evidence = next(
        row for row in evidence_rows if row["nflverse_game_id"] == provider_event_id
    )
    assert evidence["canonical_event_id"] == str(event_id)
    assert evidence["event_provider"] == "nflverse"
    assert evidence["cutoff_role"] == "t24"
    assert evidence["feature_sha256"] == "e" * 64
    with pytest.raises(ValueError, match="divergent feature snapshot replay"):
        store.insert_sports_feature_snapshot({**record, "feature_sha256": "f" * 64})
    with pytest.raises(CheckViolation, match="nfl_v02_cutoff_check"):
        store.insert_sports_feature_snapshot(
            {
                **record,
                "cutoff_role": "t90",
                "as_of": cutoff + timedelta(seconds=1),
                "feature_sha256": "1" * 64,
                "source_manifest_sha256": "2" * 64,
            }
        )
    with pytest.raises(CheckViolation, match="nfl_v02_provenance_check"):
        store.insert_sports_feature_snapshot(
            {
                **record,
                "cutoff_role": "t90",
                "as_of": kickoff - timedelta(minutes=90),
                "source_manifest": {
                    "release_test": True,
                    "nflverse_schedule_lines_used_as_prices": True,
                },
                "feature_sha256": "3" * 64,
                "source_manifest_sha256": "4" * 64,
            }
        )
    with pytest.raises(CheckViolation, match="nfl_v02_provenance_check"):
        store.insert_sports_feature_snapshot(
            {
                **record,
                "cutoff_role": "t90",
                "as_of": kickoff - timedelta(minutes=90),
                "feature_sha256": None,
                "source_manifest_sha256": None,
            }
        )
    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "UPDATE sports_feature_snapshots SET leakage_safe = false "
                "WHERE canonical_event_id = %s AND feature_version = 'nfl-game-pregame-v0.2.0'",
                (event_id,),
            )
    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "DELETE FROM sports_feature_snapshots "
                "WHERE canonical_event_id = %s AND feature_version = 'nfl-game-pregame-v0.2.0'",
                (event_id,),
            )


def test_nfl_prospective_cohort_hard_cap_predictions_and_immutability() -> None:
    store = _store()
    suffix = uuid4().hex
    cohort_key = f"release-{suffix}"
    provider_event_id = f"{datetime.now(timezone.utc).year}_99_SEA_LA"
    outside_provider_event_id = f"{datetime.now(timezone.utc).year}_98_SEA_LA"
    now = datetime.now(timezone.utc)
    kickoff = now + timedelta(hours=24, minutes=1)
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
                "week": 1,
                "event_date": kickoff.date(),
                "scheduled_start": kickoff,
                "home_participant_key": "nfl:team:LA",
                "away_participant_key": "nfl:team:SEA",
                "venue_key": None,
                "neutral_site": False,
                "status": "scheduled",
                "metadata": {"release_test": True},
            },
            {
                "sport_key": "nfl",
                "provider": "nflverse",
                "provider_event_id": outside_provider_event_id,
                "season": kickoff.year,
                "season_phase": "REG",
                "week": 98,
                "event_date": kickoff.date(),
                "scheduled_start": kickoff,
                "home_participant_key": "nfl:team:LA",
                "away_participant_key": "nfl:team:SEA",
                "venue_key": None,
                "neutral_site": False,
                "status": "scheduled",
                "metadata": {"release_test": True},
            },
        ]
    )
    with store._connect() as conn:
        event_id = conn.execute(
            """
            SELECT id FROM canonical_sports_events
            WHERE sport_key = 'nfl' AND provider = 'nflverse'
              AND provider_event_id = %s
            """,
            (provider_event_id,),
        ).fetchone()[0]
        outside_event_id = conn.execute(
            """
            SELECT id FROM canonical_sports_events
            WHERE sport_key = 'nfl' AND provider = 'nflverse'
              AND provider_event_id = %s
            """,
            (outside_provider_event_id,),
        ).fetchone()[0]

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
    manifest = build_nfl_prospective_cohort_manifest(
        cohort_key=cohort_key,
        season=kickoff.year,
        starts_at=now - timedelta(hours=1),
        ends_at=kickoff + timedelta(days=1),
        dependencies=dependencies,
        source_commit="d" * 40,
        nflverse_game_ids=(provider_event_id,),
        snapshot_roles=("t24",),
    )
    assert store.insert_nfl_prospective_cohort(manifest) == 1
    assert store.insert_nfl_prospective_cohort(manifest) == 0
    prop_only_manifest = build_nfl_prospective_cohort_manifest(
        cohort_key=f"{cohort_key}-props",
        season=kickoff.year,
        starts_at=now - timedelta(hours=1),
        ends_at=kickoff + timedelta(days=1),
        dependencies=dependencies,
        source_commit="d" * 40,
        nflverse_game_ids=(provider_event_id,),
        snapshot_roles=("close",),
        featured_markets=(),
        player_prop_markets=("player_pass_yds",),
    )
    assert prop_only_manifest["featured_markets"] == []
    assert store.insert_nfl_prospective_cohort(prop_only_manifest) == 1
    with pytest.raises(ValueError, match="divergent immutable prospective cohort"):
        store.insert_nfl_prospective_cohort(
            {**manifest, "manifest_sha256": "e" * 64}
        )

    authorization = build_nfl_prospective_credit_authorization(
        manifest,
        hard_credit_budget=3,
        approved_at=now - timedelta(minutes=1),
        approved_by="release-test",
        approval_reference=f"release-test:{suffix}",
        valid_until=kickoff,
    )
    assert store.insert_nfl_prospective_credit_authorization(authorization.as_record()) == 1
    assert store.insert_nfl_prospective_credit_authorization(authorization.as_record()) == 0
    stored_authorization = store.fetch_nfl_prospective_credit_authorization(
        cohort_key=cohort_key
    )
    assert stored_authorization is not None
    assert stored_authorization["authorization_sha256"] == authorization.authorization_sha256
    assert stored_authorization["hard_credit_budget"] == 3

    request = {
        "cohort_key": cohort_key,
        "cohort_manifest_sha256": manifest["manifest_sha256"],
        "request_key": "f" * 64,
        "request_kind": "featured",
        "snapshot_role": "t24",
        "endpoint": "/v4/sports/americanfootball_nfl/odds",
        "provider_event_id": None,
        "markets": ("h2h", "spreads", "totals"),
        "regions": "us",
        "bookmakers": (),
        "canonical_event_ids": (str(event_id),),
        "dispatch_at": now - timedelta(minutes=1),
        "target_at": now + timedelta(minutes=1),
        "expires_at": now + timedelta(minutes=1),
        "expected_credits": 3,
        "authorization_sha256": authorization.authorization_sha256,
        "reserved_at": now,
    }
    outside_scope = store.claim_nfl_prospective_credit_reservation(
        **{
            **request,
            "request_key": "0" * 64,
            "canonical_event_ids": (str(outside_event_id),),
        }
    )
    assert outside_scope == {
        "allowed": False,
        "reason": "canonical_event_outside_exact_scope",
    }
    claim = store.claim_nfl_prospective_credit_reservation(**request)
    assert claim["allowed"] is True
    assert claim["reserved_credits"] == 3
    assert store.claim_nfl_prospective_credit_reservation(**request) == {
        "allowed": False,
        "reason": "request_already_reserved",
    }
    mismatched_cost = store.claim_nfl_prospective_credit_reservation(
        **{**request, "request_key": "1" * 64, "expected_credits": 1}
    )
    assert mismatched_cost == {"allowed": False, "reason": "expected_credit_mismatch"}
    over_budget = store.claim_nfl_prospective_credit_reservation(
        **{**request, "request_key": "2" * 64}
    )
    assert over_budget["allowed"] is False
    assert over_budget["reason"] == "prospective_hard_credit_budget"

    result = {
        "cohort_key": cohort_key,
        "request_key": request["request_key"],
        "status": "blocked_shared_quota",
        "observed_at": now,
        "expected_credits": 3,
        "actual_credits": 0,
        "provider_credit_event_id": None,
        "raw_provider_payload_id": None,
        "events_seen": 0,
        "quotes_seen": 0,
        "quotes_inserted": 0,
        "quarantined": 0,
        "duplicate_quotes": 0,
        "reason_code": "shared_quota_blocked",
        "result_sha256": "2" * 64,
    }
    assert store.insert_nfl_prospective_capture_result(result) == 1
    assert store.insert_nfl_prospective_capture_result(result) == 0
    fetched = store.fetch_nfl_prospective_capture_results(cohort_key=cohort_key)
    assert fetched[0]["status"] == "blocked_shared_quota"
    assert fetched[0]["actual_credits"] == 0

    unavailable = build_nfl_prospective_prediction_record(
        manifest,
        canonical_event_id=str(event_id),
        snapshot_role="t24",
        market_key="moneyline",
        selection_key="home",
        as_of=kickoff - timedelta(hours=24),
        availability_status="unavailable",
        missing_reason="phase4_game_environment_unqualified",
    )
    assert store.insert_nfl_prospective_predictions([unavailable]) == 1
    assert store.insert_nfl_prospective_predictions([unavailable]) == 0
    with pytest.raises(RaiseException, match="precede canonical kickoff"):
        store.insert_nfl_prospective_predictions([{**unavailable, "as_of": kickoff}])
    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "UPDATE nfl_prospective_cohorts SET dependency_ready = true "
                "WHERE cohort_key = %s",
                (cohort_key,),
            )


def test_nfl_polymarket_snapshots_and_bet_pass_decisions_are_immutable() -> None:
    store = _store()
    suffix = uuid4().hex
    provider_event_id = f"release-polymarket-{suffix}"
    kickoff = datetime.now(timezone.utc) + timedelta(days=2)
    captured_at = kickoff - timedelta(hours=24)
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
        event_id = conn.execute(
            """
            SELECT id FROM canonical_sports_events
            WHERE sport_key = 'nfl' AND provider_event_id = %s
            """,
            (provider_event_id,),
        ).fetchone()[0]
    raw_payload_id = store.save_raw_payload(
        "polymarket_us",
        "/fixture/nfl",
        {"release_test": True},
        {"release_test": True},
    )
    market_id = f"release-market-{suffix}"
    side_id = f"release-side-{suffix}"
    snapshot_hash = "6" * 64
    payload = {
        "sport_key": "nfl",
        "markets": [
            {
                "sport_key": "nfl",
                "market_id": market_id,
                "slug": market_id,
                "question": "Release test market",
                "event_id": f"event-{suffix}",
                "event_slug": f"event-{suffix}",
                "event_title": "Seattle at Los Angeles",
                "category": "sports",
                "sports_market_type": "moneyline",
                "line": None,
                "game_start_time": kickoff,
                "start_date": captured_at,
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
                "canonical_event_id": str(event_id),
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
                "fetched_at": captured_at,
                "snapshot_role": "t24",
                "observed_at": captured_at - timedelta(seconds=1),
                "requested_snapshot_at": captured_at,
                "canonical_event_start": kickoff,
                "raw_provider_payload_id": raw_payload_id,
                "snapshot_sha256": snapshot_hash,
            }
        ],
        "links": [
            {
                "sport_key": "nfl",
                "canonical_event_id": str(event_id),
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
                "raw": {"release_test": True},
            }
        ],
    }
    first = store.upsert_polymarket_data(payload)
    second = store.upsert_polymarket_data(payload)
    assert first == {"markets": 1, "sides": 1, "snapshots": 1, "links": 1}
    assert second == {"markets": 1, "sides": 1, "snapshots": 0, "links": 1}
    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "UPDATE polymarket_price_snapshots SET price = 0.49 "
                "WHERE snapshot_sha256 = %s",
                (snapshot_hash,),
            )

    decision = {
        "decision_key": "7" * 64,
        "canonical_event_id": str(event_id),
        "polymarket_market_id": market_id,
        "polymarket_side_id": side_id,
        "market_slug": market_id,
        "market_key": "moneyline",
        "selection_key": "nfl:team:SEA",
        "line": None,
        "model_probability": 0.55,
        "executable_price": 0.48,
        "limit_price_ceiling": 0.50,
        "fee_per_contract": 0.012,
        "slippage_buffer_per_contract": 0.01,
        "net_edge_per_contract": 0.058,
        "decision": "PASS",
        "reasons": ["prospective_evidence_not_eligible"],
        "model_eligible": True,
        "prospective_evidence_eligible": False,
        "rules_verified": True,
        "quote_observed_at": captured_at,
        "decided_at": captured_at + timedelta(seconds=1),
        "expires_at": captured_at + timedelta(minutes=2),
        "recommended_risk_usd": 0,
        "recommended_contracts": 0,
        "manual_execution_required": True,
        "order_submission_enabled": False,
        "policy_version": "release-test",
        "operating_mode": "zero_stake_shadow",
        "raw": {"release_test": True},
    }
    assert store.insert_nfl_bet_pass_decision(decision) == 1
    assert store.insert_nfl_bet_pass_decision(decision) == 0
    with pytest.raises(CheckViolation):
        store.insert_nfl_bet_pass_decision(
            {
                **decision,
                "decision_key": "8" * 64,
                "decision": "BET",
                "reasons": [],
            }
        )
    with pytest.raises(RaiseException, match="immutable"):
        with store._connect() as conn:
            conn.execute(
                "DELETE FROM nfl_bet_pass_decisions WHERE decision_key = %s",
                (decision["decision_key"],),
            )


def test_available_paper_prediction_can_terminalize_without_a_quote() -> None:
    store = _store()
    suffix = uuid4().hex
    now = datetime.now(timezone.utc)
    kickoff = now + timedelta(days=2)
    cutoff = kickoff - timedelta(minutes=90)
    provider_event_id = f"{kickoff.year}_98_SEA_LA"
    for key, name in (
        ("nfl:team:SEA", "Seattle Seahawks"),
        ("nfl:team:LA", "Los Angeles Rams"),
    ):
        store.upsert_canonical_sports_participants(
            [
                {
                    "sport_key": "nfl",
                    "participant_type": "team",
                    "canonical_key": key,
                    "display_name": name,
                    "metadata": {"release_test": True},
                }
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
                "week": 98,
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
                WHERE sport_key = 'nfl' AND provider_event_id = %s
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
    source_commit = ("d" * 8) + suffix
    cohort_key = f"paper-card-release-{suffix}"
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

    def digest(value: str) -> str:
        return hashlib.sha256(f"{suffix}:{value}".encode()).hexdigest()

    feature_hash = digest("feature")
    assert store.insert_sports_feature_snapshot(
        {
            "sport_key": "nfl",
            "canonical_event_id": event_id,
            "feature_version": "nfl-game-pregame-v0.2.0",
            "cutoff_role": "t90",
            "as_of": cutoff,
            "source_cutoff": cutoff - timedelta(seconds=1),
            "features": {"release_test": 1},
            "missingness": {},
            "leakage_safe": True,
            "canonical_event_start": kickoff,
            "context_source_cutoff": cutoff - timedelta(seconds=1),
            "market_source_cutoff": cutoff - timedelta(seconds=1),
            "baseline_source_cutoff": cutoff - timedelta(days=1),
            "source_manifest": {
                "release_test": True,
                "nflverse_schedule_lines_used_as_prices": False,
            },
            "source_manifest_sha256": digest("feature-manifest"),
            "feature_sha256": feature_hash,
            "operating_mode": "zero_stake_shadow",
        }
    ) == 1
    with store._connect() as conn:
        feature_id = conn.execute(
            "SELECT id FROM sports_feature_snapshots WHERE feature_sha256 = %s",
            (feature_hash,),
        ).fetchone()[0]

    run_key = digest("run")
    assert store.insert_nfl_paper_run(
        {
            "run_key": run_key,
            "protocol_version": "nfl-paper-v0.1.0",
            "cohort_key": cohort_key,
            "cohort_manifest_sha256": manifest["manifest_sha256"],
            "source_commit": source_commit,
            "snapshot_role": "t90",
            "scheduled_for": cutoff,
            "policy_version": "release-paper-card-v0.1.0",
            "policy_sha256": digest("policy"),
            "model_version": "release-model-v0.1.0",
            "model_artifact_sha256": digest("artifact"),
            "feature_version": "nfl-game-pregame-v0.2.0",
            "run_manifest": {
                "canonical_event_id": event_id,
                "nflverse_game_id": provider_event_id,
            },
            "run_manifest_sha256": digest("run-manifest"),
            "operating_mode": "zero_stake_paper",
            "cash_stakes_enabled": False,
            "order_submission_enabled": False,
        }
    ) == 1
    prediction_key = digest("prediction")
    assert store.insert_nfl_paper_predictions(
        [
            {
                "prediction_key": prediction_key,
                "run_key": run_key,
                "canonical_event_id": event_id,
                "source_prospective_prediction_id": None,
                "feature_snapshot_id": feature_id,
                "snapshot_role": "t90",
                "market_family": "moneyline",
                "market_key": "moneyline",
                "period_key": "full_game",
                "participant_key": None,
                "selection_key": "nfl:team:SEA",
                "line": None,
                "model_probability": 0.60,
                "push_probability": 0.01,
                "as_of": cutoff,
                "availability_status": "available",
                "missing_reason": None,
                "model_eligible": False,
                "prediction": {"release_test": True},
                "prediction_sha256": digest("prediction-sha"),
                "operating_mode": "zero_stake_paper",
            }
        ]
    ) == 1
    prediction = store.fetch_nfl_paper_predictions(run_key=run_key)[0]
    decision = {
        "decision_key": digest("decision"),
        "run_key": run_key,
        "paper_prediction_id": prediction["id"],
        "canonical_event_id": event_id,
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
        "reasons": ["polymarket_t90_quote_missing"],
        "model_eligible": False,
        "prospective_evidence_eligible": False,
        "rules_verified": False,
        "live_action_eligible": False,
        "quote_observed_at": None,
        "decided_at": cutoff + timedelta(seconds=1),
        "expires_at": kickoff,
        "flat_stake_units": 0,
        "policy_stake_units": 0,
        "cash_stake_usd": 0,
        "policy_version": "release-paper-card-v0.1.0",
        "decision_sha256": digest("decision-sha"),
        "operating_mode": "zero_stake_paper",
        "paper_only": True,
        "order_submission_enabled": False,
        "raw": {"release_test": True},
    }
    assert store.fetch_nfl_paper_polymarket_quote_candidates(run_key=run_key) == []
    assert store.insert_nfl_paper_decisions([decision]) == 1
    assert store.insert_nfl_paper_decisions([decision]) == 0

    raw_payload_id = store.save_raw_payload(
        "polymarket_us",
        "/fixture/nfl-paper-card",
        {"release_test": True},
        {"release_test": True},
    )
    market_id = f"paper-card-market-{suffix}"
    side_id = f"paper-card-side-{suffix}"
    market_rules = (
        "This market will settle to the winner of the NFL game. Overtime is included "
        "if played. If the game ends in a tie, the market will settle to $0.50."
    )
    assert store.upsert_polymarket_data(
        {
            "sport_key": "nfl",
            "markets": [
                {
                    "sport_key": "nfl",
                    "market_id": market_id,
                    "slug": market_id,
                    "question": "Release paper-card moneyline",
                    "event_id": f"paper-card-event-{suffix}",
                    "event_slug": f"paper-card-event-{suffix}",
                    "event_title": "Seattle at Los Angeles",
                    "category": "sports",
                    "sports_market_type": "moneyline",
                    "line": None,
                    "game_start_time": kickoff,
                    "start_date": cutoff,
                    "end_date": kickoff,
                    "active": True,
                    "closed": False,
                    "archived": False,
                    "raw": {
                        "sportsMarketType": "football_team_full_game_winner",
                        "rules": market_rules,
                    },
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
                    "fetched_at": cutoff,
                    "snapshot_role": "t90",
                    "observed_at": cutoff - timedelta(seconds=1),
                    "requested_snapshot_at": cutoff,
                    "canonical_event_start": kickoff,
                    "raw_provider_payload_id": raw_payload_id,
                    "snapshot_sha256": digest("snapshot"),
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
                    "raw": {
                        "selection_key": "nfl:team:SEA",
                        "release_test": True,
                    },
                }
            ],
        }
    )["snapshots"] == 1
    candidates = store.fetch_nfl_paper_polymarket_quote_candidates(run_key=run_key)
    assert len(candidates) == 1
    assert candidates[0]["paper_prediction_id"] == prediction["id"]
    assert candidates[0]["requested_snapshot_at"] == cutoff
    assert candidates[0]["linked_selection_key"] == "nfl:team:SEA"
    assert store.fetch_nfl_paper_decisions(run_key=run_key)[0]["decision"] == "UNAVAILABLE"
