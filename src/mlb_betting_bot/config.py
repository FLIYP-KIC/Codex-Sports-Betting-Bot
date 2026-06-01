from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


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
    the_odds_api_key: str | None
    sportsdataio_api_key: str | None
    odds_api_io_key: str | None
    sharpapi_key: str | None
    kaggle_username: str | None
    kaggle_key: str | None
    visual_crossing_api_key: str | None
    openweather_api_key: str | None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            timezone=os.getenv("MLB_BOT_TIMEZONE", "America/Puerto_Rico"),
            bankroll=_float_env("MLB_BOT_BANKROLL", 1000.0),
            data_dir=Path(os.getenv("MLB_BOT_DATA_DIR", "data")),
            duckdb_path=Path(os.getenv("MLB_BOT_DUCKDB_PATH", "data/mlb_betting.duckdb")),
            the_odds_api_key=os.getenv("THE_ODDS_API_KEY") or None,
            sportsdataio_api_key=os.getenv("SPORTSDATAIO_API_KEY") or None,
            odds_api_io_key=os.getenv("ODDS_API_IO_KEY") or None,
            sharpapi_key=os.getenv("SHARPAPI_KEY") or None,
            kaggle_username=os.getenv("KAGGLE_USERNAME") or None,
            kaggle_key=os.getenv("KAGGLE_KEY") or None,
            visual_crossing_api_key=os.getenv("VISUAL_CROSSING_API_KEY") or None,
            openweather_api_key=os.getenv("OPENWEATHER_API_KEY") or None,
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
        providers.append("MLB Stats API")
        providers.append("Open-Meteo")
        return providers


def load_settings() -> Settings:
    return Settings.from_env()

