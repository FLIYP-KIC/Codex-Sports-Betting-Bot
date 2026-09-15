from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable, Protocol
from urllib.parse import urlparse

from nfl_betting_bot.identity import (
    NFLVERSE_NAME_PROVIDER,
    canonical_team_key,
    match_provider_event,
    normalize_identity,
)


NFL_CONTEXT_SCHEMA_VERSION = 1
NFL_CONTEXT_FAMILIES = frozenset(
    {
        "qb_status",
        "roster",
        "practice",
        "injury",
        "inactive",
        "depth_chart",
        "weather",
        "coaching",
        "venue",
    }
)


class NFLContextSchemaDriftError(ValueError):
    """Raised before persistence when an injected context payload changes shape."""


@dataclass(frozen=True)
class NFLContextSourceContract:
    source_key: str
    display_name: str
    access_method: str
    allowed_families: tuple[str, ...]
    allowed_source_hosts: tuple[str, ...]
    authentication_required: bool
    automated_acquisition: bool
    paid: bool
    fixture_only_in_tests: bool
    review_status: str
    controls: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


NFL_CONTEXT_SOURCE_CONTRACTS = {
    "nflverse": NFLContextSourceContract(
        source_key="nflverse",
        display_name="nflverse release assets",
        access_method="checksum_manifested_release",
        allowed_families=("qb_status", "roster", "practice", "injury", "depth_chart"),
        allowed_source_hosts=("github.com",),
        authentication_required=False,
        automated_acquisition=True,
        paid=False,
        fixture_only_in_tests=True,
        review_status="approved_with_attribution_and_upstream_terms_review",
        controls=(
            "cc_by_attribution",
            "artifact_sha256",
            "gsis_identity",
            "provider_timestamp_when_available",
            "local_capture_as_first_known_when_unavailable",
        ),
    ),
    "nfl_official_reports": NFLContextSourceContract(
        source_key="nfl_official_reports",
        display_name="NFL official personnel reports",
        access_method="manual_reviewed_publication",
        allowed_families=("qb_status", "practice", "injury", "inactive"),
        allowed_source_hosts=("operations.nfl.com", "www.nfl.com", "nfl.com"),
        authentication_required=False,
        automated_acquisition=False,
        paid=False,
        fixture_only_in_tests=True,
        review_status="manual_capture_only_automated_scraping_not_approved",
        controls=("source_url", "publication_time", "raw_payload"),
    ),
    "nfl_team_publications": NFLContextSourceContract(
        source_key="nfl_team_publications",
        display_name="NFL club publications",
        access_method="manual_reviewed_publication",
        allowed_families=("depth_chart",),
        allowed_source_hosts=("www.nfl.com", "nfl.com"),
        authentication_required=False,
        automated_acquisition=False,
        paid=False,
        fixture_only_in_tests=True,
        review_status="manual_capture_only_per_document_source_review_required",
        controls=("source_url", "publication_time", "source_confidence"),
    ),
    "nws_noaa": NFLContextSourceContract(
        source_key="nws_noaa",
        display_name="NOAA/National Weather Service API",
        access_method="public_api",
        allowed_families=("weather",),
        allowed_source_hosts=("api.weather.gov",),
        authentication_required=False,
        automated_acquisition=True,
        paid=False,
        fixture_only_in_tests=True,
        review_status="approved_public_api_user_agent_required",
        controls=("user_agent", "forecast_issue_time", "forecast_valid_time"),
    ),
    "open_meteo": NFLContextSourceContract(
        source_key="open_meteo",
        display_name="Open-Meteo global forecast API",
        access_method="public_api",
        allowed_families=("weather",),
        allowed_source_hosts=("api.open-meteo.com",),
        authentication_required=False,
        automated_acquisition=True,
        paid=False,
        fixture_only_in_tests=True,
        review_status="approved_global_forecast_capture_time_is_first_known_time",
        controls=(
            "reviewed_venue_coordinates",
            "capture_time",
            "forecast_valid_time",
            "raw_payload",
        ),
    ),
    "nfl_context_manual": NFLContextSourceContract(
        source_key="nfl_context_manual",
        display_name="Versioned NFL context registry",
        access_method="version_controlled_manual",
        allowed_families=("coaching", "venue"),
        allowed_source_hosts=(),
        authentication_required=False,
        automated_acquisition=False,
        paid=False,
        fixture_only_in_tests=True,
        review_status="approved_append_only_evidence_required",
        controls=("repository_reference", "validity_window", "raw_payload"),
    ),
    "sportradar_nfl_official": NFLContextSourceContract(
        source_key="sportradar_nfl_official",
        display_name="Sportradar Official NFL API game roster",
        access_method="licensed_api",
        allowed_families=("inactive",),
        allowed_source_hosts=("api.sportradar.com",),
        authentication_required=True,
        automated_acquisition=True,
        paid=True,
        fixture_only_in_tests=True,
        review_status="implementation_ready_production_license_required",
        controls=(
            "production_access_only",
            "credential_header_only",
            "event_specific_t75_capture",
            "both_teams_required",
            "provider_request_budget",
            "raw_payload",
            "local_capture_as_first_known_time",
        ),
    ),
}


class NFLContextStore(Protocol):
    def save_raw_payload(
        self,
        provider: str,
        endpoint: str,
        params: dict[str, Any],
        payload: dict[str, Any],
    ) -> int: ...

    def fetch_canonical_sports_events(
        self,
        *,
        sport_key: str,
        start_at: datetime,
        end_at: datetime,
    ) -> list[dict[str, Any]]: ...

    def fetch_sports_provider_identity_mappings(self, **kwargs: Any) -> list[dict[str, Any]]: ...

    def upsert_sports_provider_identity_mappings(
        self, records: Iterable[dict[str, Any]]
    ) -> int: ...

    def fetch_nfl_context_identity_overrides(self, **kwargs: Any) -> list[dict[str, Any]]: ...

    def insert_nfl_context_snapshots(self, records: Iterable[dict[str, Any]]) -> int: ...

    def insert_nfl_context_ingest_quarantine(self, records: Iterable[dict[str, Any]]) -> int: ...


@dataclass(frozen=True)
class NFLContextResponse:
    payload: dict[str, Any]
    fetched_at: datetime


@dataclass(frozen=True)
class NFLContextIngestResult:
    raw_provider_payload_id: int
    records_seen: int
    snapshots_inserted: int
    duplicate_snapshots: int
    quarantined: int


@dataclass(frozen=True)
class NFLContextCutoffAudit:
    as_of: datetime
    valid_at: datetime
    selected_records: tuple[dict[str, Any], ...]
    excluded_counts: dict[str, int]
    missing_families: tuple[str, ...]


_RECORD_KEYS = frozenset(
    {
        "record_id",
        "family",
        "published_at",
        "observed_at",
        "provider_updated_at",
        "valid_from",
        "valid_to",
        "event",
        "team",
        "player",
        "venue",
        "facts",
    }
)
_TOP_LEVEL_KEYS = frozenset({"schema_version", "sport_key", "source_key", "source_url", "records"})
_EVENT_KEYS = frozenset({"provider_event_id", "commence_time", "home_team", "away_team"})
_IDENTITY_KEYS = frozenset({"provider_id", "name"})
_VENUE_KEYS = frozenset({"provider_id", "name", "canonical_key"})
_PLAYER_FAMILIES = frozenset(
    {"qb_status", "roster", "practice", "injury", "inactive", "depth_chart"}
)
_FAMILY_FACT_KEYS = {
    "qb_status": frozenset({"status", "starter_probability"}),
    "roster": frozenset({"roster_status", "position"}),
    "practice": frozenset({"participation", "body_area"}),
    "injury": frozenset({"game_status", "body_area"}),
    "inactive": frozenset({"is_active"}),
    "depth_chart": frozenset(
        {"position", "depth_rank", "starter_probability", "source_confidence"}
    ),
    "weather": frozenset(
        {
            "forecast_issued_at",
            "forecast_valid_at",
            "temperature_f",
            "wind_mph",
            "precipitation_probability",
        }
    ),
    "coaching": frozenset({"role", "coach_name", "prior_sample_end_at"}),
    "venue": frozenset({"timezone", "latitude", "longitude", "roof", "surface"}),
}


def list_nfl_context_sources() -> list[dict[str, Any]]:
    """Return reviewed source decisions without performing provider I/O."""

    return [
        NFL_CONTEXT_SOURCE_CONTRACTS[key].as_dict() for key in sorted(NFL_CONTEXT_SOURCE_CONTRACTS)
    ]


def ingest_nfl_context_snapshot(
    response: NFLContextResponse,
    *,
    store: NFLContextStore,
    source_key: str,
    endpoint: str,
    raw_provider_payload_id: int | None = None,
) -> NFLContextIngestResult:
    """Validate and append one injected NFL context payload without network access."""

    fetched_at = _require_aware(response.fetched_at, "fetched_at")
    _validate_endpoint(endpoint)
    records = _validate_payload(response.payload, source_key=source_key)
    raw_payload_id = raw_provider_payload_id
    if raw_payload_id is None:
        raw_payload_id = store.save_raw_payload(
            provider=source_key,
            endpoint=endpoint,
            params={
                "schema_version": NFL_CONTEXT_SCHEMA_VERSION,
                "source_key": source_key,
                "transport": "injected",
            },
            payload={**response.payload, "local_fetched_at": fetched_at.isoformat()},
        )
    elif raw_payload_id <= 0:
        raise NFLContextSchemaDriftError("raw_provider_payload_id must be positive")

    snapshots: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    event_resolution_cache: dict[tuple[str, datetime, datetime], dict[str, Any]] = {}
    player_resolution_cache: dict[tuple[str, str, datetime], dict[str, Any]] = {}
    venue_resolution_cache: dict[tuple[str, str, datetime], dict[str, Any]] = {}
    for record in records:
        family = str(record["family"])
        event = record["event"]
        provider_event_start = _parse_time(event["commence_time"], "event.commence_time")
        published_at = _parse_time(record["published_at"], "record.published_at")
        observed_at = _parse_time(record["observed_at"], "record.observed_at")
        provider_updated_at = _optional_time(
            record["provider_updated_at"], "record.provider_updated_at"
        )
        valid_from = _optional_time(record["valid_from"], "record.valid_from")
        valid_to = _optional_time(record["valid_to"], "record.valid_to")

        event_cache_key = (
            str(event["provider_event_id"]),
            provider_event_start,
            observed_at,
        )
        event_resolution = event_resolution_cache.get(event_cache_key)
        if event_resolution is None:
            candidates = store.fetch_canonical_sports_events(
                sport_key="nfl",
                start_at=provider_event_start - timedelta(days=1),
                end_at=provider_event_start + timedelta(days=1),
            )
            event_resolution = _resolve_event(
                event,
                candidates=candidates,
                store=store,
                source_key=source_key,
                observed_at=observed_at,
            )
            event_resolution_cache[event_cache_key] = event_resolution
        if event_resolution["status"] != "matched":
            quarantine.append(
                _quarantine_record(
                    record,
                    source_key=source_key,
                    raw_payload_id=raw_payload_id,
                    fetched_at=fetched_at,
                    published_at=published_at,
                    observed_at=observed_at,
                    event_start=provider_event_start,
                    reason_code=f"{event_resolution['status']}_event",
                    details={"candidate_keys": event_resolution.get("candidate_keys", [])},
                )
            )
            continue
        canonical_event = event_resolution["candidate"]
        canonical_event_start = _require_aware(
            canonical_event["scheduled_start"], "canonical_event.scheduled_start"
        )

        temporal_reason = _temporal_reason(
            record,
            published_at=published_at,
            observed_at=observed_at,
            fetched_at=fetched_at,
            provider_updated_at=provider_updated_at,
            canonical_event_start=canonical_event_start,
        )
        if temporal_reason is not None:
            quarantine.append(
                _quarantine_record(
                    record,
                    source_key=source_key,
                    raw_payload_id=raw_payload_id,
                    fetched_at=fetched_at,
                    published_at=published_at,
                    observed_at=observed_at,
                    event_start=provider_event_start,
                    reason_code=temporal_reason,
                    details={"canonical_event_start": canonical_event_start.isoformat()},
                )
            )
            continue

        team_resolution = _resolve_team(record["team"])
        if team_resolution["status"] != "matched":
            quarantine.append(
                _identity_quarantine(
                    record,
                    source_key=source_key,
                    raw_payload_id=raw_payload_id,
                    fetched_at=fetched_at,
                    published_at=published_at,
                    observed_at=observed_at,
                    event_start=provider_event_start,
                    reason_code="unmatched_team",
                    identity=record["team"],
                )
            )
            continue
        team_key = team_resolution["canonical_key"]
        if team_key not in {
            canonical_event["home_participant_key"],
            canonical_event["away_participant_key"],
        }:
            quarantine.append(
                _identity_quarantine(
                    record,
                    source_key=source_key,
                    raw_payload_id=raw_payload_id,
                    fetched_at=fetched_at,
                    published_at=published_at,
                    observed_at=observed_at,
                    event_start=provider_event_start,
                    reason_code="event_team_mismatch",
                    identity=record["team"],
                )
            )
            continue

        participant_key: str | None = None
        if record["player"] is not None:
            player_cache_key = (
                str(record["player"]["provider_id"]),
                str(record["player"]["name"]),
                observed_at,
            )
            player_resolution = player_resolution_cache.get(player_cache_key)
            if player_resolution is None:
                player_resolution = _resolve_mapped_identity(
                    record["player"]["provider_id"],
                    provider_name=record["player"]["name"],
                    entity_type="player",
                    source_key=source_key,
                    store=store,
                    observed_at=observed_at,
                )
                player_resolution_cache[player_cache_key] = player_resolution
            if player_resolution["status"] != "matched":
                quarantine.append(
                    _identity_quarantine(
                        record,
                        source_key=source_key,
                        raw_payload_id=raw_payload_id,
                        fetched_at=fetched_at,
                        published_at=published_at,
                        observed_at=observed_at,
                        event_start=provider_event_start,
                        reason_code=f"{player_resolution['status']}_player",
                        identity=record["player"],
                        details={"candidate_keys": player_resolution.get("candidate_keys", [])},
                    )
                )
                continue
            participant_key = player_resolution["canonical_key"]

        venue_key: str | None = None
        if record["venue"] is not None:
            venue_cache_key = (
                str(record["venue"]["provider_id"]),
                str(canonical_event.get("canonical_key") or canonical_event.get("id")),
                observed_at,
            )
            venue_resolution = venue_resolution_cache.get(venue_cache_key)
            if venue_resolution is None:
                venue_resolution = _resolve_venue(
                    record["venue"],
                    canonical_event=canonical_event,
                    source_key=source_key,
                    store=store,
                    observed_at=observed_at,
                )
                venue_resolution_cache[venue_cache_key] = venue_resolution
            if venue_resolution["status"] != "matched":
                quarantine.append(
                    _identity_quarantine(
                        record,
                        source_key=source_key,
                        raw_payload_id=raw_payload_id,
                        fetched_at=fetched_at,
                        published_at=published_at,
                        observed_at=observed_at,
                        event_start=provider_event_start,
                        reason_code=f"{venue_resolution['status']}_venue",
                        identity=record["venue"],
                        details={"candidate_keys": venue_resolution.get("candidate_keys", [])},
                    )
                )
                continue
            venue_key = venue_resolution["canonical_key"]

        raw_record_sha256 = hashlib.sha256(
            json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        facts = record["facts"]
        snapshots.append(
            {
                "sport_key": "nfl",
                "source_key": source_key,
                "context_family": family,
                "provider_record_id": str(record["record_id"]),
                "canonical_event_id": canonical_event["id"],
                "provider_event_id": str(event["provider_event_id"]),
                "provider_event_start": provider_event_start,
                "canonical_event_start": canonical_event_start,
                "team_key": team_key,
                "participant_key": participant_key,
                "venue_key": venue_key,
                "provider_team_id": str(record["team"]["provider_id"]),
                "provider_team_name": str(record["team"]["name"]),
                "provider_participant_id": (
                    str(record["player"]["provider_id"]) if record["player"] is not None else None
                ),
                "provider_participant_name": (
                    str(record["player"]["name"]) if record["player"] is not None else None
                ),
                "provider_venue_id": (
                    str(record["venue"]["provider_id"]) if record["venue"] is not None else None
                ),
                "provider_venue_name": (
                    str(record["venue"]["name"]) if record["venue"] is not None else None
                ),
                "published_at": published_at,
                "observed_at": observed_at,
                "fetched_at": fetched_at,
                "provider_updated_at": provider_updated_at,
                "valid_from": valid_from,
                "valid_to": valid_to,
                "source_confidence": _source_confidence(facts),
                "raw_provider_payload_id": raw_payload_id,
                "raw_record_sha256": raw_record_sha256,
                "facts": facts,
            }
        )

    inserted = store.insert_nfl_context_snapshots(snapshots) if snapshots else 0
    if quarantine:
        store.insert_nfl_context_ingest_quarantine(quarantine)
    return NFLContextIngestResult(
        raw_provider_payload_id=raw_payload_id,
        records_seen=len(records),
        snapshots_inserted=inserted,
        duplicate_snapshots=len(snapshots) - inserted,
        quarantined=len(quarantine),
    )


def audit_nfl_context_cutoff(
    records: Iterable[dict[str, Any]],
    *,
    as_of: datetime,
    valid_at: datetime,
    required_families: Iterable[str] = NFL_CONTEXT_FAMILIES,
) -> NFLContextCutoffAudit:
    """Select only context knowable by a decision cutoff, with explicit gaps."""

    cutoff = _require_aware(as_of, "as_of")
    applicable_at = _require_aware(valid_at, "valid_at")
    required = frozenset(required_families)
    unknown = sorted(required - NFL_CONTEXT_FAMILIES)
    if unknown:
        raise ValueError("unknown NFL context families: " + ", ".join(unknown))

    excluded: dict[str, int] = {}
    selected: dict[tuple[Any, ...], dict[str, Any]] = {}
    for record in records:
        reason = _cutoff_exclusion(record, as_of=cutoff, valid_at=applicable_at)
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
            continue
        family = str(record["context_family"])
        key = (
            family,
            record.get("source_key"),
            record.get("team_key"),
            record.get("participant_key"),
            record.get("venue_key"),
        )
        previous = selected.get(key)
        if previous is None or _record_order(record) > _record_order(previous):
            selected[key] = record

    chosen = tuple(sorted(selected.values(), key=_selected_sort_key))
    present = {str(record["context_family"]) for record in chosen}
    return NFLContextCutoffAudit(
        as_of=cutoff,
        valid_at=applicable_at,
        selected_records=chosen,
        excluded_counts=dict(sorted(excluded.items())),
        missing_families=tuple(sorted(required - present)),
    )


def _validate_payload(payload: object, *, source_key: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise NFLContextSchemaDriftError("context payload must be an object")
    _require_exact_keys(payload, _TOP_LEVEL_KEYS, "payload")
    if payload["schema_version"] != NFL_CONTEXT_SCHEMA_VERSION:
        raise NFLContextSchemaDriftError("unsupported context schema_version")
    if payload["sport_key"] != "nfl":
        raise NFLContextSchemaDriftError("context sport_key must be nfl")
    if payload["source_key"] != source_key:
        raise NFLContextSchemaDriftError("payload source_key does not match the adapter")
    contract = NFL_CONTEXT_SOURCE_CONTRACTS.get(source_key)
    if contract is None:
        raise NFLContextSchemaDriftError(f"unreviewed NFL context source: {source_key}")
    _validate_source_url(str(payload["source_url"]), contract)
    records = payload["records"]
    if not isinstance(records, list) or not records:
        raise NFLContextSchemaDriftError("context records must be a non-empty list")
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise NFLContextSchemaDriftError(f"record[{index}] must be an object")
        _require_exact_keys(record, _RECORD_KEYS, f"record[{index}]")
        family = record["family"]
        if family not in NFL_CONTEXT_FAMILIES:
            raise NFLContextSchemaDriftError(f"record[{index}] has unsupported family")
        if family not in contract.allowed_families:
            raise NFLContextSchemaDriftError(
                f"source {source_key} is not approved for context family {family}"
            )
        if not str(record["record_id"]).strip():
            raise NFLContextSchemaDriftError(f"record[{index}].record_id is required")
        _validate_event(record["event"], index)
        _validate_identity(record["team"], f"record[{index}].team", required=True)
        _validate_identity(
            record["player"],
            f"record[{index}].player",
            required=family in _PLAYER_FAMILIES,
        )
        _validate_venue(
            record["venue"],
            f"record[{index}].venue",
            required=family in {"weather", "venue"},
        )
        for field in (
            "published_at",
            "observed_at",
            "provider_updated_at",
            "valid_from",
            "valid_to",
        ):
            if record[field] is not None:
                _parse_time(record[field], f"record[{index}].{field}")
        if record["published_at"] is None or record["observed_at"] is None:
            raise NFLContextSchemaDriftError(
                f"record[{index}] requires published_at and observed_at"
            )
        valid_from = _optional_time(record["valid_from"], "valid_from")
        valid_to = _optional_time(record["valid_to"], "valid_to")
        if valid_from and valid_to and valid_to < valid_from:
            raise NFLContextSchemaDriftError(f"record[{index}] has invalid validity window")
        _validate_facts(str(family), record["facts"], index)
    return records


def _validate_event(value: object, index: int) -> None:
    if not isinstance(value, dict):
        raise NFLContextSchemaDriftError(f"record[{index}].event must be an object")
    _require_exact_keys(value, _EVENT_KEYS, f"record[{index}].event")
    if not all(str(value[key]).strip() for key in _EVENT_KEYS):
        raise NFLContextSchemaDriftError(f"record[{index}].event fields are required")
    _parse_time(value["commence_time"], f"record[{index}].event.commence_time")


def _validate_identity(value: object, label: str, *, required: bool) -> None:
    if value is None:
        if required:
            raise NFLContextSchemaDriftError(f"{label} is required")
        return
    if not isinstance(value, dict):
        raise NFLContextSchemaDriftError(f"{label} must be an object or null")
    _require_exact_keys(value, _IDENTITY_KEYS, label)
    if not all(str(value[key]).strip() for key in _IDENTITY_KEYS):
        raise NFLContextSchemaDriftError(f"{label} fields are required")


def _validate_venue(value: object, label: str, *, required: bool) -> None:
    if value is None:
        if required:
            raise NFLContextSchemaDriftError(f"{label} is required")
        return
    if not isinstance(value, dict):
        raise NFLContextSchemaDriftError(f"{label} must be an object or null")
    _require_exact_keys(value, _VENUE_KEYS, label)
    if not str(value["provider_id"]).strip() or not str(value["name"]).strip():
        raise NFLContextSchemaDriftError(f"{label} provider fields are required")


def _validate_facts(family: str, facts: object, index: int) -> None:
    if not isinstance(facts, dict):
        raise NFLContextSchemaDriftError(f"record[{index}].facts must be an object")
    missing = sorted(_FAMILY_FACT_KEYS[family] - facts.keys())
    if missing:
        raise NFLContextSchemaDriftError(
            f"record[{index}].facts missing fields: {', '.join(missing)}"
        )
    for field in ("starter_probability", "source_confidence", "precipitation_probability"):
        if field in facts and not _bounded_probability(facts[field]):
            raise NFLContextSchemaDriftError(f"record[{index}].facts.{field} is invalid")
    if "depth_rank" in facts and (
        isinstance(facts["depth_rank"], bool)
        or not isinstance(facts["depth_rank"], int)
        or facts["depth_rank"] <= 0
    ):
        raise NFLContextSchemaDriftError(f"record[{index}].facts.depth_rank is invalid")
    if "is_active" in facts and not isinstance(facts["is_active"], bool):
        raise NFLContextSchemaDriftError(f"record[{index}].facts.is_active must be boolean")
    for field in ("forecast_issued_at", "forecast_valid_at", "prior_sample_end_at"):
        if field in facts:
            _parse_time(facts[field], f"record[{index}].facts.{field}")


def _resolve_event(
    event: dict[str, Any],
    *,
    candidates: list[dict[str, Any]],
    store: NFLContextStore,
    source_key: str,
    observed_at: datetime,
) -> dict[str, Any]:
    mappings = store.fetch_sports_provider_identity_mappings(
        sport_key="nfl",
        entity_type="event",
        provider=source_key,
        provider_id=str(event["provider_event_id"]),
        observed_at=observed_at,
    )
    mapped_keys = {
        record["canonical_key"] for record in mappings if record.get("mapping_status") == "matched"
    }
    if (
        any(record.get("mapping_status") == "ambiguous" for record in mappings)
        or len(mapped_keys) > 1
    ):
        return {"status": "ambiguous", "candidate_keys": sorted(mapped_keys)}
    if len(mapped_keys) == 1:
        matched = [record for record in candidates if record.get("canonical_key") in mapped_keys]
        if len(matched) == 1:
            return {"status": "matched", "candidate": matched[0]}
        return {"status": "unmatched", "candidate_keys": sorted(mapped_keys)}

    resolution = match_provider_event(event, candidates)
    if resolution["status"] != "matched":
        return {
            "status": resolution["status"],
            "candidate_keys": [
                candidate.get("canonical_key") for candidate in resolution.get("candidates", [])
            ],
        }
    candidate = resolution["candidate"]
    store.upsert_sports_provider_identity_mappings(
        [
            {
                "sport_key": "nfl",
                "entity_type": "event",
                "provider": source_key,
                "provider_id": str(event["provider_event_id"]),
                "canonical_key": candidate["canonical_key"],
                "mapping_status": "matched",
                "valid_from": observed_at,
                "valid_to": None,
                "evidence": {
                    "method": "unique_team_kickoff_match",
                    "provider_commence_time": str(event["commence_time"]),
                },
            }
        ]
    )
    return {"status": "matched", "candidate": candidate}


def _resolve_team(identity: dict[str, Any]) -> dict[str, Any]:
    keys = {
        key
        for key in (
            canonical_team_key(identity.get("provider_id")),
            canonical_team_key(identity.get("name")),
        )
        if key is not None
    }
    if len(keys) != 1:
        return {"status": "unmatched", "candidate_keys": sorted(keys)}
    return {"status": "matched", "canonical_key": next(iter(keys))}


def _resolve_mapped_identity(
    provider_id: str,
    *,
    provider_name: str | None = None,
    entity_type: str,
    source_key: str,
    store: NFLContextStore,
    observed_at: datetime,
) -> dict[str, Any]:
    if source_key == "nflverse" and entity_type == "player":
        canonical_gsis_id = str(provider_id).strip()
        if canonical_gsis_id.startswith("00-") and canonical_gsis_id[3:].isdigit():
            return {
                "status": "matched",
                "canonical_key": f"nfl:player:{canonical_gsis_id}",
            }
    overrides = store.fetch_nfl_context_identity_overrides(
        source_key=source_key,
        entity_type=entity_type,
        provider_id=str(provider_id),
        observed_at=observed_at,
    )
    records = overrides or store.fetch_sports_provider_identity_mappings(
        sport_key="nfl",
        entity_type=entity_type,
        provider=source_key,
        provider_id=str(provider_id),
        observed_at=observed_at,
    )
    if not records and entity_type == "player" and provider_name:
        records = store.fetch_sports_provider_identity_mappings(
            sport_key="nfl",
            entity_type="player",
            provider=NFLVERSE_NAME_PROVIDER,
            provider_id=normalize_identity(provider_name),
            observed_at=observed_at,
        )
    matched = {
        record["canonical_key"] for record in records if record.get("mapping_status") == "matched"
    }
    if any(record.get("mapping_status") == "ambiguous" for record in records) or len(matched) > 1:
        return {"status": "ambiguous", "candidate_keys": sorted(matched)}
    if len(matched) == 1:
        return {"status": "matched", "canonical_key": next(iter(matched))}
    return {"status": "unmatched", "candidate_keys": []}


def _resolve_venue(
    identity: dict[str, Any],
    *,
    canonical_event: dict[str, Any],
    source_key: str,
    store: NFLContextStore,
    observed_at: datetime,
) -> dict[str, Any]:
    event_venue = canonical_event.get("venue_key")
    asserted = identity.get("canonical_key")
    if asserted and event_venue and str(asserted) == str(event_venue):
        return {"status": "matched", "canonical_key": str(event_venue)}
    resolution = _resolve_mapped_identity(
        str(identity["provider_id"]),
        provider_name=identity["name"],
        entity_type="venue",
        source_key=source_key,
        store=store,
        observed_at=observed_at,
    )
    if resolution["status"] == "matched" and event_venue:
        if resolution["canonical_key"] != str(event_venue):
            return {
                "status": "ambiguous",
                "candidate_keys": [resolution["canonical_key"], str(event_venue)],
            }
    return resolution


def _temporal_reason(
    record: dict[str, Any],
    *,
    published_at: datetime,
    observed_at: datetime,
    fetched_at: datetime,
    provider_updated_at: datetime | None,
    canonical_event_start: datetime,
) -> str | None:
    if observed_at > fetched_at:
        return "future_observation"
    if published_at > fetched_at:
        return "future_publication"
    if published_at > observed_at:
        return "publication_after_observation"
    if provider_updated_at and provider_updated_at > fetched_at:
        return "future_provider_timestamp"
    knowledge_times = [published_at, observed_at, fetched_at]
    if provider_updated_at:
        knowledge_times.append(provider_updated_at)
    facts = record["facts"]
    for field in ("forecast_issued_at", "prior_sample_end_at"):
        if field in facts:
            value = _parse_time(facts[field], f"facts.{field}")
            if value > fetched_at:
                return "future_provider_timestamp"
            knowledge_times.append(value)
    if any(value >= canonical_event_start for value in knowledge_times):
        return "post_kickoff"
    return None


def _cutoff_exclusion(record: dict[str, Any], *, as_of: datetime, valid_at: datetime) -> str | None:
    for field in ("published_at", "observed_at", "fetched_at", "provider_updated_at"):
        value = _optional_time(record.get(field), field)
        if value and value > as_of:
            return f"{field}_after_cutoff"
    facts = record.get("facts") or {}
    for field in ("forecast_issued_at", "prior_sample_end_at"):
        value = _optional_time(facts.get(field), f"facts.{field}")
        if value and value > as_of:
            return f"{field}_after_cutoff"
    valid_from = _optional_time(record.get("valid_from"), "valid_from")
    valid_to = _optional_time(record.get("valid_to"), "valid_to")
    if valid_from and valid_at < valid_from:
        return "not_yet_valid"
    if valid_to and valid_at > valid_to:
        return "no_longer_valid"
    return None


def _record_order(record: dict[str, Any]) -> tuple[datetime, datetime, int]:
    return (
        _parse_time(record["observed_at"], "observed_at"),
        _parse_time(record["fetched_at"], "fetched_at"),
        int(record.get("id") or 0),
    )


def _selected_sort_key(record: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(record["context_family"]),
        str(record.get("team_key") or ""),
        str(record.get("participant_key") or ""),
        str(record.get("venue_key") or ""),
    )


def _quarantine_record(
    record: dict[str, Any],
    *,
    source_key: str,
    raw_payload_id: int,
    fetched_at: datetime,
    published_at: datetime,
    observed_at: datetime,
    event_start: datetime,
    reason_code: str,
    details: dict[str, Any],
    provider_entity_id: str | None = None,
    provider_entity_name: str | None = None,
) -> dict[str, Any]:
    return {
        "sport_key": "nfl",
        "source_key": source_key,
        "context_family": str(record["family"]),
        "provider_record_id": str(record["record_id"]),
        "provider_event_id": str(record["event"]["provider_event_id"]),
        "provider_entity_id": provider_entity_id,
        "provider_entity_name": provider_entity_name,
        "reason_code": reason_code,
        "published_at": published_at,
        "observed_at": observed_at,
        "fetched_at": fetched_at,
        "provider_event_start": event_start,
        "raw_provider_payload_id": raw_payload_id,
        "details": details,
    }


def _identity_quarantine(
    record: dict[str, Any],
    *,
    identity: dict[str, Any],
    details: dict[str, Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    return _quarantine_record(
        record,
        provider_entity_id=str(identity.get("provider_id") or "") or None,
        provider_entity_name=str(identity.get("name") or "") or None,
        details=details or {},
        **kwargs,
    )


def _source_confidence(facts: dict[str, Any]) -> float | None:
    value = facts.get("source_confidence")
    return float(value) if value is not None else None


def _validate_endpoint(endpoint: str) -> None:
    if not endpoint.startswith("/") or "?" in endpoint or "#" in endpoint:
        raise ValueError("context endpoint must be a credential-free path")


def _validate_source_url(url: str, contract: NFLContextSourceContract) -> None:
    if contract.allowed_source_hosts:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in contract.allowed_source_hosts:
            raise NFLContextSchemaDriftError(
                f"source_url is outside the approved host set for {contract.source_key}"
            )
    elif not url.startswith("repo://"):
        raise NFLContextSchemaDriftError("manual context source_url must use repo://")


def _require_exact_keys(value: dict[str, Any], expected: frozenset[str], label: str) -> None:
    missing = sorted(expected - value.keys())
    unexpected = sorted(value.keys() - expected)
    if missing or unexpected:
        pieces = []
        if missing:
            pieces.append("missing " + ", ".join(missing))
        if unexpected:
            pieces.append("unexpected " + ", ".join(unexpected))
        raise NFLContextSchemaDriftError(f"{label} schema drift: {'; '.join(pieces)}")


def _bounded_probability(value: object) -> bool:
    return (
        not isinstance(value, bool) and isinstance(value, (int, float)) and 0 <= float(value) <= 1
    )


def _optional_time(value: object, label: str) -> datetime | None:
    return None if value in (None, "") else _parse_time(value, label)


def _parse_time(value: object, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise NFLContextSchemaDriftError(f"{label} must be an RFC 3339 timestamp") from exc
    return _require_aware(parsed, label)


def _require_aware(value: datetime, label: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise NFLContextSchemaDriftError(f"{label} must include a timezone")
    return value
