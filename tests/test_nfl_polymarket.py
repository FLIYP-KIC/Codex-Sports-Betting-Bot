from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from nfl_betting_bot.polymarket import (
    build_nfl_polymarket_snapshot,
    ingest_polymarket_nfl,
    plan_nfl_polymarket_capture,
)


KICKOFF = datetime(2026, 9, 18, 0, 15, tzinfo=timezone.utc)
AS_OF = KICKOFF - timedelta(hours=24)


def test_nfl_polymarket_selects_one_main_contract_per_family_and_normalizes_sides() -> None:
    result = build_nfl_polymarket_snapshot(
        event_payload=_event_payload(),
        canonical_events=[_canonical_event()],
        start_at=KICKOFF - timedelta(hours=1),
        end_at=KICKOFF + timedelta(hours=1),
        snapshot_role="t24",
        requested_snapshot_at=AS_OF,
        client=FakePolymarketClient(),
        as_of=AS_OF + timedelta(seconds=20),
    )

    assert result["coverage"] == {
        "events_seen": 1,
        "canonical_events": 1,
        "matched_events": 1,
        "selected_markets": 3,
        "sides": 6,
        "priced_sides": 6,
        "unmatched_sides": 0,
    }
    assert {market["slug"] for market in result["markets"]} == {
        "nfl-det-buf-moneyline",
        "nfl-det-buf-spread-3pt5",
        "nfl-det-buf-total-47pt5",
    }
    moneyline = [
        row for row in result["snapshots"] if row["market_slug"] == "nfl-det-buf-moneyline"
    ]
    long_side = next(row for row in moneyline if row["side_id"] == "ml-det")
    short_side = next(row for row in moneyline if row["side_id"] == "ml-buf")
    assert long_side["best_bid"] == 0.48
    assert long_side["best_ask"] == 0.52
    assert long_side["best_ask_quantity"] == 12
    assert short_side["best_bid"] == 0.48
    assert short_side["best_ask"] == 0.52
    assert short_side["best_ask_quantity"] == 15
    assert all(row["canonical_event_id"] == _canonical_event()["id"] for row in moneyline)
    assert result["provider_requests_made"] == 4
    assert result["authenticated_api_used"] is False
    assert result["order_submission_enabled"] is False


def test_nfl_polymarket_dry_run_contacts_only_public_client_and_does_not_write() -> None:
    store = NoWriteStore()
    result = ingest_polymarket_nfl(
        settings=SimpleNamespace(polymarket_us_gateway_url="https://gateway.polymarket.us"),
        store=store,
        start_at=KICKOFF - timedelta(hours=1),
        end_at=KICKOFF + timedelta(hours=1),
        snapshot_role="t24",
        requested_snapshot_at=AS_OF,
        write=False,
        client=FakePolymarketClient(),
        canonical_events=[_canonical_event()],
    )

    assert result["writes"] is False
    assert result["coverage"]["matched_events"] == 1
    assert store.write_calls == []


def test_nfl_polymarket_plan_has_a_bounded_request_ceiling() -> None:
    plan = plan_nfl_polymarket_capture([_canonical_event()])

    assert plan["planned_book_requests_ceiling"] == 3
    assert plan["fallback_bbo_requests_ceiling"] == 3
    assert plan["provider_requests_maximum"] == 7
    assert plan["paid_credits_used"] == 0
    assert plan["order_submission_enabled"] is False


class NoWriteStore:
    def __init__(self) -> None:
        self.write_calls: list[str] = []

    def save_raw_payload(self, *args, **kwargs):
        self.write_calls.append("save_raw_payload")
        raise AssertionError("dry run must not save provider payloads")

    def upsert_polymarket_data(self, *args, **kwargs):
        self.write_calls.append("upsert_polymarket_data")
        raise AssertionError("dry run must not write normalized data")


@dataclass(frozen=True)
class FakePolymarketClient:
    def fetch_league_events(self, **_kwargs):
        return _event_payload()

    def fetch_market_book(self, slug: str):
        assert slug in {
            "nfl-det-buf-moneyline",
            "nfl-det-buf-spread-3pt5",
            "nfl-det-buf-total-47pt5",
        }
        return {
            "marketData": {
                "bestBid": {"value": "0.48", "currency": "USD"},
                "bestAsk": {"value": "0.52", "currency": "USD"},
                "currentPx": {"value": "0.50", "currency": "USD"},
                "lastTradePx": {"value": "0.49", "currency": "USD"},
                "bidDepth": 2,
                "askDepth": 2,
                "bids": [{"px": {"value": "0.48"}, "qty": "15"}],
                "offers": [{"px": {"value": "0.52"}, "qty": "12"}],
                "transactTime": (AS_OF + timedelta(seconds=10)).isoformat(),
            }
        }

    def fetch_market_bbo(self, slug: str):
        raise AssertionError(f"book succeeds; BBO fallback is unexpected for {slug}")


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
                    _market("ml", "moneyline", "football_team_full_game_winner", None, 0.51),
                    _market("sp-alt", "spread-10pt5", "football_team_full_game_spread", 10.5, 0.74),
                    _market("sp", "spread-3pt5", "football_team_full_game_spread", 3.5, 0.51),
                    _market("to-alt", "total-60pt5", "football_team_full_game_total", 60.5, 0.77),
                    _market("to", "total-47pt5", "football_team_full_game_total", 47.5, 0.50),
                    _market("1h", "first-half", "football_team_first_half_spread", 1.5, 0.50),
                ],
            }
        ]
    }


def _market(
    market_id: str,
    slug_suffix: str,
    sports_type: str,
    line: float | None,
    long_ask: float,
) -> dict:
    is_total = sports_type == "football_team_full_game_total"
    long_description = "Over" if is_total else (f"+{line}" if line else "Detroit Lions")
    short_description = "Under" if is_total else (f"-{line}" if line else "Buffalo Bills")
    return {
        "id": market_id,
        "slug": f"nfl-det-buf-{slug_suffix}",
        "question": f"Fixture {slug_suffix}",
        "sportsMarketType": sports_type,
        "line": line,
        "active": True,
        "closed": False,
        "archived": False,
        "gameStartTime": KICKOFF.isoformat(),
        "marketSides": [
            {
                "id": f"{market_id}-det" if market_id != "ml" else "ml-det",
                "description": long_description,
                "long": True,
                "quote": {"value": str(long_ask)},
                "team": {} if is_total else {"name": "Detroit Lions", "abbreviation": "det"},
            },
            {
                "id": f"{market_id}-buf" if market_id != "ml" else "ml-buf",
                "description": short_description,
                "long": False,
                "quote": {"value": str(round(1.02 - long_ask, 2))},
                "team": {} if is_total else {"name": "Buffalo Bills", "abbreviation": "buf"},
            },
        ],
    }
