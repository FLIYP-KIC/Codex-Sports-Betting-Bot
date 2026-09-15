from __future__ import annotations

import os
from dataclasses import dataclass, field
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


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return int(raw)


def _csv_env(name: str) -> tuple[str, ...]:
    return tuple(value.strip() for value in os.getenv(name, "").split(",") if value.strip())


@dataclass(frozen=True)
class Settings:
    timezone: str
    bankroll: float
    data_dir: Path
    duckdb_path: Path
    database_url: str | None = field(repr=False)
    local_worker_secret: str | None = field(repr=False)
    telegram_bot_token: str | None = field(repr=False)
    telegram_chat_id: str | None = field(repr=False)
    firecrawl_api_url: str
    firecrawl_api_version: str
    firecrawl_api_key: str | None = field(repr=False)
    supabase_url: str | None
    supabase_key: str | None = field(repr=False)
    supabase_log_table: str
    supabase_sync_enabled: bool
    the_odds_api_key: str | None = field(repr=False)
    sportsdataio_api_key: str | None = field(repr=False)
    odds_api_io_key: str | None = field(repr=False)
    sharpapi_key: str | None = field(repr=False)
    kaggle_username: str | None
    kaggle_key: str | None = field(repr=False)
    visual_crossing_api_key: str | None = field(repr=False)
    openweather_api_key: str | None = field(repr=False)
    polymarket_enabled: bool
    polymarket_us_gateway_url: str
    the_odds_api_monthly_budget: int = 500
    the_odds_api_daily_budget: int = 12
    the_odds_api_protected_reserve: int = 12
    the_odds_api_consumer_id: str = "mlb-betting-bot"
    the_odds_api_scheduled_stages: tuple[str, ...] = ("morning",)
    sportsgameodds_api_key: str | None = field(default=None, repr=False)
    sportsgameodds_api_url: str = "https://api.sportsgameodds.com/v2"
    sportsgameodds_enabled: bool = True
    sportsgameodds_monthly_object_budget: int = 2500
    sportsgameodds_daily_request_budget: int = 3
    sportsgameodds_max_events: int = 30
    balldontlie_api_key: str | None = field(default=None, repr=False)
    balldontlie_api_url: str = "https://api.balldontlie.io/mlb/v1"
    balldontlie_enabled: bool = True
    balldontlie_daily_budget: int = 20
    api_sports_api_key: str | None = field(default=None, repr=False)
    api_sports_api_url: str = "https://v1.baseball.api-sports.io"
    api_sports_enabled: bool = True
    api_sports_daily_budget: int = 100
    api_sports_recovery_reserve: int = 20
    api_sports_mlb_league_id: int = 1
    sportsdataio_api_url: str = "https://api.sportsdata.io/v3/mlb"
    sportsdataio_contract_test_enabled: bool = True
    sportsdataio_daily_budget: int = 2
    crawl4ai_api_url: str = "http://crawl4ai:11235"
    crawl4ai_api_token: str | None = field(default=None, repr=False)
    crawl4ai_enabled: bool = False
    mlb_context_source_urls: tuple[str, ...] = ()
    supplemental_provider_shadow_mode: bool = True
    sharpapi_api_url: str = "https://api.sharpapi.io"
    sharpapi_enabled: bool = True
    sharpapi_daily_budget: int = 24
    sharpapi_max_pages: int = 2
    sportradar_nfl_api_key: str | None = field(default=None, repr=False)
    sportradar_nfl_api_url: str = (
        "https://api.sportradar.com/nfl/official/production/v7/en"
    )
    sportradar_nfl_enabled: bool = False
    sportradar_nfl_daily_request_budget: int = 20
    sportradar_nfl_recovery_reserve: int = 1

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            timezone=os.getenv("MLB_BOT_TIMEZONE", "America/Phoenix"),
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
            the_odds_api_monthly_budget=_int_env("THE_ODDS_API_MONTHLY_BUDGET", 500),
            the_odds_api_daily_budget=_int_env("THE_ODDS_API_DAILY_BUDGET", 12),
            the_odds_api_protected_reserve=_int_env(
                "THE_ODDS_API_PROTECTED_RESERVE", 12
            ),
            the_odds_api_consumer_id=os.getenv(
                "THE_ODDS_API_CONSUMER_ID", "mlb-betting-bot"
            ),
            the_odds_api_scheduled_stages=_csv_env("THE_ODDS_API_SCHEDULED_STAGES")
            or ("morning",),
            sportsgameodds_api_key=os.getenv("SPORTSGAMEODDS_API_KEY") or None,
            sportsgameodds_api_url=os.getenv(
                "SPORTSGAMEODDS_API_URL", "https://api.sportsgameodds.com/v2"
            ),
            sportsgameodds_enabled=_bool_env("SPORTSGAMEODDS_ENABLED", True),
            sportsgameodds_monthly_object_budget=_int_env(
                "SPORTSGAMEODDS_MONTHLY_OBJECT_BUDGET", 2500
            ),
            sportsgameodds_daily_request_budget=_int_env(
                "SPORTSGAMEODDS_DAILY_REQUEST_BUDGET", 3
            ),
            sportsgameodds_max_events=_int_env("SPORTSGAMEODDS_MAX_EVENTS", 30),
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
            balldontlie_api_key=os.getenv("BALLDONTLIE_API_KEY") or None,
            balldontlie_api_url=os.getenv(
                "BALLDONTLIE_API_URL", "https://api.balldontlie.io/mlb/v1"
            ),
            balldontlie_enabled=_bool_env("BALLDONTLIE_ENABLED", True),
            balldontlie_daily_budget=_int_env("BALLDONTLIE_DAILY_BUDGET", 20),
            api_sports_api_key=os.getenv("API_SPORTS_API_KEY") or None,
            api_sports_api_url=os.getenv(
                "API_SPORTS_API_URL", "https://v1.baseball.api-sports.io"
            ),
            api_sports_enabled=_bool_env("API_SPORTS_ENABLED", True),
            api_sports_daily_budget=_int_env("API_SPORTS_DAILY_BUDGET", 100),
            api_sports_recovery_reserve=_int_env("API_SPORTS_RECOVERY_RESERVE", 20),
            api_sports_mlb_league_id=_int_env("API_SPORTS_MLB_LEAGUE_ID", 1),
            sportsdataio_api_url=os.getenv(
                "SPORTSDATAIO_API_URL", "https://api.sportsdata.io/v3/mlb"
            ),
            sportsdataio_contract_test_enabled=_bool_env(
                "SPORTSDATAIO_CONTRACT_TEST_ENABLED", True
            ),
            sportsdataio_daily_budget=_int_env("SPORTSDATAIO_DAILY_BUDGET", 2),
            crawl4ai_api_url=os.getenv("CRAWL4AI_API_URL", "http://crawl4ai:11235"),
            crawl4ai_api_token=os.getenv("CRAWL4AI_API_TOKEN") or None,
            crawl4ai_enabled=_bool_env("CRAWL4AI_ENABLED", False),
            mlb_context_source_urls=_csv_env("MLB_CONTEXT_SOURCE_URLS"),
            supplemental_provider_shadow_mode=_bool_env(
                "SUPPLEMENTAL_PROVIDER_SHADOW_MODE", True
            ),
            sharpapi_api_url=os.getenv("SHARPAPI_API_URL", "https://api.sharpapi.io"),
            sharpapi_enabled=_bool_env("SHARPAPI_ENABLED", True),
            sharpapi_daily_budget=_int_env("SHARPAPI_DAILY_BUDGET", 24),
            sharpapi_max_pages=_int_env("SHARPAPI_MAX_PAGES", 2),
            sportradar_nfl_api_key=os.getenv("SPORTRADAR_NFL_API_KEY") or None,
            sportradar_nfl_api_url=os.getenv(
                "SPORTRADAR_NFL_API_URL",
                "https://api.sportradar.com/nfl/official/production/v7/en",
            ),
            sportradar_nfl_enabled=_bool_env("SPORTRADAR_NFL_ENABLED", False),
            sportradar_nfl_daily_request_budget=_int_env(
                "SPORTRADAR_NFL_DAILY_REQUEST_BUDGET", 20
            ),
            sportradar_nfl_recovery_reserve=_int_env(
                "SPORTRADAR_NFL_RECOVERY_RESERVE", 1
            ),
        )

    def configured_providers(self) -> list[str]:
        providers: list[str] = []
        if self.the_odds_api_key:
            providers.append("The Odds API")
        if self.balldontlie_enabled and self.balldontlie_api_key:
            providers.append("BALLDONTLIE")
        if self.api_sports_enabled and self.api_sports_api_key:
            providers.append("API-Sports")
        if self.sportsdataio_api_key:
            providers.append("SportsDataIO")
        if self.odds_api_io_key:
            providers.append("Odds-API.io")
        if self.sharpapi_enabled and self.sharpapi_key:
            providers.append("SharpAPI")
        if self.sportsgameodds_enabled and self.sportsgameodds_api_key:
            providers.append("SportsGameOdds")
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
        if self.firecrawl_api_url and self.firecrawl_api_key:
            providers.append("Firecrawl")
        if self.crawl4ai_enabled and self.crawl4ai_api_url and self.crawl4ai_api_token:
            providers.append("Crawl4AI")
        if self.polymarket_enabled:
            providers.append("Polymarket US")
        if self.sportradar_nfl_enabled and self.sportradar_nfl_api_key:
            providers.append("Sportradar NFL")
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
