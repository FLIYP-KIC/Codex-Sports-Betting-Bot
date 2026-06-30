from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from typer.testing import CliRunner

from mlb_betting_bot import cli
from mlb_betting_bot.config import Settings


def test_compare_daily_preview_command_outputs_json(monkeypatch) -> None:
    calls: dict[str, object] = {}

    def fake_compare(**kwargs):
        calls.update(kwargs)
        return {
            "mode": "preview_compare",
            "writes": False,
            "card_date": kwargs["card_date"].isoformat(),
            "odds": None,
        }

    monkeypatch.setattr(cli, "load_settings", _settings)
    monkeypatch.setattr(cli, "_store", lambda: object())
    monkeypatch.setattr(cli, "build_daily_preview_comparison", fake_compare)

    result = CliRunner().invoke(
        cli.app,
        [
            "compare-daily-preview",
            "--card-date",
            "2026-06-05",
            "--no-odds",
            "--baseline-model",
            "--no-polymarket",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["mode"] == "preview_compare"
    assert payload["writes"] is False
    assert calls["card_date"] == date(2026, 6, 5)
    assert calls["use_odds"] is False
    assert calls["use_trained_model"] is False
    assert calls["use_polymarket"] is False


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
        polymarket_enabled=False,
        polymarket_us_gateway_url="https://gateway.polymarket.us",
    )
