# MLB Data Source Catalog

Sources checked June 1, 2026. Use licensing and provider terms before production
use, especially for scraped or redistributable data.

## Free or Open Baseball Data

| Source | Auth | Primary Use | Notes |
| --- | --- | --- | --- |
| MLB Stats API | None | Schedule, game IDs, probable pitchers, box scores, linescores, play-by-play, lineups once posted | Public but unofficially documented; good live backbone. |
| pybaseball | None | Statcast, FanGraphs, Baseball Reference, standings, Lahman/Retrosheet helpers | Python package that wraps common baseball data sources. |
| Baseball Savant / Statcast | None | Pitch-level events, batted-ball quality, pitch movement, xwOBA-style inputs | Prefer access through pybaseball for repeatable pulls. |
| Retrosheet | None | Historical event files, game logs, play-by-play CSVs | Excellent for historical modeling and validation. |
| Chadwick Bureau Baseball Databank | None | Lahman-style historical batting, pitching, fielding, teams, people | Good long-run historical context; not enough for modern betting alone. |
| Chadwick Register | None | Player/person ID mapping | Useful glue across MLBAM, Retrosheet, Baseball Reference, FanGraphs IDs. |

## Kaggle Datasets

| Dataset | Auth | Primary Use | Notes |
| --- | --- | --- | --- |
| MLB Statcast data (`s903124/mlb-statcast-data`) | `KAGGLE_USERNAME`, `KAGGLE_KEY` | Historical pitch-level Statcast snapshot | License is listed as unknown; verify before use. |
| MLB Baseball Umpire Scorecards 2015-2022 (`mattop/mlb-baseball-umpire-scorecards-2015-2022`) | `KAGGLE_USERNAME`, `KAGGLE_KEY` | Umpire tendencies and historical zone/run context | CC0 per Kaggle listing. |

## Odds and Betting APIs

| Provider | Env Var | Primary Use | Notes |
| --- | --- | --- | --- |
| The Odds API | `THE_ODDS_API_KEY` | U.S. sportsbook odds, game markets, some props depending plan | Good first odds provider for MVP. |
| SportsDataIO | `SPORTSDATAIO_API_KEY` | MLB stats, injuries, projected/confirmed lineups, odds products | More complete but plan-gated. |
| Odds-API.io | `ODDS_API_IO_KEY` | Alternative odds feed | Validate U.S. book and prop coverage before relying on it. |
| SharpAPI | `SHARPAPI_KEY` | Alternative MLB odds feed | Evaluate coverage, latency, and settlement data. |

## Weather and Park Context

| Provider | Env Var | Primary Use | Notes |
| --- | --- | --- | --- |
| Open-Meteo | None | Forecast and historical weather by lat/lon | No key for basic use; good default for park weather. |
| Visual Crossing | `VISUAL_CROSSING_API_KEY` | Forecast, historical weather, current conditions | Useful if we need one paid weather source with history and forecasts. |
| NOAA/NWS | None for many endpoints | U.S. weather observations and alerts | More work to map to ballparks, but good for verification. |

## Recommended Initial Data Stack

1. MLB Stats API for schedule, game IDs, probable pitchers, and lineups.
2. pybaseball/Statcast for historical pitch and batted-ball features.
3. Retrosheet and Baseball Databank for historical baselines and ID mapping.
4. The Odds API for current market prices.
5. Open-Meteo first, Visual Crossing if better history/forecast consistency is
   needed.
6. Kaggle datasets as supplemental snapshots, not the primary pipeline.

