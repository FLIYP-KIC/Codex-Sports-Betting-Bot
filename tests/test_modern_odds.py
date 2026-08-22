from __future__ import annotations

import json
from datetime import date, datetime, timezone
from urllib.error import HTTPError, URLError

import duckdb
import pytest

from mlb_betting_bot.clients.provider_http import ProviderHTTPError
from mlb_betting_bot.modern_odds import (
    HistoricalOddsSnapshot,
    TheOddsAPIHistoricalClient,
    build_backfill_plan,
    build_modern_decision_price_mart,
    flatten_historical_snapshot,
    load_backfill_artifact_records,
    materialize_modern_odds_records,
    match_event_to_mlb_game,
    run_historical_backfill,
)
from mlb_betting_bot.odds import TheOddsAPIRequestError


def _games() -> list[dict]:
    return [
        {
            "mlb_game_pk": 1,
            "start_time": "2025-07-01T23:05:00Z",
            "home_team_name": "New York Yankees",
            "away_team_name": "Boston Red Sox",
        },
        {
            "mlb_game_pk": 2,
            "start_time": "2025-07-02T02:05:00Z",
            "home_team_name": "New York Yankees",
            "away_team_name": "Boston Red Sox",
        },
    ]


def _event() -> dict:
    return {
        "id": "evt-1",
        "commence_time": "2025-07-01T23:05:00Z",
        "home_team": "New York Yankees",
        "away_team": "Boston Red Sox",
        "bookmakers": [
            {
                "key": "draftkings",
                "title": "DraftKings",
                "last_update": "2025-07-01T22:03:00Z",
                "markets": [
                    {
                        "key": "h2h",
                        "outcomes": [
                            {"name": "New York Yankees", "price": -120},
                            {"name": "Boston Red Sox", "price": 110},
                        ],
                    },
                    {
                        "key": "totals",
                        "outcomes": [
                            {"name": "Over", "point": 8.5, "price": -105},
                            {"name": "Under", "point": 8.5, "price": -115},
                        ],
                    },
                    {
                        "key": "spreads",
                        "outcomes": [
                            {"name": "New York Yankees", "point": -1.5, "price": 145},
                            {"name": "Boston Red Sox", "point": 1.5, "price": -165},
                        ],
                    },
                ],
            },
            {
                "key": "fanduel",
                "title": "FanDuel",
                "last_update": "2025-07-01T22:02:00Z",
                "markets": [
                    {
                        "key": "h2h",
                        "outcomes": [
                            {"name": "New York Yankees", "price": -118},
                            {"name": "Boston Red Sox", "price": 108},
                        ],
                    },
                    {
                        "key": "spreads",
                        "outcomes": [
                            {"name": "New York Yankees", "point": -1.5, "price": 150},
                            {"name": "Boston Red Sox", "point": 1.5, "price": -170},
                        ],
                    },
                ],
            },
        ],
    }


class _Response:
    def __init__(self, payload: dict):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self, _size=-1) -> bytes:
        return json.dumps(self.payload).encode()


def test_historical_client_parses_provider_snapshot_wrapper() -> None:
    requested = datetime(2025, 7, 1, 22, 5, tzinfo=timezone.utc)
    client = TheOddsAPIHistoricalClient(
        "key",
        opener=lambda *_args, **_kwargs: _Response(
            {
                "timestamp": "2025-07-01T22:05:00Z",
                "previous_timestamp": "2025-07-01T22:00:00Z",
                "next_timestamp": "2025-07-01T22:10:00Z",
                "data": [_event()],
            }
        ),
    )

    response = client.fetch_mlb_snapshot(requested)

    assert response.snapshot_at == requested
    assert response.previous_snapshot_at.isoformat() == "2025-07-01T22:00:00+00:00"
    assert len(response.events) == 1


@pytest.mark.parametrize(
    "error",
    [
        HTTPError(
            "https://api.the-odds-api.com/v4/historical?apiKey=secret",
            403,
            "apiKey=secret",
            {},
            None,
        ),
        URLError("https://collector.invalid/?apiKey=secret"),
    ],
)
def test_historical_client_redacts_provider_request_errors(error) -> None:
    def opener(*_args, **_kwargs):
        raise error

    client = TheOddsAPIHistoricalClient("secret", opener=opener)

    with pytest.raises(TheOddsAPIRequestError) as raised:
        client.fetch_mlb_snapshot(datetime(2025, 7, 1, 22, 5, tzinfo=timezone.utc))

    assert "secret" not in str(raised.value)
    assert "https://" not in str(raised.value)
    assert raised.value.__suppress_context__ is True


def test_historical_client_repr_does_not_expose_api_key() -> None:
    assert "secret" not in repr(TheOddsAPIHistoricalClient("secret"))


def test_historical_client_rejects_oversized_response() -> None:
    class OversizedResponse(_Response):
        def read(self, size=-1):
            return b"x" * size

    client = TheOddsAPIHistoricalClient(
        "secret",
        opener=lambda *_args, **_kwargs: OversizedResponse({}),
    )

    with pytest.raises(ProviderHTTPError, match="exceeded"):
        client.fetch_mlb_snapshot(datetime(2025, 7, 1, 22, 5, tzinfo=timezone.utc))


def test_backfill_plan_deduplicates_times_and_calculates_credit_ceiling() -> None:
    plan = build_backfill_plan(
        _games(),
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 2),
        roles=("t_minus_60", "closing"),
    )

    assert len(plan.requests) == 4
    assert plan.projected_credits == 4 * 3 * 1 * 10


def test_backfill_plan_keeps_late_game_on_explicit_local_game_date() -> None:
    game = {
        "mlb_game_pk": 3,
        "game_date": "2025-07-01",
        "start_time": "2025-07-02T02:05:00Z",
        "home_team_name": "Los Angeles Dodgers",
        "away_team_name": "Arizona Diamondbacks",
    }

    plan = build_backfill_plan(
        [game],
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 1),
        roles=("t_minus_60",),
    )

    assert len(plan.requests) == 1


def test_legacy_t_minus_15_role_is_rejected_in_new_plans() -> None:
    with pytest.raises(ValueError, match="t_minus_15"):
        build_backfill_plan(
            _games()[:1],
            start_date=date(2025, 7, 1),
            end_date=date(2025, 7, 1),
            roles=("t_minus_15",),
        )


def test_dry_run_never_calls_provider_or_writes_checkpoint(tmp_path) -> None:
    plan = build_backfill_plan(
        _games()[:1],
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 1),
        roles=("t_minus_60",),
    )
    client = TheOddsAPIHistoricalClient(
        "key", opener=lambda *_args, **_kwargs: pytest.fail("provider was called")
    )

    result = run_historical_backfill(
        plan,
        client=client,
        games=_games(),
        output_dir=tmp_path,
    )

    assert result.execute is False
    assert result.credits_spent == 0
    assert list(tmp_path.iterdir()) == []


def test_execute_rejects_projected_spend_above_hard_cap(tmp_path) -> None:
    plan = build_backfill_plan(
        _games()[:1],
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 1),
        roles=("t_minus_60",),
    )
    with pytest.raises(ValueError, match="exceeds max_credits"):
        run_historical_backfill(
            plan,
            client=TheOddsAPIHistoricalClient("key"),
            games=_games(),
            output_dir=tmp_path,
            execute=True,
            max_credits=1,
        )


def test_execute_with_fake_provider_checkpoints_and_resumes_idempotently(tmp_path) -> None:
    plan = build_backfill_plan(
        _games()[:1],
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 1),
        roles=("t_minus_60",),
    )

    class FakeClient:
        calls = 0

        def fetch_mlb_snapshot(self, requested_at, **_kwargs):
            self.calls += 1
            return HistoricalOddsSnapshot(
                requested_at=requested_at,
                snapshot_at=requested_at,
                previous_snapshot_at=None,
                next_snapshot_at=None,
                events=[_event()],
            )

    client = FakeClient()
    first = run_historical_backfill(
        plan,
        client=client,
        games=_games(),
        output_dir=tmp_path,
        execute=True,
        max_credits=plan.projected_credits,
    )
    second = run_historical_backfill(
        plan,
        client=client,
        games=_games(),
        output_dir=tmp_path,
        execute=True,
        max_credits=plan.projected_credits,
    )

    assert first.requests_completed == 1
    assert first.credits_spent == plan.projected_credits
    assert second.requests_completed == 0
    assert client.calls == 1
    assert len(load_backfill_artifact_records(tmp_path)) == 10


def test_execute_retries_only_with_budget_and_counts_every_attempt(tmp_path) -> None:
    plan = build_backfill_plan(
        _games()[:1],
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 1),
        roles=("t_minus_60",),
    )

    class FlakyClient:
        calls = 0

        def fetch_mlb_snapshot(self, requested_at, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError("temporary")
            return HistoricalOddsSnapshot(
                requested_at=requested_at,
                snapshot_at=requested_at,
                previous_snapshot_at=None,
                next_snapshot_at=None,
                events=[_event()],
            )

    sleeps: list[float] = []
    client = FlakyClient()
    result = run_historical_backfill(
        plan,
        client=client,
        games=_games(),
        output_dir=tmp_path,
        execute=True,
        max_credits=plan.projected_credits * 2,
        sleeper=sleeps.append,
    )

    assert client.calls == 2
    assert sleeps == [1.0]
    assert result.provider_attempts == 2
    assert result.credits_spent == plan.projected_credits * 2


def test_retry_never_makes_call_beyond_credit_hard_cap(tmp_path) -> None:
    plan = build_backfill_plan(
        _games()[:1],
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 1),
        roles=("t_minus_60",),
    )

    class AlwaysFailClient:
        calls = 0

        def fetch_mlb_snapshot(self, requested_at, **_kwargs):
            self.calls += 1
            raise TimeoutError(str(requested_at))

    client = AlwaysFailClient()
    with pytest.raises(ValueError, match="retry would exceed max_credits"):
        run_historical_backfill(
            plan,
            client=client,
            games=_games(),
            output_dir=tmp_path,
            execute=True,
            max_credits=plan.projected_credits,
            sleeper=lambda _seconds: None,
        )

    assert client.calls == 1


def test_event_mapping_uses_time_to_disambiguate_doubleheader() -> None:
    event = _event()
    mapping = match_event_to_mlb_game(event, _games())

    assert mapping == {"mlb_game_pk": 1, "status": "matched", "reason": None}


def test_event_mapping_quarantines_multiple_candidates_inside_tolerance() -> None:
    games = _games()
    games[1]["start_time"] = "2025-07-02T00:00:00Z"

    mapping = match_event_to_mlb_game(_event(), games)

    assert mapping == {
        "mlb_game_pk": None,
        "status": "ambiguous",
        "reason": "multiple_team_time_candidates",
    }


def test_flatten_only_labels_role_for_that_events_target_time() -> None:
    snapshot = HistoricalOddsSnapshot(
        requested_at=datetime(2025, 7, 1, 22, 5, tzinfo=timezone.utc),
        snapshot_at=datetime(2025, 7, 1, 22, 5, tzinfo=timezone.utc),
        previous_snapshot_at=None,
        next_snapshot_at=None,
        events=[_event()],
    )

    records = flatten_historical_snapshot(
        snapshot,
        roles=("t_minus_60", "t_minus_30"),
        games=_games(),
    )

    assert len(records) == 10
    assert {record.snapshot_role for record in records} == {"t_minus_60"}
    assert all(record.mlb_game_pk == 1 for record in records)
    assert len({record.record_fingerprint for record in records}) == 10


def test_flatten_labels_t_minus_30_at_exact_production_refresh_time() -> None:
    snapshot = HistoricalOddsSnapshot(
        requested_at=datetime(2025, 7, 1, 22, 35, tzinfo=timezone.utc),
        snapshot_at=datetime(2025, 7, 1, 22, 35, tzinfo=timezone.utc),
        previous_snapshot_at=None,
        next_snapshot_at=None,
        events=[_event()],
    )

    records = flatten_historical_snapshot(
        snapshot,
        roles=("t_minus_30",),
        games=_games(),
    )

    assert len(records) == 10
    assert {record.snapshot_role for record in records} == {"t_minus_30"}


def test_materialization_is_idempotent_and_mart_requires_pregame_two_sided_books(tmp_path) -> None:
    snapshot = HistoricalOddsSnapshot(
        requested_at=datetime(2025, 7, 1, 22, 5, tzinfo=timezone.utc),
        snapshot_at=datetime(2025, 7, 1, 22, 5, tzinfo=timezone.utc),
        previous_snapshot_at=None,
        next_snapshot_at=None,
        events=[_event()],
    )
    records = flatten_historical_snapshot(
        snapshot,
        roles=("t_minus_60",),
        games=_games(),
    )
    path = tmp_path / "odds.duckdb"

    assert materialize_modern_odds_records(records, path) == 10
    assert materialize_modern_odds_records(records, path) == 10
    assert build_modern_decision_price_mart(path) == 6

    with duckdb.connect(str(path), read_only=True) as conn:
        rows = conn.execute(
            """
            SELECT market, selection, best_odds, book_count,
                   consensus_method, quality_status
            FROM mart_mlb_modern_decision_prices
            ORDER BY market, selection
            """
        ).fetchall()
    assert rows[0] == (
        "h2h",
        "Boston Red Sox",
        110,
        2,
        "leave_one_best_book_out",
        "valid",
    )
    assert rows[-1][-1] == "insufficient_books"

    with duckdb.connect(str(path), read_only=True) as conn:
        spread = conn.execute(
            """
            SELECT best_book_key, consensus_no_vig_probability, quality_status
            FROM mart_mlb_modern_decision_prices
            WHERE market = 'spreads' AND selection = 'New York Yankees'
            """
        ).fetchone()
    assert spread[0] == "fanduel"
    assert spread[1] is not None
    assert spread[2] == "valid"
