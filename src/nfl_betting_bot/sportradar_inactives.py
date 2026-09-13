from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Protocol

from mlb_betting_bot.clients.sportradar_nfl import SportradarNFLClient
from nfl_betting_bot.context import (
    NFLContextResponse,
    ingest_nfl_context_snapshot,
)
from nfl_betting_bot.identity import (
    NFLVERSE_NAME_PROVIDER,
    match_provider_event,
    normalize_identity,
    team_display_name,
)


SPORTRADAR_NFL_SOURCE_KEY = "sportradar_nfl_official"
SPORTRADAR_NFL_SOURCE_URL = "https://api.sportradar.com/nfl/official/production/v7/en"
SPORTRADAR_INACTIVE_VERSION = "nfl-sportradar-inactives-v0.1.0"
_GAME_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_PREGAME_GAME_STATUSES = frozenset({"scheduled", "created"})


class NFLInactiveContractError(ValueError):
    """Raised before persistence when an inactive feed cannot prove its contract."""


class NFLInactiveStore(Protocol):
    def fetch_canonical_sports_events(self, **kwargs: Any) -> list[dict[str, Any]]: ...

    def fetch_sports_provider_event_mappings(self, **kwargs: Any) -> list[dict[str, Any]]: ...

    def fetch_sports_provider_identity_mappings(self, **kwargs: Any) -> list[dict[str, Any]]: ...

    def fetch_nfl_context_identity_overrides(self, **kwargs: Any) -> list[dict[str, Any]]: ...

    def upsert_sports_provider_identity_mappings(
        self, records: Iterable[dict[str, Any]]
    ) -> int: ...

    def save_raw_payload(
        self,
        provider: str,
        endpoint: str,
        params: dict[str, Any],
        payload: dict[str, Any],
    ) -> int: ...

    def claim_provider_requests(self, **kwargs: Any) -> dict[str, Any]: ...

    def claim_scheduled_run(self, **kwargs: Any) -> dict[str, Any] | None: ...

    def finish_scheduled_run(self, run_id: str, **kwargs: Any) -> None: ...


@dataclass(frozen=True)
class NFLInactiveCaptureJob:
    canonical_event_id: str
    canonical_key: str
    nflverse_game_id: str
    provider_event_id: str
    kickoff: datetime
    dispatch_at: datetime
    expires_at: datetime

    @property
    def run_key(self) -> str:
        return f"nfl-inactives:{SPORTRADAR_NFL_SOURCE_KEY}:{self.nflverse_game_id}:t75"


@dataclass(frozen=True)
class NFLInactiveCapturePlan:
    jobs: tuple[NFLInactiveCaptureJob, ...]
    blockers: tuple[dict[str, str], ...]


def build_sportradar_event_mappings(
    schedule_payload: dict[str, Any],
    canonical_events: Iterable[dict[str, Any]],
    *,
    observed_at: datetime,
) -> tuple[tuple[dict[str, Any], ...], tuple[dict[str, str], ...]]:
    """Match a licensed weekly schedule to nflverse events without guessing."""

    observed = _aware(observed_at, "observed_at")
    games = _weekly_games(schedule_payload)
    candidates = list(canonical_events)
    mappings: list[dict[str, Any]] = []
    blockers: list[dict[str, str]] = []
    seen_provider_ids: set[str] = set()
    seen_canonical_keys: set[str] = set()
    for game in games:
        event = _schedule_event(game)
        provider_id = event["provider_event_id"]
        if provider_id in seen_provider_ids:
            raise NFLInactiveContractError("Sportradar schedule contains duplicate game ids")
        seen_provider_ids.add(provider_id)
        resolution = match_provider_event(event, candidates, tolerance=timedelta(minutes=5))
        if resolution["status"] != "matched":
            blockers.append(
                {
                    "provider_event_id": provider_id,
                    "reason_code": f"{resolution['status']}_event",
                }
            )
            continue
        candidate = resolution["candidate"]
        canonical_key = str(candidate["canonical_key"])
        if canonical_key in seen_canonical_keys:
            raise NFLInactiveContractError("multiple Sportradar games matched one canonical event")
        seen_canonical_keys.add(canonical_key)
        mappings.append(
            {
                "sport_key": "nfl",
                "entity_type": "event",
                "provider": SPORTRADAR_NFL_SOURCE_KEY,
                "provider_id": provider_id,
                "canonical_key": canonical_key,
                "mapping_status": "matched",
                "valid_from": observed,
                "valid_to": None,
                "evidence": {
                    "method": "unique_team_kickoff_match",
                    "provider_commence_time": event["commence_time"],
                    "source_contract": SPORTRADAR_INACTIVE_VERSION,
                },
            }
        )
    return tuple(mappings), tuple(blockers)


def plan_sportradar_inactive_capture(
    canonical_events: Iterable[dict[str, Any]],
    event_mappings: Iterable[dict[str, Any]],
    *,
    dispatch_minutes_before_kickoff: int = 75,
    expires_minutes_before_kickoff: int = 45,
) -> NFLInactiveCapturePlan:
    """Create one durable, event-specific inactive request per mapped game."""

    if not 60 <= dispatch_minutes_before_kickoff <= 90:
        raise ValueError("inactive dispatch must be between 60 and 90 minutes before kickoff")
    if not 1 <= expires_minutes_before_kickoff < dispatch_minutes_before_kickoff:
        raise ValueError("inactive expiry must follow dispatch and precede kickoff")
    provider_ids: dict[str, list[str]] = {}
    for mapping in event_mappings:
        if mapping.get("mapping_status") == "matched":
            provider_ids.setdefault(str(mapping["canonical_key"]), []).append(
                str(mapping["provider_id"])
            )
    jobs: list[NFLInactiveCaptureJob] = []
    blockers: list[dict[str, str]] = []
    for event in canonical_events:
        canonical_key = str(event.get("canonical_key") or "")
        matches = sorted(set(provider_ids.get(canonical_key, [])))
        nflverse_game_id = str(event.get("provider_event_id") or "")
        if len(matches) != 1:
            blockers.append(
                {
                    "nflverse_game_id": nflverse_game_id,
                    "reason_code": (
                        "missing_sportradar_event_mapping"
                        if not matches
                        else "ambiguous_sportradar_event_mapping"
                    ),
                }
            )
            continue
        kickoff = _aware(event.get("scheduled_start"), "scheduled_start")
        jobs.append(
            NFLInactiveCaptureJob(
                canonical_event_id=str(event["id"]),
                canonical_key=canonical_key,
                nflverse_game_id=nflverse_game_id,
                provider_event_id=matches[0],
                kickoff=kickoff,
                dispatch_at=kickoff - timedelta(minutes=dispatch_minutes_before_kickoff),
                expires_at=kickoff - timedelta(minutes=expires_minutes_before_kickoff),
            )
        )
    return NFLInactiveCapturePlan(
        jobs=tuple(sorted(jobs, key=lambda job: (job.dispatch_at, job.nflverse_game_id))),
        blockers=tuple(sorted(blockers, key=lambda row: row["nflverse_game_id"])),
    )


def build_sportradar_inactive_context(
    canonical_event: dict[str, Any],
    *,
    roster_payload: dict[str, Any],
    fetched_at: datetime,
) -> dict[str, Any]:
    """Normalize a complete pregame Game Roster response into inactive facts."""

    captured = _aware(fetched_at, "fetched_at").astimezone(timezone.utc)
    kickoff = _aware(canonical_event.get("scheduled_start"), "scheduled_start").astimezone(
        timezone.utc
    )
    if captured >= kickoff:
        raise NFLInactiveContractError("inactive roster must be captured before kickoff")
    provider_game_id = _uuid(roster_payload.get("id"), "roster.id")
    scheduled = _timestamp(roster_payload.get("scheduled"), "roster.scheduled")
    if abs((scheduled - kickoff).total_seconds()) > 300:
        raise NFLInactiveContractError("roster kickoff does not match the canonical event")
    game_status = str(roster_payload.get("status") or "").strip().lower()
    if game_status not in _PREGAME_GAME_STATUSES:
        raise NFLInactiveContractError("roster is not a pregame declaration")

    expected = {
        "home": str(canonical_event.get("home_participant_key") or ""),
        "away": str(canonical_event.get("away_participant_key") or ""),
    }
    records: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for side in ("home", "away"):
        team = roster_payload.get(side)
        if not isinstance(team, dict):
            raise NFLInactiveContractError(f"roster.{side} must be an object")
        alias = str(team.get("alias") or "").strip().upper()
        team_name = team_display_name(alias)
        if team_name is None or f"nfl:team:{alias}" != expected[side]:
            raise NFLInactiveContractError(f"roster.{side} does not match the canonical event")
        team_id = _uuid(team.get("id"), f"roster.{side}.id")
        players = team.get("players")
        if not isinstance(players, list):
            raise NFLInactiveContractError(f"roster.{side}.players must be a list")
        player_ids = [
            _uuid(player.get("id"), f"roster.{side}.player.id")
            for player in players
            if isinstance(player, dict)
        ]
        if len(player_ids) < 45 or len(player_ids) != len(players):
            raise NFLInactiveContractError(f"roster.{side} does not contain a complete game roster")
        if len(set(player_ids)) != len(player_ids):
            raise NFLInactiveContractError(f"roster.{side} contains duplicate players")
        inactive = [
            player
            for player in players
            if isinstance(player, dict)
            and str(player.get("status") or "").strip().lower() == "deactivated"
        ]
        if not 1 <= len(inactive) <= 15:
            raise NFLInactiveContractError(
                f"roster.{side} does not contain a complete inactive declaration"
            )
        counts[side] = len(inactive)
        for player in inactive:
            player_id = _uuid(player.get("id"), f"roster.{side}.player.id")
            player_name = str(player.get("name") or "").strip()
            if not player_name:
                raise NFLInactiveContractError(f"roster.{side}.player.name is required")
            records.append(
                {
                    "record_id": f"{provider_game_id}:{team_id}:{player_id}:inactive",
                    "family": "inactive",
                    # The feed does not expose a per-list publication timestamp.
                    # Local capture is therefore the conservative first-known time.
                    "published_at": captured.isoformat(),
                    "observed_at": captured.isoformat(),
                    "provider_updated_at": None,
                    "valid_from": captured.isoformat(),
                    "valid_to": kickoff.isoformat(),
                    "event": {
                        "provider_event_id": provider_game_id,
                        "commence_time": scheduled.isoformat(),
                        "home_team": team_display_name(expected["home"]),
                        "away_team": team_display_name(expected["away"]),
                    },
                    "team": {"provider_id": alias, "name": team_name},
                    "player": {"provider_id": player_id, "name": player_name},
                    "venue": None,
                    "facts": {
                        "is_active": False,
                        "position": str(player.get("position") or "").strip() or None,
                        "provider_player_status": "deactivated",
                        "provider_in_game_status": (
                            str(player.get("in_game_status") or "").strip().lower() or None
                        ),
                        "provider_game_status": game_status,
                        "publication_time_semantics": ("local_capture_is_first_known_time"),
                        "source_confidence": 1.0,
                    },
                }
            )
    return {
        "schema_version": 1,
        "sport_key": "nfl",
        "source_key": SPORTRADAR_NFL_SOURCE_KEY,
        "source_url": f"{SPORTRADAR_NFL_SOURCE_URL}/games/{provider_game_id}/roster.json",
        "records": records,
        "inactive_counts": counts,
    }


def validate_sportradar_inactive_player_identities(
    payload: dict[str, Any],
    *,
    store: NFLInactiveStore,
    observed_at: datetime,
) -> None:
    """Require every declared inactive to resolve before any context row is accepted."""

    observed = _aware(observed_at, "observed_at")
    unresolved: list[str] = []
    records = payload.get("records")
    if not isinstance(records, list):
        raise NFLInactiveContractError("normalized inactive records are missing")
    for record in records:
        player = record.get("player") if isinstance(record, dict) else None
        if not isinstance(player, dict):
            raise NFLInactiveContractError("normalized inactive player identity is missing")
        provider_id = str(player.get("provider_id") or "")
        provider_name = str(player.get("name") or "")
        mappings = store.fetch_nfl_context_identity_overrides(
            source_key=SPORTRADAR_NFL_SOURCE_KEY,
            entity_type="player",
            provider_id=provider_id,
            observed_at=observed,
        ) or store.fetch_sports_provider_identity_mappings(
            sport_key="nfl",
            entity_type="player",
            provider=SPORTRADAR_NFL_SOURCE_KEY,
            provider_id=provider_id,
            observed_at=observed,
        )
        if not mappings:
            mappings = store.fetch_sports_provider_identity_mappings(
                sport_key="nfl",
                entity_type="player",
                provider=NFLVERSE_NAME_PROVIDER,
                provider_id=normalize_identity(provider_name),
                observed_at=observed,
            )
        matched = {
            str(mapping["canonical_key"])
            for mapping in mappings
            if mapping.get("mapping_status") == "matched"
        }
        ambiguous = any(
            mapping.get("mapping_status") == "ambiguous" for mapping in mappings
        )
        if ambiguous or len(matched) != 1:
            unresolved.append(provider_id)
    if unresolved:
        raise NFLInactiveContractError(
            f"inactive roster has {len(unresolved)} unresolved player identities"
        )


def run_sportradar_inactive_cycle(
    *,
    store: NFLInactiveStore,
    client: SportradarNFLClient,
    canonical_events: list[dict[str, Any]],
    season: int,
    season_type: str,
    week: int,
    as_of: datetime,
    daily_request_budget: int,
    recovery_reserve: int,
    lease_seconds: int = 900,
) -> dict[str, Any]:
    """Sync one week and execute due T75 roster jobs through durable request gates."""

    now = _aware(as_of, "as_of").astimezone(timezone.utc)
    if not canonical_events:
        return _cycle_summary(now, status="no_events")
    schedule_calls = 0
    roster_calls = 0
    errors: list[dict[str, str]] = []
    sync_key = f"nfl-inactives:{SPORTRADAR_NFL_SOURCE_KEY}:schedule:{season}:{season_type}:{week}"
    mapping_sync_at = min(
        _aware(event["scheduled_start"], "scheduled_start") for event in canonical_events
    ) - timedelta(days=6)
    sync = None
    if now >= mapping_sync_at:
        sync = store.claim_scheduled_run(
            source=SPORTRADAR_NFL_SOURCE_KEY,
            task_id="weekly_schedule_mapping",
            run_key=sync_key,
            scheduled_for=mapping_sync_at,
            request={"season": season, "season_type": season_type, "week": week},
            lease_seconds=lease_seconds,
            max_attempts=3,
        )
    if sync is not None:
        quota = _claim_request(
            store,
            now=now,
            category="nfl_schedule",
            daily_request_budget=daily_request_budget,
            recovery_reserve=recovery_reserve,
            category_limit=3,
        )
        if not quota["allowed"]:
            store.finish_scheduled_run(
                sync["id"], status="error", error="provider_daily_request_limit"
            )
            errors.append({"run_key": sync_key, "reason_code": "provider_daily_request_limit"})
        else:
            try:
                schedule_calls += 1
                response = client.fetch_weekly_schedule(
                    season=season, season_type=season_type, week=week
                )
                if not isinstance(response.payload, dict):
                    raise NFLInactiveContractError("weekly schedule response must be an object")
                raw_id = store.save_raw_payload(
                    provider=SPORTRADAR_NFL_SOURCE_KEY,
                    endpoint=f"/games/{season}/{season_type}/{week}/schedule.json",
                    params={"contract_version": SPORTRADAR_INACTIVE_VERSION},
                    payload=response.payload,
                )
                mappings, mapping_blockers = build_sportradar_event_mappings(
                    response.payload, canonical_events, observed_at=now
                )
                enriched = [
                    {
                        **mapping,
                        "evidence": {
                            **mapping["evidence"],
                            "raw_provider_payload_id": raw_id,
                        },
                    }
                    for mapping in mappings
                ]
                if enriched:
                    store.upsert_sports_provider_identity_mappings(enriched)
                if mapping_blockers:
                    raise NFLInactiveContractError(
                        f"weekly schedule has {len(mapping_blockers)} unresolved event mappings"
                    )
            except Exception as exc:
                store.finish_scheduled_run(
                    sync["id"],
                    status="error",
                    error=type(exc).__name__,
                    retry_delay_seconds=300,
                )
                errors.append({"run_key": sync_key, "reason_code": type(exc).__name__})
            else:
                store.finish_scheduled_run(
                    sync["id"],
                    status="success",
                    result={"mapped_events": len(enriched), "raw_provider_payload_id": raw_id},
                )

    mappings = store.fetch_sports_provider_event_mappings(
        sport_key="nfl",
        provider=SPORTRADAR_NFL_SOURCE_KEY,
        canonical_keys=tuple(str(event["canonical_key"]) for event in canonical_events),
    )
    plan = plan_sportradar_inactive_capture(canonical_events, mappings)
    executed: list[dict[str, Any]] = []
    for job in plan.jobs:
        if not job.dispatch_at <= now <= job.expires_at:
            continue
        claim = store.claim_scheduled_run(
            source=SPORTRADAR_NFL_SOURCE_KEY,
            task_id="game_day_inactives",
            run_key=job.run_key,
            scheduled_for=job.dispatch_at,
            request={
                "nflverse_game_id": job.nflverse_game_id,
                "provider_event_id": job.provider_event_id,
                "kickoff": job.kickoff.isoformat(),
            },
            lease_seconds=lease_seconds,
            max_attempts=2,
        )
        if claim is None:
            continue
        request_category = "nfl_inactives" if int(claim["attempt"]) == 1 else "recovery"
        quota = _claim_request(
            store,
            now=now,
            category=request_category,
            daily_request_budget=daily_request_budget,
            recovery_reserve=recovery_reserve,
            category_limit=(
                max(1, daily_request_budget - recovery_reserve)
                if request_category == "nfl_inactives"
                else max(1, recovery_reserve)
            ),
        )
        if not quota["allowed"]:
            store.finish_scheduled_run(
                claim["id"], status="error", error="provider_daily_request_limit"
            )
            errors.append({"run_key": job.run_key, "reason_code": "provider_daily_request_limit"})
            continue
        try:
            roster_calls += 1
            response = client.fetch_game_roster(game_id=job.provider_event_id)
            if not isinstance(response.payload, dict):
                raise NFLInactiveContractError("game roster response must be an object")
            raw_roster_id = store.save_raw_payload(
                provider=SPORTRADAR_NFL_SOURCE_KEY,
                endpoint=f"/games/{job.provider_event_id}/roster.json",
                params={
                    "contract_version": SPORTRADAR_INACTIVE_VERSION,
                    "transport": "licensed_api",
                },
                payload={**response.payload, "local_fetched_at": now.isoformat()},
            )
            event = next(
                event for event in canonical_events if str(event["id"]) == job.canonical_event_id
            )
            payload = build_sportradar_inactive_context(
                event, roster_payload=response.payload, fetched_at=now
            )
            inactive_counts = payload.pop("inactive_counts")
            validate_sportradar_inactive_player_identities(
                payload, store=store, observed_at=now
            )
            result = ingest_nfl_context_snapshot(
                NFLContextResponse(payload=payload, fetched_at=now),
                store=store,
                source_key=SPORTRADAR_NFL_SOURCE_KEY,
                endpoint=f"/games/{job.provider_event_id}/roster.json",
                raw_provider_payload_id=raw_roster_id,
            )
            if result.quarantined:
                raise NFLInactiveContractError("inactive roster contains unresolved identities")
        except Exception as exc:
            store.finish_scheduled_run(
                claim["id"],
                status="error",
                error=type(exc).__name__,
                retry_delay_seconds=60,
            )
            errors.append({"run_key": job.run_key, "reason_code": type(exc).__name__})
        else:
            outcome = {
                "run_key": job.run_key,
                "nflverse_game_id": job.nflverse_game_id,
                "inactive_counts": inactive_counts,
                "records_seen": result.records_seen,
                "snapshots_inserted": result.snapshots_inserted,
                "duplicate_snapshots": result.duplicate_snapshots,
                "quarantined": result.quarantined,
            }
            store.finish_scheduled_run(claim["id"], status="success", result=outcome)
            executed.append(outcome)
    cycle_status = "error" if errors else "mapping_blocked" if plan.blockers else "ok"
    return {
        "schema_version": 1,
        "collection_version": SPORTRADAR_INACTIVE_VERSION,
        "as_of": now.isoformat(),
        "status": cycle_status,
        "scheduled_games": len(canonical_events),
        "planned_roster_jobs": len(plan.jobs),
        "mapping_blockers": list(plan.blockers),
        "executed": executed,
        "errors": errors,
        "provider_requests_made": schedule_calls + roster_calls,
        "schedule_requests_made": schedule_calls,
        "roster_requests_made": roster_calls,
        "paid_credits_used": 0,
        "licensed_provider_requests_made": schedule_calls + roster_calls,
        "stakes_enabled": False,
        "stake_units": 0,
    }


def _claim_request(
    store: NFLInactiveStore,
    *,
    now: datetime,
    category: str,
    daily_request_budget: int,
    recovery_reserve: int,
    category_limit: int,
) -> dict[str, Any]:
    return store.claim_provider_requests(
        provider=SPORTRADAR_NFL_SOURCE_KEY,
        usage_date=now.date(),
        category=category,
        requests=1,
        requests_limit=daily_request_budget,
        recovery_reserve=recovery_reserve,
        category_limit=category_limit,
    )


def _cycle_summary(now: datetime, *, status: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "collection_version": SPORTRADAR_INACTIVE_VERSION,
        "as_of": now.isoformat(),
        "status": status,
        "scheduled_games": 0,
        "planned_roster_jobs": 0,
        "mapping_blockers": [],
        "executed": [],
        "errors": [],
        "provider_requests_made": 0,
        "schedule_requests_made": 0,
        "roster_requests_made": 0,
        "paid_credits_used": 0,
        "licensed_provider_requests_made": 0,
        "stakes_enabled": False,
        "stake_units": 0,
    }


def _weekly_games(payload: dict[str, Any]) -> list[dict[str, Any]]:
    week = payload.get("week")
    games = week.get("games") if isinstance(week, dict) else None
    if not isinstance(games, list) or not games:
        raise NFLInactiveContractError("weekly schedule is missing week.games")
    if not all(isinstance(game, dict) for game in games):
        raise NFLInactiveContractError("weekly schedule games must be objects")
    return games


def _schedule_event(game: dict[str, Any]) -> dict[str, Any]:
    home = game.get("home")
    away = game.get("away")
    if not isinstance(home, dict) or not isinstance(away, dict):
        raise NFLInactiveContractError("weekly schedule game teams are missing")
    provider_id = _uuid(game.get("id"), "schedule.game.id")
    scheduled = _timestamp(game.get("scheduled"), "schedule.game.scheduled")
    home_alias = str(home.get("alias") or "").strip()
    away_alias = str(away.get("alias") or "").strip()
    if not home_alias or not away_alias:
        raise NFLInactiveContractError("weekly schedule game aliases are missing")
    return {
        "provider_event_id": provider_id,
        "commence_time": scheduled.isoformat(),
        "home_team": home_alias,
        "away_team": away_alias,
    }


def _uuid(value: object, label: str) -> str:
    normalized = str(value or "").strip().lower()
    if _GAME_ID.fullmatch(normalized) is None:
        raise NFLInactiveContractError(f"{label} must be a UUID")
    return normalized


def _timestamp(value: object, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise NFLInactiveContractError(f"{label} must be an ISO 8601 timestamp") from exc
    return _aware(parsed, label).astimezone(timezone.utc)


def _aware(value: object, label: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise NFLInactiveContractError(f"{label} must be timezone-aware")
    return value
