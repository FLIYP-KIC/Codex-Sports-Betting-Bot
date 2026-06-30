from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from mlb_betting_bot.config import Settings
from mlb_betting_bot.daily import _active_ev_policy, build_daily_preview, build_daily_preview_comparison


def test_preview_daily_scores_live_schedule_without_store_writes() -> None:
    store = ReadOnlyStore()
    result = build_daily_preview(
        settings=_settings(),
        store=store,
        card_date=datetime(2026, 6, 5, tzinfo=timezone.utc).date(),
        use_odds=True,
        use_trained_model=False,
        use_polymarket=False,
        schedule_client=FakeScheduleClient(),
        odds_client=FakeOddsClient(),
        as_of=datetime(2026, 6, 5, 18, 0, tzinfo=timezone.utc),
    )

    assert result["mode"] == "preview"
    assert result["writes"] is False
    assert result["schedule"]["games_found"] == 3
    assert result["schedule"]["context_games"] == 0
    assert result["schedule"]["eligible_games"] == 1
    assert result["schedule"]["exclusions"]["live"] == 1
    assert result["schedule"]["exclusions"]["already_started"] == 1
    assert result["odds"]["usage"] == {"requests_remaining": 99}
    assert len(result["card"]["predictions"]) == 1
    assert store.write_calls == []


def test_active_ev_policy_uses_store_policy_when_available() -> None:
    policy = _active_ev_policy(StoreWithActivePolicy())

    assert policy.tracked_thresholds["moneyline"] == 55.0
    assert policy.tracked_thresholds["total"] == 65.0
    assert policy.source == "postgres"


def test_compare_daily_preview_reports_stored_vs_preview_diff_without_writes() -> None:
    store = StoreWithStoredCard()
    result = build_daily_preview_comparison(
        settings=_settings(),
        store=store,
        card_date=datetime(2026, 6, 5, tzinfo=timezone.utc).date(),
        use_odds=True,
        use_trained_model=False,
        use_polymarket=False,
        schedule_client=FakeScheduleClient(),
        odds_client=FakeOddsClient(),
        as_of=datetime(2026, 6, 5, 18, 0, tzinfo=timezone.utc),
    )

    assert result["mode"] == "preview_compare"
    assert result["writes"] is False
    assert result["deltas"]["recommendation_count"] == {"stored": 1, "preview": 0, "delta": -1}
    assert result["deltas"]["recommendations"]["removed"][0]["selection"] == "Under 8.5 runs"
    assert result["odds"]["usage"] == {"requests_remaining": 99}
    assert store.write_calls == []


class ReadOnlyStore:
    def __init__(self) -> None:
        self.write_calls: list[str] = []

    def latest_model_run(self, target: str | None = None):
        return None

    def fetch_games(self, start_date=None, end_date=None):
        return []

    def save_raw_payload(self, *args, **kwargs):
        self.write_calls.append("save_raw_payload")
        raise AssertionError("preview must not save raw payloads")

    def insert_recommendation_card(self, *args, **kwargs):
        self.write_calls.append("insert_recommendation_card")
        raise AssertionError("preview must not insert cards")

    def insert_predictions(self, *args, **kwargs):
        self.write_calls.append("insert_predictions")
        raise AssertionError("preview must not insert predictions")


class StoreWithStoredCard(ReadOnlyStore):
    def fetch_recommendation_cards(self, start_date=None, end_date=None):
        return [
            {
                "id": "stored-card",
                "card_date": "2026-06-05",
                "as_of": "2026-06-05T16:00:00+00:00",
                "card": {
                    "as_of": "2026-06-05T16:00:00+00:00",
                    "status": "PRICED_EV",
                    "summary": "stored summary",
                    "recommendations": [
                        {
                            "mlb_game_pk": 1,
                            "away_team": "Away 1",
                            "home_team": "Home 1",
                            "market": "total",
                            "selection": "Under 8.5",
                            "display_line": "Under 8.5 runs",
                            "line": 8.5,
                            "book": "StoredBook",
                            "odds": -110,
                            "ev_pct": 12.5,
                            "display_ev_pct": 12.5,
                            "selection_status": "watchlist",
                            "adjusted_selection_status": "watchlist",
                            "review_flags": ["clv_no_data"],
                        }
                    ],
                },
                "created_at": "2026-06-05T16:00:00+00:00",
            }
        ]


class StoreWithActivePolicy:
    def active_ev_policy_run(self):
        return {
            "policy_version": "test-policy",
            "config": {"min_sample": 25, "max_odds_age_minutes": 60, "source": "postgres"},
            "thresholds": {
                "tracked_thresholds": {"moneyline": 55.0, "total": 65.0},
                "watchlist_thresholds": {"moneyline": 3.0, "total": 4.0},
            },
        }


class FakeScheduleClient:
    def fetch_schedule(self, start_date, end_date):
        return {
            "dates": [
                {
                    "date": "2026-06-05",
                    "games": [
                        _game(1, "2026-06-05T20:00:00Z", "Pre-Game"),
                        _game(2, "2026-06-05T17:00:00Z", "Pre-Game"),
                        _game(3, "2026-06-05T17:00:00Z", "In Progress"),
                    ],
                }
            ]
        }


@dataclass(frozen=True)
class FakeOddsResponse:
    events: list[dict]
    usage: dict[str, int]


class FakeOddsClient:
    def fetch_mlb_odds_with_usage(self, **kwargs):
        return FakeOddsResponse(events=[], usage={"requests_remaining": 99})


def _game(game_pk: int, start_time: str, status: str) -> dict:
    return {
        "gamePk": game_pk,
        "gameDate": start_time,
        "officialDate": "2026-06-05",
        "status": {"detailedState": status},
        "teams": {
            "away": {"team": {"id": 111, "name": f"Away {game_pk}"}},
            "home": {"team": {"id": 222, "name": f"Home {game_pk}"}},
        },
        "venue": {"name": "Test Park"},
    }


def _settings() -> Settings:
    return Settings(
        timezone="UTC",
        bankroll=1000.0,
        data_dir=Path("data"),
        duckdb_path=Path("data/mlb.duckdb"),
        database_url="postgresql://example",
        local_worker_secret=None,
        telegram_bot_token=None,
        telegram_chat_id=None,
        firecrawl_api_url="http://localhost:3002",
        firecrawl_api_version="v2",
        firecrawl_api_key=None,
        supabase_url=None,
        supabase_key=None,
        supabase_log_table="bot_data_log",
        supabase_sync_enabled=False,
        the_odds_api_key="test",
        sportsdataio_api_key=None,
        odds_api_io_key=None,
        sharpapi_key=None,
        kaggle_username=None,
        kaggle_key=None,
        visual_crossing_api_key=None,
        openweather_api_key=None,
        polymarket_enabled=True,
        polymarket_us_gateway_url="https://gateway.polymarket.us",
    )
