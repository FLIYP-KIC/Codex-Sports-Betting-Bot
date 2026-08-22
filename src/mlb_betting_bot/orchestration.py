from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, time as clock_time, timedelta, timezone
from enum import StrEnum
from typing import Any, Protocol
from zoneinfo import ZoneInfo


class JobAction(StrEnum):
    REFRESH_AND_SCORE = "refresh_and_score"
    COLLECT_CLOSING_LINES = "collect_closing_lines"
    NIGHTLY = "nightly"


@dataclass(frozen=True)
class SchedulerConfig:
    timezone_name: str = "America/Phoenix"
    morning_time: clock_time = clock_time(8, 0)
    nightly_time: clock_time = clock_time(3, 0)
    refresh_minutes: tuple[int, ...] = (60, 30)
    closing_minutes: int = 5
    cohort_minutes: int = 30
    poll_seconds: int = 60
    lease_seconds: int = 3600
    max_attempts: int = 3
    retry_base_seconds: int = 60

    @classmethod
    def from_env(cls) -> SchedulerConfig:
        return cls(
            timezone_name=os.getenv("MLB_BOT_TIMEZONE", cls.timezone_name),
            morning_time=_parse_clock(os.getenv("MLB_BOT_MORNING_TIME", "08:00")),
            nightly_time=_parse_clock(os.getenv("MLB_BOT_NIGHTLY_TIME", "03:00")),
            refresh_minutes=_parse_int_tuple(
                os.getenv("MLB_BOT_REFRESH_MINUTES", "60,30")
            ),
            closing_minutes=_positive_int_env("MLB_BOT_CLOSING_MINUTES", 5),
            cohort_minutes=_positive_int_env("MLB_BOT_COHORT_MINUTES", 30),
            poll_seconds=_positive_int_env("MLB_BOT_SCHEDULER_POLL_SECONDS", 60),
            lease_seconds=_positive_int_env("MLB_BOT_SCHEDULER_LEASE_SECONDS", 3600),
            max_attempts=_positive_int_env("MLB_BOT_SCHEDULER_MAX_ATTEMPTS", 3),
            retry_base_seconds=_positive_int_env(
                "MLB_BOT_SCHEDULER_RETRY_BASE_SECONDS", 60
            ),
        )

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone_name)


@dataclass(frozen=True)
class ScheduledJob:
    run_key: str
    task_id: str
    action: JobAction
    card_date: date
    scheduled_for: datetime
    expires_at: datetime
    stage: str
    game_pks: tuple[int, ...] = ()
    notify: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_key": self.run_key,
            "task_id": self.task_id,
            "action": self.action.value,
            "card_date": self.card_date.isoformat(),
            "scheduled_for": self.scheduled_for.isoformat(),
            "expires_at": self.expires_at.isoformat(),
            "stage": self.stage,
            "game_pks": list(self.game_pks),
            "notify": self.notify,
        }


class SchedulerStore(Protocol):
    def fetch_games(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> list[dict[str, Any]]: ...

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
    ) -> dict[str, Any] | None: ...

    def finish_scheduled_run(
        self,
        run_id: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        retry_delay_seconds: int = 0,
    ) -> None: ...

    def heartbeat_scheduled_run(self, run_id: str) -> bool: ...


class SchedulerOperations(Protocol):
    def refresh_and_score(
        self,
        *,
        card_date: date,
        stage: str,
        notify: bool,
        notification_key: str | None = None,
    ) -> dict[str, Any]: ...

    def collect_closing_lines(
        self,
        *,
        card_date: date,
        game_pks: tuple[int, ...] = (),
    ) -> dict[str, Any]: ...

    def nightly(self, *, card_date: date) -> dict[str, Any]: ...


def build_schedule(
    card_date: date,
    games: Iterable[dict[str, Any]],
    config: SchedulerConfig,
) -> list[ScheduledJob]:
    tz = config.timezone
    start_of_day = datetime.combine(card_date, clock_time.min, tzinfo=tz)
    end_of_day = start_of_day + timedelta(days=1) - timedelta(microseconds=1)
    morning_at = datetime.combine(card_date, config.morning_time, tzinfo=tz)
    next_day = card_date + timedelta(days=1)
    nightly_at = datetime.combine(next_day, config.nightly_time, tzinfo=tz)
    nightly_expires = datetime.combine(next_day, clock_time.max, tzinfo=tz)
    jobs = [
        ScheduledJob(
            run_key=f"{card_date.isoformat()}:morning",
            task_id="scheduled_morning_card",
            action=JobAction.REFRESH_AND_SCORE,
            card_date=card_date,
            scheduled_for=morning_at,
            expires_at=end_of_day,
            stage="morning",
            notify=True,
        ),
        ScheduledJob(
            run_key=f"{card_date.isoformat()}:nightly",
            task_id="scheduled_nightly",
            action=JobAction.NIGHTLY,
            card_date=card_date,
            scheduled_for=nightly_at,
            expires_at=nightly_expires,
            stage="nightly",
        ),
    ]
    for cohort_start, cohort_games in _game_cohorts(games, config.cohort_minutes):
        game_pks = tuple(sorted(int(game["mlb_game_pk"]) for game in cohort_games))
        bucket = cohort_start.astimezone(timezone.utc).strftime("%Y%m%dT%H%MZ")
        for minutes in config.refresh_minutes:
            scheduled_for = cohort_start - timedelta(minutes=minutes)
            jobs.append(
                ScheduledJob(
                    run_key=f"{card_date.isoformat()}:t{minutes}:{bucket}",
                    task_id=f"scheduled_t{minutes}_refresh",
                    action=JobAction.REFRESH_AND_SCORE,
                    card_date=card_date,
                    scheduled_for=scheduled_for,
                    expires_at=cohort_start,
                    stage=f"t{minutes}",
                    game_pks=game_pks,
                    notify=False,
                )
            )
        closing_at = cohort_start - timedelta(minutes=config.closing_minutes)
        jobs.append(
            ScheduledJob(
                run_key=(
                    f"{card_date.isoformat()}:t{config.closing_minutes}-closing:{bucket}"
                ),
                task_id="scheduled_closing_lines",
                action=JobAction.COLLECT_CLOSING_LINES,
                card_date=card_date,
                scheduled_for=closing_at,
                expires_at=cohort_start,
                stage=f"t{config.closing_minutes}_closing",
                game_pks=game_pks,
            )
        )
    return sorted(jobs, key=lambda job: (job.scheduled_for, job.run_key))


def due_jobs(schedule: Iterable[ScheduledJob], as_of: datetime) -> list[ScheduledJob]:
    now = _aware(as_of)
    return [
        job
        for job in schedule
        if job.scheduled_for.astimezone(timezone.utc) <= now.astimezone(timezone.utc)
        <= job.expires_at.astimezone(timezone.utc)
    ]


def plan_cycle(
    store: SchedulerStore,
    *,
    as_of: datetime,
    config: SchedulerConfig,
) -> list[ScheduledJob]:
    now = _aware(as_of).astimezone(config.timezone)
    today = now.date()
    yesterday = today - timedelta(days=1)
    today_games = store.fetch_games(today, today)
    yesterday_games = store.fetch_games(yesterday, yesterday)
    schedule = [
        *build_schedule(today, today_games, config),
        *build_schedule(yesterday, yesterday_games, config),
    ]
    return sorted(due_jobs(schedule, now), key=lambda job: (job.scheduled_for, job.run_key))


def run_scheduler_cycle(
    store: SchedulerStore,
    operations: SchedulerOperations,
    *,
    as_of: datetime,
    config: SchedulerConfig,
    execute: bool,
) -> dict[str, Any]:
    jobs = plan_cycle(store, as_of=as_of, config=config)
    report: dict[str, Any] = {
        "as_of": _aware(as_of).isoformat(),
        "execute": execute,
        "due": [job.as_dict() for job in jobs],
        "executed": [],
        "skipped": [],
        "failed": [],
    }
    if not execute:
        return report

    for job in jobs:
        request = job.as_dict()
        claim = store.claim_scheduled_run(
            source="docker_scheduler",
            task_id=job.task_id,
            run_key=job.run_key,
            scheduled_for=job.scheduled_for,
            request=request,
            lease_seconds=config.lease_seconds,
            max_attempts=config.max_attempts,
        )
        if claim is None:
            report["skipped"].append({"run_key": job.run_key, "reason": "already_claimed"})
            continue
        run_id = str(claim["id"])
        attempt = int(claim.get("attempt") or 1)
        try:
            store.heartbeat_scheduled_run(run_id)
            result = _execute_job(operations, job)
            store.heartbeat_scheduled_run(run_id)
            store.finish_scheduled_run(run_id, status="success", result=result)
            report["executed"].append(
                {"run_key": job.run_key, "run_id": run_id, "attempt": attempt, "result": result}
            )
        except Exception as exc:
            retry_delay = config.retry_base_seconds * (2 ** max(0, attempt - 1))
            store.finish_scheduled_run(
                run_id,
                status="error",
                error=f"{type(exc).__name__}: {exc}",
                retry_delay_seconds=retry_delay,
            )
            report["failed"].append(
                {
                    "run_key": job.run_key,
                    "run_id": run_id,
                    "attempt": attempt,
                    "error": f"{type(exc).__name__}: {exc}",
                    "retry_delay_seconds": retry_delay,
                }
            )
    return report


def run_scheduler_loop(
    store: SchedulerStore,
    operations: SchedulerOperations,
    *,
    config: SchedulerConfig,
    now: Callable[[], datetime] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_cycle: Callable[[dict[str, Any]], None] | None = None,
) -> None:
    clock = now or (lambda: datetime.now(timezone.utc))
    while True:
        report = run_scheduler_cycle(
            store,
            operations,
            as_of=clock(),
            config=config,
            execute=True,
        )
        if on_cycle:
            on_cycle(report)
        sleep(config.poll_seconds)


def _execute_job(operations: SchedulerOperations, job: ScheduledJob) -> dict[str, Any]:
    if job.action == JobAction.REFRESH_AND_SCORE:
        return operations.refresh_and_score(
            card_date=job.card_date,
            stage=job.stage,
            notify=job.notify,
            notification_key=job.run_key if job.notify else None,
        )
    if job.action == JobAction.COLLECT_CLOSING_LINES:
        return operations.collect_closing_lines(
            card_date=job.card_date,
            game_pks=job.game_pks,
        )
    if job.action == JobAction.NIGHTLY:
        return operations.nightly(card_date=job.card_date)
    raise ValueError(f"Unsupported scheduled action: {job.action}")


def _game_cohorts(
    games: Iterable[dict[str, Any]], cohort_minutes: int
) -> list[tuple[datetime, list[dict[str, Any]]]]:
    eligible: list[tuple[datetime, dict[str, Any]]] = []
    for game in games:
        status = str(game.get("status") or "").lower()
        if any(token in status for token in ("final", "postponed", "canceled", "cancelled")):
            continue
        raw_start = game.get("start_time")
        if not raw_start:
            continue
        start = datetime.fromisoformat(str(raw_start).replace("Z", "+00:00"))
        eligible.append((_aware(start), game))
    eligible.sort(key=lambda item: (item[0], int(item[1]["mlb_game_pk"])))

    cohorts: list[tuple[datetime, list[dict[str, Any]]]] = []
    for start, game in eligible:
        if not cohorts or start >= cohorts[-1][0] + timedelta(minutes=cohort_minutes):
            cohorts.append((start, [game]))
        else:
            cohorts[-1][1].append(game)
    return cohorts


def _parse_clock(raw: str) -> clock_time:
    try:
        parsed = datetime.strptime(raw, "%H:%M")
    except ValueError as exc:
        raise ValueError(f"Expected HH:MM clock value, got {raw!r}") from exc
    return clock_time(parsed.hour, parsed.minute)


def _parse_int_tuple(raw: str) -> tuple[int, ...]:
    values = tuple(int(item.strip()) for item in raw.split(",") if item.strip())
    if not values or any(value <= 0 for value in values):
        raise ValueError("MLB_BOT_REFRESH_MINUTES must contain positive integers")
    return values


def _positive_int_env(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Scheduler datetimes must be timezone-aware")
    return value
