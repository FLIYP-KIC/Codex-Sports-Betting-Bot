from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from mlb_betting_bot.orchestration import (
    JobAction,
    SchedulerConfig,
    build_schedule,
    due_jobs,
    plan_cycle,
    run_scheduler_cycle,
)


def _game(game_pk: int, start_time: str, status: str = "Scheduled") -> dict:
    return {"mlb_game_pk": game_pk, "start_time": start_time, "status": status}


class FakeStore:
    def __init__(self, games_by_date=None):
        self.games_by_date = games_by_date or {}
        self.claimed: set[str] = set()
        self.runs: dict[str, dict] = {}
        self.finishes: list[dict] = []
        self.heartbeats: list[str] = []

    def fetch_games(self, start_date=None, end_date=None):
        return self.games_by_date.get(start_date, [])

    def claim_scheduled_run(self, **kwargs):
        key = kwargs["run_key"]
        if key in self.claimed:
            return None
        self.claimed.add(key)
        run = {"id": f"run-{len(self.claimed)}", "attempt": 1, **kwargs}
        self.runs[key] = run
        return run

    def finish_scheduled_run(self, run_id, **kwargs):
        self.finishes.append({"run_id": run_id, **kwargs})

    def heartbeat_scheduled_run(self, run_id):
        self.heartbeats.append(run_id)
        return True


class FakeOperations:
    def __init__(self, fail_stage=None):
        self.calls = []
        self.fail_stage = fail_stage

    def refresh_and_score(
        self, *, card_date, stage, notify, notification_key=None
    ):
        self.calls.append(("refresh", card_date, stage, notify, notification_key))
        if stage == self.fail_stage:
            raise RuntimeError("provider unavailable")
        return {"stage": stage, "notify": notify}

    def collect_closing_lines(self, *, card_date, game_pks=()):
        self.calls.append(("closing", card_date, game_pks))
        return {"closing": True}

    def nightly(self, *, card_date):
        self.calls.append(("nightly", card_date))
        return {"nightly": True}


def test_build_schedule_groups_nearby_starts_and_sets_notification_policy() -> None:
    config = SchedulerConfig(timezone_name="America/Phoenix", cohort_minutes=30)
    games = [
        _game(1, "2026-07-12T20:00:00Z"),
        _game(2, "2026-07-12T20:20:00Z"),
        _game(3, "2026-07-12T22:00:00Z"),
        _game(4, "2026-07-12T23:00:00Z", status="Final"),
    ]

    jobs = build_schedule(date(2026, 7, 12), games, config)

    assert len(jobs) == 8  # morning/nightly plus three phases for two cohorts
    assert sum(job.action == JobAction.COLLECT_CLOSING_LINES for job in jobs) == 2
    first_t60 = next(job for job in jobs if job.stage == "t60")
    assert first_t60.game_pks == (1, 2)
    assert first_t60.notify is False
    assert next(job for job in jobs if job.stage == "morning").notify is True


def test_due_jobs_catches_up_refresh_before_first_pitch_but_expires_after() -> None:
    config = SchedulerConfig(timezone_name="UTC")
    schedule = build_schedule(
        date(2026, 7, 12), [_game(1, "2026-07-12T20:00:00Z")], config
    )

    before_pitch = due_jobs(schedule, datetime(2026, 7, 12, 19, 45, tzinfo=timezone.utc))
    after_pitch = due_jobs(schedule, datetime(2026, 7, 12, 20, 1, tzinfo=timezone.utc))

    assert {job.stage for job in before_pitch} >= {"morning", "t60"}
    assert "t60" not in {job.stage for job in after_pitch}
    assert "t30" not in {job.stage for job in after_pitch}
    assert "t5_closing" not in {job.stage for job in after_pitch}


def test_plan_cycle_includes_previous_dates_nightly_job() -> None:
    store = FakeStore()
    config = SchedulerConfig(timezone_name="UTC")

    jobs = plan_cycle(
        store,
        as_of=datetime(2026, 7, 13, 3, 5, tzinfo=timezone.utc),
        config=config,
    )

    nightly = [job for job in jobs if job.action == JobAction.NIGHTLY]
    assert len(nightly) == 1
    assert nightly[0].card_date == date(2026, 7, 12)


def test_scheduler_cycle_is_idempotent_and_only_morning_notifies() -> None:
    card_date = date(2026, 7, 12)
    store = FakeStore({card_date: [_game(1, "2026-07-12T20:00:00Z")]})
    operations = FakeOperations()
    config = SchedulerConfig(timezone_name="UTC")
    now = datetime(2026, 7, 12, 19, 35, tzinfo=timezone.utc)

    first = run_scheduler_cycle(store, operations, as_of=now, config=config, execute=True)
    second = run_scheduler_cycle(store, operations, as_of=now, config=config, execute=True)

    assert len(first["executed"]) == 4  # prior nightly catch-up, morning, T-60, T-30
    assert len(second["executed"]) == 0
    assert len(second["skipped"]) == 4
    refresh_calls = [call for call in operations.calls if call[0] == "refresh"]
    assert [call[3] for call in refresh_calls] == [True, False, False]
    assert [call[4] for call in refresh_calls] == [
        f"{card_date.isoformat()}:morning",
        None,
        None,
    ]
    assert len(store.heartbeats) == 2 * len(first["executed"])


def test_scheduler_cycle_records_failure_and_exponential_retry_delay() -> None:
    card_date = date(2026, 7, 12)
    store = FakeStore({card_date: [_game(1, "2026-07-12T20:00:00Z")]})
    operations = FakeOperations(fail_stage="t60")
    config = SchedulerConfig(timezone_name="UTC", retry_base_seconds=30)

    report = run_scheduler_cycle(
        store,
        operations,
        as_of=datetime(2026, 7, 12, 19, 5, tzinfo=timezone.utc),
        config=config,
        execute=True,
    )

    assert len(report["failed"]) == 1
    assert report["failed"][0]["retry_delay_seconds"] == 30
    failed_finish = next(item for item in store.finishes if item["status"] == "error")
    assert "provider unavailable" in failed_finish["error"]


def test_closing_job_preserves_its_game_cohort() -> None:
    card_date = date(2026, 7, 12)
    store = FakeStore({card_date: [_game(1, "2026-07-12T20:00:00Z")]})
    operations = FakeOperations()

    run_scheduler_cycle(
        store,
        operations,
        as_of=datetime(2026, 7, 12, 19, 56, tzinfo=timezone.utc),
        config=SchedulerConfig(timezone_name="UTC"),
        execute=True,
    )

    assert ("closing", card_date, (1,)) in operations.calls


def test_dry_run_never_claims_or_executes() -> None:
    card_date = date(2026, 7, 12)
    store = FakeStore({card_date: [_game(1, "2026-07-12T20:00:00Z")]})
    operations = FakeOperations()

    report = run_scheduler_cycle(
        store,
        operations,
        as_of=datetime(2026, 7, 12, 19, 35, tzinfo=timezone.utc),
        config=SchedulerConfig(timezone_name="UTC"),
        execute=False,
    )

    assert report["due"]
    assert not store.claimed
    assert not operations.calls


def test_scheduler_rejects_naive_clock() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        due_jobs([], datetime(2026, 7, 12, 8, 0))


def test_local_morning_schedule_tracks_daylight_saving_offset() -> None:
    config = SchedulerConfig(timezone_name="America/New_York")

    winter = next(
        job for job in build_schedule(date(2026, 1, 12), [], config) if job.stage == "morning"
    )
    summer = next(
        job for job in build_schedule(date(2026, 7, 12), [], config) if job.stage == "morning"
    )

    assert winter.scheduled_for.utcoffset().total_seconds() == -5 * 60 * 60
    assert summer.scheduled_for.utcoffset().total_seconds() == -4 * 60 * 60
