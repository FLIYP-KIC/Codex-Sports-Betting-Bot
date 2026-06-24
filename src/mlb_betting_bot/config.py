from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return float(raw)


@dataclass(frozen=True)
class Settings:
    timezone: str
    bankroll: float
    data_dir: Path
    duckdb_path: Path
    database_url: str | None
    local_worker_secret: str | None
    telegram_bot_token: str | None
    telegram_chat_id: str | None
    firecrawl_api_url: str
    firecrawl_api_version: str
    firecrawl_api_key: str | None
    supabase_url: str | None
    supabase_key: str | None
    supabase_log_table: str
    supabase_sync_enabled: bool
    the_odds_api_key: str | None
    sportsdataio_api_key: str | None
    odds_api_io_key: str | None
    sharpapi_key: str | None
    kaggle_username: str | None
    kaggle_key: str | None
    visual_crossing_api_key: str | None
    openweather_api_key: str | None
    polymarket_enabled: bool
    polymarket_us_gateway_url: str

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            timezone=os.getenv("MLB_BOT_TIMEZONE", "America/Puerto_Rico"),
            bankroll=_float_env("MLB_BOT_BANKROLL", 1000.0),
            data_dir=Path(os.getenv("MLB_BOT_DATA_DIR", "data")),
            duckdb_path=Path(os.getenv("MLB_BOT_DUCKDB_PATH", "data/mlb_betting.duckdb")),
            database_url=os.getenv("DATABASE_URL") or None,
            local_worker_secret=os.getenv("LOCAL_WORKER_SECRET") or None,
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN") or None,
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID") or None,
            firecrawl_api_url=os.getenv("FIRECRAWL_API_URL", "http://localhost:3002"),
            firecrawl_api_version=os.getenv("FIRECRAWL_API_VERSION", "v2"),
            firecrawl_api_key=os.getenv("FIRECRAWL_API_KEY") or None,
            supabase_url=os.getenv("SUPABASE_URL") or None,
            supabase_key=os.getenv("SUPABASE_KEY") or os.getenv("SUPABASE_ANON_KEY") or None,
            supabase_log_table=os.getenv("SUPABASE_LOG_TABLE", "bot_data_log"),
            supabase_sync_enabled=_bool_env("SUPABASE_SYNC_ENABLED", False),
            the_odds_api_key=os.getenv("THE_ODDS_API_KEY") or None,
            sportsdataio_api_key=os.getenv("SPORTSDATAIO_API_KEY") or None,
            odds_api_io_key=os.getenv("ODDS_API_IO_KEY") or None,
            sharpapi_key=os.getenv("SHARPAPI_KEY") or None,
            kaggle_username=os.getenv("KAGGLE_USERNAME") or None,
            kaggle_key=os.getenv("KAGGLE_KEY") or None,
            visual_crossing_api_key=os.getenv("VISUAL_CROSSING_API_KEY") or None,
            openweather_api_key=os.getenv("OPENWEATHER_API_KEY") or None,
            polymarket_enabled=_bool_env("POLYMARKET_ENABLED", True),
            polymarket_us_gateway_url=os.getenv(
                "POLYMARKET_US_GATEWAY_URL",
                "https://gateway.polymarket.us",
            ),
        )

    def configured_providers(self) -> list[str]:
        providers: list[str] = []
        if self.the_odds_api_key:
            providers.append("The Odds API")
        if self.sportsdataio_api_key:
            providers.append("SportsDataIO")
        if self.odds_api_io_key:
            providers.append("Odds-API.io")
        if self.sharpapi_key:
            providers.append("SharpAPI")
        if self.kaggle_username and self.kaggle_key:
            providers.append("Kaggle")
        if self.visual_crossing_api_key:
            providers.append("Visual Crossing")
        if self.openweather_api_key:
            providers.append("OpenWeather")
        if self.database_url:
            providers.append("Postgres")
        if self.supabase_url and self.supabase_key:
            providers.append("Supabase")
        if self.local_worker_secret:
            providers.append("Local Worker")
        if self.firecrawl_api_url:
            providers.append("Firecrawl")
        if self.polymarket_enabled:
            providers.append("Polymarket US")
        if self.telegram_bot_token and self.telegram_chat_id:
            providers.append("Telegram")
        providers.append("MLB Stats API")
        providers.append("Open-Meteo")
        return providers


def load_settings() -> Settings:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    return Settings.from_env()
