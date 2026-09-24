from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from mlb_betting_bot.actual_bets import build_actual_bet_records_from_card
from mlb_betting_bot.odds import expected_usage_credits
from mlb_betting_bot.paper import build_paper_bet_records


MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "infra" / "postgres" / "migrations"


class PostgresStore:
    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("DATABASE_URL is required")
        self.database_url = database_url

    def run_migrations(self, migrations_dir: Path = MIGRATIONS_DIR) -> None:
        with self._connect() as conn:
            for path in sorted(migrations_dir.glob("*.sql")):
                conn.execute(path.read_text())

    def save_raw_payload(
        self,
        provider: str,
        endpoint: str,
        params: dict[str, Any],
        payload: dict[str, Any],
    ) -> int:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO raw_provider_payloads (provider, endpoint, params, payload)
                VALUES (%s, %s, %s::jsonb, %s::jsonb)
                RETURNING id
                """,
                (provider, endpoint, _json(params), _json(payload)),
            ).fetchone()
        return int(row[0])

    def fetch_latest_raw_payload(
        self,
        *,
        provider: str,
        endpoint: str,
        fetched_after: datetime | None = None,
    ) -> dict[str, Any] | None:
        clauses = ["provider = %s", "endpoint = %s"]
        params: list[Any] = [provider, endpoint]
        if fetched_after is not None:
            clauses.append("fetched_at >= %s")
            params.append(fetched_after)
        with self._connect() as conn:
            row = conn.execute(
                f"""
                SELECT id, params, payload, fetched_at
                FROM raw_provider_payloads
                WHERE {' AND '.join(clauses)}
                ORDER BY fetched_at DESC
                LIMIT 1
                """,  # noqa: S608 - clauses are fixed literals
                params,
            ).fetchone()
        if row is None:
            return None
        return {
            "id": int(row[0]),
            "params": row[1] or {},
            "payload": row[2] or {},
            "fetched_at": row[3],
        }

    def upsert_canonical_sports_participants(
        self, records: Iterable[dict[str, Any]]
    ) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                conn.execute(
                    """
                    INSERT INTO canonical_sports_participants (
                        sport_key, participant_type, canonical_key, display_name,
                        metadata, updated_at
                    )
                    VALUES (
                        %(sport_key)s, %(participant_type)s, %(canonical_key)s,
                        %(display_name)s, %(metadata)s::jsonb, now()
                    )
                    ON CONFLICT (sport_key, participant_type, canonical_key) DO UPDATE SET
                        display_name = EXCLUDED.display_name,
                        metadata = EXCLUDED.metadata,
                        updated_at = now()
                    """,
                    {**record, "metadata": _json(record.get("metadata") or {})},
                )
                count += 1
        return count

    def upsert_canonical_sports_events(self, records: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                conn.execute(
                    """
                    INSERT INTO canonical_sports_events (
                        sport_key, provider, provider_event_id, season, season_phase,
                        week, event_date, scheduled_start, home_participant_key,
                        away_participant_key, venue_key, neutral_site, status,
                        metadata, updated_at
                    )
                    VALUES (
                        %(sport_key)s, %(provider)s, %(provider_event_id)s, %(season)s,
                        %(season_phase)s, %(week)s, %(event_date)s, %(scheduled_start)s,
                        %(home_participant_key)s, %(away_participant_key)s,
                        %(venue_key)s, %(neutral_site)s, %(status)s,
                        %(metadata)s::jsonb, now()
                    )
                    ON CONFLICT (sport_key, provider, provider_event_id) DO UPDATE SET
                        season = EXCLUDED.season,
                        season_phase = EXCLUDED.season_phase,
                        week = EXCLUDED.week,
                        event_date = EXCLUDED.event_date,
                        scheduled_start = EXCLUDED.scheduled_start,
                        home_participant_key = EXCLUDED.home_participant_key,
                        away_participant_key = EXCLUDED.away_participant_key,
                        venue_key = EXCLUDED.venue_key,
                        neutral_site = EXCLUDED.neutral_site,
                        status = EXCLUDED.status,
                        metadata = EXCLUDED.metadata,
                        updated_at = now()
                    """,
                    {**record, "metadata": _json(record.get("metadata") or {})},
                )
                count += 1
        return count

    def fetch_canonical_sports_events(
        self,
        *,
        sport_key: str,
        start_at: datetime,
        end_at: datetime,
        include_release_test: bool = False,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, provider, provider_event_id, scheduled_start,
                       home_participant_key, away_participant_key, venue_key,
                       sport_key || ':' || provider || ':' || provider_event_id AS canonical_key
                FROM canonical_sports_events
                WHERE sport_key = %s
                  AND scheduled_start >= %s
                  AND scheduled_start <= %s
                  AND (%s OR NOT (metadata @> '{"release_test": true}'::jsonb))
                ORDER BY scheduled_start, provider_event_id
                """,
                (sport_key, start_at, end_at, include_release_test),
            ).fetchall()
        return [
            {
                "id": str(row[0]),
                "provider": row[1],
                "provider_event_id": row[2],
                "scheduled_start": row[3],
                "home_participant_key": row[4],
                "away_participant_key": row[5],
                "venue_key": row[6],
                "canonical_key": row[7],
            }
            for row in rows
        ]

    def upsert_sports_provider_identity_mappings(
        self, records: Iterable[dict[str, Any]]
    ) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                conn.execute(
                    """
                    INSERT INTO sports_provider_identity_mappings (
                        sport_key, entity_type, provider, provider_id, canonical_key,
                        mapping_status, valid_from, valid_to, evidence
                    )
                    VALUES (
                        %(sport_key)s, %(entity_type)s, %(provider)s, %(provider_id)s,
                        %(canonical_key)s, %(mapping_status)s, %(valid_from)s,
                        %(valid_to)s, %(evidence)s::jsonb
                    )
                    ON CONFLICT (
                        sport_key, entity_type, provider, provider_id, canonical_key
                    ) DO UPDATE SET
                        mapping_status = EXCLUDED.mapping_status,
                        valid_from = EXCLUDED.valid_from,
                        valid_to = EXCLUDED.valid_to,
                        evidence = EXCLUDED.evidence
                    """,
                    {**record, "evidence": _json(record.get("evidence") or {})},
                )
                count += 1
        return count

    def fetch_sports_provider_identity_mappings(
        self,
        *,
        sport_key: str,
        entity_type: str,
        provider: str,
        provider_id: str,
        observed_at: datetime,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT canonical_key, mapping_status, evidence
                FROM sports_provider_identity_mappings
                WHERE sport_key = %s
                  AND entity_type = %s
                  AND provider = %s
                  AND provider_id = %s
                  AND (valid_from IS NULL OR valid_from <= %s)
                  AND (valid_to IS NULL OR valid_to >= %s)
                ORDER BY canonical_key
                """,
                (
                    sport_key,
                    entity_type,
                    provider,
                    provider_id,
                    observed_at,
                    observed_at,
                ),
            ).fetchall()
        return [
            {"canonical_key": row[0], "mapping_status": row[1], "evidence": row[2] or {}}
            for row in rows
        ]

    def fetch_sports_provider_event_mappings(
        self,
        *,
        sport_key: str,
        provider: str,
        canonical_keys: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        if not canonical_keys:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT canonical_key, provider_id, mapping_status, evidence
                FROM sports_provider_identity_mappings
                WHERE sport_key = %s
                  AND entity_type = 'event'
                  AND provider = %s
                  AND canonical_key = ANY(%s)
                ORDER BY canonical_key, provider_id
                """,
                (sport_key, provider, list(canonical_keys)),
            ).fetchall()
        return [
            {
                "canonical_key": row[0],
                "provider_id": row[1],
                "mapping_status": row[2],
                "evidence": row[3] or {},
            }
            for row in rows
        ]

    def insert_sports_market_quotes(self, records: Iterable[dict[str, Any]]) -> int:
        inserted = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO sports_market_quotes (
                        sport_key, canonical_event_id, provider, provider_event_id,
                        provider_sport_key, bookmaker, bookmaker_title, market_key,
                        provider_market_key,
                        period_key, participant_key, selection_key,
                        provider_selection_name, provider_participant_id,
                        provider_participant_name, line, american_odds, snapshot_role,
                        observed_at, provider_event_start, provider_snapshot_at,
                        requested_snapshot_at,
                        provider_bookmaker_updated_at, provider_market_updated_at,
                        provider_credit_event_id, provider_credit_cost,
                        raw_provider_payload_id, raw_outcome_sha256, raw
                    )
                    VALUES (
                        %(sport_key)s, %(canonical_event_id)s, %(provider)s,
                        %(provider_event_id)s, %(provider_sport_key)s,
                        %(bookmaker)s, %(bookmaker_title)s,
                        %(market_key)s, %(provider_market_key)s, %(period_key)s,
                        %(participant_key)s, %(selection_key)s,
                        %(provider_selection_name)s, %(provider_participant_id)s,
                        %(provider_participant_name)s, %(line)s, %(american_odds)s,
                        %(snapshot_role)s, %(observed_at)s, %(provider_event_start)s,
                        %(provider_snapshot_at)s, %(requested_snapshot_at)s,
                        %(provider_bookmaker_updated_at)s,
                        %(provider_market_updated_at)s, %(provider_credit_event_id)s,
                        %(provider_credit_cost)s, %(raw_provider_payload_id)s,
                        %(raw_outcome_sha256)s, %(raw)s::jsonb
                    )
                    ON CONFLICT DO NOTHING
                    RETURNING id
                    """,
                    {**record, "raw": _json(record.get("raw") or {})},
                ).fetchone()
                inserted += row is not None
        return inserted

    def insert_sports_market_ingest_quarantine(
        self, records: Iterable[dict[str, Any]]
    ) -> int:
        inserted = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO sports_market_ingest_quarantine (
                        sport_key, provider, provider_event_id, entity_type,
                        provider_entity_id, provider_entity_name, reason_code,
                        snapshot_role, provider_snapshot_at, provider_event_start,
                        requested_snapshot_at, raw_provider_payload_id, details
                    )
                    VALUES (
                        %(sport_key)s, %(provider)s, %(provider_event_id)s,
                        %(entity_type)s, %(provider_entity_id)s,
                        %(provider_entity_name)s, %(reason_code)s,
                        %(snapshot_role)s, %(provider_snapshot_at)s,
                        %(provider_event_start)s, %(requested_snapshot_at)s,
                        %(raw_provider_payload_id)s, %(details)s::jsonb
                    )
                    ON CONFLICT DO NOTHING
                    RETURNING id
                    """,
                    {**record, "details": _json(record.get("details") or {})},
                ).fetchone()
                inserted += row is not None
        return inserted

    def insert_nfl_context_snapshots(self, records: Iterable[dict[str, Any]]) -> int:
        inserted = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO nfl_context_snapshots (
                        sport_key, source_key, context_family, provider_record_id,
                        canonical_event_id, provider_event_id, provider_event_start,
                        canonical_event_start, team_key, participant_key, venue_key,
                        provider_team_id, provider_team_name,
                        provider_participant_id, provider_participant_name,
                        provider_venue_id, provider_venue_name, published_at,
                        observed_at, fetched_at, provider_updated_at, valid_from,
                        valid_to, source_confidence, raw_provider_payload_id,
                        raw_record_sha256, facts
                    )
                    VALUES (
                        %(sport_key)s, %(source_key)s, %(context_family)s,
                        %(provider_record_id)s, %(canonical_event_id)s,
                        %(provider_event_id)s, %(provider_event_start)s,
                        %(canonical_event_start)s, %(team_key)s,
                        %(participant_key)s, %(venue_key)s, %(provider_team_id)s,
                        %(provider_team_name)s, %(provider_participant_id)s,
                        %(provider_participant_name)s, %(provider_venue_id)s,
                        %(provider_venue_name)s, %(published_at)s, %(observed_at)s,
                        %(fetched_at)s, %(provider_updated_at)s, %(valid_from)s,
                        %(valid_to)s, %(source_confidence)s,
                        %(raw_provider_payload_id)s, %(raw_record_sha256)s,
                        %(facts)s::jsonb
                    )
                    ON CONFLICT DO NOTHING
                    RETURNING id
                    """,
                    {**record, "facts": _json(record.get("facts") or {})},
                ).fetchone()
                inserted += row is not None
        return inserted

    def insert_nfl_context_ingest_quarantine(self, records: Iterable[dict[str, Any]]) -> int:
        inserted = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO nfl_context_ingest_quarantine (
                        sport_key, source_key, context_family, provider_record_id,
                        provider_event_id, provider_entity_id, provider_entity_name,
                        reason_code, published_at, observed_at, fetched_at,
                        provider_event_start, raw_provider_payload_id, details
                    )
                    VALUES (
                        %(sport_key)s, %(source_key)s, %(context_family)s,
                        %(provider_record_id)s, %(provider_event_id)s,
                        %(provider_entity_id)s, %(provider_entity_name)s,
                        %(reason_code)s, %(published_at)s, %(observed_at)s,
                        %(fetched_at)s, %(provider_event_start)s,
                        %(raw_provider_payload_id)s, %(details)s::jsonb
                    )
                    ON CONFLICT DO NOTHING
                    RETURNING id
                    """,
                    {**record, "details": _json(record.get("details") or {})},
                ).fetchone()
                inserted += row is not None
        return inserted

    def append_nfl_context_identity_overrides(self, records: Iterable[dict[str, Any]]) -> int:
        inserted = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO nfl_context_identity_overrides (
                        source_key, entity_type, provider_id, canonical_key,
                        mapping_status, valid_from, valid_to, published_at,
                        observed_at, fetched_at, evidence, raw_provider_payload_id
                    )
                    VALUES (
                        %(source_key)s, %(entity_type)s, %(provider_id)s,
                        %(canonical_key)s, %(mapping_status)s, %(valid_from)s,
                        %(valid_to)s, %(published_at)s, %(observed_at)s,
                        %(fetched_at)s, %(evidence)s::jsonb,
                        %(raw_provider_payload_id)s
                    )
                    ON CONFLICT DO NOTHING
                    RETURNING id
                    """,
                    {**record, "evidence": _json(record.get("evidence") or {})},
                ).fetchone()
                inserted += row is not None
        return inserted

    def fetch_nfl_context_identity_overrides(
        self,
        *,
        source_key: str,
        entity_type: str,
        provider_id: str,
        observed_at: datetime,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT ON (canonical_key)
                       canonical_key, mapping_status, evidence, observed_at
                FROM nfl_context_identity_overrides
                WHERE source_key = %s
                  AND entity_type = %s
                  AND provider_id = %s
                  AND published_at <= %s
                  AND observed_at <= %s
                  AND fetched_at <= %s
                  AND (valid_from IS NULL OR valid_from <= %s)
                  AND (valid_to IS NULL OR valid_to >= %s)
                ORDER BY canonical_key, observed_at DESC, id DESC
                """,
                (
                    source_key,
                    entity_type,
                    provider_id,
                    observed_at,
                    observed_at,
                    observed_at,
                    observed_at,
                    observed_at,
                ),
            ).fetchall()
        return [
            {
                "canonical_key": row[0],
                "mapping_status": row[1],
                "evidence": row[2] or {},
                "observed_at": row[3],
            }
            for row in rows
        ]

    def fetch_nfl_context_snapshots_as_of(
        self,
        *,
        canonical_event_id: str,
        as_of: datetime,
        valid_at: datetime,
    ) -> list[dict[str, Any]]:
        """Read only records knowable by the cutoff and applicable at valid_at."""

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, source_key, context_family, provider_record_id,
                       canonical_event_id, provider_event_id, provider_event_start,
                       canonical_event_start, team_key, participant_key, venue_key,
                       published_at, observed_at, fetched_at, provider_updated_at,
                       valid_from, valid_to, source_confidence,
                       raw_provider_payload_id, raw_record_sha256, facts
                FROM nfl_context_snapshots
                WHERE canonical_event_id = %s
                  AND published_at <= %s
                  AND observed_at <= %s
                  AND fetched_at <= %s
                  AND (provider_updated_at IS NULL OR provider_updated_at <= %s)
                  AND (valid_from IS NULL OR valid_from <= %s)
                  AND (valid_to IS NULL OR valid_to >= %s)
                ORDER BY context_family, observed_at, fetched_at, id
                """,
                (
                    canonical_event_id,
                    as_of,
                    as_of,
                    as_of,
                    as_of,
                    valid_at,
                    valid_at,
                ),
            ).fetchall()
        fields = (
            "id",
            "source_key",
            "context_family",
            "provider_record_id",
            "canonical_event_id",
            "provider_event_id",
            "provider_event_start",
            "canonical_event_start",
            "team_key",
            "participant_key",
            "venue_key",
            "published_at",
            "observed_at",
            "fetched_at",
            "provider_updated_at",
            "valid_from",
            "valid_to",
            "source_confidence",
            "raw_provider_payload_id",
            "raw_record_sha256",
            "facts",
        )
        return [dict(zip(fields, row, strict=True)) for row in rows]

    def insert_sports_feature_snapshot(self, record: dict[str, Any]) -> int:
        """Insert one immutable feature snapshot and fail on divergent replay."""

        payload = {
            **record,
            "features": _json(record.get("features") or {}),
            "missingness": _json(record.get("missingness") or {}),
            "source_manifest": _json(record.get("source_manifest") or {}),
        }
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO sports_feature_snapshots (
                    sport_key, canonical_event_id, feature_version, cutoff_role,
                    as_of, source_cutoff, features, missingness, leakage_safe,
                    canonical_event_start, context_source_cutoff,
                    market_source_cutoff, baseline_source_cutoff, source_manifest,
                    source_manifest_sha256, feature_sha256, operating_mode
                )
                VALUES (
                    %(sport_key)s, %(canonical_event_id)s, %(feature_version)s,
                    %(cutoff_role)s, %(as_of)s, %(source_cutoff)s,
                    %(features)s::jsonb, %(missingness)s::jsonb,
                    %(leakage_safe)s, %(canonical_event_start)s,
                    %(context_source_cutoff)s, %(market_source_cutoff)s,
                    %(baseline_source_cutoff)s, %(source_manifest)s::jsonb,
                    %(source_manifest_sha256)s, %(feature_sha256)s,
                    %(operating_mode)s
                )
                ON CONFLICT DO NOTHING
                RETURNING id
                """,
                payload,
            ).fetchone()
            if row is not None:
                return 1
            existing = conn.execute(
                """
                SELECT feature_sha256, source_manifest_sha256
                FROM sports_feature_snapshots
                WHERE sport_key = %(sport_key)s
                  AND canonical_event_id = %(canonical_event_id)s
                  AND feature_version = %(feature_version)s
                  AND cutoff_role = %(cutoff_role)s
                  AND as_of = %(as_of)s
                """,
                payload,
            ).fetchone()
        if existing is None:
            raise RuntimeError("feature snapshot insert conflicted without an identity match")
        if existing != (record["feature_sha256"], record["source_manifest_sha256"]):
            raise ValueError("divergent feature snapshot replay against immutable stored hashes")
        return 0

    def fetch_sports_feature_snapshot(
        self,
        *,
        canonical_event_id: str,
        feature_version: str,
        cutoff_role: str,
        as_of: datetime,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, sport_key, canonical_event_id, feature_version, cutoff_role,
                       as_of, source_cutoff, features, missingness, leakage_safe,
                       canonical_event_start, context_source_cutoff,
                       market_source_cutoff, baseline_source_cutoff, source_manifest,
                       source_manifest_sha256, feature_sha256, operating_mode
                FROM sports_feature_snapshots
                WHERE canonical_event_id = %s
                  AND feature_version = %s
                  AND cutoff_role = %s
                  AND as_of = %s
                """,
                (canonical_event_id, feature_version, cutoff_role, as_of),
            ).fetchone()
        if row is None:
            return None
        fields = (
            "id",
            "sport_key",
            "canonical_event_id",
            "feature_version",
            "cutoff_role",
            "as_of",
            "source_cutoff",
            "features",
            "missingness",
            "leakage_safe",
            "canonical_event_start",
            "context_source_cutoff",
            "market_source_cutoff",
            "baseline_source_cutoff",
            "source_manifest",
            "source_manifest_sha256",
            "feature_sha256",
            "operating_mode",
        )
        return {
            **dict(zip(fields, row, strict=True)),
            "canonical_event_id": str(row[2]),
        }

    def fetch_nfl_walk_forward_feature_snapshots(
        self,
        *,
        start_season: int | None = None,
        end_season: int | None = None,
        include_release_test: bool = False,
    ) -> list[dict[str, Any]]:
        """Read immutable v0.2 NFL features with their canonical event identity."""

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT e.id, e.provider, e.provider_event_id, e.season, e.week,
                       e.event_date, e.scheduled_start, e.home_participant_key,
                       e.away_participant_key, e.status, f.sport_key,
                       f.feature_version, f.cutoff_role, f.as_of, f.source_cutoff,
                       f.features, f.missingness, f.leakage_safe,
                       f.canonical_event_start, f.context_source_cutoff,
                       f.market_source_cutoff, f.baseline_source_cutoff,
                       f.source_manifest, f.source_manifest_sha256,
                       f.feature_sha256, f.operating_mode
                FROM sports_feature_snapshots AS f
                JOIN canonical_sports_events AS e ON e.id = f.canonical_event_id
                WHERE f.sport_key = 'nfl'
                  AND e.sport_key = 'nfl'
                  AND e.provider = 'nflverse'
                  AND f.feature_version = 'nfl-game-pregame-v0.2.0'
                  AND (
                      %(include_release_test)s
                      OR NOT (e.metadata @> '{"release_test": true}'::jsonb)
                  )
                  AND (%(start_season)s IS NULL OR e.season >= %(start_season)s)
                  AND (%(end_season)s IS NULL OR e.season <= %(end_season)s)
                ORDER BY e.event_date, e.provider_event_id, f.cutoff_role, f.as_of
                """,
                {
                    "start_season": start_season,
                    "end_season": end_season,
                    "include_release_test": include_release_test,
                },
            ).fetchall()
        fields = (
            "canonical_event_id",
            "event_provider",
            "nflverse_game_id",
            "season",
            "week",
            "event_date",
            "scheduled_start",
            "home_participant_key",
            "away_participant_key",
            "event_status",
            "sport_key",
            "feature_version",
            "cutoff_role",
            "as_of",
            "source_cutoff",
            "features",
            "missingness",
            "leakage_safe",
            "canonical_event_start",
            "context_source_cutoff",
            "market_source_cutoff",
            "baseline_source_cutoff",
            "source_manifest",
            "source_manifest_sha256",
            "feature_sha256",
            "operating_mode",
        )
        return [
            {
                **dict(zip(fields, row, strict=True)),
                "canonical_event_id": str(row[0]),
            }
            for row in rows
        ]

    def insert_nfl_prospective_cohort(self, manifest: dict[str, Any]) -> int:
        """Insert one immutable NFL prospective cohort manifest."""

        payload = {
            "cohort_key": manifest["cohort_key"],
            "protocol_version": manifest["protocol_version"],
            "season": manifest["season"],
            "nflverse_game_ids": manifest.get("nflverse_game_ids", []),
            "starts_at": manifest["starts_at"],
            "ends_at": manifest["ends_at"],
            "source_commit": manifest["source_commit"],
            "feature_version": manifest["feature_version"],
            "snapshot_roles": manifest["snapshot_roles"],
            "featured_markets": manifest["featured_markets"],
            "player_prop_markets": manifest["player_prop_markets"],
            "regions": manifest["regions"],
            "bookmakers": manifest["bookmakers"],
            "dependencies": _json(manifest["dependencies"]),
            "dependency_ready": manifest["dependency_ready"],
            "prediction_policy": manifest["prediction_policy"],
            "manifest": _json(manifest),
            "manifest_sha256": manifest["manifest_sha256"],
            "operating_mode": manifest["operating_mode"],
            "stakes_enabled": manifest["stakes_enabled"],
            "stake_units": manifest["stake_units"],
        }
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO nfl_prospective_cohorts (
                    cohort_key, protocol_version, season, nflverse_game_ids,
                    starts_at, ends_at,
                    source_commit, feature_version, snapshot_roles,
                    featured_markets, player_prop_markets, regions, bookmakers,
                    dependencies, dependency_ready, prediction_policy, manifest,
                    manifest_sha256, operating_mode, stakes_enabled, stake_units
                )
                VALUES (
                    %(cohort_key)s, %(protocol_version)s, %(season)s,
                    %(nflverse_game_ids)s,
                    %(starts_at)s, %(ends_at)s, %(source_commit)s,
                    %(feature_version)s, %(snapshot_roles)s,
                    %(featured_markets)s, %(player_prop_markets)s, %(regions)s,
                    %(bookmakers)s, %(dependencies)s::jsonb,
                    %(dependency_ready)s, %(prediction_policy)s,
                    %(manifest)s::jsonb, %(manifest_sha256)s,
                    %(operating_mode)s, %(stakes_enabled)s, %(stake_units)s
                )
                ON CONFLICT (cohort_key) DO NOTHING
                RETURNING manifest_sha256
                """,
                payload,
            ).fetchone()
            if row is not None:
                return 1
            existing = conn.execute(
                """
                SELECT manifest_sha256
                FROM nfl_prospective_cohorts
                WHERE cohort_key = %s
                """,
                (manifest["cohort_key"],),
            ).fetchone()
        if existing is None:
            raise RuntimeError("prospective cohort insert conflicted without an identity match")
        if existing[0] != manifest["manifest_sha256"]:
            raise ValueError("divergent immutable prospective cohort replay")
        return 0

    def insert_nfl_prospective_credit_authorization(self, record: dict[str, Any]) -> int:
        """Record the separate human-approved hard cap for one immutable cohort."""

        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO nfl_prospective_credit_authorizations (
                    cohort_key, cohort_manifest_sha256, authorization_sha256,
                    hard_credit_budget, approved_at, approved_by,
                    approval_reference, valid_until, operating_mode
                )
                VALUES (
                    %(cohort_key)s, %(cohort_manifest_sha256)s,
                    %(authorization_sha256)s, %(hard_credit_budget)s,
                    %(approved_at)s, %(approved_by)s, %(approval_reference)s,
                    %(valid_until)s,
                    'zero_stake_shadow'
                )
                ON CONFLICT (cohort_key) DO NOTHING
                RETURNING authorization_sha256
                """,
                record,
            ).fetchone()
            if row is not None:
                return 1
            existing = conn.execute(
                """
                SELECT authorization_sha256
                FROM nfl_prospective_credit_authorizations
                WHERE cohort_key = %s
                """,
                (record["cohort_key"],),
            ).fetchone()
        if existing is None:
            raise RuntimeError("credit authorization conflicted without an identity match")
        if existing[0] != record["authorization_sha256"]:
            raise ValueError("divergent immutable prospective credit authorization replay")
        return 0

    def fetch_nfl_prospective_credit_authorization(
        self, *, cohort_key: str
    ) -> dict[str, Any] | None:
        """Return the immutable authorization needed by the live capture adapter."""

        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT cohort_key, cohort_manifest_sha256, authorization_sha256,
                       hard_credit_budget, approved_at, approved_by,
                       approval_reference, valid_until
                FROM nfl_prospective_credit_authorizations
                WHERE cohort_key = %s
                """,
                (cohort_key,),
            ).fetchone()
        if row is None:
            return None
        fields = (
            "cohort_key",
            "cohort_manifest_sha256",
            "authorization_sha256",
            "hard_credit_budget",
            "approved_at",
            "approved_by",
            "approval_reference",
            "valid_until",
        )
        return dict(zip(fields, row, strict=True))

    def claim_nfl_prospective_credit_reservation(
        self,
        *,
        cohort_key: str,
        cohort_manifest_sha256: str,
        request_key: str,
        request_kind: str,
        snapshot_role: str,
        endpoint: str,
        provider_event_id: str | None,
        markets: tuple[str, ...],
        regions: str,
        bookmakers: tuple[str, ...],
        canonical_event_ids: tuple[str, ...],
        dispatch_at: datetime,
        target_at: datetime,
        expires_at: datetime,
        expected_credits: int,
        authorization_sha256: str,
        reserved_at: datetime,
    ) -> dict[str, Any]:
        """Atomically reserve against a separately approved cohort hard cap."""

        with self._connect() as conn:
            authorization = conn.execute(
                """
                SELECT a.hard_credit_budget, a.approved_at, a.valid_until,
                       a.cohort_manifest_sha256, c.manifest_sha256,
                       c.starts_at, c.ends_at, c.snapshot_roles,
                       c.featured_markets, c.player_prop_markets,
                       c.regions, c.bookmakers, c.manifest->'capture_policy',
                       c.protocol_version, c.nflverse_game_ids
                FROM nfl_prospective_credit_authorizations AS a
                JOIN nfl_prospective_cohorts AS c USING (cohort_key)
                WHERE a.cohort_key = %s
                  AND a.authorization_sha256 = %s
                FOR UPDATE OF a
                """,
                (cohort_key, authorization_sha256),
            ).fetchone()
            if authorization is None:
                return {"allowed": False, "reason": "missing_credit_authorization"}
            (
                hard_budget,
                approved_at,
                valid_until,
                authorized_manifest,
                cohort_manifest,
                cohort_start,
                cohort_end,
                cohort_roles,
                cohort_featured_markets,
                cohort_prop_markets,
                cohort_regions,
                cohort_bookmakers,
                capture_policy,
                cohort_protocol_version,
                cohort_nflverse_game_ids,
            ) = authorization
            if (
                cohort_manifest_sha256 != authorized_manifest
                or cohort_manifest_sha256 != cohort_manifest
            ):
                return {"allowed": False, "reason": "cohort_manifest_mismatch"}
            if not approved_at <= reserved_at <= valid_until:
                return {"allowed": False, "reason": "credit_authorization_expired"}
            if not cohort_start <= reserved_at <= cohort_end:
                return {"allowed": False, "reason": "outside_cohort_window"}
            if snapshot_role not in cohort_roles:
                return {"allowed": False, "reason": "snapshot_role_outside_cohort"}
            expected_markets = (
                tuple(cohort_featured_markets)
                if request_kind == "featured"
                else tuple(cohort_prop_markets)
                if request_kind == "player_props"
                else ()
            )
            if tuple(markets) != expected_markets:
                return {"allowed": False, "reason": "markets_outside_cohort"}
            if regions != cohort_regions or tuple(bookmakers) != tuple(cohort_bookmakers):
                return {"allowed": False, "reason": "provider_scope_outside_cohort"}
            featured_endpoint = "/v4/sports/americanfootball_nfl/odds"
            if request_kind == "featured":
                endpoint_matches = provider_event_id is None and endpoint == featured_endpoint
            else:
                endpoint_matches = bool(provider_event_id) and endpoint == (
                    f"/v4/sports/americanfootball_nfl/events/{provider_event_id}/odds"
                )
            if not endpoint_matches:
                return {"allowed": False, "reason": "provider_endpoint_outside_cohort"}
            calculated_credits = expected_usage_credits(
                markets=tuple(markets),
                regions=regions,
                bookmakers=tuple(bookmakers) or None,
            )
            if expected_credits != calculated_credits:
                return {"allowed": False, "reason": "expected_credit_mismatch"}
            if not canonical_event_ids or len(set(canonical_event_ids)) != len(
                canonical_event_ids
            ):
                return {"allowed": False, "reason": "canonical_event_scope_invalid"}
            event_rows = conn.execute(
                """
                SELECT id, provider_event_id,
                       sport_key || ':' || provider || ':' || provider_event_id,
                       scheduled_start
                FROM canonical_sports_events
                WHERE sport_key = 'nfl'
                  AND id = ANY(%s::uuid[])
                """,
                (list(canonical_event_ids),),
            ).fetchall()
            if len(event_rows) != len(canonical_event_ids):
                return {"allowed": False, "reason": "canonical_event_scope_invalid"}
            if any(
                kickoff is None
                or not cohort_start <= kickoff <= cohort_end
                or reserved_at >= kickoff
                for _, _, _, kickoff in event_rows
            ):
                return {"allowed": False, "reason": "canonical_event_window_invalid"}
            if cohort_protocol_version == "nfl-prospective-v0.2.0" and (
                not cohort_nflverse_game_ids
                or any(
                    nflverse_game_id not in cohort_nflverse_game_ids
                    for _, nflverse_game_id, _, _ in event_rows
                )
            ):
                return {"allowed": False, "reason": "canonical_event_outside_exact_scope"}
            if not isinstance(capture_policy, dict):
                return {"allowed": False, "reason": "capture_policy_invalid"}
            lead = timedelta(seconds=int(capture_policy["dispatch_lead_seconds"]))
            fixed_offsets = {
                "t72": timedelta(hours=72),
                "t24": timedelta(hours=24),
                "t90": timedelta(minutes=90),
                "t30": timedelta(minutes=30),
                "t5": timedelta(minutes=5),
            }
            expected_windows = set()
            for _, _, _, kickoff in event_rows:
                if snapshot_role in fixed_offsets:
                    expected_target = kickoff - fixed_offsets[snapshot_role]
                    expected_windows.add(
                        (expected_target - lead, expected_target, expected_target)
                    )
                elif snapshot_role == "open":
                    expected_target = max(
                        cohort_start,
                        kickoff
                        - timedelta(
                            seconds=int(
                                capture_policy["open_target_before_kickoff_seconds"]
                            )
                        ),
                    )
                    expected_windows.add(
                        (
                            expected_target,
                            expected_target,
                            kickoff
                            - timedelta(
                                seconds=int(
                                    capture_policy["open_expires_before_kickoff_seconds"]
                                )
                            ),
                        )
                    )
                else:
                    expected_target = kickoff - timedelta(
                        seconds=int(capture_policy["close_target_before_kickoff_seconds"])
                    )
                    expected_windows.add((expected_target - lead, expected_target, kickoff))
            if expected_windows != {(dispatch_at, target_at, expires_at)}:
                return {"allowed": False, "reason": "capture_window_outside_cohort"}
            if not dispatch_at <= reserved_at < expires_at:
                return {"allowed": False, "reason": "outside_capture_window"}
            if request_kind == "player_props":
                event_mapping = conn.execute(
                    """
                    SELECT 1
                    FROM sports_provider_identity_mappings
                    WHERE sport_key = 'nfl'
                      AND entity_type = 'event'
                      AND provider = 'the_odds_api'
                      AND provider_id = %s
                      AND mapping_status = 'matched'
                      AND canonical_key = %s
                    LIMIT 1
                    """,
                    (provider_event_id, event_rows[0][2]),
                ).fetchone()
                if len(event_rows) != 1 or event_mapping is None:
                    return {"allowed": False, "reason": "provider_event_mapping_invalid"}
            existing = conn.execute(
                """
                SELECT id
                FROM nfl_prospective_capture_reservations
                WHERE cohort_key = %s AND request_key = %s
                """,
                (cohort_key, request_key),
            ).fetchone()
            if existing is not None:
                return {"allowed": False, "reason": "request_already_reserved"}
            reserved_credits = int(
                conn.execute(
                    """
                    SELECT coalesce(sum(expected_credits), 0)
                    FROM nfl_prospective_capture_reservations
                    WHERE cohort_key = %s
                    """,
                    (cohort_key,),
                ).fetchone()[0]
            )
            if reserved_credits + expected_credits > hard_budget:
                return {
                    "allowed": False,
                    "reason": "prospective_hard_credit_budget",
                    "hard_credit_budget": hard_budget,
                    "reserved_credits": reserved_credits,
                }
            row = conn.execute(
                """
                INSERT INTO nfl_prospective_capture_reservations (
                    cohort_key, request_key, request_kind, snapshot_role,
                    endpoint, provider_event_id, markets, regions, bookmakers,
                    canonical_event_ids,
                    dispatch_at, target_at, expires_at, expected_credits,
                    authorization_sha256, reserved_at
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::uuid[],
                    %s, %s, %s, %s, %s, %s
                )
                RETURNING id
                """,
                (
                    cohort_key,
                    request_key,
                    request_kind,
                    snapshot_role,
                    endpoint,
                    provider_event_id,
                    list(markets),
                    regions,
                    list(bookmakers),
                    list(canonical_event_ids),
                    dispatch_at,
                    target_at,
                    expires_at,
                    expected_credits,
                    authorization_sha256,
                    reserved_at,
                ),
            ).fetchone()
        return {
            "allowed": True,
            "reservation_id": str(row[0]),
            "expected_credits": expected_credits,
            "hard_credit_budget": int(hard_budget),
            "reserved_credits": reserved_credits + expected_credits,
        }

    def insert_nfl_prospective_capture_result(self, record: dict[str, Any]) -> int:
        """Append one terminal result for an at-most-once prospective request."""

        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO nfl_prospective_capture_results (
                    cohort_key, request_key, status, observed_at,
                    expected_credits, actual_credits, provider_credit_event_id,
                    raw_provider_payload_id, events_seen, quotes_seen,
                    quotes_inserted, quarantined, duplicate_quotes, reason_code,
                    result_sha256
                )
                VALUES (
                    %(cohort_key)s, %(request_key)s, %(status)s,
                    %(observed_at)s, %(expected_credits)s, %(actual_credits)s,
                    %(provider_credit_event_id)s, %(raw_provider_payload_id)s,
                    %(events_seen)s, %(quotes_seen)s, %(quotes_inserted)s,
                    %(quarantined)s, %(duplicate_quotes)s, %(reason_code)s,
                    %(result_sha256)s
                )
                ON CONFLICT (cohort_key, request_key) DO NOTHING
                RETURNING result_sha256
                """,
                record,
            ).fetchone()
            if row is not None:
                return 1
            existing = conn.execute(
                """
                SELECT result_sha256
                FROM nfl_prospective_capture_results
                WHERE cohort_key = %s AND request_key = %s
                """,
                (record["cohort_key"], record["request_key"]),
            ).fetchone()
        if existing is None:
            raise RuntimeError("capture result conflicted without an identity match")
        if existing[0] != record["result_sha256"]:
            raise ValueError("divergent immutable prospective capture result replay")
        return 0

    def fetch_nfl_prospective_capture_results(self, *, cohort_key: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT request_key, status, observed_at, expected_credits,
                       actual_credits, provider_credit_event_id,
                       raw_provider_payload_id, events_seen, quotes_seen,
                       quotes_inserted, quarantined, duplicate_quotes,
                       reason_code, result_sha256
                FROM nfl_prospective_capture_results
                WHERE cohort_key = %s
                ORDER BY observed_at, request_key
                """,
                (cohort_key,),
            ).fetchall()
        fields = (
            "request_key",
            "status",
            "observed_at",
            "expected_credits",
            "actual_credits",
            "provider_credit_event_id",
            "raw_provider_payload_id",
            "events_seen",
            "quotes_seen",
            "quotes_inserted",
            "quarantined",
            "duplicate_quotes",
            "reason_code",
            "result_sha256",
        )
        return [
            {
                **dict(zip(fields, row, strict=True)),
                "provider_credit_event_id": str(row[5]) if row[5] else None,
            }
            for row in rows
        ]

    def fetch_nfl_prospective_capture_quotes(
        self, *, cohort_key: str
    ) -> list[dict[str, Any]]:
        """Return normalized quotes linked to one prospective cohort's raw payloads."""

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT result.request_key, quote.market_key, quote.bookmaker,
                       quote.participant_key, quote.selection_key, quote.line,
                       quote.american_odds, quote.snapshot_role,
                       quote.provider_event_id, quote.provider_participant_id,
                       quote.provider_participant_name,
                       quote.provider_snapshot_at, quote.requested_snapshot_at,
                       quote.provider_credit_cost, quote.raw_outcome_sha256
                FROM nfl_prospective_capture_results AS result
                JOIN sports_market_quotes AS quote
                  ON quote.raw_provider_payload_id = result.raw_provider_payload_id
                WHERE result.cohort_key = %s
                ORDER BY result.request_key, quote.market_key, quote.bookmaker,
                         quote.participant_key, quote.line, quote.selection_key
                """,
                (cohort_key,),
            ).fetchall()
        fields = (
            "request_key",
            "market_key",
            "bookmaker",
            "participant_key",
            "selection_key",
            "line",
            "american_odds",
            "snapshot_role",
            "provider_event_id",
            "provider_participant_id",
            "provider_participant_name",
            "provider_snapshot_at",
            "requested_snapshot_at",
            "provider_credit_cost",
            "raw_outcome_sha256",
        )
        return [dict(zip(fields, row, strict=True)) for row in rows]

    def insert_nfl_prospective_predictions(self, records: Iterable[dict[str, Any]]) -> int:
        inserted = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO nfl_prospective_predictions (
                        cohort_key, canonical_event_id, snapshot_role,
                        market_key, participant_key, selection_key, bookmaker,
                        line, american_odds, model_probability,
                        market_no_vig_probability, push_probability,
                        feature_snapshot_id, market_quote_id, as_of,
                        feature_as_of, quote_observed_at, availability_status,
                        missing_reason, prediction, prediction_sha256,
                        operating_mode, stakes_enabled, stake_units,
                        wager_placement_enabled
                    )
                    VALUES (
                        %(cohort_key)s, %(canonical_event_id)s,
                        %(snapshot_role)s, %(market_key)s, %(participant_key)s,
                        %(selection_key)s, %(bookmaker)s, %(line)s,
                        %(american_odds)s, %(model_probability)s,
                        %(market_no_vig_probability)s, %(push_probability)s,
                        %(feature_snapshot_id)s, %(market_quote_id)s, %(as_of)s,
                        %(feature_as_of)s, %(quote_observed_at)s,
                        %(availability_status)s, %(missing_reason)s,
                        %(prediction)s::jsonb, %(prediction_sha256)s,
                        'zero_stake_shadow', false, 0, false
                    )
                    ON CONFLICT DO NOTHING
                    RETURNING id
                    """,
                    {**record, "prediction": _json(record.get("prediction") or {})},
                ).fetchone()
                if row is not None:
                    inserted += 1
                    continue
                existing = conn.execute(
                    """
                    SELECT prediction_sha256
                    FROM nfl_prospective_predictions
                    WHERE cohort_key = %(cohort_key)s
                      AND canonical_event_id = %(canonical_event_id)s
                      AND snapshot_role = %(snapshot_role)s
                      AND market_key = %(market_key)s
                      AND COALESCE(participant_key, '') = COALESCE(%(participant_key)s, '')
                      AND selection_key = %(selection_key)s
                      AND COALESCE(bookmaker, '') = COALESCE(%(bookmaker)s, '')
                      AND COALESCE(line, -999999) = COALESCE(%(line)s, -999999)
                      AND as_of = %(as_of)s
                    """,
                    record,
                ).fetchone()
                if existing is None:
                    raise RuntimeError(
                        "prospective prediction conflicted without an identity match"
                    )
                if existing[0] != record["prediction_sha256"]:
                    raise ValueError("divergent immutable prospective prediction replay")
        return inserted

    def upsert_games(self, games: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for game in games:
                conn.execute(
                    """
                    INSERT INTO games (
                        mlb_game_pk, game_date, start_time, venue_name, status,
                        home_team_id, away_team_id, home_team_name, away_team_name,
                        home_score, away_score, probable_home_pitcher_id,
                        probable_away_pitcher_id, metadata, updated_at
                    )
                    VALUES (
                        %(mlb_game_pk)s, %(game_date)s, %(start_time)s, %(venue_name)s,
                        %(status)s, %(home_team_id)s, %(away_team_id)s,
                        %(home_team_name)s, %(away_team_name)s, %(home_score)s,
                        %(away_score)s, %(probable_home_pitcher_id)s,
                        %(probable_away_pitcher_id)s, %(metadata)s::jsonb, now()
                    )
                    ON CONFLICT (mlb_game_pk) DO UPDATE SET
                        game_date = EXCLUDED.game_date,
                        start_time = EXCLUDED.start_time,
                        venue_name = EXCLUDED.venue_name,
                        status = EXCLUDED.status,
                        home_team_id = EXCLUDED.home_team_id,
                        away_team_id = EXCLUDED.away_team_id,
                        home_team_name = EXCLUDED.home_team_name,
                        away_team_name = EXCLUDED.away_team_name,
                        home_score = EXCLUDED.home_score,
                        away_score = EXCLUDED.away_score,
                        probable_home_pitcher_id = EXCLUDED.probable_home_pitcher_id,
                        probable_away_pitcher_id = EXCLUDED.probable_away_pitcher_id,
                        metadata = EXCLUDED.metadata,
                        updated_at = now()
                    """,
                    {**game, "metadata": _json(game.get("metadata") or {})},
                )
                count += 1
        return count

    def fetch_games(
        self,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_date:
            clauses.append("game_date >= %s")
            params.append(start_date)
        if end_date:
            clauses.append("game_date <= %s")
            params.append(end_date)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT mlb_game_pk, game_date, start_time, venue_name, status,
                       home_team_id, away_team_id, home_team_name, away_team_name,
                       home_score, away_score, probable_home_pitcher_id,
                       probable_away_pitcher_id, metadata
                FROM games
                {where}
                ORDER BY game_date, start_time NULLS LAST, mlb_game_pk
                """,
                params,
            ).fetchall()
        return [
            {
                "mlb_game_pk": row[0],
                "game_date": row[1].isoformat() if hasattr(row[1], "isoformat") else row[1],
                "start_time": row[2].isoformat() if hasattr(row[2], "isoformat") else row[2],
                "venue_name": row[3],
                "status": row[4],
                "home_team_id": row[5],
                "away_team_id": row[6],
                "home_team_name": row[7],
                "away_team_name": row[8],
                "home_score": row[9],
                "away_score": row[10],
                "probable_home_pitcher_id": row[11],
                "probable_away_pitcher_id": row[12],
                "metadata": row[13],
            }
            for row in rows
        ]

    def insert_model_run(self, payload: dict[str, Any]) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO model_runs (
                    model_name, model_version, target, train_start, train_end,
                    validation_start, validation_end, holdout_start, holdout_end,
                    metrics, artifact_uri
                )
                VALUES (
                    %(model_name)s, %(model_version)s, %(target)s, %(train_start)s,
                    %(train_end)s, %(validation_start)s, %(validation_end)s,
                    %(holdout_start)s, %(holdout_end)s, %(metrics)s::jsonb,
                    %(artifact_uri)s
                )
                RETURNING id
                """,
                {**payload, "metrics": _json(payload.get("metrics") or {})},
            ).fetchone()
            return str(row[0])

    def insert_backtest_run(
        self,
        name: str,
        config: dict[str, Any],
        metrics: dict[str, Any],
        *,
        model_run_id: str | None = None,
        status: str = "success",
    ) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO backtest_runs (
                    model_run_id, name, config, metrics, finished_at, status
                )
                VALUES (%s, %s, %s::jsonb, %s::jsonb, now(), %s)
                RETURNING id
                """,
                (model_run_id, name, _json(config), _json(metrics), status),
            ).fetchone()
            return str(row[0])

    def latest_backtest_run(self, name: str | None = None) -> dict[str, Any] | None:
        clauses: list[str] = []
        params: list[Any] = []
        if name:
            clauses.append("name = %s")
            params.append(name)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            row = conn.execute(
                f"""
                SELECT id, model_run_id, name, config, metrics, started_at, finished_at, status
                FROM backtest_runs
                {where}
                ORDER BY started_at DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        if not row:
            return None
        return {
            "id": str(row[0]),
            "model_run_id": str(row[1]) if row[1] else None,
            "name": row[2],
            "config": row[3],
            "metrics": row[4],
            "started_at": row[5].isoformat() if hasattr(row[5], "isoformat") else row[5],
            "finished_at": row[6].isoformat() if hasattr(row[6], "isoformat") else row[6],
            "status": row[7],
        }

    def insert_ev_policy_run(
        self,
        *,
        policy_version: str,
        config: dict[str, Any],
        thresholds: dict[str, Any],
        metrics: dict[str, Any],
        source_backtest_run_id: str | None = None,
        active: bool = True,
        status: str = "active",
    ) -> str:
        with self._connect() as conn:
            if active:
                conn.execute("UPDATE ev_policy_runs SET active = false WHERE active")
            row = conn.execute(
                """
                INSERT INTO ev_policy_runs (
                    policy_version, source_backtest_run_id, config, thresholds,
                    metrics, status, active
                )
                VALUES (%s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s)
                ON CONFLICT (policy_version) DO UPDATE SET
                    source_backtest_run_id = EXCLUDED.source_backtest_run_id,
                    config = EXCLUDED.config,
                    thresholds = EXCLUDED.thresholds,
                    metrics = EXCLUDED.metrics,
                    status = EXCLUDED.status,
                    active = EXCLUDED.active
                RETURNING id
                """,
                (
                    policy_version,
                    source_backtest_run_id,
                    _json(config),
                    _json(thresholds),
                    _json(metrics),
                    status,
                    active,
                ),
            ).fetchone()
            return str(row[0])

    def active_ev_policy_run(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, policy_version, config, thresholds, metrics, status,
                       active, created_at
                FROM ev_policy_runs
                WHERE active
                ORDER BY created_at DESC
                LIMIT 1
                """
            ).fetchone()
        if not row:
            return None
        return {
            "id": str(row[0]),
            "policy_version": row[1],
            "config": row[2],
            "thresholds": row[3],
            "metrics": row[4],
            "status": row[5],
            "active": row[6],
            "created_at": row[7].isoformat() if hasattr(row[7], "isoformat") else row[7],
        }

    def latest_model_run(self, target: str | None = None) -> dict[str, Any] | None:
        clauses: list[str] = []
        params: list[Any] = []
        if target:
            clauses.append("target = %s")
            params.append(target)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            row = conn.execute(
                f"""
                SELECT id, model_name, model_version, target, metrics, artifact_uri, created_at
                FROM model_runs
                {where}
                ORDER BY created_at DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        if not row:
            return None
        return {
            "id": str(row[0]),
            "model_name": row[1],
            "model_version": row[2],
            "target": row[3],
            "metrics": row[4],
            "artifact_uri": row[5],
            "created_at": row[6].isoformat() if hasattr(row[6], "isoformat") else row[6],
        }

    def insert_predictions(
        self,
        model_run_id: str | None,
        predictions: Iterable[dict[str, Any]],
        as_of: datetime,
        *,
        runline_model_run_id: str | None = None,
    ) -> int:
        count = 0
        with self._connect() as conn:
            for prediction in predictions:
                conn.execute(
                    """
                    INSERT INTO predictions (
                        model_run_id, mlb_game_pk, market, selection, probability,
                        expected_total, prediction, as_of
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                    """,
                    (
                        model_run_id,
                        prediction["mlb_game_pk"],
                        "moneyline",
                        prediction["moneyline_lean"],
                        prediction["home_win_probability"],
                        prediction["expected_total_runs"],
                        _json(prediction),
                        as_of,
                    ),
                )
                count += 1
                projection = prediction.get("runline_projection")
                if not isinstance(projection, dict) or runline_model_run_id is None:
                    continue
                runline_classes = (
                    ("AWAY_2_PLUS", "away_2_plus_probability"),
                    ("ONE_RUN_GAME", "one_run_probability"),
                    ("HOME_2_PLUS", "home_2_plus_probability"),
                )
                for selection, probability_key in runline_classes:
                    probability = projection.get(probability_key)
                    if probability is None:
                        continue
                    conn.execute(
                        """
                        INSERT INTO predictions (
                            model_run_id, mlb_game_pk, market, selection, probability,
                            expected_total, prediction, as_of
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                        """,
                        (
                            runline_model_run_id,
                            prediction["mlb_game_pk"],
                            "runline",
                            selection,
                            float(probability),
                            None,
                            _json(
                                {
                                    "target": "full_game_runline_standard_1_5",
                                    "class": selection,
                                    "projection": projection,
                                }
                            ),
                            as_of,
                        ),
                    )
                    count += 1
        return count

    def insert_odds_snapshots(self, records: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                payload: dict[str, Any] = {
                    "mlb_game_pk": None,
                    "provider_snapshot_at": None,
                    "requested_snapshot_at": None,
                    "snapshot_role": None,
                    "mapping_status": "unmapped",
                    "mapping_reason": None,
                    "record_fingerprint": None,
                    "raw_payload_id": None,
                    **record,
                    "raw": _json(record.get("raw") or {}),
                }
                if payload.get("fetched_at") is None:
                    payload["fetched_at"] = payload.get("provider_snapshot_at") or datetime.now().astimezone()
                row = conn.execute(
                    """
                    INSERT INTO odds_snapshots (
                        provider, provider_event_id, game_date, commence_time,
                        home_team, away_team, book, book_key, market, selection,
                        line, odds, last_update, fetched_at, raw_payload_id, raw,
                        mlb_game_pk, provider_snapshot_at, requested_snapshot_at,
                        snapshot_role, mapping_status, mapping_reason,
                        record_fingerprint
                    )
                    VALUES (
                        %(provider)s, %(provider_event_id)s, %(game_date)s,
                        %(commence_time)s, %(home_team)s, %(away_team)s,
                        %(book)s, %(book_key)s, %(market)s, %(selection)s,
                        %(line)s, %(odds)s, %(last_update)s, %(fetched_at)s,
                        %(raw_payload_id)s, %(raw)s::jsonb, %(mlb_game_pk)s,
                        %(provider_snapshot_at)s, %(requested_snapshot_at)s,
                        %(snapshot_role)s, %(mapping_status)s,
                        %(mapping_reason)s, %(record_fingerprint)s
                    )
                    ON CONFLICT (record_fingerprint)
                        WHERE record_fingerprint IS NOT NULL
                    DO NOTHING
                    RETURNING id
                    """,
                    payload,
                ).fetchone()
                if row:
                    count += 1
        return count

    def insert_weather_snapshots(self, records: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                payload = {
                    "relative_humidity_2m": None,
                    "surface_pressure_hpa": None,
                    "wind_gusts_10m_mph": None,
                    **record,
                    "raw": _json(record.get("raw") or {}),
                }
                conn.execute(
                    """
                    INSERT INTO weather_snapshots (
                        provider, game_date, mlb_game_pk, venue_name, latitude,
                        longitude, forecast_for, temperature_max_f,
                        temperature_min_f, precipitation_probability_max,
                        wind_speed_10m_mph, wind_direction_10m, roof_type,
                        forecast_hour_local, temperature_2m_f,
                        relative_humidity_2m, precipitation_probability,
                        precipitation_in, surface_pressure_hpa,
                        wind_gusts_10m_mph, raw
                    )
                    VALUES (
                        %(provider)s, %(game_date)s, %(mlb_game_pk)s,
                        %(venue_name)s, %(latitude)s, %(longitude)s,
                        %(forecast_for)s, %(temperature_max_f)s,
                        %(temperature_min_f)s, %(precipitation_probability_max)s,
                        %(wind_speed_10m_mph)s, %(wind_direction_10m)s,
                        %(roof_type)s, %(forecast_hour_local)s,
                        %(temperature_2m_f)s, %(relative_humidity_2m)s,
                        %(precipitation_probability)s, %(precipitation_in)s,
                        %(surface_pressure_hpa)s, %(wind_gusts_10m_mph)s,
                        %(raw)s::jsonb
                    )
                    """,
                    payload,
                )
                count += 1
        return count

    def insert_game_context_snapshots(self, records: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                payload = {
                    "probable_pitchers_available": False,
                    "home_lineup": [],
                    "away_lineup": [],
                    "home_bullpen_pitches_1d": None,
                    "home_bullpen_pitches_2d": None,
                    "home_bullpen_pitches_3d": None,
                    "away_bullpen_pitches_1d": None,
                    "away_bullpen_pitches_2d": None,
                    "away_bullpen_pitches_3d": None,
                    "home_bullpen_availability": "unknown",
                    "away_bullpen_availability": "unknown",
                    "weather_review_reason": None,
                    "refresh_metadata": {},
                }
                payload.update(record)
                payload["home_lineup"] = _json(record.get("home_lineup") or [])
                payload["away_lineup"] = _json(record.get("away_lineup") or [])
                payload["refresh_metadata"] = _json(record.get("refresh_metadata") or {})
                payload["raw"] = _json(record.get("raw") or {})
                conn.execute(
                    """
                    INSERT INTO game_context_snapshots (
                        game_date, mlb_game_pk, source, status,
                        probable_home_pitcher_id, probable_away_pitcher_id,
                        probable_pitchers_available, pitcher_confirmed,
                        lineup_confirmed, injury_fresh,
                        bullpen_risk, weather_fresh, context_confidence,
                        home_catcher_id, away_catcher_id, home_catcher_name,
                        away_catcher_name, home_pitchers_used, away_pitchers_used,
                        home_bullpen_pitchers_used, away_bullpen_pitchers_used,
                        home_bullpen_recent_pitches, away_bullpen_recent_pitches,
                        transactions_count, home_lineup, away_lineup,
                        home_bullpen_pitches_1d, home_bullpen_pitches_2d,
                        home_bullpen_pitches_3d, away_bullpen_pitches_1d,
                        away_bullpen_pitches_2d, away_bullpen_pitches_3d,
                        home_bullpen_availability, away_bullpen_availability,
                        refresh_metadata, weather_review_reason,
                        fetched_at, raw
                    )
                    VALUES (
                        %(game_date)s, %(mlb_game_pk)s, %(source)s, %(status)s,
                        %(probable_home_pitcher_id)s, %(probable_away_pitcher_id)s,
                        %(probable_pitchers_available)s, %(pitcher_confirmed)s,
                        %(lineup_confirmed)s,
                        %(injury_fresh)s, %(bullpen_risk)s, %(weather_fresh)s,
                        %(context_confidence)s, %(home_catcher_id)s,
                        %(away_catcher_id)s, %(home_catcher_name)s,
                        %(away_catcher_name)s, %(home_pitchers_used)s,
                        %(away_pitchers_used)s, %(home_bullpen_pitchers_used)s,
                        %(away_bullpen_pitchers_used)s,
                        %(home_bullpen_recent_pitches)s,
                        %(away_bullpen_recent_pitches)s,
                        %(transactions_count)s, %(home_lineup)s::jsonb,
                        %(away_lineup)s::jsonb, %(home_bullpen_pitches_1d)s,
                        %(home_bullpen_pitches_2d)s, %(home_bullpen_pitches_3d)s,
                        %(away_bullpen_pitches_1d)s, %(away_bullpen_pitches_2d)s,
                        %(away_bullpen_pitches_3d)s,
                        %(home_bullpen_availability)s,
                        %(away_bullpen_availability)s,
                        %(refresh_metadata)s::jsonb, %(weather_review_reason)s,
                        %(fetched_at)s, %(raw)s::jsonb
                    )
                    """,
                    payload,
                )
                count += 1
        return count

    def insert_source_health_run(
        self,
        *,
        source: str,
        category: str,
        status: str,
        metrics: dict[str, Any],
        freshness_minutes: float | None = None,
        error: str | None = None,
    ) -> int:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO source_health_runs (
                    source, category, status, freshness_minutes, metrics, error
                )
                VALUES (%s, %s, %s, %s, %s::jsonb, %s)
                RETURNING id
                """,
                (source, category, status, freshness_minutes, _json(metrics), error),
            ).fetchone()
            return int(row[0])

    def upsert_provider_entity_mappings(self, records: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                conn.execute(
                    """
                    INSERT INTO provider_entity_mappings (
                        provider, entity_type, provider_entity_id, mlb_entity_id,
                        canonical_name, confidence, match_status, match_reason, metadata
                    )
                    VALUES (
                        %(provider)s, %(entity_type)s, %(provider_entity_id)s,
                        %(mlb_entity_id)s, %(canonical_name)s, %(confidence)s,
                        %(match_status)s, %(match_reason)s, %(metadata)s::jsonb
                    )
                    ON CONFLICT (provider, entity_type, provider_entity_id) DO UPDATE SET
                        mlb_entity_id = EXCLUDED.mlb_entity_id,
                        canonical_name = EXCLUDED.canonical_name,
                        confidence = EXCLUDED.confidence,
                        match_status = EXCLUDED.match_status,
                        match_reason = EXCLUDED.match_reason,
                        metadata = EXCLUDED.metadata,
                        updated_at = now()
                    """,
                    {**record, "metadata": _json(record.get("metadata") or {})},
                )
                count += 1
        return count

    def fetch_provider_entity_mapping(
        self,
        *,
        provider: str,
        entity_type: str,
        mlb_entity_id: str,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT provider_entity_id, canonical_name, confidence,
                       match_status, match_reason, metadata, updated_at
                FROM provider_entity_mappings
                WHERE provider = %s
                  AND entity_type = %s
                  AND mlb_entity_id = %s
                ORDER BY confidence DESC, updated_at DESC
                LIMIT 1
                """,
                (provider, entity_type, mlb_entity_id),
            ).fetchone()
        if not row:
            return None
        return {
            "provider_entity_id": row[0],
            "canonical_name": row[1],
            "confidence": row[2],
            "match_status": row[3],
            "match_reason": row[4],
            "metadata": row[5] or {},
            "updated_at": row[6].isoformat() if row[6] else None,
        }

    def fetch_provider_entity_mappings(
        self,
        *,
        provider: str,
        entity_type: str,
    ) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT provider_entity_id, mlb_entity_id
                FROM provider_entity_mappings
                WHERE provider = %s
                  AND entity_type = %s
                  AND match_status = 'matched'
                  AND mlb_entity_id IS NOT NULL
                """,
                (provider, entity_type),
            ).fetchall()
        return {str(row[0]): str(row[1]) for row in rows}

    def insert_provider_game_observations(self, records: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO provider_game_observations (
                        provider, provider_game_id, game_date, start_time,
                        home_team_id, away_team_id, home_team_name, away_team_name,
                        status, home_score, away_score, mlb_game_pk, mapping_status,
                        mapping_reason, conflict_flags, fetched_at, raw_payload_id,
                        raw, observation_fingerprint
                    )
                    VALUES (
                        %(provider)s, %(provider_game_id)s, %(game_date)s,
                        %(start_time)s, %(home_team_id)s, %(away_team_id)s,
                        %(home_team_name)s, %(away_team_name)s, %(status)s,
                        %(home_score)s, %(away_score)s, %(mlb_game_pk)s,
                        %(mapping_status)s, %(mapping_reason)s,
                        %(conflict_flags)s::jsonb, %(fetched_at)s,
                        %(raw_payload_id)s, %(raw)s::jsonb,
                        %(observation_fingerprint)s
                    )
                    ON CONFLICT (observation_fingerprint) DO NOTHING
                    RETURNING id
                    """,
                    {
                        **record,
                        "conflict_flags": _json(record.get("conflict_flags") or []),
                        "raw": _json(record.get("raw") or {}),
                    },
                ).fetchone()
                if row:
                    count += 1
        return count

    def insert_supplemental_context_signals(self, records: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO supplemental_context_signals (
                        game_date, mlb_game_pk, signal_type, subject, signal_value,
                        provider, source_url, source_class, confidence,
                        corroboration_count, scoring_eligible, effective_at,
                        expires_at, content_hash, metadata, fetched_at,
                        signal_fingerprint
                    )
                    VALUES (
                        %(game_date)s, %(mlb_game_pk)s, %(signal_type)s,
                        %(subject)s, %(signal_value)s, %(provider)s,
                        %(source_url)s, %(source_class)s, %(confidence)s,
                        %(corroboration_count)s, %(scoring_eligible)s,
                        %(effective_at)s, %(expires_at)s, %(content_hash)s,
                        %(metadata)s::jsonb, %(fetched_at)s,
                        %(signal_fingerprint)s
                    )
                    ON CONFLICT (signal_fingerprint) DO NOTHING
                    RETURNING id
                    """,
                    {**record, "metadata": _json(record.get("metadata") or {})},
                ).fetchone()
                if row:
                    count += 1
        return count

    def claim_provider_requests(
        self,
        *,
        provider: str,
        usage_date: date,
        category: str,
        requests: int,
        requests_limit: int,
        recovery_reserve: int,
        category_limit: int,
    ) -> dict[str, Any]:
        if requests <= 0:
            raise ValueError("requests must be positive")
        with self._connect() as conn:
            conn.execute("LOCK TABLE provider_request_usage IN SHARE ROW EXCLUSIVE MODE")
            total = int(
                conn.execute(
                    """
                    SELECT coalesce(sum(requests_used), 0)
                    FROM provider_request_usage
                    WHERE provider = %s AND usage_date = %s
                    """,
                    (provider, usage_date),
                ).fetchone()[0]
            )
            current = conn.execute(
                """
                SELECT requests_used FROM provider_request_usage
                WHERE provider = %s AND usage_date = %s AND category = %s
                """,
                (provider, usage_date, category),
            ).fetchone()
            category_used = int(current[0]) if current else 0
            allowed = provider_request_allowed(
                total_used=total,
                category_used=category_used,
                requested=requests,
                requests_limit=requests_limit,
                recovery_reserve=recovery_reserve,
                category_limit=category_limit,
                recovery=category == "recovery",
            )
            if allowed:
                conn.execute(
                    """
                    INSERT INTO provider_request_usage (
                        provider, usage_date, category, requests_used,
                        requests_limit, recovery_reserve, last_requested_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, now())
                    ON CONFLICT (provider, usage_date, category) DO UPDATE SET
                        requests_used = provider_request_usage.requests_used + EXCLUDED.requests_used,
                        requests_limit = EXCLUDED.requests_limit,
                        recovery_reserve = EXCLUDED.recovery_reserve,
                        last_requested_at = now()
                    """,
                    (
                        provider,
                        usage_date,
                        category,
                        requests,
                        requests_limit,
                        recovery_reserve,
                    ),
                )
                total += requests
                category_used += requests
            return {
                "allowed": allowed,
                "provider": provider,
                "category": category,
                "requests_used": total,
                "category_used": category_used,
                "requests_limit": requests_limit,
                "requests_remaining": max(0, requests_limit - total),
                "recovery_reserve": recovery_reserve,
            }

    def claim_provider_credit_request(
        self,
        *,
        provider: str,
        consumer_id: str,
        category: str,
        endpoint: str,
        markets: tuple[str, ...],
        regions: str,
        bookmakers: tuple[str, ...],
        expected_credits: int,
        monthly_limit: int,
        daily_limit: int,
        protected_reserve: int,
        requested_at: datetime,
    ) -> dict[str, Any]:
        """Atomically reserve provider credits before any network request."""

        billing_period = requested_at.date().replace(day=1)
        usage_date = requested_at.date()
        with self._connect() as conn:
            conn.execute("LOCK TABLE provider_credit_events IN SHARE ROW EXCLUSIVE MODE")
            circuit = conn.execute(
                """
                SELECT state, reason_code
                FROM provider_credit_circuits
                WHERE provider = %s AND billing_period = %s
                """,
                (provider, billing_period),
            ).fetchone()
            if circuit and circuit[0] == "open":
                return {
                    "allowed": False,
                    "reason": f"circuit_open:{circuit[1] or 'terminal_error'}",
                }

            latest = conn.execute(
                """
                SELECT reported_used, reported_remaining
                FROM provider_credit_events
                WHERE provider = %s AND billing_period = %s
                  AND reported_remaining IS NOT NULL
                ORDER BY requested_at DESC, finished_at DESC NULLS LAST
                LIMIT 1
                """,
                (provider, billing_period),
            ).fetchone()
            daily_reserved = int(
                conn.execute(
                    """
                    SELECT coalesce(sum(expected_credits), 0)
                    FROM provider_credit_events
                    WHERE provider = %s AND consumer_id = %s
                      AND requested_at::date = %s
                      AND status IN ('planned', 'success')
                    """,
                    (provider, consumer_id, usage_date),
                ).fetchone()[0]
            )
            if daily_reserved + expected_credits > daily_limit:
                return {"allowed": False, "reason": "daily_credit_limit"}

            if latest:
                reported_used = int(latest[0]) if latest[0] is not None else None
                reported_remaining = int(latest[1]) if latest[1] is not None else None
                if reported_used is not None and reported_used + expected_credits > monthly_limit:
                    return {"allowed": False, "reason": "monthly_credit_limit"}
                if (
                    reported_remaining is not None
                    and reported_remaining - expected_credits < protected_reserve
                ):
                    return {"allowed": False, "reason": "protected_reserve"}

            row = conn.execute(
                """
                INSERT INTO provider_credit_events (
                    provider, consumer_id, category, endpoint, markets, regions,
                    bookmakers, expected_credits, monthly_limit, daily_limit,
                    protected_reserve, billing_period, status, requested_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'planned', %s)
                RETURNING id
                """,
                (
                    provider,
                    consumer_id,
                    category,
                    endpoint,
                    list(markets),
                    regions,
                    list(bookmakers),
                    expected_credits,
                    monthly_limit,
                    daily_limit,
                    protected_reserve,
                    billing_period,
                    requested_at,
                ),
            ).fetchone()
        return {
            "allowed": True,
            "request_id": str(row[0]),
            "expected_credits": expected_credits,
        }

    def finish_provider_credit_request(
        self,
        request_id: str,
        *,
        status: str,
        http_status: int | None,
        error_code: str | None,
        usage: dict[str, int | None],
        terminal: bool,
    ) -> None:
        if status not in {"success", "error"}:
            raise ValueError("provider credit request status must be success or error")
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE provider_credit_events
                SET status = %s, http_status = %s, error_code = %s,
                    reported_last = %s, reported_used = %s,
                    reported_remaining = %s, finished_at = now()
                WHERE id = %s
                RETURNING provider, billing_period
                """,
                (
                    status,
                    http_status,
                    error_code,
                    usage.get("requests_last"),
                    usage.get("requests_used"),
                    usage.get("requests_remaining"),
                    request_id,
                ),
            ).fetchone()
            if row is None:
                raise ValueError("provider credit request was not found")
            provider, billing_period = row
            if terminal:
                conn.execute(
                    """
                    INSERT INTO provider_credit_circuits (
                        provider, billing_period, state, reason_code, opened_at, updated_at
                    )
                    VALUES (%s, %s, 'open', %s, now(), now())
                    ON CONFLICT (provider, billing_period) DO UPDATE SET
                        state = 'open', reason_code = EXCLUDED.reason_code,
                        opened_at = now(), updated_at = now()
                    """,
                    (provider, billing_period, error_code or "terminal_http_error"),
                )

    def fetch_provider_credit_summary(
        self,
        *,
        provider: str,
        as_of: datetime,
    ) -> dict[str, Any]:
        billing_period = as_of.date().replace(day=1)
        with self._connect() as conn:
            latest = conn.execute(
                """
                SELECT reported_used, reported_remaining, reported_last,
                       requested_at, error_code, status
                FROM provider_credit_events
                WHERE provider = %s AND billing_period = %s
                ORDER BY requested_at DESC, finished_at DESC NULLS LAST
                LIMIT 1
                """,
                (provider, billing_period),
            ).fetchone()
            circuit = conn.execute(
                """
                SELECT state, reason_code, opened_at
                FROM provider_credit_circuits
                WHERE provider = %s AND billing_period = %s
                """,
                (provider, billing_period),
            ).fetchone()
        return {
            "provider": provider,
            "billing_period": billing_period.isoformat(),
            "reported_used": latest[0] if latest else None,
            "reported_remaining": latest[1] if latest else None,
            "reported_last": latest[2] if latest else None,
            "last_requested_at": latest[3].isoformat() if latest else None,
            "last_error_code": latest[4] if latest else None,
            "last_status": latest[5] if latest else None,
            "circuit_state": circuit[0] if circuit else "closed",
            "circuit_reason": circuit[1] if circuit else None,
            "circuit_opened_at": circuit[2].isoformat() if circuit and circuit[2] else None,
        }

    def claim_provider_object_request(
        self,
        *,
        provider: str,
        consumer_id: str,
        category: str,
        expected_objects: int,
        monthly_object_limit: int,
        daily_request_limit: int,
        requested_at: datetime,
    ) -> dict[str, Any]:
        """Reserve a bounded event-object response before requesting it."""

        billing_period = requested_at.date().replace(day=1)
        with self._connect() as conn:
            conn.execute("LOCK TABLE provider_object_usage IN SHARE ROW EXCLUSIVE MODE")
            period_objects = int(
                conn.execute(
                    """
                    SELECT coalesce(sum(
                        CASE WHEN status = 'success'
                             THEN coalesce(actual_objects, expected_objects)
                             ELSE expected_objects END
                    ), 0)
                    FROM provider_object_usage
                    WHERE provider = %s AND billing_period = %s
                      AND status IN ('planned', 'success')
                    """,
                    (provider, billing_period),
                ).fetchone()[0]
            )
            daily_requests = int(
                conn.execute(
                    """
                    SELECT count(*)
                    FROM provider_object_usage
                    WHERE provider = %s AND consumer_id = %s
                      AND requested_at::date = %s
                      AND status IN ('planned', 'success')
                    """,
                    (provider, consumer_id, requested_at.date()),
                ).fetchone()[0]
            )
            allowed, reason = provider_object_request_allowed(
                period_objects=period_objects,
                daily_requests=daily_requests,
                expected_objects=expected_objects,
                monthly_object_limit=monthly_object_limit,
                daily_request_limit=daily_request_limit,
            )
            if not allowed and reason == "monthly_object_limit":
                return {
                    "allowed": False,
                    "reason": reason,
                    "objects_used": period_objects,
                }
            if not allowed:
                return {
                    "allowed": False,
                    "reason": reason,
                    "requests_used": daily_requests,
                }
            row = conn.execute(
                """
                INSERT INTO provider_object_usage (
                    provider, consumer_id, category, billing_period,
                    expected_objects, monthly_object_limit, daily_request_limit,
                    status, requested_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'planned', %s)
                RETURNING id
                """,
                (
                    provider,
                    consumer_id,
                    category,
                    billing_period,
                    expected_objects,
                    monthly_object_limit,
                    daily_request_limit,
                    requested_at,
                ),
            ).fetchone()
        return {
            "allowed": True,
            "request_id": str(row[0]),
            "objects_used": period_objects,
            "objects_remaining_after_reservation": max(
                0, monthly_object_limit - period_objects - expected_objects
            ),
        }

    def finish_provider_object_request(
        self,
        request_id: str,
        *,
        status: str,
        actual_objects: int | None,
        error_code: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if status not in {"success", "error"}:
            raise ValueError("provider object request status must be success or error")
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE provider_object_usage
                SET status = %s, actual_objects = %s, error_code = %s,
                    metadata = %s::jsonb, finished_at = now()
                WHERE id = %s
                RETURNING id
                """,
                (status, actual_objects, error_code, _json(metadata or {}), request_id),
            ).fetchone()
        if row is None:
            raise ValueError("provider object request was not found")

    def fetch_provider_intake_summary(self, game_date: date) -> dict[str, Any]:
        with self._connect() as conn:
            observations = conn.execute(
                """
                SELECT provider, count(*)::int,
                       count(*) FILTER (WHERE mapping_status = 'matched')::int,
                       count(*) FILTER (WHERE jsonb_array_length(conflict_flags) > 0)::int,
                       max(fetched_at)
                FROM provider_game_observations
                WHERE game_date = %s
                GROUP BY provider
                ORDER BY provider
                """,
                (game_date,),
            ).fetchall()
            signals = conn.execute(
                """
                SELECT count(*)::int,
                       count(*) FILTER (WHERE scoring_eligible)::int,
                       max(fetched_at)
                FROM supplemental_context_signals
                WHERE game_date = %s
                """,
                (game_date,),
            ).fetchone()
            usage = conn.execute(
                """
                SELECT provider, category, requests_used, requests_limit,
                       recovery_reserve, last_requested_at
                FROM provider_request_usage
                WHERE usage_date = %s
                ORDER BY provider, category
                """,
                (game_date,),
            ).fetchall()
        return {
            "providers": [
                {
                    "provider": row[0],
                    "observations": row[1],
                    "matched": row[2],
                    "conflicts": row[3],
                    "fetched_at": row[4].isoformat() if row[4] else None,
                }
                for row in observations
            ],
            "signals": {
                "total": int(signals[0] or 0),
                "scoring_eligible": int(signals[1] or 0),
                "fetched_at": signals[2].isoformat() if signals[2] else None,
            },
            "usage": [
                {
                    "provider": row[0],
                    "category": row[1],
                    "requests_used": row[2],
                    "requests_limit": row[3],
                    "recovery_reserve": row[4],
                    "last_requested_at": row[5].isoformat() if row[5] else None,
                }
                for row in usage
            ],
        }

    def latest_supplemental_content_hash(self, source_url: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT content_hash
                FROM supplemental_context_signals
                WHERE source_url = %s
                ORDER BY fetched_at DESC
                LIMIT 1
                """,
                (source_url,),
            ).fetchone()
        return str(row[0]) if row else None

    def insert_recommendation_card(self, card: dict[str, Any]) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO recommendation_cards (card_date, as_of, status, summary, card)
                VALUES (%s, %s, %s, %s, %s::jsonb)
                RETURNING id
                """,
                (
                    card["card_date"],
                    card["as_of"],
                    card["status"],
                    card["summary"],
                    _json(card),
                ),
            ).fetchone()
            return str(row[0])

    def update_recommendation_card(self, card_id: str, card: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE recommendation_cards
                SET status = %s, summary = %s, card = %s::jsonb
                WHERE id = %s
                """,
                (card["status"], card["summary"], _json(card), card_id),
            )

    def insert_paper_bets_from_card(
        self,
        recommendation_card_id: str,
        model_run_id: str | None,
        card: dict[str, Any],
        *,
        runline_model_run_id: str | None = None,
    ) -> int:
        records = build_paper_bet_records(
            recommendation_card_id=recommendation_card_id,
            model_run_id=model_run_id,
            runline_model_run_id=runline_model_run_id,
            card=card,
        )
        return self.insert_paper_bets(records)

    def insert_paper_bets(self, records: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO paper_bets (
                        dedupe_key, recommendation_card_id, model_run_id, game_date,
                        mlb_game_pk, commence_time, home_team, away_team, market,
                        selection, display_line, side, book, book_key, odds, line,
                        model_probability, implied_probability, fair_line, play_to_odds,
                        ev_pct, threshold_pct, stake, stake_units, closing_odds,
                        closing_line, closing_book, closed_at, clv_implied_delta_pct,
                        line_clv, recommendation
                    )
                    SELECT
                        %(dedupe_key)s, %(recommendation_card_id)s, %(model_run_id)s,
                        %(game_date)s, %(mlb_game_pk)s, %(commence_time)s,
                        %(home_team)s, %(away_team)s, %(market)s, %(selection)s,
                        %(display_line)s, %(side)s, %(book)s, %(book_key)s, %(odds)s,
                        %(line)s, %(model_probability)s, %(implied_probability)s,
                        %(fair_line)s, %(play_to_odds)s, %(ev_pct)s, %(threshold_pct)s,
                        %(stake)s, %(stake_units)s, %(closing_odds)s,
                        %(closing_line)s, %(closing_book)s, %(closed_at)s,
                        %(clv_implied_delta_pct)s, %(line_clv)s,
                        %(recommendation)s::jsonb
                    WHERE NOT EXISTS (
                        SELECT 1
                        FROM paper_bets existing
                        WHERE existing.game_date = %(game_date)s
                          AND existing.mlb_game_pk = %(mlb_game_pk)s
                          AND existing.market = %(market)s
                          AND existing.selection = %(selection)s
                          AND existing.line IS NOT DISTINCT FROM %(line)s
                    )
                    ON CONFLICT (dedupe_key) DO NOTHING
                    RETURNING id
                    """,
                    {
                        "closing_odds": None,
                        "closing_line": None,
                        "closing_book": None,
                        "closed_at": None,
                        "clv_implied_delta_pct": None,
                        "line_clv": None,
                        **record,
                        "recommendation": _json(record.get("recommendation") or {}),
                    },
                ).fetchone()
                if row:
                    count += 1
        return count

    def fetch_paper_bets(
        self,
        game_date: date | None = None,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        status: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if game_date:
            clauses.append("game_date = %s")
            params.append(game_date)
        if start_date:
            clauses.append("game_date >= %s")
            params.append(start_date)
        if end_date:
            clauses.append("game_date <= %s")
            params.append(end_date)
        if status:
            clauses.append("status = %s")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_sql = "LIMIT %s" if limit is not None else ""
        if limit is not None:
            params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, dedupe_key, recommendation_card_id, model_run_id, game_date,
                       mlb_game_pk, commence_time, home_team, away_team, market,
                       selection, display_line, side, book, book_key, odds, line,
                       model_probability, implied_probability, fair_line, play_to_odds,
                       ev_pct, threshold_pct, stake, stake_units, status, result,
                       actual_home_score, actual_away_score, actual_total_runs,
                       profit_units, closing_odds, closing_line, closing_book, closed_at,
                       clv_implied_delta_pct, line_clv, recommendation, settled_at,
                       created_at, updated_at
                FROM paper_bets
                {where}
                ORDER BY game_date DESC, created_at DESC
                {limit_sql}
                """,
                params,
            ).fetchall()
        return [_paper_bet_from_row(row) for row in rows]

    def fetch_open_paper_bets(self, game_date: date | None = None) -> list[dict[str, Any]]:
        return self.fetch_paper_bets(game_date, status="open")

    def settle_paper_bets(self, settlements: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for settlement in settlements:
                cursor = conn.execute(
                    """
                    UPDATE paper_bets
                    SET status = %(status)s,
                        result = %(result)s,
                        actual_home_score = %(actual_home_score)s,
                        actual_away_score = %(actual_away_score)s,
                        actual_total_runs = %(actual_total_runs)s,
                        profit_units = %(profit_units)s,
                        settled_at = %(settled_at)s,
                        updated_at = now()
                    WHERE id = %(id)s AND status = 'open'
                    """,
                    settlement,
                )
                count += max(cursor.rowcount, 0)
        return count

    def insert_actual_bets_from_card(
        self,
        recommendation_card_id: str,
        model_run_id: str | None,
        card: dict[str, Any],
    ) -> int:
        records = build_actual_bet_records_from_card(
            source_card_id=recommendation_card_id,
            model_run_id=model_run_id,
            card=card,
            source_type="card_recommendation",
        )
        return self.insert_actual_bets(records)

    def insert_actual_bets(self, records: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO actual_bets (
                        dedupe_key, source_type, source_card_id, source_paper_bet_id,
                        model_run_id, game_date, mlb_game_pk, commence_time, home_team,
                        away_team, market, selection, display_line, side, book, book_key,
                        entry_odds, entry_line, model_probability, implied_probability,
                        fair_line, play_to_odds, ev_pct, threshold_pct, stake, stake_units,
                        closing_odds, closing_line, closing_book, closed_at,
                        clv_implied_delta_pct, line_clv, notes, metadata
                    )
                    VALUES (
                        %(dedupe_key)s, %(source_type)s, %(source_card_id)s,
                        %(source_paper_bet_id)s, %(model_run_id)s, %(game_date)s,
                        %(mlb_game_pk)s, %(commence_time)s, %(home_team)s, %(away_team)s,
                        %(market)s, %(selection)s, %(display_line)s, %(side)s,
                        %(book)s, %(book_key)s, %(entry_odds)s, %(entry_line)s,
                        %(model_probability)s, %(implied_probability)s, %(fair_line)s,
                        %(play_to_odds)s, %(ev_pct)s, %(threshold_pct)s, %(stake)s,
                        %(stake_units)s, %(closing_odds)s, %(closing_line)s,
                        %(closing_book)s, %(closed_at)s, %(clv_implied_delta_pct)s,
                        %(line_clv)s, %(notes)s, %(metadata)s::jsonb
                    )
                    ON CONFLICT (dedupe_key) DO NOTHING
                    RETURNING id
                    """,
                    {**record, "metadata": _json(record.get("metadata") or {})},
                ).fetchone()
                if row:
                    count += 1
                    self.insert_actual_bet_event(
                        str(row[0]),
                        "created",
                        {
                            "source_type": record.get("source_type"),
                            "dedupe_key": record.get("dedupe_key"),
                        },
                        conn=conn,
                    )
        return count

    def fetch_actual_bets(
        self,
        game_date: date | None = None,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        status: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if game_date:
            clauses.append("game_date = %s")
            params.append(game_date)
        if start_date:
            clauses.append("game_date >= %s")
            params.append(start_date)
        if end_date:
            clauses.append("game_date <= %s")
            params.append(end_date)
        if status:
            clauses.append("status = %s")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_sql = "LIMIT %s" if limit is not None else ""
        if limit is not None:
            params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, dedupe_key, source_type, source_card_id, source_paper_bet_id,
                       model_run_id, game_date, mlb_game_pk, commence_time, home_team,
                       away_team, market, selection, display_line, side, book, book_key,
                       entry_odds, entry_line, model_probability, implied_probability,
                       fair_line, play_to_odds, ev_pct, threshold_pct, stake, stake_units,
                       closing_odds, closing_line, closing_book, closed_at,
                       clv_implied_delta_pct, line_clv, status, result,
                       actual_home_score, actual_away_score, actual_total_runs,
                       profit_units, profit_amount, notes, metadata, settled_at,
                       created_at, updated_at
                FROM actual_bets
                {where}
                ORDER BY game_date DESC, created_at DESC
                {limit_sql}
                """,
                params,
            ).fetchall()
        return [_actual_bet_from_row(row) for row in rows]

    def fetch_actual_bet(self, bet_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, dedupe_key, source_type, source_card_id, source_paper_bet_id,
                       model_run_id, game_date, mlb_game_pk, commence_time, home_team,
                       away_team, market, selection, display_line, side, book, book_key,
                       entry_odds, entry_line, model_probability, implied_probability,
                       fair_line, play_to_odds, ev_pct, threshold_pct, stake, stake_units,
                       closing_odds, closing_line, closing_book, closed_at,
                       clv_implied_delta_pct, line_clv, status, result,
                       actual_home_score, actual_away_score, actual_total_runs,
                       profit_units, profit_amount, notes, metadata, settled_at,
                       created_at, updated_at
                FROM actual_bets
                WHERE id = %s
                """,
                (bet_id,),
            ).fetchone()
        return _actual_bet_from_row(row) if row else None

    def fetch_open_actual_bets(self, game_date: date | None = None) -> list[dict[str, Any]]:
        return self.fetch_actual_bets(game_date, status="open")

    def settle_actual_bets(self, settlements: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for settlement in settlements:
                cursor = conn.execute(
                    """
                    UPDATE actual_bets
                    SET status = %(status)s,
                        result = %(result)s,
                        actual_home_score = %(actual_home_score)s,
                        actual_away_score = %(actual_away_score)s,
                        actual_total_runs = %(actual_total_runs)s,
                        profit_units = %(profit_units)s,
                        profit_amount = %(profit_amount)s,
                        settled_at = %(settled_at)s,
                        updated_at = now()
                    WHERE id = %(id)s AND status = 'open'
                    RETURNING id
                    """,
                    settlement,
                )
                row = cursor.fetchone()
                if row:
                    count += 1
                    self.insert_actual_bet_event(
                        str(row[0]),
                        "settled",
                        {
                            "status": settlement.get("status"),
                            "result": settlement.get("result"),
                            "profit_units": settlement.get("profit_units"),
                            "profit_amount": settlement.get("profit_amount"),
                        },
                        conn=conn,
                    )
        return count

    def fetch_latest_game_context(self, game_date: date) -> dict[int, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT ON (mlb_game_pk)
                       mlb_game_pk, game_date, source, status,
                       probable_home_pitcher_id, probable_away_pitcher_id,
                       probable_pitchers_available, pitcher_confirmed,
                       lineup_confirmed, injury_fresh,
                       bullpen_risk, weather_fresh, context_confidence,
                       home_catcher_id, away_catcher_id, home_catcher_name,
                       away_catcher_name, home_pitchers_used, away_pitchers_used,
                       home_bullpen_pitchers_used, away_bullpen_pitchers_used,
                       home_bullpen_recent_pitches, away_bullpen_recent_pitches,
                       transactions_count, home_lineup, away_lineup,
                       home_bullpen_pitches_1d, home_bullpen_pitches_2d,
                       home_bullpen_pitches_3d, away_bullpen_pitches_1d,
                       away_bullpen_pitches_2d, away_bullpen_pitches_3d,
                       home_bullpen_availability, away_bullpen_availability,
                       refresh_metadata, weather_review_reason, fetched_at
                FROM game_context_snapshots
                WHERE game_date = %s
                ORDER BY mlb_game_pk, fetched_at DESC
                """,
                (game_date,),
            ).fetchall()
        return {
            int(row[0]): {
                "mlb_game_pk": row[0],
                "game_date": row[1].isoformat() if hasattr(row[1], "isoformat") else row[1],
                "source": row[2],
                "status": row[3],
                "probable_home_pitcher_id": row[4],
                "probable_away_pitcher_id": row[5],
                "probable_pitchers_available": row[6],
                "pitcher_confirmed": row[7],
                "lineup_confirmed": row[8],
                "injury_fresh": row[9],
                "bullpen_risk": row[10],
                "weather_fresh": row[11],
                "context_confidence": row[12],
                "home_catcher_id": row[13],
                "away_catcher_id": row[14],
                "home_catcher_name": row[15],
                "away_catcher_name": row[16],
                "home_pitchers_used": row[17],
                "away_pitchers_used": row[18],
                "home_bullpen_pitchers_used": row[19],
                "away_bullpen_pitchers_used": row[20],
                "home_bullpen_recent_pitches": row[21],
                "away_bullpen_recent_pitches": row[22],
                "transactions_count": row[23],
                "home_lineup": row[24] or [],
                "away_lineup": row[25] or [],
                "home_bullpen_pitches_1d": row[26],
                "home_bullpen_pitches_2d": row[27],
                "home_bullpen_pitches_3d": row[28],
                "away_bullpen_pitches_1d": row[29],
                "away_bullpen_pitches_2d": row[30],
                "away_bullpen_pitches_3d": row[31],
                "home_bullpen_availability": row[32],
                "away_bullpen_availability": row[33],
                "refresh_metadata": row[34] or {},
                "weather_review_reason": row[35],
                "fetched_at": row[36].isoformat() if hasattr(row[36], "isoformat") else row[36],
            }
            for row in rows
        }

    def fetch_latest_weather(
        self,
        game_date: date,
        *,
        as_of: datetime | None = None,
    ) -> dict[int, dict[str, Any]]:
        cutoff = as_of or datetime.now(timezone.utc)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT ON (mlb_game_pk)
                       mlb_game_pk, provider, game_date, forecast_for,
                       forecast_hour_local, temperature_2m_f,
                       relative_humidity_2m, precipitation_probability,
                       precipitation_in, wind_speed_10m_mph,
                       wind_direction_10m, surface_pressure_hpa,
                       wind_gusts_10m_mph, roof_type, fetched_at
                FROM weather_snapshots
                WHERE game_date = %s AND mlb_game_pk IS NOT NULL
                  AND fetched_at <= %s
                ORDER BY mlb_game_pk, fetched_at DESC
                """,
                (game_date, cutoff),
            ).fetchall()
        result: dict[int, dict[str, Any]] = {}
        for row in rows:
            age_minutes = max(0.0, (cutoff - row[14]).total_seconds() / 60)
            result[int(row[0])] = {
                "mlb_game_pk": row[0],
                "provider": row[1],
                "game_date": row[2].isoformat() if hasattr(row[2], "isoformat") else row[2],
                "forecast_for": row[3].isoformat() if hasattr(row[3], "isoformat") else row[3],
                "forecast_hour_local": row[4],
                "temperature_2m_f": row[5],
                "relative_humidity_2m": row[6],
                "precipitation_probability": row[7],
                "precipitation_in": row[8],
                "wind_speed_10m_mph": row[9],
                "wind_direction_10m": row[10],
                "surface_pressure_hpa": row[11],
                "wind_gusts_10m_mph": row[12],
                "roof_type": row[13],
                "fetched_at": row[14].isoformat(),
                "age_minutes": round(age_minutes, 2),
                "fresh": age_minutes <= 120,
            }
        return result

    def fetch_clv_trends(self, *, days: int = 45) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                WITH clv AS (
                    SELECT market,
                           CASE
                               WHEN market IN ('total', 'runline') THEN COALESCE(side, '')
                               ELSE 'moneyline'
                           END AS side,
                           clv_implied_delta_pct
                    FROM actual_bets
                    WHERE clv_implied_delta_pct IS NOT NULL
                      AND game_date >= ((timezone('America/Phoenix', now()))::date - %s::int)
                    UNION ALL
                    SELECT market,
                           CASE
                               WHEN market IN ('total', 'runline') THEN COALESCE(side, '')
                               ELSE 'moneyline'
                           END AS side,
                           clv_implied_delta_pct
                    FROM paper_bets
                    WHERE clv_implied_delta_pct IS NOT NULL
                      AND game_date >= ((timezone('America/Phoenix', now()))::date - %s::int)
                )
                SELECT market, side, count(*)::int,
                       avg(clv_implied_delta_pct)::float,
                       sum(CASE WHEN clv_implied_delta_pct > 0 THEN 1 ELSE 0 END)::int
                FROM clv
                GROUP BY market, side
                """,
                (days, days),
            ).fetchall()
        return {
            f"{row[0]}:{row[1] or 'unknown'}": {
                "market": row[0],
                "side": row[1],
                "samples": row[2],
                "avg_clv_implied_delta_pct": round(float(row[3] or 0), 4),
                "positive_clv_count": row[4],
            }
            for row in rows
        }

    def fetch_odds_snapshots_for_date(self, game_date: date) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, provider, provider_event_id, game_date, commence_time,
                       home_team, away_team, book, book_key, market, selection,
                       line, odds, last_update, fetched_at, mlb_game_pk,
                       snapshot_role, mapping_status, mapping_reason,
                       provider_snapshot_at
                FROM odds_snapshots
                WHERE game_date = %s
                ORDER BY fetched_at DESC, last_update DESC NULLS LAST
                """,
                (game_date,),
            ).fetchall()
        return [
            {
                "id": row[0],
                "provider": row[1],
                "provider_event_id": row[2],
                "game_date": row[3].isoformat() if hasattr(row[3], "isoformat") else row[3],
                "commence_time": row[4].isoformat() if hasattr(row[4], "isoformat") else row[4],
                "home_team": row[5],
                "away_team": row[6],
                "book": row[7],
                "book_key": row[8],
                "market": row[9],
                "selection": row[10],
                "line": row[11],
                "odds": row[12],
                "last_update": row[13].isoformat() if hasattr(row[13], "isoformat") else row[13],
                "fetched_at": row[14].isoformat() if hasattr(row[14], "isoformat") else row[14],
                "mlb_game_pk": row[15],
                "snapshot_role": row[16],
                "mapping_status": row[17],
                "mapping_reason": row[18],
                "provider_snapshot_at": (
                    row[19].isoformat() if hasattr(row[19], "isoformat") else row[19]
                ),
            }
            for row in rows
        ]

    def update_paper_bet_closing_lines(self, updates: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for update in updates:
                cursor = conn.execute(
                    """
                    UPDATE paper_bets
                    SET closing_odds = %(closing_odds)s,
                        closing_line = %(closing_line)s,
                        closing_book = %(closing_book)s,
                        closed_at = %(closed_at)s,
                        clv_implied_delta_pct = %(clv_implied_delta_pct)s,
                        line_clv = %(line_clv)s,
                        updated_at = now()
                    WHERE id = %(id)s
                    """,
                    update,
                )
                count += max(cursor.rowcount, 0)
        return count

    def update_actual_bet_closing_lines(self, updates: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for update in updates:
                cursor = conn.execute(
                    """
                    UPDATE actual_bets
                    SET closing_odds = %(closing_odds)s,
                        closing_line = %(closing_line)s,
                        closing_book = %(closing_book)s,
                        closed_at = %(closed_at)s,
                        clv_implied_delta_pct = %(clv_implied_delta_pct)s,
                        line_clv = %(line_clv)s,
                        updated_at = now()
                    WHERE id = %(id)s
                    RETURNING id
                    """,
                    update,
                )
                row = cursor.fetchone()
                if row:
                    count += 1
                    self.insert_actual_bet_event(
                        str(row[0]),
                        "closing_line_updated",
                        {
                            "closing_odds": update.get("closing_odds"),
                            "closing_line": update.get("closing_line"),
                            "closing_book": update.get("closing_book"),
                            "closed_at": update.get("closed_at"),
                            "clv_implied_delta_pct": update.get("clv_implied_delta_pct"),
                            "line_clv": update.get("line_clv"),
                        },
                        conn=conn,
                    )
        return count

    def insert_actual_bet_event(
        self,
        actual_bet_id: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        conn=None,
    ) -> int:
        def execute(connection) -> int:
            row = connection.execute(
                """
                INSERT INTO actual_bet_events (actual_bet_id, event_type, payload)
                VALUES (%s, %s, %s::jsonb)
                RETURNING id
                """,
                (actual_bet_id, event_type, _json(payload)),
            ).fetchone()
            return int(row[0])

        if conn is not None:
            return execute(conn)
        with self._connect() as connection:
            return execute(connection)

    def latest_recommendation_card(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT card
                FROM recommendation_cards
                ORDER BY card_date DESC, as_of DESC
                LIMIT 1
                """
            ).fetchone()
        return row[0] if row else None

    def fetch_recommendation_cards(
        self,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_date:
            clauses.append("card_date >= %s")
            params.append(start_date)
        if end_date:
            clauses.append("card_date <= %s")
            params.append(end_date)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, card_date, as_of, status, summary, card, created_at
                FROM recommendation_cards
                {where}
                ORDER BY card_date ASC, as_of ASC
                """,
                params,
            ).fetchall()
        return [
            {
                "id": str(row[0]),
                "card_date": row[1].isoformat() if hasattr(row[1], "isoformat") else row[1],
                "as_of": row[2].isoformat() if hasattr(row[2], "isoformat") else row[2],
                "status": row[3],
                "summary": row[4],
                "card": row[5],
                "created_at": row[6].isoformat() if hasattr(row[6], "isoformat") else row[6],
                "model_run_id": None,
            }
            for row in rows
        ]

    def insert_automation_run(
        self,
        source: str,
        task_id: str,
        status: str,
        request: dict[str, Any],
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO automation_runs (
                    source, task_id, status, request, result, error, finished_at
                )
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, now())
                RETURNING id
                """,
                (source, task_id, status, _json(request), _json(result or {}), error),
            ).fetchone()
            return str(row[0])

    def claim_scheduled_run(
        self,
        *,
        source: str,
        task_id: str,
        run_key: str,
        scheduled_for: datetime,
        request: dict[str, Any],
        lease_seconds: int,
        max_attempts: int,
    ) -> dict[str, Any] | None:
        """Atomically claim new work or reclaim an eligible failed/stale lease."""
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO automation_runs (
                    source, task_id, status, started_at, finished_at, request, result,
                    run_key, scheduled_for, attempt, heartbeat_at, next_retry_at
                )
                VALUES (
                    %s, %s, 'running', now(), NULL, %s::jsonb, '{}'::jsonb,
                    %s, %s, 1, now(), NULL
                )
                ON CONFLICT (run_key) WHERE run_key IS NOT NULL DO UPDATE SET
                    source = EXCLUDED.source,
                    task_id = EXCLUDED.task_id,
                    status = 'running',
                    started_at = now(),
                    finished_at = NULL,
                    request = EXCLUDED.request,
                    result = '{}'::jsonb,
                    error = NULL,
                    scheduled_for = EXCLUDED.scheduled_for,
                    attempt = automation_runs.attempt + 1,
                    heartbeat_at = now(),
                    next_retry_at = NULL
                WHERE automation_runs.attempt < %s
                  AND (
                    (
                        automation_runs.status = 'error'
                        AND COALESCE(automation_runs.next_retry_at, now()) <= now()
                    )
                    OR (
                        automation_runs.status = 'running'
                        AND COALESCE(automation_runs.heartbeat_at, automation_runs.started_at)
                            <= now() - (%s * interval '1 second')
                    )
                  )
                RETURNING id, attempt, status
                """,
                (
                    source,
                    task_id,
                    _json(request),
                    run_key,
                    scheduled_for,
                    max_attempts,
                    lease_seconds,
                ),
            ).fetchone()
        if row is None:
            return None
        return {"id": str(row[0]), "attempt": int(row[1]), "status": row[2]}

    def heartbeat_scheduled_run(self, run_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE automation_runs
                SET heartbeat_at = now()
                WHERE id = %s AND status = 'running' AND run_key IS NOT NULL
                RETURNING id
                """,
                (run_id,),
            ).fetchone()
        return row is not None

    def finish_scheduled_run(
        self,
        run_id: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        retry_delay_seconds: int = 0,
    ) -> None:
        if status not in {"success", "error"}:
            raise ValueError("Scheduled run status must be 'success' or 'error'")
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE automation_runs
                SET status = %s,
                    result = %s::jsonb,
                    error = %s,
                    finished_at = now(),
                    heartbeat_at = now(),
                    next_retry_at = CASE
                        WHEN %s = 'error'
                        THEN now() + (%s * interval '1 second')
                        ELSE NULL
                    END
                WHERE id = %s AND run_key IS NOT NULL
                """,
                (
                    status,
                    _json(result or {}),
                    error,
                    status,
                    max(0, retry_delay_seconds),
                    run_id,
                ),
            )

    def insert_telegram_message(
        self,
        chat_id: str,
        message_type: str,
        text: str,
        status: str,
        telegram_message_id: str | None = None,
        error: str | None = None,
    ) -> int:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO telegram_messages (
                    chat_id, message_type, text, status, telegram_message_id, error
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (chat_id, message_type, text, status, telegram_message_id, error),
            ).fetchone()
            return int(row[0])

    def claim_telegram_notification(
        self,
        *,
        chat_id: str,
        message_type: str,
        text: str,
        notification_key: str,
    ) -> int | None:
        """Claim a scheduled notification once; existing pending/sent/error rows win."""
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO telegram_messages (
                    chat_id, message_type, text, status, notification_key
                )
                VALUES (%s, %s, %s, 'pending', %s)
                ON CONFLICT (notification_key) WHERE notification_key IS NOT NULL
                DO NOTHING
                RETURNING id
                """,
                (chat_id, message_type, text, notification_key),
            ).fetchone()
        return int(row[0]) if row else None

    def finish_telegram_notification(
        self,
        notification_id: int,
        *,
        status: str,
        telegram_message_id: str | None = None,
        error: str | None = None,
    ) -> None:
        if status not in {"sent", "error"}:
            raise ValueError("Telegram notification status must be 'sent' or 'error'")
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE telegram_messages
                SET status = %s,
                    telegram_message_id = %s,
                    error = %s
                WHERE id = %s AND notification_key IS NOT NULL
                """,
                (status, telegram_message_id, error, notification_id),
            )

    def insert_historical_source_run(
        self,
        source_id: str,
        provider: str,
        status: str,
        params: dict[str, Any],
        result: dict[str, Any],
        artifact_uri: str | None = None,
        error: str | None = None,
    ) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO historical_source_runs (
                    source_id, provider, status, params, result, artifact_uri, error, finished_at
                )
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, now())
                RETURNING id
                """,
                (
                    source_id,
                    provider,
                    status,
                    _json(params),
                    _json(result),
                    artifact_uri,
                    error,
                ),
            ).fetchone()
            return str(row[0])

    def insert_historical_source_artifacts(
        self,
        run_id: str,
        source_id: str,
        artifact_role: str,
        artifacts: Iterable[dict[str, Any]],
    ) -> int:
        count = 0
        with self._connect() as conn:
            for artifact in artifacts:
                conn.execute(
                    """
                    INSERT INTO historical_source_artifacts (
                        run_id, source_id, artifact_role, local_path, bytes, sha256, metadata
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (
                        run_id,
                        source_id,
                        artifact_role,
                        artifact["path"],
                        artifact.get("bytes"),
                        artifact.get("sha256"),
                        _json(artifact.get("metadata") or {}),
                    ),
                )
                count += 1
        return count

    def upsert_polymarket_data(self, payload: dict[str, Any]) -> dict[str, int]:
        market_count = 0
        side_count = 0
        snapshot_count = 0
        link_count = 0
        with self._connect() as conn:
            for market in payload.get("markets") or []:
                row = conn.execute(
                    """
                    INSERT INTO polymarket_markets (
                        sport_key, market_id, slug, question, event_id, event_slug, event_title,
                        category, sports_market_type, line, game_start_time, start_date,
                        end_date, active, closed, archived, raw, updated_at
                    )
                    VALUES (
                        %(sport_key)s, %(market_id)s, %(slug)s, %(question)s, %(event_id)s,
                        %(event_slug)s, %(event_title)s, %(category)s,
                        %(sports_market_type)s, %(line)s, %(game_start_time)s,
                        %(start_date)s, %(end_date)s, %(active)s, %(closed)s,
                        %(archived)s, %(raw)s::jsonb, now()
                    )
                    ON CONFLICT (market_id) DO UPDATE SET
                        sport_key = EXCLUDED.sport_key,
                        slug = EXCLUDED.slug,
                        question = EXCLUDED.question,
                        event_id = EXCLUDED.event_id,
                        event_slug = EXCLUDED.event_slug,
                        event_title = EXCLUDED.event_title,
                        category = EXCLUDED.category,
                        sports_market_type = EXCLUDED.sports_market_type,
                        line = EXCLUDED.line,
                        game_start_time = EXCLUDED.game_start_time,
                        start_date = EXCLUDED.start_date,
                        end_date = EXCLUDED.end_date,
                        active = EXCLUDED.active,
                        closed = EXCLUDED.closed,
                        archived = EXCLUDED.archived,
                        raw = EXCLUDED.raw,
                        updated_at = now()
                    RETURNING market_id
                    """,
                    {
                        **market,
                        "sport_key": market.get("sport_key") or payload.get("sport_key") or "mlb",
                        "raw": _json(market.get("raw") or {}),
                    },
                ).fetchone()
                if row:
                    market_count += 1

            for side in payload.get("sides") or []:
                row = conn.execute(
                    """
                    INSERT INTO polymarket_market_sides (
                        side_id, market_id, identifier, description, side_label,
                        long_side, team_id, team_name, latest_price, raw, updated_at
                    )
                    VALUES (
                        %(side_id)s, %(market_id)s, %(identifier)s, %(description)s,
                        %(side_label)s, %(long_side)s, %(team_id)s, %(team_name)s,
                        %(latest_price)s, %(raw)s::jsonb, now()
                    )
                    ON CONFLICT (side_id) DO UPDATE SET
                        market_id = EXCLUDED.market_id,
                        identifier = EXCLUDED.identifier,
                        description = EXCLUDED.description,
                        side_label = EXCLUDED.side_label,
                        long_side = EXCLUDED.long_side,
                        team_id = EXCLUDED.team_id,
                        team_name = EXCLUDED.team_name,
                        latest_price = EXCLUDED.latest_price,
                        raw = EXCLUDED.raw,
                        updated_at = now()
                    RETURNING side_id
                    """,
                    {**side, "raw": _json(side.get("raw") or {})},
                ).fetchone()
                if row:
                    side_count += 1

            for snapshot in payload.get("snapshots") or []:
                row = conn.execute(
                    """
                    INSERT INTO polymarket_price_snapshots (
                        sport_key, canonical_event_id, market_id, side_id,
                        market_slug, side_label, price,
                        implied_probability, american_odds, best_bid, best_ask,
                        current_price, last_trade_price, bid_depth, ask_depth,
                        book, raw, fetched_at, snapshot_role, observed_at,
                        requested_snapshot_at, canonical_event_start,
                        best_bid_quantity, best_ask_quantity,
                        raw_provider_payload_id, snapshot_sha256
                    )
                    VALUES (
                        %(sport_key)s, %(canonical_event_id)s, %(market_id)s,
                        %(side_id)s, %(market_slug)s, %(side_label)s,
                        %(price)s, %(implied_probability)s, %(american_odds)s,
                        %(best_bid)s, %(best_ask)s, %(current_price)s,
                        %(last_trade_price)s, %(bid_depth)s, %(ask_depth)s,
                        %(book)s::jsonb, %(raw)s::jsonb, %(fetched_at)s,
                        %(snapshot_role)s, %(observed_at)s,
                        %(requested_snapshot_at)s, %(canonical_event_start)s,
                        %(best_bid_quantity)s, %(best_ask_quantity)s,
                        %(raw_provider_payload_id)s, %(snapshot_sha256)s
                    )
                    ON CONFLICT (snapshot_sha256)
                        WHERE snapshot_sha256 IS NOT NULL DO NOTHING
                    RETURNING id
                    """,
                    {
                        **snapshot,
                        "sport_key": snapshot.get("sport_key") or payload.get("sport_key") or "mlb",
                        "canonical_event_id": snapshot.get("canonical_event_id"),
                        "snapshot_role": snapshot.get("snapshot_role"),
                        "observed_at": snapshot.get("observed_at"),
                        "requested_snapshot_at": snapshot.get("requested_snapshot_at"),
                        "canonical_event_start": snapshot.get("canonical_event_start"),
                        "best_bid_quantity": snapshot.get("best_bid_quantity"),
                        "best_ask_quantity": snapshot.get("best_ask_quantity"),
                        "raw_provider_payload_id": snapshot.get("raw_provider_payload_id"),
                        "snapshot_sha256": snapshot.get("snapshot_sha256"),
                        "book": _json(snapshot.get("book") or {}),
                        "raw": _json(snapshot.get("raw") or {}),
                    },
                ).fetchone()
                if row:
                    snapshot_count += 1

            for link in payload.get("links") or []:
                row = conn.execute(
                    """
                    INSERT INTO polymarket_game_links (
                        sport_key, canonical_event_id, market_id, side_id,
                        market_slug, game_date, mlb_game_pk,
                        market_type, selection, side_label, line, match_status,
                        confidence, match_reason, raw, updated_at
                    )
                    VALUES (
                        %(sport_key)s, %(canonical_event_id)s, %(market_id)s,
                        %(side_id)s, %(market_slug)s, %(game_date)s,
                        %(mlb_game_pk)s, %(market_type)s, %(selection)s,
                        %(side_label)s, %(line)s, %(match_status)s, %(confidence)s,
                        %(match_reason)s, %(raw)s::jsonb, now()
                    )
                    ON CONFLICT (market_id, side_id, game_date) DO UPDATE SET
                        sport_key = EXCLUDED.sport_key,
                        canonical_event_id = EXCLUDED.canonical_event_id,
                        market_slug = EXCLUDED.market_slug,
                        mlb_game_pk = EXCLUDED.mlb_game_pk,
                        market_type = EXCLUDED.market_type,
                        selection = EXCLUDED.selection,
                        side_label = EXCLUDED.side_label,
                        line = EXCLUDED.line,
                        match_status = EXCLUDED.match_status,
                        confidence = EXCLUDED.confidence,
                        match_reason = EXCLUDED.match_reason,
                        raw = EXCLUDED.raw,
                        updated_at = now()
                    RETURNING id
                    """,
                    {
                        **link,
                        "sport_key": link.get("sport_key") or payload.get("sport_key") or "mlb",
                        "canonical_event_id": link.get("canonical_event_id"),
                        "raw": _json(link.get("raw") or {}),
                    },
                ).fetchone()
                if row:
                    link_count += 1
        return {
            "markets": market_count,
            "sides": side_count,
            "snapshots": snapshot_count,
            "links": link_count,
        }

    def fetch_polymarket_links(
        self,
        game_date: date | None = None,
        *,
        status: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if game_date:
            clauses.append("pgl.game_date = %s")
            params.append(game_date)
        if status:
            clauses.append("pgl.match_status = %s")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_sql = "LIMIT %s" if limit is not None else ""
        if limit is not None:
            params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT pgl.market_id, pgl.side_id, pgl.market_slug, pgl.game_date,
                       pgl.mlb_game_pk, pgl.market_type, pgl.selection, pgl.side_label,
                       pgl.line, pgl.match_status, pgl.confidence, pgl.match_reason,
                       pm.question, pm.event_title, pms.latest_price,
                       latest.price, latest.american_odds, latest.fetched_at
                FROM polymarket_game_links pgl
                JOIN polymarket_markets pm ON pm.market_id = pgl.market_id
                JOIN polymarket_market_sides pms ON pms.side_id = pgl.side_id
                LEFT JOIN LATERAL (
                    SELECT price, american_odds, fetched_at
                    FROM polymarket_price_snapshots
                    WHERE side_id = pgl.side_id
                    ORDER BY fetched_at DESC
                    LIMIT 1
                ) latest ON true
                {where}
                ORDER BY pgl.game_date DESC, pgl.match_status, pm.event_title, pgl.market_type
                {limit_sql}
                """,
                params,
            ).fetchall()
        return [
            {
                "market_id": row[0],
                "side_id": row[1],
                "market_slug": row[2],
                "game_date": row[3].isoformat() if hasattr(row[3], "isoformat") else row[3],
                "mlb_game_pk": row[4],
                "market_type": row[5],
                "selection": row[6],
                "side_label": row[7],
                "line": row[8],
                "match_status": row[9],
                "confidence": row[10],
                "match_reason": row[11],
                "question": row[12],
                "event_title": row[13],
                "latest_side_price": row[14],
                "price": row[15],
                "american_odds": row[16],
                "fetched_at": row[17].isoformat() if hasattr(row[17], "isoformat") else row[17],
            }
            for row in rows
        ]

    def insert_nfl_bet_pass_decision(self, record: dict[str, Any]) -> int:
        """Append one immutable NFL BET/PASS decision-support record."""

        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO nfl_bet_pass_decisions (
                    decision_key, canonical_event_id, polymarket_market_id,
                    polymarket_side_id, market_slug, market_key, selection_key,
                    line, model_probability, executable_price, limit_price_ceiling,
                    fee_per_contract, slippage_buffer_per_contract,
                    net_edge_per_contract, decision, reasons, model_eligible,
                    prospective_evidence_eligible, rules_verified,
                    quote_observed_at, decided_at, expires_at,
                    recommended_risk_usd, recommended_contracts,
                    manual_execution_required, order_submission_enabled,
                    policy_version, operating_mode, raw
                )
                VALUES (
                    %(decision_key)s, %(canonical_event_id)s,
                    %(polymarket_market_id)s, %(polymarket_side_id)s,
                    %(market_slug)s, %(market_key)s, %(selection_key)s,
                    %(line)s, %(model_probability)s, %(executable_price)s,
                    %(limit_price_ceiling)s, %(fee_per_contract)s,
                    %(slippage_buffer_per_contract)s, %(net_edge_per_contract)s,
                    %(decision)s, %(reasons)s::jsonb, %(model_eligible)s,
                    %(prospective_evidence_eligible)s, %(rules_verified)s,
                    %(quote_observed_at)s, %(decided_at)s, %(expires_at)s,
                    %(recommended_risk_usd)s, %(recommended_contracts)s,
                    %(manual_execution_required)s, %(order_submission_enabled)s,
                    %(policy_version)s, %(operating_mode)s, %(raw)s::jsonb
                )
                ON CONFLICT (decision_key) DO NOTHING
                RETURNING id
                """,
                {
                    **record,
                    "reasons": _json(record.get("reasons") or []),
                    "raw": _json(record.get("raw") or {}),
                },
            ).fetchone()
        return int(row is not None)

    def fetch_nfl_bet_pass_decisions(
        self,
        *,
        canonical_event_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Read recent immutable decision-support records."""

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT decision_key, canonical_event_id, polymarket_market_id,
                       polymarket_side_id, market_slug, market_key, selection_key,
                       line, model_probability, executable_price,
                       limit_price_ceiling, fee_per_contract,
                       slippage_buffer_per_contract, net_edge_per_contract,
                       decision, reasons, model_eligible,
                       prospective_evidence_eligible, rules_verified,
                       quote_observed_at, decided_at, expires_at,
                       recommended_risk_usd, recommended_contracts,
                       manual_execution_required, order_submission_enabled,
                       policy_version, operating_mode, raw
                FROM nfl_bet_pass_decisions
                WHERE (%s IS NULL OR canonical_event_id = %s::uuid)
                ORDER BY decided_at DESC
                LIMIT %s
                """,
                (canonical_event_id, canonical_event_id, limit),
            ).fetchall()
        fields = (
            "decision_key",
            "canonical_event_id",
            "polymarket_market_id",
            "polymarket_side_id",
            "market_slug",
            "market_key",
            "selection_key",
            "line",
            "model_probability",
            "executable_price",
            "limit_price_ceiling",
            "fee_per_contract",
            "slippage_buffer_per_contract",
            "net_edge_per_contract",
            "decision",
            "reasons",
            "model_eligible",
            "prospective_evidence_eligible",
            "rules_verified",
            "quote_observed_at",
            "decided_at",
            "expires_at",
            "recommended_risk_usd",
            "recommended_contracts",
            "manual_execution_required",
            "order_submission_enabled",
            "policy_version",
            "operating_mode",
            "raw",
        )
        return [
            {
                **dict(zip(fields, row, strict=True)),
                "canonical_event_id": str(row[1]),
            }
            for row in rows
        ]

    def insert_nfl_paper_run(self, record: dict[str, Any]) -> int:
        """Append one immutable zero-dollar NFL paper run."""

        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO nfl_paper_runs (
                    run_key, protocol_version, cohort_key, cohort_manifest_sha256,
                    source_commit, snapshot_role, scheduled_for, policy_version,
                    policy_sha256, model_version, model_artifact_sha256,
                    feature_version, run_manifest, run_manifest_sha256,
                    operating_mode, cash_stakes_enabled, order_submission_enabled
                )
                VALUES (
                    %(run_key)s, %(protocol_version)s, %(cohort_key)s,
                    %(cohort_manifest_sha256)s, %(source_commit)s,
                    %(snapshot_role)s, %(scheduled_for)s, %(policy_version)s,
                    %(policy_sha256)s, %(model_version)s,
                    %(model_artifact_sha256)s, %(feature_version)s,
                    %(run_manifest)s::jsonb, %(run_manifest_sha256)s,
                    %(operating_mode)s, %(cash_stakes_enabled)s,
                    %(order_submission_enabled)s
                )
                ON CONFLICT (run_key) DO NOTHING
                RETURNING run_key
                """,
                {**record, "run_manifest": _json(record.get("run_manifest") or {})},
            ).fetchone()
            if row is not None:
                return 1
            existing = conn.execute(
                """
                SELECT run_manifest_sha256
                FROM nfl_paper_runs
                WHERE run_key = %(run_key)s
                """,
                record,
            ).fetchone()
        if existing is None:
            raise RuntimeError("paper run insert conflicted without a run-key match")
        if existing[0] != record["run_manifest_sha256"]:
            raise ValueError("divergent immutable paper run replay")
        return 0

    def fetch_nfl_paper_runs(
        self,
        *,
        run_key: str | None = None,
        cohort_key: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Read immutable NFL paper run manifests."""

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT run_key, protocol_version, cohort_key, cohort_manifest_sha256,
                       source_commit, snapshot_role, scheduled_for, policy_version,
                       policy_sha256, model_version, model_artifact_sha256,
                       feature_version, run_manifest, run_manifest_sha256,
                       operating_mode, cash_stakes_enabled, order_submission_enabled,
                       created_at
                FROM nfl_paper_runs
                WHERE (%s::text IS NULL OR run_key = %s)
                  AND (%s::text IS NULL OR cohort_key = %s)
                ORDER BY scheduled_for DESC, run_key
                LIMIT %s
                """,
                (run_key, run_key, cohort_key, cohort_key, limit),
            ).fetchall()
        fields = (
            "run_key",
            "protocol_version",
            "cohort_key",
            "cohort_manifest_sha256",
            "source_commit",
            "snapshot_role",
            "scheduled_for",
            "policy_version",
            "policy_sha256",
            "model_version",
            "model_artifact_sha256",
            "feature_version",
            "run_manifest",
            "run_manifest_sha256",
            "operating_mode",
            "cash_stakes_enabled",
            "order_submission_enabled",
            "created_at",
        )
        return [dict(zip(fields, row, strict=True)) for row in rows]

    def insert_nfl_paper_predictions(self, records: Iterable[dict[str, Any]]) -> int:
        """Append idempotent research-only NFL paper predictions."""

        inserted = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO nfl_paper_predictions (
                        prediction_key, run_key, canonical_event_id,
                        source_prospective_prediction_id, feature_snapshot_id,
                        snapshot_role, market_family, market_key, period_key,
                        participant_key, selection_key, line, model_probability,
                        push_probability, as_of, availability_status, missing_reason,
                        model_eligible, prediction, prediction_sha256, operating_mode
                    )
                    VALUES (
                        %(prediction_key)s, %(run_key)s, %(canonical_event_id)s,
                        %(source_prospective_prediction_id)s, %(feature_snapshot_id)s,
                        %(snapshot_role)s, %(market_family)s, %(market_key)s,
                        %(period_key)s, %(participant_key)s, %(selection_key)s,
                        %(line)s, %(model_probability)s, %(push_probability)s,
                        %(as_of)s, %(availability_status)s, %(missing_reason)s,
                        %(model_eligible)s, %(prediction)s::jsonb,
                        %(prediction_sha256)s, %(operating_mode)s
                    )
                    ON CONFLICT (prediction_key) DO NOTHING
                    RETURNING id
                    """,
                    {
                        **record,
                        "source_prospective_prediction_id": record.get(
                            "source_prospective_prediction_id"
                        ),
                        "feature_snapshot_id": record.get("feature_snapshot_id"),
                        "participant_key": record.get("participant_key"),
                        "line": record.get("line"),
                        "model_probability": record.get("model_probability"),
                        "missing_reason": record.get("missing_reason"),
                        "prediction": _json(record.get("prediction") or {}),
                    },
                ).fetchone()
                if row is not None:
                    inserted += 1
                    continue
                existing = conn.execute(
                    """
                    SELECT prediction_sha256
                    FROM nfl_paper_predictions
                    WHERE prediction_key = %(prediction_key)s
                    """,
                    record,
                ).fetchone()
                if existing is None:
                    raise RuntimeError(
                        "paper prediction insert conflicted without a prediction-key match"
                    )
                if existing[0] != record["prediction_sha256"]:
                    raise ValueError("divergent immutable paper prediction replay")
        return inserted

    def fetch_nfl_paper_predictions(
        self,
        *,
        run_key: str,
        availability_status: str | None = None,
    ) -> list[dict[str, Any]]:
        """Read paper predictions for one frozen run."""

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, prediction_key, run_key, canonical_event_id,
                       source_prospective_prediction_id, feature_snapshot_id,
                       snapshot_role, market_family, market_key, period_key,
                       participant_key, selection_key, line, model_probability,
                       push_probability, as_of, availability_status, missing_reason,
                       model_eligible, prediction, prediction_sha256, operating_mode,
                       created_at
                FROM nfl_paper_predictions
                WHERE run_key = %s
                  AND (%s::text IS NULL OR availability_status = %s)
                ORDER BY as_of, canonical_event_id, market_family, market_key,
                         participant_key NULLS FIRST, selection_key, line NULLS FIRST
                """,
                (run_key, availability_status, availability_status),
            ).fetchall()
        fields = (
            "id",
            "prediction_key",
            "run_key",
            "canonical_event_id",
            "source_prospective_prediction_id",
            "feature_snapshot_id",
            "snapshot_role",
            "market_family",
            "market_key",
            "period_key",
            "participant_key",
            "selection_key",
            "line",
            "model_probability",
            "push_probability",
            "as_of",
            "availability_status",
            "missing_reason",
            "model_eligible",
            "prediction",
            "prediction_sha256",
            "operating_mode",
            "created_at",
        )
        return [_stringify_uuid_fields(fields, row) for row in rows]

    def insert_nfl_paper_decisions(self, records: Iterable[dict[str, Any]]) -> int:
        """Append idempotent PAPER_BET, PASS, or UNAVAILABLE decisions."""

        inserted = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO nfl_paper_decisions (
                        decision_key, run_key, paper_prediction_id,
                        canonical_event_id, sports_market_quote_id,
                        polymarket_price_snapshot_id, snapshot_role, market_family,
                        market_key, period_key, participant_key, selection_key, line,
                        venue_type, venue_key, model_probability, entry_probability,
                        american_odds, decimal_odds, edge_probability, decision,
                        reasons, model_eligible, prospective_evidence_eligible,
                        rules_verified, live_action_eligible, quote_observed_at,
                        decided_at, expires_at, flat_stake_units, policy_stake_units,
                        cash_stake_usd, policy_version, decision_sha256,
                        operating_mode, paper_only, order_submission_enabled, raw
                    )
                    VALUES (
                        %(decision_key)s, %(run_key)s, %(paper_prediction_id)s,
                        %(canonical_event_id)s, %(sports_market_quote_id)s,
                        %(polymarket_price_snapshot_id)s, %(snapshot_role)s,
                        %(market_family)s, %(market_key)s, %(period_key)s,
                        %(participant_key)s, %(selection_key)s, %(line)s,
                        %(venue_type)s, %(venue_key)s, %(model_probability)s,
                        %(entry_probability)s, %(american_odds)s, %(decimal_odds)s,
                        %(edge_probability)s, %(decision)s, %(reasons)s::jsonb,
                        %(model_eligible)s, %(prospective_evidence_eligible)s,
                        %(rules_verified)s, %(live_action_eligible)s,
                        %(quote_observed_at)s, %(decided_at)s, %(expires_at)s,
                        %(flat_stake_units)s, %(policy_stake_units)s,
                        %(cash_stake_usd)s, %(policy_version)s,
                        %(decision_sha256)s, %(operating_mode)s, %(paper_only)s,
                        %(order_submission_enabled)s, %(raw)s::jsonb
                    )
                    ON CONFLICT (decision_key) DO NOTHING
                    RETURNING id
                    """,
                    {
                        **record,
                        "sports_market_quote_id": record.get("sports_market_quote_id"),
                        "polymarket_price_snapshot_id": record.get(
                            "polymarket_price_snapshot_id"
                        ),
                        "participant_key": record.get("participant_key"),
                        "line": record.get("line"),
                        "venue_key": record.get("venue_key"),
                        "model_probability": record.get("model_probability"),
                        "entry_probability": record.get("entry_probability"),
                        "american_odds": record.get("american_odds"),
                        "decimal_odds": record.get("decimal_odds"),
                        "edge_probability": record.get("edge_probability"),
                        "quote_observed_at": record.get("quote_observed_at"),
                        "reasons": _json(record.get("reasons") or []),
                        "raw": _json(record.get("raw") or {}),
                    },
                ).fetchone()
                if row is not None:
                    inserted += 1
                    continue
                existing = conn.execute(
                    """
                    SELECT decision_sha256
                    FROM nfl_paper_decisions
                    WHERE decision_key = %(decision_key)s
                    """,
                    record,
                ).fetchone()
                if existing is None:
                    raise RuntimeError(
                        "paper decision insert conflicted without a decision-key match"
                    )
                if existing[0] != record["decision_sha256"]:
                    raise ValueError("divergent immutable paper decision replay")
        return inserted

    def fetch_nfl_paper_polymarket_quote_candidates(
        self,
        *,
        run_key: str,
    ) -> list[dict[str, Any]]:
        """Read exact-cutoff public quotes that can price one immutable paper run."""

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT prediction.id AS paper_prediction_id,
                       snapshot.id, snapshot.sport_key,
                       snapshot.canonical_event_id, snapshot.market_id,
                       snapshot.side_id, snapshot.market_slug,
                       snapshot.snapshot_role, snapshot.observed_at,
                       snapshot.requested_snapshot_at, snapshot.fetched_at,
                       snapshot.best_bid, snapshot.best_ask,
                       snapshot.best_bid_quantity, snapshot.best_ask_quantity,
                       snapshot.american_odds, snapshot.snapshot_sha256,
                       game_link.market_type,
                       game_link.raw->>'selection_key' AS linked_selection_key,
                       game_link.line, game_link.match_status,
                       game_link.confidence, game_link.raw AS game_link_raw,
                       market.active AS market_active,
                       market.closed AS market_closed,
                       market.archived AS market_archived,
                       market.raw AS market_raw
                FROM nfl_paper_predictions AS prediction
                JOIN polymarket_game_links AS game_link
                  ON game_link.sport_key = 'nfl'
                 AND game_link.canonical_event_id = prediction.canonical_event_id
                 AND game_link.market_type = prediction.market_key
                 AND game_link.line IS NOT DISTINCT FROM prediction.line
                 AND game_link.raw->>'selection_key' = prediction.selection_key
                 AND game_link.match_status = 'matched'
                JOIN polymarket_price_snapshots AS snapshot
                  ON snapshot.market_id = game_link.market_id
                 AND snapshot.side_id = game_link.side_id
                 AND snapshot.sport_key = 'nfl'
                 AND snapshot.canonical_event_id = prediction.canonical_event_id
                 AND snapshot.snapshot_role = prediction.snapshot_role
                 AND snapshot.requested_snapshot_at = prediction.as_of
                JOIN polymarket_markets AS market
                  ON market.market_id = snapshot.market_id
                WHERE prediction.run_key = %s
                ORDER BY prediction.id, snapshot.fetched_at, snapshot.observed_at,
                         snapshot.id
                """,
                (run_key,),
            ).fetchall()
        fields = (
            "paper_prediction_id",
            "id",
            "sport_key",
            "canonical_event_id",
            "market_id",
            "side_id",
            "market_slug",
            "snapshot_role",
            "observed_at",
            "requested_snapshot_at",
            "fetched_at",
            "best_bid",
            "best_ask",
            "best_bid_quantity",
            "best_ask_quantity",
            "american_odds",
            "snapshot_sha256",
            "market_type",
            "linked_selection_key",
            "line",
            "match_status",
            "confidence",
            "game_link_raw",
            "market_active",
            "market_closed",
            "market_archived",
            "market_raw",
        )
        return [_stringify_uuid_fields(fields, row) for row in rows]

    def fetch_nfl_paper_decisions(
        self,
        *,
        run_key: str | None = None,
        decision: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Read immutable paper decisions without dropping PASS or UNAVAILABLE rows."""

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, decision_key, run_key, paper_prediction_id,
                       canonical_event_id, sports_market_quote_id,
                       polymarket_price_snapshot_id, snapshot_role, market_family,
                       market_key, period_key, participant_key, selection_key, line,
                       venue_type, venue_key, model_probability, entry_probability,
                       american_odds, decimal_odds, edge_probability, decision,
                       reasons, model_eligible, prospective_evidence_eligible,
                       rules_verified, live_action_eligible, quote_observed_at,
                       decided_at, expires_at, flat_stake_units, policy_stake_units,
                       cash_stake_usd, policy_version, decision_sha256,
                       operating_mode, paper_only, order_submission_enabled, raw,
                       created_at
                FROM nfl_paper_decisions
                WHERE (%s::text IS NULL OR run_key = %s)
                  AND (%s::text IS NULL OR decision = %s)
                ORDER BY decided_at DESC, canonical_event_id, market_family,
                         market_key, participant_key NULLS FIRST, selection_key
                LIMIT %s
                """,
                (run_key, run_key, decision, decision, limit),
            ).fetchall()
        fields = (
            "id",
            "decision_key",
            "run_key",
            "paper_prediction_id",
            "canonical_event_id",
            "sports_market_quote_id",
            "polymarket_price_snapshot_id",
            "snapshot_role",
            "market_family",
            "market_key",
            "period_key",
            "participant_key",
            "selection_key",
            "line",
            "venue_type",
            "venue_key",
            "model_probability",
            "entry_probability",
            "american_odds",
            "decimal_odds",
            "edge_probability",
            "decision",
            "reasons",
            "model_eligible",
            "prospective_evidence_eligible",
            "rules_verified",
            "live_action_eligible",
            "quote_observed_at",
            "decided_at",
            "expires_at",
            "flat_stake_units",
            "policy_stake_units",
            "cash_stake_usd",
            "policy_version",
            "decision_sha256",
            "operating_mode",
            "paper_only",
            "order_submission_enabled",
            "raw",
            "created_at",
        )
        return [_stringify_uuid_fields(fields, row) for row in rows]

    def fetch_nfl_paper_closing_quote_candidates(
        self,
        *,
        run_key: str,
    ) -> list[dict[str, Any]]:
        """Read same-market/side public close snapshots for one paper run."""

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT decision.decision_key, decision.canonical_event_id,
                       close.id, close.sport_key, close.market_id, close.side_id,
                       close.market_slug, close.snapshot_role, close.observed_at,
                       close.requested_snapshot_at, close.fetched_at,
                       close.best_bid, close.best_ask, close.best_bid_quantity,
                       close.best_ask_quantity, close.american_odds,
                       close.snapshot_sha256, entry.market_id AS entry_market_id,
                       entry.side_id AS entry_side_id,
                       close_payload.fetched_at AS raw_payload_fetched_at
                FROM nfl_paper_decisions AS decision
                JOIN polymarket_price_snapshots AS entry
                  ON entry.id = decision.polymarket_price_snapshot_id
                JOIN polymarket_price_snapshots AS close
                  ON close.sport_key = 'nfl'
                 AND close.canonical_event_id = decision.canonical_event_id
                 AND close.market_id = entry.market_id
                 AND close.side_id = entry.side_id
                 AND close.snapshot_role = 'close'
                JOIN raw_provider_payloads AS close_payload
                  ON close_payload.id = close.raw_provider_payload_id
                WHERE decision.run_key = %s
                  AND decision.decision IN ('PAPER_BET', 'PASS')
                ORDER BY decision.decision_key, close.fetched_at,
                         close.observed_at, close.id
                """,
                (run_key,),
            ).fetchall()
        fields = (
            "decision_key",
            "canonical_event_id",
            "id",
            "sport_key",
            "market_id",
            "side_id",
            "market_slug",
            "snapshot_role",
            "observed_at",
            "requested_snapshot_at",
            "fetched_at",
            "best_bid",
            "best_ask",
            "best_bid_quantity",
            "best_ask_quantity",
            "american_odds",
            "snapshot_sha256",
            "entry_market_id",
            "entry_side_id",
            "raw_payload_fetched_at",
        )
        return [_stringify_uuid_fields(fields, row) for row in rows]

    def insert_nfl_paper_settlements(self, records: Iterable[dict[str, Any]]) -> int:
        """Append idempotent, versioned NFL paper settlements."""

        inserted = 0
        with self._connect() as conn:
            for record in records:
                row = conn.execute(
                    """
                    INSERT INTO nfl_paper_settlements (
                        settlement_key, decision_key, settlement_version,
                        supersedes_settlement_key, result, outcome_value,
                        official_result_source, official_result_observed_at,
                        rules_version, closing_sports_market_quote_id,
                        closing_polymarket_price_snapshot_id, closing_probability,
                        closing_american_odds, clv_probability, flat_profit_units,
                        policy_profit_units, cash_profit_usd, settled_at,
                        settlement_sha256, settlement_policy_sha256,
                        outcome_observation_sha256, settlement_basis_sha256, raw
                    )
                    VALUES (
                        %(settlement_key)s, %(decision_key)s,
                        %(settlement_version)s, %(supersedes_settlement_key)s,
                        %(result)s, %(outcome_value)s, %(official_result_source)s,
                        %(official_result_observed_at)s, %(rules_version)s,
                        %(closing_sports_market_quote_id)s,
                        %(closing_polymarket_price_snapshot_id)s,
                        %(closing_probability)s, %(closing_american_odds)s,
                        %(clv_probability)s, %(flat_profit_units)s,
                        %(policy_profit_units)s, %(cash_profit_usd)s,
                        %(settled_at)s, %(settlement_sha256)s,
                        %(settlement_policy_sha256)s,
                        %(outcome_observation_sha256)s,
                        %(settlement_basis_sha256)s, %(raw)s::jsonb
                    )
                    ON CONFLICT (settlement_key) DO NOTHING
                    RETURNING id
                    """,
                    {
                        **record,
                        "supersedes_settlement_key": record.get(
                            "supersedes_settlement_key"
                        ),
                        "outcome_value": record.get("outcome_value"),
                        "closing_sports_market_quote_id": record.get(
                            "closing_sports_market_quote_id"
                        ),
                        "closing_polymarket_price_snapshot_id": record.get(
                            "closing_polymarket_price_snapshot_id"
                        ),
                        "closing_probability": record.get("closing_probability"),
                        "closing_american_odds": record.get("closing_american_odds"),
                        "clv_probability": record.get("clv_probability"),
                        "raw": _json(record.get("raw") or {}),
                    },
                ).fetchone()
                if row is not None:
                    inserted += 1
                    continue
                existing = conn.execute(
                    """
                    SELECT settlement_sha256
                    FROM nfl_paper_settlements
                    WHERE settlement_key = %(settlement_key)s
                    """,
                    record,
                ).fetchone()
                if existing is None:
                    raise RuntimeError(
                        "paper settlement insert conflicted without a settlement-key match"
                    )
                if existing[0] != record["settlement_sha256"]:
                    raise ValueError("divergent immutable paper settlement replay")
        return inserted

    def fetch_nfl_paper_settlements(
        self,
        *,
        run_key: str | None = None,
        decision_key: str | None = None,
        latest_only: bool = True,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Read paper settlements, using the highest appended version by default."""

        latest_clause = (
            "AND settlement.settlement_version = ("
            "SELECT MAX(candidate.settlement_version) "
            "FROM nfl_paper_settlements AS candidate "
            "WHERE candidate.decision_key = settlement.decision_key)"
            if latest_only
            else ""
        )
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT settlement.id, settlement.settlement_key,
                       settlement.decision_key, decision.run_key,
                       settlement.settlement_version,
                       settlement.supersedes_settlement_key, settlement.result,
                       settlement.outcome_value, settlement.official_result_source,
                       settlement.official_result_observed_at,
                       settlement.rules_version,
                       settlement.closing_sports_market_quote_id,
                       settlement.closing_polymarket_price_snapshot_id,
                       settlement.closing_probability,
                       settlement.closing_american_odds,
                       settlement.clv_probability, settlement.flat_profit_units,
                       settlement.policy_profit_units, settlement.cash_profit_usd,
                       settlement.settled_at, settlement.settlement_sha256,
                       settlement.settlement_policy_sha256,
                       settlement.outcome_observation_sha256,
                       settlement.settlement_basis_sha256,
                       settlement.raw, settlement.created_at
                FROM nfl_paper_settlements AS settlement
                JOIN nfl_paper_decisions AS decision
                  ON decision.decision_key = settlement.decision_key
                WHERE (%s::text IS NULL OR decision.run_key = %s)
                  AND (%s::text IS NULL OR settlement.decision_key = %s)
                  {latest_clause}
                ORDER BY settlement.settled_at DESC, settlement.decision_key
                LIMIT %s
                """,
                (run_key, run_key, decision_key, decision_key, limit),
            ).fetchall()
        fields = (
            "id",
            "settlement_key",
            "decision_key",
            "run_key",
            "settlement_version",
            "supersedes_settlement_key",
            "result",
            "outcome_value",
            "official_result_source",
            "official_result_observed_at",
            "rules_version",
            "closing_sports_market_quote_id",
            "closing_polymarket_price_snapshot_id",
            "closing_probability",
            "closing_american_odds",
            "clv_probability",
            "flat_profit_units",
            "policy_profit_units",
            "cash_profit_usd",
            "settled_at",
            "settlement_sha256",
            "settlement_policy_sha256",
            "outcome_observation_sha256",
            "settlement_basis_sha256",
            "raw",
            "created_at",
        )
        return [_stringify_uuid_fields(fields, row) for row in rows]

    def _connect(self):
        import psycopg

        return psycopg.connect(self.database_url)


def provider_request_allowed(
    *,
    total_used: int,
    category_used: int,
    requested: int,
    requests_limit: int,
    recovery_reserve: int,
    category_limit: int,
    recovery: bool = False,
) -> bool:
    usable_limit = requests_limit if recovery else requests_limit - recovery_reserve
    return (
        requested > 0
        and total_used + requested <= usable_limit
        and category_used + requested <= category_limit
    )


def provider_object_request_allowed(
    *,
    period_objects: int,
    daily_requests: int,
    expected_objects: int,
    monthly_object_limit: int,
    daily_request_limit: int,
) -> tuple[bool, str | None]:
    if expected_objects <= 0:
        return False, "invalid_object_reservation"
    if period_objects + expected_objects > monthly_object_limit:
        return False, "monthly_object_limit"
    if daily_requests >= daily_request_limit:
        return False, "daily_request_limit"
    return True, None


def _json(value: Any) -> str:
    return json.dumps(value, default=str)


def _stringify_uuid_fields(fields: tuple[str, ...], row: tuple[Any, ...]) -> dict[str, Any]:
    record = dict(zip(fields, row, strict=True))
    for field in (
        "id",
        "canonical_event_id",
        "paper_prediction_id",
        "source_prospective_prediction_id",
    ):
        if record.get(field) is not None:
            record[field] = str(record[field])
    return record


def _paper_bet_from_row(row) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "dedupe_key": row[1],
        "recommendation_card_id": str(row[2]) if row[2] else None,
        "model_run_id": str(row[3]) if row[3] else None,
        "game_date": row[4].isoformat() if hasattr(row[4], "isoformat") else row[4],
        "mlb_game_pk": row[5],
        "commence_time": row[6].isoformat() if hasattr(row[6], "isoformat") else row[6],
        "home_team": row[7],
        "away_team": row[8],
        "market": row[9],
        "selection": row[10],
        "display_line": row[11],
        "side": row[12],
        "book": row[13],
        "book_key": row[14],
        "odds": row[15],
        "line": row[16],
        "model_probability": row[17],
        "implied_probability": row[18],
        "fair_line": row[19],
        "play_to_odds": row[20],
        "ev_pct": row[21],
        "threshold_pct": row[22],
        "stake": row[23],
        "stake_units": row[24],
        "status": row[25],
        "result": row[26],
        "actual_home_score": row[27],
        "actual_away_score": row[28],
        "actual_total_runs": row[29],
        "profit_units": row[30],
        "closing_odds": row[31],
        "closing_line": row[32],
        "closing_book": row[33],
        "closed_at": row[34].isoformat() if hasattr(row[34], "isoformat") else row[34],
        "clv_implied_delta_pct": row[35],
        "line_clv": row[36],
        "recommendation": row[37],
        "settled_at": row[38].isoformat() if hasattr(row[38], "isoformat") else row[38],
        "created_at": row[39].isoformat() if hasattr(row[39], "isoformat") else row[39],
        "updated_at": row[40].isoformat() if hasattr(row[40], "isoformat") else row[40],
    }


def _actual_bet_from_row(row) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "dedupe_key": row[1],
        "source_type": row[2],
        "source_card_id": str(row[3]) if row[3] else None,
        "source_paper_bet_id": str(row[4]) if row[4] else None,
        "model_run_id": str(row[5]) if row[5] else None,
        "game_date": row[6].isoformat() if hasattr(row[6], "isoformat") else row[6],
        "mlb_game_pk": row[7],
        "commence_time": row[8].isoformat() if hasattr(row[8], "isoformat") else row[8],
        "home_team": row[9],
        "away_team": row[10],
        "market": row[11],
        "selection": row[12],
        "display_line": row[13],
        "side": row[14],
        "book": row[15],
        "book_key": row[16],
        "entry_odds": row[17],
        "entry_line": row[18],
        "model_probability": row[19],
        "implied_probability": row[20],
        "fair_line": row[21],
        "play_to_odds": row[22],
        "ev_pct": row[23],
        "threshold_pct": row[24],
        "stake": row[25],
        "stake_units": row[26],
        "closing_odds": row[27],
        "closing_line": row[28],
        "closing_book": row[29],
        "closed_at": row[30].isoformat() if hasattr(row[30], "isoformat") else row[30],
        "clv_implied_delta_pct": row[31],
        "line_clv": row[32],
        "status": row[33],
        "result": row[34],
        "actual_home_score": row[35],
        "actual_away_score": row[36],
        "actual_total_runs": row[37],
        "profit_units": row[38],
        "profit_amount": row[39],
        "notes": row[40],
        "metadata": row[41],
        "settled_at": row[42].isoformat() if hasattr(row[42], "isoformat") else row[42],
        "created_at": row[43].isoformat() if hasattr(row[43], "isoformat") else row[43],
        "updated_at": row[44].isoformat() if hasattr(row[44], "isoformat") else row[44],
    }
