# Sports Data Source Catalog

MLB sources checked June 4, 2026; NFL sources checked September 9, 2026. Use licensing
and provider terms before production use, especially for scraped or redistributable
data.

## Free or Open NFL Data

| Source | Auth | Primary Use | Notes |
| --- | --- | --- | --- |
| [nflverse-data](https://github.com/nflverse/nflverse-data/releases) | None | Historical schedules, results, lines, play-by-play, weekly player/kicking/defensive stats, weekly rosters, snap counts, player IDs | Primary NFL research source. Release asset URLs, download manifests, schema validation, and 2016-2025 game materialization are implemented. Weekly player-stat releases currently end at 2024; play-by-play remains the current postgame source. |

The current NFL model uses schedules and play-by-play. Historical lines in the
schedule release are diagnostic labels, not timestamp-matched decision prices.
NFLverse player, roster, and ID releases are registered for the player-prop phase,
and nflverse GSIS IDs seed the canonical player mapping used by context records.

## Point-in-Time NFL Context

| Source | Access | Approved Use | Phase 3 controls |
| --- | --- | --- | --- |
| [nflverse-data](https://github.com/nflverse/nflverse-data) | Public release assets | Roster windows, canonical GSIS identity, practice/injury reports, and dated depth charts | Retain asset hashes and attribution. Injury rows use local capture as first-known because they lack publication timestamps. Not an official inactive source. |
| [NFL Football Operations](https://operations.nfl.com/calendar-events/nfl-important-dates) and linked official publications | Manual reviewed capture only | QB status, practice participation, injury/game status, and official inactives | Automated scraping is disabled. Every row requires source URL plus publication, observation, and fetch times. |
| NFL club publications reached through [NFL.com](https://www.nfl.com/teams/) | Manual reviewed capture only | Timestamped depth charts and roster notices | Per-document source review; automated scraping is disabled; source confidence is required. |
| [NOAA/NWS API](https://www.weather.gov/documentation/services-web-api) | Public API; identifiable User-Agent required | Pregame forecast snapshots | Store forecast issue and valid times separately. Tests and CI use fixtures only; realized weather cannot replace a forecast. |
| [Open-Meteo Forecast API](https://open-meteo.com/en/docs) | Public API; no key for the basic endpoint | Global pregame forecasts, including international NFL venues | Only reviewed coordinates are queried. Because the generic response has no model-run issue timestamp, local capture time is stored conservatively as the first-known/issue time; raw response and forecast-valid hour are retained. |
| [Sportradar Official NFL API Game Roster](https://developer.sportradar.com/football/reference/nfl-game-roster) | Licensed production API key | Official game-day inactive declarations | Production v7 host and header-only credential are enforced. Capture is event-specific at T-75, requires complete rosters and declared `deactivated` players for both teams, retains raw payloads, and uses local capture as first-known time. Disabled until a production license/key is configured. |
| Version-controlled manual registry | Repository-reviewed facts | Coaching and venue validity windows | Append-only evidence, publication/observation/fetch times, and explicit validity windows. |

Migration `018_nfl_context_snapshots.sql` registers these decisions and stores
immutable accepted records, quarantines, and versioned identity overrides. The Phase
3.1 adapter accepts injected payloads only: it has no HTTP transport and spends no
provider credits. Travel/rest and offensive-line continuity are derived in Phase 3.2
from the canonical schedule plus point-in-time availability/depth facts.

Phase 3.2 adds no source or transport. Its feature builder reads only injected or
already-persisted cutoff-safe records, verifies the Phase 1 nflverse feature version,
uses exact-role sportsbook quotes for game-market consensus, and records a source
manifest plus deterministic hashes. Nflverse schedule lines remain diagnostic labels
and are never accepted as entry prices or market features.

Phase 3.3 adds the first live context transport: a dry-run-first Open-Meteo adapter
for global forecasts. It queries only version-controlled venue coordinates, stores
the exact upstream payload, and appends both venue and weather records through the
existing cutoff and quarantine contract. The initial registry covers the 2026 Week
1 Melbourne Cricket Ground game; unknown stadiums remain explicit collection gaps
until reviewed coordinates are added. This source is free and consumes no Odds API
or sportsbook credits.

Phase 3.4 expands the venue registry to all 38 unique 2026 regular-season stadium
IDs and adds local nflverse injury/practice and dated-depth-chart normalization.
The adapter retains GSIS identity, provider timestamps where supplied, local fetch
time, raw provenance, and explicit validity windows. It uses no paid credits.
At that Phase 3.4 milestone, official game-day inactives still lacked an approved
transport; Firecrawl was not used as an unreviewed substitute.

Phase 3.5 implements that transport against Sportradar's licensed weekly Schedule
and Game Roster endpoints. One weekly request establishes exact event mappings;
one T-75 roster request per game supplies declared inactives, with a single reserved
recovery request and durable run keys. The implementation is complete, but live
coverage remains zero until a production subscription and API key are supplied.
NFL.com scraping remains disabled, and nflverse participation/roster rows remain
postgame or non-official evidence rather than substitutes for declared inactives.

Phase 4.1 also adds no source or transport. Its offline walk-forward runner accepts
only prepared v0.2 snapshots whose market provenance is `sports_market_quotes`,
rejects nflverse schedule lines as prices or features, and records zero provider
requests and zero paid credits in its artifact manifest. Synthetic test frames prove
the evaluation and leakage contracts but are not historical performance evidence.

Phase 4.2 reads only the local sanitized artifact set produced by Phase 4.1. Its
model-card verifier performs no acquisition, loads no executable model, and records
zero provider requests and paid credits. Declaring an artifact
`real_timestamp_matched` is an explicit review input and never inferred from a
fixture or from nflverse diagnostic lines.

Phase 4.3 adds no source or transport. It reads immutable v0.2 snapshots from
Postgres, re-hashes their feature/source payloads, and joins only nflverse event
identity and final scores. Schedule spread and total fields are removed before the
join. Its historical credit calculator applies the provider's documented ten-times
historical multiplier but performs no request.

Phase 5.1 registers weekly-roster, snap-count, and kicking-stat release assets and
uses them with schedules, players, and weekly player stats to construct regular
season player-game outcome labels. The weekly roster defines the candidate set;
GSIS/PFR identity conflicts and source rows without a candidate are quarantined.
Snap/stat presence is an observed-participation proxy, not an official game-day
active list. Routes remain unavailable. Evaluation reads local files only, uses no
sportsbook price, and spends no paid credits.

Phase 5.2 reuses the local weekly player and kicking releases for conditional
completion, yardage, touchdown, interception, catch, and kick-efficiency labels.
It adds no live source or transport. Game-environment inputs must be explicit Phase
4 simulated score draws, pre-kickoff and hash-bound to their reviewed model card;
realized nflverse scores and schedule lines are rejected as inputs. The currently
committed Phase 4 card is unqualified, so only injected/synthetic implementation
evidence is available and every prop family remains blocked.

The Phase 5.3 defensive-source audit registers the separate nflverse
`player_stats_def` release and validates all four provider defensive outcomes
against 2024 play-by-play. Sacks and defensive interceptions match exactly;
non-special-teams solo tackles and tackles-plus-assists exceed 99.6% nonzero-row
agreement and pass predeclared aggregate-error gates. Because the published weekly
defensive release ends at 2024, it is retained as a historical cross-check while
the existing current play-by-play refresh makes the ongoing postgame source
available. This does not supply pregame defensive opportunity predictions or
coupled draws.

The defensive opportunity extension joins weekly defender candidates to the player
identity spine, defensive snap counts, and accepted PBP outcomes. It emits
chronological participation, primary-role, snap, count, and per-snap-rate
predictions for offline Phase 5 research. Identity conflicts and positive outcomes
without defensive snaps are quarantined. The 2022–2024 evidence uses only local
nflverse assets and zero sportsbook credits. Historical weekly rosters are not
timestamped official inactive reports. The Phase 5.2 extension supplies
synthetic-contract defensive draws from these predictions and the existing
offensive draws. The Phase 5.3 defensive evaluator prices the four registered
markets from those hash-bound draws. Neither step adds a source or transport, and
neither is real calibration evidence.

Phase 6.1 adds no new source. Its prospective planner reads canonical nflverse
schedule identities and existing The Odds API event mappings, then dry-runs all
seven capture roles. The activation adapter reuses the Phase 2 provider, shared
quota ledger, circuit breaker, raw-payload store, quote schema, and
mapping/quarantine path. Live execution is disabled by default and requires an
exact immutable cohort authorization with a positive hard cap and expiry. Tests and
CI use fixtures only; authorization registration itself performs zero provider I/O.

## Free or Open Baseball Data

| Source | Auth | Primary Use | Notes |
| --- | --- | --- | --- |
| MLB Stats API | None | Schedule, game IDs, probable pitchers, box scores, linescores, play-by-play, lineups once posted | Public but unofficially documented; good live backbone. |
| pybaseball | None | Statcast, FanGraphs, Baseball Reference, standings, Lahman/Retrosheet helpers | Python package that wraps common baseball data sources. |
| Baseball Savant / Statcast | None | Pitch-level events, batted-ball quality, pitch movement, xwOBA-style inputs | Prefer access through pybaseball for repeatable pulls. |
| Retrosheet | None | Historical event files, game logs, play-by-play CSVs | Excellent for historical modeling and validation. |
| Retrosheet Game Logs | None | Lightweight game-level files with 161 fields per record | Individual season ZIPs verified for 2016 and 2025; 2016-2025 downloaded/materialized locally. |
| Chadwick Register | None | Player/person ID mapping | Useful glue across MLBAM, Retrosheet, Baseball Reference, FanGraphs IDs; GitHub download/materialization verified. |
| Chadwick Retrosheet / Retrosplits | None | GitHub-hosted Retrosheet-derived snapshots and split data | Useful for reproducible GitHub snapshots and fast baseline features. |
| SABR Lahman Database | None | Lahman-style historical batting, pitching, fielding, teams, people | Current version 2025 covers 1871-2025; use as historical context, not modern betting truth. |

## Kaggle Datasets

| Dataset | Auth | Primary Use | Notes |
| --- | --- | --- | --- |
| MLB Statcast data (`s903124/mlb-statcast-data`) | `KAGGLE_USERNAME`, `KAGGLE_KEY` | Historical pitch-level Statcast snapshot | License is listed as unknown; verify before use. |
| MLB Baseball Umpire Scorecards 2015-2022 (`mattop/mlb-baseball-umpire-scorecards-2015-2022`) | `KAGGLE_USERNAME`, `KAGGLE_KEY` | Umpire tendencies and historical zone/run context | CC0 per Kaggle listing. |
| MLB Vegas Odds (`christophertreasure/major-league-baseball-vegas-data`) | `KAGGLE_USERNAME`, `KAGGLE_KEY` | Free historical moneyline, totals, and run-line odds through 2021-style archives | Primary free closing-line benchmark source for V1. Download/materialization verified locally. |

Kaggle connection checks passed June 4, 2026:

- `mattop/mlb-baseball-umpire-scorecards-2015-2022` lists
  `mlb-umpire-scorecard.csv`; download, extract, and DuckDB materialization
  passed locally.
- `s903124/mlb-statcast-data` lists `statcast_2017.csv` and
  `Statcast_2018.csv` through `Statcast_2021.csv`; use as supplemental
  snapshot only.
- `christophertreasure/major-league-baseball-vegas-data` lists
  `oddsData.csv` and `oddsDataMLB.csv`; download and historical odds staging
  passed locally.

## Odds and Betting APIs

| Provider | Env Var | Primary Use | Notes |
| --- | --- | --- | --- |
| The Odds API | `THE_ODDS_API_KEY` | U.S. sportsbook NFL/MLB game markets and event-level supported player props | NFL featured and prop payload contracts are fixture-tested. Live NFL execution requires an expiring manifest-bound hard cap in addition to the shared quota gate. Current featured/event costs are estimated before I/O and reconciled from response headers. |
| SportsDataIO | `SPORTSDATAIO_API_KEY` | MLB stats, injuries, projected/confirmed lineups, odds products | More complete but plan-gated. |
| Odds-API.io | `ODDS_API_IO_KEY` | Alternative odds feed | Validate U.S. book and prop coverage before relying on it. |
| SharpAPI | `SHARPAPI_KEY` | Shadow MLB moneyline, run-line, and total pricing | Free books are normalized only as complete main-market pairs; never actionable before promotion. |
| SportsGameOdds | `SPORTSGAMEODDS_API_KEY` | Independent free-tier MLB shadow odds | Object-metered and limited to three bounded pulls/day; complete main-market pairs only. |

## Historical Odds Archives

| Source | Auth | Primary Use | Notes |
| --- | --- | --- | --- |
| Kaggle MLB Vegas Odds (`christophertreasure/major-league-baseball-vegas-data`) | `KAGGLE_USERNAME`, `KAGGLE_KEY` | Primary free historical closing-price benchmark | Staged locally as `kaggle_mlb_vegas_odds`; contributes 104,360 normalized odds rows for 2016-2021. |
| Sportsbook Reviews Online MLB archive | None | Secondary/cross-check historical open/close odds archive | Staged locally as `sbro_mlb_odds_archive`; contributes 79,282 normalized odds rows for 2016-2021 from season XLSX files. |
| The Odds API historical odds | `THE_ODDS_API_KEY` plus historical plan access | Future paid backfill for 2022-2025 and beyond | Placeholder adapter only for this milestone. See [The Odds API v4 guide](https://the-odds-api.com/liveapi/guides/v4/). |
| SportsDataIO MLB odds warehouse | `SPORTSDATAIO_API_KEY` plus plan access | Future paid historical odds and richer market archive | Placeholder adapter only for this milestone. See [SportsDataIO MLB docs](https://sportsdata.io/developers/api-documentation/mlb). |

Historical odds data gap: the verified free sources currently cover MLB closing
odds through 2021. Full 2022-2025 closing-line coverage requires paid historical
odds access or accumulating our own daily odds snapshots going forward.

## Shared Data Log

| Provider | Env Var | Primary Use | Notes |
| --- | --- | --- | --- |
| Supabase | `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_LOG_TABLE` | Shared cloud log across multiple sports-bot agents | Current client writes generic log rows with `source`, `event_type`, `payload`, and `created_at`. |

## Weather and Park Context

| Provider | Env Var | Primary Use | Notes |
| --- | --- | --- | --- |
| Open-Meteo | None | Forecast and historical weather by lat/lon | No key for basic use; good default for park weather. |
| Visual Crossing | `VISUAL_CROSSING_API_KEY` | Forecast, historical weather, current conditions | Useful if we need one paid weather source with history and forecasts. |
| NOAA/NWS | None for many endpoints | U.S. weather observations and alerts | More work to map to ballparks, but good for verification. |

## Recommended Initial Data Stack

1. MLB Stats API for schedule, game IDs, probable pitchers, and lineups.
2. Chadwick Register for cross-provider ID mapping.
3. Retrosheet game logs for the 2016-2025 backtest label/schedule layer.
4. Retrosheet season CSVs for richer historical team/player/play-by-play context.
5. pybaseball/Statcast for historical pitch and batted-ball features.
6. Kaggle MLB Vegas Odds and Sportsbook Reviews Online for the free 2016-2021
   closing-line benchmark.
7. The Odds API for current market prices and future self-collected snapshots.
8. Open-Meteo first, Visual Crossing if better history/forecast consistency is
   needed.
9. Other Kaggle datasets as supplemental snapshots, not the primary pipeline.
