from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Protocol

from nfl_betting_bot.polymarket import (
    NFLPolymarketContractError,
    ingest_polymarket_nfl,
)
from nfl_betting_bot.prospective import (
    NFLProspectiveContractError,
    build_nfl_prospective_capture_plan,
    validate_nfl_prospective_cohort_manifest,
)


NFL_POLYMARKET_SCHEDULER_VERSION = "nfl-polymarket-cutoffs-v0.1.0"
NFL_POLYMARKET_SCHEDULER_SOURCE = "polymarket_us_nfl_public"


class NFLPolymarketSchedulerStore(Protocol):
    def claim_scheduled_run(self, **kwargs: Any) -> dict[str, Any] | None: ...

    def finish_scheduled_run(self, run_id: str, **kwargs: Any) -> None: ...


@dataclass(frozen=True)
class NFLPolymarketCaptureJob:
    cohort_key: str
    cohort_manifest_sha256: str
    snapshot_role: str
    canonical_event_ids: tuple[str, ...]
    nflverse_game_ids: tuple[str, ...]
    dispatch_at: datetime
    requested_snapshot_at: datetime
    expires_at: datetime
    start_at: datetime
    end_at: datetime
    run_key: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NFLPolymarketCapturePlan:
    jobs: tuple[NFLPolymarketCaptureJob, ...]
    blockers: tuple[dict[str, Any], ...]
    provider_requests_made: int = 0
    paid_credits_used: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "scheduler_version": NFL_POLYMARKET_SCHEDULER_VERSION,
            "jobs": [job.as_dict() for job in self.jobs],
            "blockers": list(self.blockers),
            "provider_requests_made": self.provider_requests_made,
            "paid_credits_used": self.paid_credits_used,
        }


def build_nfl_polymarket_cutoff_plan(
    canonical_events: Iterable[dict[str, Any]],
    *,
    manifest: dict[str, Any],
) -> NFLPolymarketCapturePlan:
    """Bind public main-market snapshots to an immutable prospective cohort schedule."""

    validate_nfl_prospective_cohort_manifest(manifest)
    events = [dict(event) for event in canonical_events]
    by_id = {str(event.get("id")): event for event in events}
    if len(by_id) != len(events):
        raise NFLProspectiveContractError("canonical event IDs must be unique")

    # The shared cutoff planner requires a provider event identity for prop requests.
    # Public Polymarket scheduling does not use that identity, so the canonical
    # nflverse ID is injected only to expose the cohort's already-frozen cutoffs.
    schedule_events = [
        {
            **event,
            "odds_provider_event_id": str(event.get("provider_event_id") or ""),
        }
        for event in events
    ]
    prospective_plan = build_nfl_prospective_capture_plan(
        schedule_events,
        manifest=manifest,
    )

    buckets: dict[
        tuple[str, datetime, datetime, datetime],
        dict[str, set[str]],
    ] = {}
    for request in prospective_plan.requests:
        key = (
            request.snapshot_role,
            request.dispatch_at,
            request.target_at,
            request.expires_at,
        )
        bucket = buckets.setdefault(
            key,
            {"canonical_event_ids": set(), "nflverse_game_ids": set()},
        )
        bucket["canonical_event_ids"].update(request.canonical_event_ids)
        bucket["nflverse_game_ids"].update(request.nflverse_game_ids)

    jobs: list[NFLPolymarketCaptureJob] = []
    for (role, dispatch_at, target_at, expires_at), identity in sorted(
        buckets.items(), key=lambda item: (item[0][1], item[0][0])
    ):
        canonical_ids = tuple(sorted(identity["canonical_event_ids"]))
        game_ids = tuple(sorted(identity["nflverse_game_ids"]))
        scoped_events = [by_id[event_id] for event_id in canonical_ids]
        kickoffs = [_aware(event["scheduled_start"], "scheduled_start") for event in scoped_events]
        run_identity = {
            "scheduler_version": NFL_POLYMARKET_SCHEDULER_VERSION,
            "snapshot_role": role,
            "canonical_event_ids": canonical_ids,
            "requested_snapshot_at": target_at,
        }
        jobs.append(
            NFLPolymarketCaptureJob(
                cohort_key=str(manifest["cohort_key"]),
                cohort_manifest_sha256=str(manifest["manifest_sha256"]),
                snapshot_role=role,
                canonical_event_ids=canonical_ids,
                nflverse_game_ids=game_ids,
                dispatch_at=dispatch_at,
                requested_snapshot_at=target_at,
                expires_at=expires_at,
                start_at=min(kickoffs) - timedelta(minutes=15),
                end_at=max(kickoffs) + timedelta(minutes=15),
                run_key=f"nfl-polymarket:{_sha256(run_identity)}",
            )
        )

    return NFLPolymarketCapturePlan(
        jobs=tuple(jobs),
        blockers=prospective_plan.blockers,
    )


def due_nfl_polymarket_jobs(
    plan: NFLPolymarketCapturePlan,
    *,
    as_of: datetime,
) -> tuple[NFLPolymarketCaptureJob, ...]:
    """Return jobs inside their predeclared no-backfill dispatch window."""

    now = _aware(as_of, "as_of")
    return tuple(
        job for job in plan.jobs if job.dispatch_at <= now <= job.expires_at
    )


def execute_nfl_polymarket_capture_job(
    job: NFLPolymarketCaptureJob,
    *,
    settings: Any,
    store: NFLPolymarketSchedulerStore,
    canonical_events: Iterable[dict[str, Any]],
    as_of: datetime,
    client: Any | None = None,
    lease_seconds: int = 180,
) -> dict[str, Any]:
    """Execute one durable public capture without credentials, credits, or order APIs."""

    now = _aware(as_of, "as_of")
    if not job.dispatch_at <= now <= job.expires_at:
        raise NFLPolymarketContractError("Polymarket cutoff job is outside its safe window")
    events_by_id = {str(event.get("id")): dict(event) for event in canonical_events}
    if set(events_by_id) != set(job.canonical_event_ids):
        raise NFLPolymarketContractError("Polymarket cutoff job event scope drifted")

    claim = store.claim_scheduled_run(
        source=NFL_POLYMARKET_SCHEDULER_SOURCE,
        task_id="nfl_main_market_cutoff",
        run_key=job.run_key,
        scheduled_for=job.requested_snapshot_at,
        request={
            "scheduler_version": NFL_POLYMARKET_SCHEDULER_VERSION,
            "cohort_key": job.cohort_key,
            "cohort_manifest_sha256": job.cohort_manifest_sha256,
            "snapshot_role": job.snapshot_role,
            "canonical_event_ids": job.canonical_event_ids,
            "nflverse_game_ids": job.nflverse_game_ids,
            "requested_snapshot_at": job.requested_snapshot_at.isoformat(),
            "authenticated_api_used": False,
            "paid_credits_used": 0,
        },
        lease_seconds=lease_seconds,
        max_attempts=3,
    )
    if claim is None:
        return {
            "run_key": job.run_key,
            "status": "already_claimed_or_completed",
            "provider_requests_made": 0,
            "paid_credits_used": 0,
        }

    result: dict[str, Any] | None = None
    try:
        result = ingest_polymarket_nfl(
            settings=settings,
            store=store,
            start_at=job.start_at,
            end_at=job.end_at,
            snapshot_role=job.snapshot_role,
            requested_snapshot_at=job.requested_snapshot_at,
            write=True,
            client=client,
            canonical_events=[events_by_id[event_id] for event_id in job.canonical_event_ids],
        )
        coverage = result["coverage"]
        if int(coverage["matched_events"]) != len(job.canonical_event_ids):
            raise NFLPolymarketContractError("not every scheduled NFL event matched Polymarket")
        if int(coverage["priced_sides"]) != int(coverage["sides"]):
            raise NFLPolymarketContractError("scheduled Polymarket snapshot has unpriced sides")
    except Exception as exc:
        store.finish_scheduled_run(
            claim["id"],
            status="error",
            error=type(exc).__name__,
            retry_delay_seconds=20,
        )
        return {
            "run_key": job.run_key,
            "status": "error",
            "reason_code": type(exc).__name__,
            "provider_requests_made": (
                int(result.get("provider_requests_made") or 0) if result else 0
            ),
            "paid_credits_used": 0,
        }

    outcome = {
        "run_key": job.run_key,
        "status": "success",
        "snapshot_role": job.snapshot_role,
        "canonical_event_ids": job.canonical_event_ids,
        "coverage": coverage,
        "provider_errors": result["provider_errors"],
        "writes": result["writes"],
        "provider_requests_made": int(result["provider_requests_made"]),
        "paid_credits_used": 0,
        "authenticated_api_used": False,
        "order_submission_enabled": False,
    }
    store.finish_scheduled_run(claim["id"], status="success", result=outcome)
    return outcome


def _sha256(value: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _aware(value: Any, field: str) -> datetime:
    if not isinstance(value, datetime):
        try:
            value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise NFLPolymarketContractError(f"{field} must be an ISO timestamp") from exc
    if value.tzinfo is None or value.utcoffset() is None:
        raise NFLPolymarketContractError(f"{field} must include a timezone")
    return value.astimezone(timezone.utc)
