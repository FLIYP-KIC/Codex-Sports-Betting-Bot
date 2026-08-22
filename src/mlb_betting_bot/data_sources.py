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
            name="Retrosheet Game Logs",
            category="baseball",
            auth_env=(),
            primary_use="Season game-log ZIPs with 161 fields per game record",
            url="https://www.retrosheet.org/gamelogs/index.html",
            notes="Verified for the 2016-2025 backtest label layer.",
        ),
        DataSource(
            name="Chadwick Register",
            category="baseball",
            auth_env=(),
            primary_use=(
                "Player/person ID mapping across MLBAM, Retrosheet, Baseball Reference, "
                "FanGraphs"
            ),
            url="https://github.com/chadwickbureau/register",
            notes="Verified GitHub historical connector; use as ID glue.",
        ),
        DataSource(
            name="Chadwick Retrosplits",
            category="baseball",
            auth_env=(),
            primary_use="Retrosheet-derived MLB split data for fast historical baselines",
            url="https://github.com/chadwickbureau/retrosplits",
            notes="Useful before deeper pitch-level feature expansion.",
        ),
        DataSource(
            name="SABR Lahman Database",
            category="baseball",
            auth_env=(),
            primary_use="Historical Lahman-style batting, pitching, fielding, teams, people",
            url="https://sabr.org/lahman-database/",
            notes="Use as long-run historical context; current version covers 1871-2025.",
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
            primary_use="Primary current U.S. moneyline, full-game spread, and totals prices",
            url="https://api.theoddsapi.com/docs",
            notes="Primary actionable price source; persist morning, T-60, T-30, and T-5 snapshots.",
        ),
        DataSource(
            name="SharpAPI",
            category="auxiliary odds",
            auth_env=("SHARPAPI_KEY",),
            primary_use="Delayed DraftKings/FanDuel MLB run-line disagreement reference",
            url="https://docs.sharpapi.io/en/api-reference/odds/",
            notes="Free tier is 12 requests/minute with a 60-second delay; never replaces primary odds.",
        ),
        DataSource(
            name="API-Sports Baseball",
            category="supplemental baseball and odds",
            auth_env=("API_SPORTS_API_KEY",),
            primary_use="Schedule/status corroboration, standings, and permitted auxiliary odds",
            url="https://api-sports.io/sports/baseball",
            notes="Free tier is quota-ledgered at 100 requests per UTC day with a protected reserve.",
        ),
        DataSource(
            name="BALLDONTLIE MLB",
            category="supplemental baseball",
            auth_env=("BALLDONTLIE_API_KEY",),
            primary_use="Team/player mappings and game-identity corroboration",
            url="https://mlb.balldontlie.io/",
            notes="Free endpoints do not supply production odds, injuries, lineups, or model statistics.",
        ),
        DataSource(
            name="SportsDataIO",
            category="contract test",
            auth_env=("SPORTSDATAIO_API_KEY",),
            primary_use="Free-trial authentication and response-shape validation only",
            url="https://sportsdata.io/developers/api-documentation/mlb",
            notes="Free-trial values are scrambled and quarantined from all real-data paths.",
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
        DataSource(
            name="Postgres",
            category="local storage",
            auth_env=("DATABASE_URL",),
            primary_use="Durable local system of record for app, automation, and audit tables",
            url="https://www.postgresql.org/",
            notes="Local working store; Supabase can mirror shared AI logs.",
        ),
        DataSource(
            name="Supabase",
            category="shared storage",
            auth_env=("SUPABASE_URL", "SUPABASE_KEY"),
            primary_use="Shared cloud data log for multiple AI sports-bot agents",
            url="https://supabase.com/docs",
            notes="Use anon key only for tables/policies intended for client-safe writes.",
        ),
        DataSource(
            name="Firecrawl",
            category="scraping",
            auth_env=("FIRECRAWL_API_URL",),
            primary_use="Supplemental public context scraping for news, lineup notes, and injuries",
            url="https://docs.firecrawl.dev/",
            notes="Self-hosted Docker path; no sportsbook-page scraping in v1.",
        ),
        DataSource(
            name="Local Worker",
            category="automation",
            auth_env=("LOCAL_WORKER_SECRET",),
            primary_use="Signed local API for optional local scripts and dashboard-adjacent jobs",
            url="http://localhost:8000/health",
            notes="No cloud scheduler in v1; local CLI jobs write directly to Postgres.",
        ),
        DataSource(
            name="Telegram",
            category="notifications",
            auth_env=("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"),
            primary_use="Recommendation summaries, PASS days, and automation failure alerts",
            url="https://core.telegram.org/bots/api",
            notes="Recommendation-only; no wager placement.",
        ),
    ]
