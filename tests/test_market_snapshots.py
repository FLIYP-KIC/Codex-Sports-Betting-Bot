from __future__ import annotations

from datetime import datetime, timezone

from mlb_betting_bot.market_snapshots import build_odds_snapshot_records, freshness_status


def test_build_odds_snapshot_records_flattens_books_and_markets() -> None:
    records = build_odds_snapshot_records(
        [
            {
                "id": "evt",
                "commence_time": "2026-06-09T23:05:00Z",
                "home_team": "Yankees",
                "away_team": "Red Sox",
                "bookmakers": [
                    {
                        "key": "draftkings",
                        "title": "DraftKings",
                        "last_update": "2026-06-09T12:00:00Z",
                        "markets": [
                            {
                                "key": "h2h",
                                "outcomes": [
                                    {"name": "Yankees", "price": -120},
                                    {"name": "Red Sox", "price": 110},
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
        fetched_at=datetime(2026, 6, 9, 12, 5, tzinfo=timezone.utc),
    )

    assert len(records) == 2
    assert records[0]["provider_event_id"] == "evt"
    assert records[0]["game_date"].isoformat() == "2026-06-09"
    assert records[0]["book_key"] == "draftkings"
    assert records[0]["market"] == "h2h"


def test_freshness_status_marks_stale() -> None:
    status = freshness_status(
        datetime(2026, 6, 9, 10, 0, tzinfo=timezone.utc),
        as_of=datetime(2026, 6, 9, 13, 0, tzinfo=timezone.utc),
        max_age_minutes=120,
    )

    assert status["status"] == "stale"
    assert status["age_minutes"] == 180
