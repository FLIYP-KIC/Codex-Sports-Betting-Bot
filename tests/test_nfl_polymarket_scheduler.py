from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from nfl_betting_bot.polymarket_scheduler import (
    build_nfl_polymarket_cutoff_plan,
    due_nfl_polymarket_jobs,
    execute_nfl_polymarket_capture_job,
)
from nfl_betting_bot.prospective import build_nfl_prospective_cohort_manifest


KICKOFF = datetime(2026, 9, 18, 0, 15, tzinfo=timezone.utc)


def test_cutoff_plan_reuses_exact_cohort_games_roles_and_no_backfill_windows() -> None:
    plan = build_nfl_polymarket_cutoff_plan(
        [_canonical_event()],
        manifest=_manifest(),
    )

    assert [job.snapshot_role for job in plan.jobs] == ["t90", "close"]
    assert [job.requested_snapshot_at for job in plan.jobs] == [
        KICKOFF - timedelta(minutes=90),
        KICKOFF - timedelta(minutes=1),
    ]
    assert all(job.nflverse_game_ids == ("2026_02_DET_BUF",) for job in plan.jobs)
    assert plan.blockers == ()

    t90 = plan.jobs[0]
    assert due_nfl_polymarket_jobs(plan, as_of=t90.dispatch_at) == (t90,)
    assert due_nfl_polymarket_jobs(
        plan, as_of=t90.expires_at + timedelta(microseconds=1)
    ) == ()


def test_cutoff_execution_is_public_persistent_and_at_most_once() -> None:
    store = FakeSchedulerStore()
    client = FakePolymarketClient()
    plan = build_nfl_polymarket_cutoff_plan([_canonical_event()], manifest=_manifest())
    job = plan.jobs[0]

    first = execute_nfl_polymarket_capture_job(
        job,
        settings=SimpleNamespace(polymarket_us_gateway_url="https://gateway.polymarket.us"),
        store=store,
        canonical_events=[_canonical_event()],
        as_of=job.dispatch_at,
        client=client,
    )
    second = execute_nfl_polymarket_capture_job(
        job,
        settings=SimpleNamespace(polymarket_us_gateway_url="https://gateway.polymarket.us"),
        store=store,
        canonical_events=[_canonical_event()],
        as_of=job.dispatch_at,
        client=client,
    )

    assert first["status"] == "success"
    assert first["provider_requests_made"] == 2
    assert first["paid_credits_used"] == 0
    assert first["authenticated_api_used"] is False
    assert first["order_submission_enabled"] is False
    assert first["coverage"]["matched_events"] == 1
    assert second["status"] == "already_claimed_or_completed"
    assert second["provider_requests_made"] == 0
    assert client.league_calls == 1
    assert client.book_calls == 1
    assert len(store.saved_payloads) == 1
    assert len(store.normalized_payloads) == 1
    assert store.finished[0][1]["status"] == "success"


class FakeSchedulerStore:
    def __init__(self) -> None:
        self.claimed: set[str] = set()
        self.finished: list[tuple[str, dict]] = []
        self.saved_payloads: list[dict] = []
        self.normalized_payloads: list[dict] = []

    def claim_scheduled_run(self, **kwargs):
        if kwargs["run_key"] in self.claimed:
            return None
        self.claimed.add(kwargs["run_key"])
        return {"id": "run-1", "attempt": 1, "status": "running"}

    def finish_scheduled_run(self, run_id, **kwargs):
        self.finished.append((run_id, kwargs))

    def save_raw_payload(self, **kwargs):
        self.saved_payloads.append(kwargs)
        return 41

    def upsert_polymarket_data(self, payload):
        self.normalized_payloads.append(payload)
        return {"markets": 1, "sides": 2, "snapshots": 2, "links": 2}


class FakePolymarketClient:
    def __init__(self) -> None:
        self.league_calls = 0
        self.book_calls = 0

    def fetch_league_events(self, **_kwargs):
        self.league_calls += 1
        return _event_payload()

    def fetch_market_book(self, slug: str):
        assert slug == "nfl-det-buf-moneyline"
        self.book_calls += 1
        return {
            "marketData": {
                "bestBid": {"value": "0.48"},
                "bestAsk": {"value": "0.52"},
                "bids": [{"px": {"value": "0.48"}, "qty": "15"}],
                "offers": [{"px": {"value": "0.52"}, "qty": "12"}],
                "transactTime": (KICKOFF - timedelta(minutes=92)).isoformat(),
            }
        }

    def fetch_market_bbo(self, slug: str):
        raise AssertionError(f"book succeeds; BBO fallback is unexpected for {slug}")


def _manifest() -> dict:
    test_cohort = "nfl-2026-week2-det-buf-receiving-test"
    dependencies = {
        "phase4_model_card": {
            "filename": "phase4.json",
            "sha256": "0" * 64,
            "eligible": False,
            "operating_mode": "zero_stake_shadow",
        },
        "phase5_opportunity_card": {
            "filename": "phase5-1.json",
            "sha256": "1" * 64,
            "eligible": True,
            "operating_mode": "zero_stake_shadow",
        },
        "phase5_coupled_card": {
            "filename": "phase5-2.json",
            "sha256": "2" * 64,
            "eligible": False,
            "operating_mode": "zero_stake_shadow",
        },
    }
    return build_nfl_prospective_cohort_manifest(
        cohort_key=test_cohort,
        season=2026,
        starts_at=KICKOFF - timedelta(days=3),
        ends_at=KICKOFF + timedelta(minutes=1),
        dependencies=dependencies,
        source_commit="a" * 40,
        nflverse_game_ids=("2026_02_DET_BUF",),
        snapshot_roles=("t90", "close"),
        featured_markets=(),
        player_prop_markets=("player_receptions", "player_reception_yds"),
    )


def _canonical_event() -> dict:
    return {
        "id": "00000000-0000-0000-0000-000000000001",
        "provider": "nflverse",
        "provider_event_id": "2026_02_DET_BUF",
        "scheduled_start": KICKOFF,
        "home_participant_key": "nfl:team:BUF",
        "away_participant_key": "nfl:team:DET",
        "venue_key": "highmark-stadium",
        "canonical_key": "nfl:nflverse:2026_02_DET_BUF",
    }


def _event_payload() -> dict:
    return {
        "events": [
            {
                "id": "event-1",
                "slug": "nfl-det-buf-2026-09-17",
                "title": "DET Lions vs BUF Bills",
                "startTime": KICKOFF.isoformat(),
                "active": True,
                "closed": False,
                "archived": False,
                "teams": [
                    {"name": "Detroit Lions", "abbreviation": "det"},
                    {"name": "Buffalo Bills", "abbreviation": "buf"},
                ],
                "markets": [
                    {
                        "id": "ml",
                        "slug": "nfl-det-buf-moneyline",
                        "question": "Detroit or Buffalo",
                        "sportsMarketType": "football_team_full_game_winner",
                        "active": True,
                        "closed": False,
                        "archived": False,
                        "gameStartTime": KICKOFF.isoformat(),
                        "marketSides": [
                            {
                                "id": "ml-det",
                                "description": "Detroit Lions",
                                "long": True,
                                "quote": {"value": "0.52"},
                                "team": {"name": "Detroit Lions", "abbreviation": "det"},
                            },
                            {
                                "id": "ml-buf",
                                "description": "Buffalo Bills",
                                "long": False,
                                "quote": {"value": "0.48"},
                                "team": {"name": "Buffalo Bills", "abbreviation": "buf"},
                            },
                        ],
                    }
                ],
            }
        ]
    }
