from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DataSource:
    name: str
    category: str
    auth_env: tuple[str, ...]
    primary_use: str
    url: str
    notes: str


def mlb_data_sources() -> list[DataSource]:
    return [
        DataSource(
            name="MLB Stats API",
            category="baseball",
            auth_env=(),
            primary_use="Schedules, probable pitchers, boxscores, linescores, play-by-play",
            url="https://statsapi.mlb.com",
            notes="Public API with community documentation; no key required.",
        ),
        DataSource(
            name="pybaseball",
            category="baseball",
            auth_env=(),
            primary_use="Statcast, FanGraphs, Baseball Reference, Lahman, Retrosheet helpers",
            url="https://github.com/jldbc/pybaseball",
            notes="Python package; use caching and respectful request cadence.",
        ),
        DataSource(
            name="Retrosheet",
            category="baseball",
            auth_env=(),
            primary_use="Historical event files, game logs, play-by-play CSVs",
            url="https://www.retrosheet.org/",
            notes="Excellent historical source for backtests.",
        ),
        DataSource(
            name="Chadwick Bureau Baseball Databank",
            category="baseball",
            auth_env=(),
            primary_use="Historical Lahman-style baseball tables",
            url="https://github.com/chadwickbureau/baseballdatabank",
            notes="Useful for player/team history and long-run baselines.",
        ),
        DataSource(
            name="Kaggle",
            category="datasets",
            auth_env=("KAGGLE_USERNAME", "KAGGLE_KEY"),
            primary_use="Supplemental public MLB datasets and snapshots",
            url="https://github.com/Kaggle/kaggle-api",
            notes="Check each dataset license before production use.",
        ),
        DataSource(
            name="The Odds API",
            category="odds",
            auth_env=("THE_ODDS_API_KEY",),
            primary_use="Current U.S. sportsbook odds",
            url="https://api.theoddsapi.com/docs",
            notes="Good first odds provider for MVP line shopping.",
        ),
        DataSource(
            name="SportsDataIO",
            category="paid sports data",
            auth_env=("SPORTSDATAIO_API_KEY",),
            primary_use="Stats, injuries, lineups, odds depending subscription",
            url="https://sportsdata.io/developers/api-documentation/mlb",
            notes="Plan-gated but useful as a consolidated provider.",
        ),
        DataSource(
            name="Open-Meteo",
            category="weather",
            auth_env=(),
            primary_use="Forecast and historical weather by ballpark coordinates",
            url="https://open-meteo.com/",
            notes="No API key required for basic non-commercial usage.",
        ),
        DataSource(
            name="Visual Crossing",
            category="weather",
            auth_env=("VISUAL_CROSSING_API_KEY",),
            primary_use="Weather history, forecast, and current conditions",
            url="https://www.visualcrossing.com/weather-api/",
            notes="Good paid/limited-free complement to Open-Meteo.",
        ),
    ]

