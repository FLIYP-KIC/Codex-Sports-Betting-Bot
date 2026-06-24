from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pytest

from mlb_betting_bot.config import Settings
from mlb_betting_bot.polymarket import (
    american_from_probability,
    attach_polymarket_references_to_card,
    build_polymarket_mlb_snapshot,
    ingest_polymarket_mlb,
    polymarket_profit_amount,
    polymarket_profit_units,
)


def test_polymarket_price_conversion_and_contract_profit() -> None:
    assert american_from_probability(0.4) == 150
    assert american_from_probability(0.6) == -150

    win_amount = polymarket_profit_amount(
        fill_price=0.47,
        contracts=31.91,
        fees=0.05,
        result="win",
    )
    loss_amount = polymarket_profit_amount(
        fill_price=0.47,
        contracts=31.91,
        fees=0.05,
        result="loss",
    )

    assert win_amount == 16.86
    assert loss_amount == -15.05
    assert polymarket_profit_units(
        profit_amount=win_amount,
        stake=15.05,
        stake_units=1.0,
    ) == pytest.approx(1.1203)


def test_polymarket_snapshot_matches_games_and_decorates_card() -> None:
    snapshot = build_polymarket_mlb_snapshot(
        event_payload=_event_payload(),
        games=[_game()],
        card_date=date(2026, 6, 7),
        timezone_name="America/Puerto_Rico",
        client=None,
    )

    assert snapshot["coverage"]["matched"] == 4
    assert snapshot["coverage"]["unmatched"] == 0
    assert snapshot["markets"][0]["sports_market_type"] == "moneyline"

    card = {
        "card_date": "2026-06-07",
        "recommendations": [
            {
                "mlb_game_pk": 123,
                "market": "moneyline",
                "selection": "New York Yankees",
                "display_line": "New York Yankees ML",
                "model_probability": 0.66,
            },
            {
                "mlb_game_pk": 123,
                "market": "total",
                "selection": "Over 8.5",
                "display_line": "Over 8.5 runs",
                "line": 8.5,
                "model_probability": 0.57,
            },
        ],
    }

    decorated = attach_polymarket_references_to_card(card, snapshot)

    moneyline_ref = decorated["recommendations"][0]["polymarket_reference"]
    total_ref = decorated["recommendations"][1]["polymarket_reference"]
    assert moneyline_ref["price"] == 0.62
    assert moneyline_ref["american_odds"] == -163
    assert moneyline_ref["edge_pct"] == 4.0
    assert total_ref["price"] == 0.53
    assert decorated["polymarket"]["references_attached"] == 2


def test_polymarket_ingest_dry_run_does_not_write() -> None:
    store = NoWriteStore()
    result = ingest_polymarket_mlb(
        settings=_settings(),
        store=store,
        card_date=date(2026, 6, 7),
        write=False,
        client=FakePolymarketClient(),
        games=[_game()],
        fetch_bbo=False,
    )

    assert result["writes"] is False
    assert result["coverage"]["matched"] == 4
    assert store.write_calls == []


class NoWriteStore:
    def __init__(self) -> None:
        self.write_calls: list[str] = []

    def fetch_games(self, start_date=None, end_date=None):
        return [_game()]

    def save_raw_payload(self, *args, **kwargs):
        self.write_calls.append("save_raw_payload")
        raise AssertionError("dry-run must not save payloads")

    def upsert_polymarket_data(self, *args, **kwargs):
        self.write_calls.append("upsert_polymarket_data")
        raise AssertionError("dry-run must not upsert polymarket data")


@dataclass(frozen=True)
class FakePolymarketClient:
    def fetch_mlb_events(self, *, league_slug: str = "mlb"):
        return _event_payload()


def _game() -> dict:
    return {
        "mlb_game_pk": 123,
        "game_date": "2026-06-07",
        "start_time": "2026-06-07T17:00:00Z",
        "home_team_name": "New York Yankees",
        "away_team_name": "Boston Red Sox",
    }


def _event_payload() -> dict:
    return {
        "events": [
            {
                "id": "event-1",
                "slug": "mlb-bos-nyy-2026-06-07",
                "title": "Boston Red Sox vs. New York Yankees",
                "description": "Boston Red Sox vs. New York Yankees",
                "startDate": "2026-06-07T17:00:00Z",
                "startTime": "2026-06-07T17:00:00Z",
                "category": "sports",
                "markets": [
                    {
                        "id": "m1",
                        "slug": "mlb-bos-nyy-2026-06-07",
                        "question": "Boston Red Sox vs. New York Yankees",
                        "sportsMarketType": "moneyline",
                        "marketType": "moneyline",
                        "active": True,
                        "marketSides": [
                            {
                                "id": "s-home",
                                "description": "New York Yankees",
                                "price": "0.62",
                                "long": True,
                                "team": {"id": 1, "name": "New York Yankees"},
                            },
                            {
                                "id": "s-away",
                                "description": "Boston Red Sox",
                                "price": "0.38",
                                "long": True,
                                "team": {"id": 2, "name": "Boston Red Sox"},
                            },
                        ],
                    },
                    {
                        "id": "m2",
                        "slug": "mlb-bos-nyy-total-8pt5-2026-06-07",
                        "question": "Total: Over/Under 8.5",
                        "sportsMarketType": "total",
                        "marketType": "total",
                        "line": 8.5,
                        "active": True,
                        "marketSides": [
                            {
                                "id": "s-over",
                                "description": "Over",
                                "price": "0.53",
                                "long": True,
                            },
                            {
                                "id": "s-under",
                                "description": "Under",
                                "price": "0.47",
                                "long": True,
                            },
                        ],
                    },
                ],
            }
        ]
    }


def _settings() -> Settings:
    return Settings(
        timezone="America/Puerto_Rico",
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
        the_odds_api_key=None,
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
