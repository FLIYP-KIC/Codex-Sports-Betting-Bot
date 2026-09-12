# Codex Sports Betting Bot

Multi-sport sports betting research and bet-selection platform, with an operating
MLB path and an NFL zero-stake research foundation.

This repository is designed to separate the parts that should stay deterministic
(data ingestion, feature generation, model calibration, EV math, bankroll limits,
and audit logging) from the parts that can use an LLM later (summarizing why a
model-backed edge exists).

## Current Scope

- MLB: full-game moneyline and totals; standard full-game `+/-1.5` run lines remain
  forced zero-stake shadow/watchlist entries.
- NFL: nflverse historical ingestion, leakage-safe team/game features, and a
  probability-first moneyline/spread/total game distribution model. NFL output is
  forced zero-stake shadow research until its documented promotion gates pass.
- NFL odds: immutable open/72h/24h/90m/30m/5m/close fixture-tested storage supports
  moneyline, spread, total, and provider-supported player prop quotes, with exact
  requested cutoffs and delayed-capture quarantine. Live capture remains disabled
  pending restored credits and an approved hard budget.
- NFL player props: price and player-identity ingestion, opportunity baselines, and
  coupled-simulation machinery are ready, but every family remains unavailable
  until its game-environment dependency and independent validation pass.
- NFL context: immutable fixture/manual contracts cover roster identity, QB status,
  practice, injury, inactives, depth charts, weather forecasts, coaching, and venue
  windows. Source records retain published/observed/fetched/valid timestamps and
  ambiguous or post-kickoff records are quarantined. No live context collector is
  enabled in this phase.
- NFL pregame features: versioned immutable snapshots combine the Phase 1 nflverse
  baseline with only cutoff-visible context, exact-role game-market consensus,
  travel/rest, offensive-line continuity, and explicit missingness. The v0.2 path
  remains zero-stake and excludes nflverse schedule lines as prices.
- NFL evaluation: offline expanding walk-forward folds compare seven game and market
  benchmarks by cutoff role, freeze embargoed split manifests and artifact hashes,
  and report calibration, interval, and subgroup diagnostics. Phase 4.1 cannot
  promote a model and always emits zero stake.
- NFL model governance: an offline Phase 4.2 verifier independently re-hashes the
  evaluation corpus, predictions, splits, and files; rechecks holdout isolation,
  model inputs, calibration provenance, and every statistical gate; and emits an
  immutable fail-closed model card. No real v0.2 evidence set is claimed yet.
- NFL evidence preparation: Phase 4.3 deterministically assembles immutable stored
  v0.2 features and nflverse final-score labels, rechecks hashes and identities, and
  reports local coverage without provider I/O. The current two-season evidence
  inventory remains empty.
- NFL live weather: the Phase 3 global collector uses reviewed venue coordinates,
  stores raw Open-Meteo responses plus immutable venue/forecast facts, and reports
  unknown venues instead of guessing. It uses no sportsbook credits.
- NFL player opportunities: an offline Phase 5.1 baseline builds canonical
  player-game participation, primary-role, position-specific count, and team-volume
  distributions from nflverse weekly rosters, player stats, snap counts, and kicking
  stats. The current-season refresh consumes nflverse's unified weekly player-stat
  release and audits every final game's PBP, player-stat, and snap-count coverage.
  Chronological artifacts remain zero-stake and do not price props.
- NFL prospective evidence: Phase 6.1 freezes hash-bound cohorts and plans every
  fixed snapshot role. The activation adapter remains off by default and executes
  only through separate expiring hard-cap authorization plus the shared quota gate.
- Role: selection and simulated tracking only. The repository never places wagers.

## Key Documents

- [Prompt evaluation](docs/prompt-evaluation.md)
- [Data source catalog](docs/data-source-catalog.md)
- [Historical data pipeline](docs/historical-data-pipeline.md)
- [Architecture](docs/architecture.md)
- [NFL model foundation](docs/nfl-model-foundation.md)
- [NFL phases 2–6 execution roadmap](docs/nfl-phases-2-6-roadmap.md)
- [NFL walk-forward benchmark contract](docs/nfl-walk-forward-benchmarks.md)
- [NFL Phase 4 real-evidence preparation](docs/nfl-phase4-real-evidence.md)
- [NFLverse current-season refresh](docs/nflverse-current-season-refresh.md)
- [NFL player opportunity models](docs/nfl-player-opportunity-models.md)
- [NFL prospective evidence protocol](docs/nfl-prospective-protocol.md)
- [Prediction model v0.3](docs/model-v0.3.md)
- [Pregame context and weather](docs/pregame-context.md)
- [Modern odds and Statcast roadmap](docs/odds-statcast-roadmap.md)
- [Scheduled runtime operations](docs/operations-scheduler.md)
- [Supplemental daily providers](docs/supplemental-providers.md)
- [SharpEdge Command Center design](docs/design/sharpedge-command-center/README.md)

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
python3 scripts/local_secrets.py init
```

The initializer creates a mode-`0600` `.env`, generates independent database and
worker credentials, and keeps `POSTGRES_PASSWORD` synchronized with the host
`DATABASE_URL` without printing either secret. Fill the remaining `.env` slots with
only the providers you plan to use. Do not commit real keys.

Before enabling a serialized trained model, copy its reviewed SHA-256 from the
sanitized file under `docs/model-artifacts/` into `MLB_BOT_MART_MODEL_SHA256` or
`MLB_BOT_RUNLINE_MODEL_SHA256`. The loader verifies the exact bytes before
deserialization and fails closed when the trusted digest is absent or mismatched.

The permanent-free supplemental providers run in shadow mode by default. Add
`BALLDONTLIE_API_KEY` and `API_SPORTS_API_KEY` to `.env`, then inspect the
available endpoints without exposing credentials:

```bash
mlb-bot probe-supplemental-providers --read-only
```

SportsDataIO free-trial responses are deliberately quarantined as contract
metadata because the provider scrambles trial values. They never enter games,
features, predictions, recommendations, or dashboard performance totals.

## Local Services

Start local Postgres after initializing `.env`:

```bash
docker compose --env-file .env -f infra/docker-compose.yml up -d postgres
mlb-bot migrate
```

For an initialized database volume, rotate both local credentials with
`python3 scripts/local_secrets.py rotate`, then recreate `worker` and `scheduler`.
The rotation command executes `ALTER ROLE` before replacing `.env`; merely changing
`POSTGRES_PASSWORD` does not update an existing Postgres role.

If that command says Docker is not running, open Docker Desktop first, wait for
it to report that the engine is running, then run the two commands again. Check
that Postgres is listening with:

```bash
docker ps --filter name=mlb-betting-postgres
```

The dashboard will persist cards once Postgres is running and migrations have
created the local tables.

## NFL Research Pipeline

The NFL adapter uses the public
[nflverse-data releases](https://github.com/nflverse/nflverse-data/releases) for
schedules and play-by-play. Downloads are checksum-manifested under ignored local
`data/`; no sportsbook API is contacted by these commands.

```bash
nfl-bot sources
nfl-bot fetch-nflverse schedules --output-dir data/nflverse
nfl-bot fetch-nflverse players --output-dir data/nflverse

for season in {2016..2025}; do
  nfl-bot fetch-nflverse pbp --season "$season" --output-dir data/nflverse
done

# Refresh the current public season and audit every finalized game.
nfl-bot refresh-current-season-nflverse \
  --season 2026 \
  --role postgame \
  --output-dir data/nflverse

# Re-run the completeness audit from local files only (zero network requests).
nfl-bot audit-current-season-nflverse \
  --season 2026 \
  --output-dir data/nflverse

# Execute one idempotent scheduler planning cycle.
NFLVERSE_REFRESH_ENABLED=true nfl-bot current-season-nflverse-scheduler \
  --season 2026 \
  --output-dir data/nflverse \
  --once

nfl-bot materialize-nflverse \
  --schedules-file data/nflverse/schedules/games.parquet \
  --pbp-file data/nflverse/pbp/2016/play_by_play_2016.parquet \
  --pbp-file data/nflverse/pbp/2017/play_by_play_2017.parquet \
  --pbp-file data/nflverse/pbp/2018/play_by_play_2018.parquet \
  --pbp-file data/nflverse/pbp/2019/play_by_play_2019.parquet \
  --pbp-file data/nflverse/pbp/2020/play_by_play_2020.parquet \
  --pbp-file data/nflverse/pbp/2021/play_by_play_2021.parquet \
  --pbp-file data/nflverse/pbp/2022/play_by_play_2022.parquet \
  --pbp-file data/nflverse/pbp/2023/play_by_play_2023.parquet \
  --pbp-file data/nflverse/pbp/2024/play_by_play_2024.parquet \
  --pbp-file data/nflverse/pbp/2025/play_by_play_2025.parquet \
  --duckdb-path data/nfl/nfl_betting.duckdb

# Sync only local nflverse identities to canonical Postgres; no sportsbook call.
nfl-bot sync-canonical-identities \
  --duckdb-path data/nfl/nfl_betting.duckdb \
  --players-file data/nflverse/players/players.parquet

# Zero-I/O estimate for all seven required roles.
nfl-bot odds-credit-estimate \
  --event-count 16 \
  --kickoff-clusters 4 \
  --player-prop-market player_pass_yds \
  --player-prop-market player_rush_yds

# Reviewed source decisions only: zero provider requests and zero paid credits.
nfl-bot context-sources

# Offline Phase 5.3 family pricing/evaluation; all read only local artifacts.
nfl-bot passing-prop-evaluation --help
nfl-bot rushing-prop-evaluation --help
nfl-bot receiving-prop-evaluation --help
nfl-bot kicking-prop-evaluation --help
nfl-bot touchdown-prop-evaluation --help
nfl-bot defensive-prop-evaluation --help
nfl-bot defensive-source-audit --help
nfl-bot prop-readiness-ledger --help

# Optional local fixture/manual import after migrations; never contacts the source.
nfl-bot ingest-context-fixture \
  --fixture-file tests/fixtures/nfl_context/nws_weather.json \
  --fetched-at 2026-09-09T00:02:00Z \
  --endpoint /fixtures/nfl-context/nws-weather.json

# Deterministically reproduce a cutoff feature snapshot with zero provider I/O.
nfl-bot build-pregame-feature-fixture \
  --fixture-file tests/fixtures/nfl_features/pregame_t24_minimal.json

nfl-bot build-feature-mart \
  --duckdb-path data/nfl/nfl_betting.duckdb \
  --start-season 2016 \
  --end-season 2025

nfl-bot train-game-model \
  --duckdb-path data/nfl/nfl_betting.duckdb \
  --output-dir data/artifacts/models

# Refit the v0.1 baseline chronologically and evaluate the locked 90/10
# moneyline-calibration challenger. This uses only local nflverse-derived data,
# writes zero-stake diagnostics, and does not qualify Phase 4.
nfl-bot calibration-challenger \
  --duckdb-path data/nfl/nfl_betting.duckdb \
  --output-dir data/artifacts/nfl-phase4-calibration-challenger-v0.1.0

# Assemble and evaluate stored Phase 4 evidence; all preparation is provider-free.
nfl-bot phase4-evidence-status --start-season 2020 --end-season 2025

nfl-bot historical-odds-credit-estimate \
  --event-count 1615 \
  --kickoff-clusters 717 \
  --snapshot-role t24

nfl-bot assemble-phase4-evidence \
  --schedules-file data/nflverse/schedules/games.parquet \
  --output-dir data/nfl/evaluation/phase4-real-v0.1.0 \
  --start-season 2020 \
  --end-season 2025

nfl-bot walk-forward-benchmarks \
  --input-file data/nfl/evaluation/phase4-real-v0.1.0/pregame-v0.2.csv \
  --output-dir data/artifacts/nfl-walk-forward-v0.1.0 \
  --test-season 2024 \
  --test-season 2025

# Independently verify an artifact set and write a new zero-stake model card.
nfl-bot model-card-review \
  --artifact-dir data/artifacts/nfl-walk-forward-v0.1.0 \
  --output-file data/artifacts/nfl-model-card-v0.1.0.json \
  --evidence-kind real_timestamp_matched \
  --selected-benchmark phase3_context_blend \
  --reviewed-at 2026-09-08T16:00:00Z \
  --expected-source-commit "$(git rev-parse HEAD)"

# Build local nflverse opportunity distributions with no provider I/O.
nfl-bot opportunity-benchmarks \
  --schedules-file data/nflverse/schedules/games.parquet \
  --weekly-rosters-file data/nflverse/weekly_rosters/2022/roster_weekly_2022.parquet \
  --weekly-rosters-file data/nflverse/weekly_rosters/2023/roster_weekly_2023.parquet \
  --weekly-rosters-file data/nflverse/weekly_rosters/2024/roster_weekly_2024.parquet \
  --players-file data/nflverse/players/players.parquet \
  --player-stats-file data/nflverse/player_stats/2022/player_stats_2022.parquet \
  --player-stats-file data/nflverse/player_stats/2023/player_stats_2023.parquet \
  --player-stats-file data/nflverse/player_stats/2024/player_stats_2024.parquet \
  --snap-counts-file data/nflverse/snap_counts/2022/snap_counts_2022.parquet \
  --snap-counts-file data/nflverse/snap_counts/2023/snap_counts_2023.parquet \
  --snap-counts-file data/nflverse/snap_counts/2024/snap_counts_2024.parquet \
  --kicking-stats-file data/nflverse/player_stats_kicking/2022/player_stats_kicking_2022.parquet \
  --kicking-stats-file data/nflverse/player_stats_kicking/2023/player_stats_kicking_2023.parquet \
  --kicking-stats-file data/nflverse/player_stats_kicking/2024/player_stats_kicking_2024.parquet \
  --output-dir data/artifacts/nfl-player-opportunity-v0.1.0 \
  --evidence-kind real_nflverse \
  --test-season 2023 \
  --test-season 2024

# Offline Phase 5.2 engine. The current Phase 4 card keeps this unqualified and
# zero-stake until real timestamp-matched game-environment evidence passes review.
nfl-bot coupled-player-simulation \
  --player-opportunity-predictions-file data/artifacts/nfl-player-opportunity-v0.1.0/player_predictions.csv \
  --team-volume-predictions-file data/artifacts/nfl-player-opportunity-v0.1.0/team_predictions.csv \
  --player-stats-file data/nflverse/player_stats/2022/player_stats_2022.parquet \
  --player-stats-file data/nflverse/player_stats/2023/player_stats_2023.parquet \
  --player-stats-file data/nflverse/player_stats/2024/player_stats_2024.parquet \
  --kicking-stats-file data/nflverse/player_stats_kicking/2022/player_stats_kicking_2022.parquet \
  --kicking-stats-file data/nflverse/player_stats_kicking/2023/player_stats_kicking_2023.parquet \
  --kicking-stats-file data/nflverse/player_stats_kicking/2024/player_stats_kicking_2024.parquet \
  --game-environment-draws-file data/artifacts/nfl-game-environment-v0.2.0/draws.parquet \
  --phase4-model-card-file docs/model-cards/nfl-game-distribution-v0.2.0-readiness.json \
  --phase5-1-readiness-card-file docs/model-cards/nfl-player-opportunity-v0.1.0-readiness.json \
  --output-dir data/artifacts/nfl-player-coupled-simulation-v0.1.0 \
  --evidence-kind real_nflverse_unqualified \
  --simulation-samples 500

# Freeze and register an immutable Phase 6.1 cohort, then inspect its complete
# request/credit plan. These commands make zero sportsbook-provider requests.
nfl-bot prepare-prospective-cohort \
  --cohort-key nfl-2026-prospective-v3 \
  --season 2026 \
  --starts-at 2026-09-10T20:25:27Z \
  --ends-at 2027-01-11T08:00:00Z \
  --output-file data/nfl/prospective/nfl-2026-prospective-v3/cohort-manifest.json

nfl-bot register-prospective-cohort \
  --manifest-file data/nfl/prospective/nfl-2026-prospective-v3/cohort-manifest.json

nfl-bot prospective-capture-plan \
  --manifest-file data/nfl/prospective/nfl-2026-prospective-v3/cohort-manifest.json \
  --as-of 2026-09-10T20:25:27Z

# After a repository owner approves the manifest's exact markets, positive cap,
# and expiry, register that approval without contacting the provider.
nfl-bot register-prospective-authorization \
  --manifest-file data/nfl/prospective/active/cohort-manifest.json \
  --hard-credit-budget 6 \
  --approved-at 2026-09-10T22:30:00Z \
  --approved-by repository-owner \
  --approval-reference task-approval \
  --valid-until 2026-09-11T00:35:00Z

# Provider-free preview is the default. Add --execute only after registration.
nfl-bot run-prospective-capture-cycle \
  --manifest-file data/nfl/prospective/active/cohort-manifest.json

# Plan upcoming free global weather collection; add --execute to contact Open-Meteo.
nfl-bot collect-open-meteo-weather \
  --start-at 2026-09-10T22:00:00Z \
  --end-at 2026-09-11T01:00:00Z
```

See [the NFL foundation document](docs/nfl-model-foundation.md) and the
[phases 2–6 execution roadmap](docs/nfl-phases-2-6-roadmap.md) for cutoff rules,
market semantics, credit safety, current evidence, and the route to point-in-time
context, player props, and prospective paper tracking. The
[Phase 5.2 contract](docs/nfl-player-coupled-simulation.md) documents the
conditional-efficiency hierarchy, joint constraints, and blocked promotion boundary.
The [Phase 4 real-evidence document](docs/nfl-phase4-real-evidence.md) records the
offline assembler, current inventory, historical credit estimate, and remaining
authorization boundary.
The [prospective protocol](docs/nfl-prospective-protocol.md) records the frozen
cohort, two credit gates, fixed-cutoff scheduler contract, local 2,448-credit
full-cohort dry-run ceiling, activation commands, and zero-stake controls.

Connect an existing, secured Firecrawl instance only after it is version-pinned,
authenticated, and published on loopback or an internal network. Set
`FIRECRAWL_API_URL` and `FIRECRAWL_API_KEY`; unauthenticated instances are skipped.
This repository intentionally does not clone or launch upstream Firecrawl because
its default self-host Compose file publishes an unauthenticated API. Do not expose a
local crawler through Cloudflare Tunnel or another public route. See
[the Firecrawl security notes](infra/firecrawl/README.md).

Run a local daily analysis and write the card to the dashboard database:

```bash
mlb-bot run-daily \
  --card-date 2026-06-04 \
  --ingest-start-date 2026-03-01 \
  --ingest-end-date 2026-06-04
```

If `THE_ODDS_API_KEY` is configured, `run-daily` fetches MLB moneyline and totals
prices, evaluates EV, and stores priced recommendations with direct line labels
such as `Boston Red Sox ML -105` or `Over 8.5 runs -110`. Each priced card also
stores the best book, model probability, implied probability, fair line, and
play-to price. To force model-only leans:

```bash
mlb-bot run-daily \
  --card-date 2026-06-04 \
  --ingest-start-date 2026-03-01 \
  --ingest-end-date 2026-06-04 \
  --no-odds
```

Preview a live slate without writing cards, predictions, odds payloads, or paper
bets:

```bash
mlb-bot preview-daily --card-date 2026-06-05 --use-odds
```

`run-daily` inserts passing priced recommendations into the local paper-bet
ledger and posts the card to Telegram by default when `TELEGRAM_BOT_TOKEN` and
`TELEGRAM_CHAT_ID` are configured. Use `--no-send-telegram` for a local-only
card run. Refresh final scores and settle open paper bets for one date:

```bash
mlb-bot settle-paper-bets --date 2026-06-05
```

When the shared Supabase log table is ready, mirror the run to Supabase:

```bash
mlb-bot run-daily --card-date 2026-06-01 --sync-supabase
```

Build the historical data lake before first real live picks:

```bash
mlb-bot historical-sources
mlb-bot check-historical-source chadwick_register
mlb-bot check-historical-source retrosheet_season_csvs --season 2025
mlb-bot check-historical-source retrosheet_game_logs --season 2016
mlb-bot check-historical-source retrosheet_game_logs --season 2025
mlb-bot check-historical-source kaggle_umpire_scorecards
mlb-bot ingest-historical chadwick_register
mlb-bot ingest-historical kaggle_umpire_scorecards
mlb-bot ingest-historical-range retrosheet_game_logs --start-season 2016 --end-season 2025
mlb-bot stage-retrosheet-game-logs --start-season 2016 --end-season 2025
# Optional: use --max-requests for a weather smoke test before a full backfill.
mlb-bot ingest-open-meteo-game-weather --start-season 2016 --end-season 2025
mlb-bot build-backtest-mart --start-season 2016 --end-season 2025
mlb-bot train-mart-model
mlb-bot ingest-historical kaggle_mlb_vegas_odds --record-db
mlb-bot ingest-historical-range sbro_mlb_odds_archive \
  --start-season 2016 \
  --end-season 2021 \
  --no-extract \
  --no-materialize \
  --record-db
mlb-bot build-historical-odds --start-season 2016 --end-season 2025
mlb-bot historical-odds-backtest
mlb-bot train-runline-model
```

`train-mart-model` writes `model.joblib`, `metrics.json`, and `predictions.csv`
under `data/artifacts/models/`, then records the run in Postgres when
`DATABASE_URL` is configured. `run-daily` uses the latest saved mart model
automatically and falls back to the transparent baseline only when no trained
artifact is available.

`historical-odds-backtest` writes `mart_mlb_priced_backtest` in DuckDB and saves
`summary.json` plus `priced_bets.csv` under
`data/artifacts/backtests/historical_odds_closing_line/`. The identity-v2
free-source closing-price benchmark covers 2016-2021. At the default 3% edge,
the current moneyline/totals walk-forward produced 4,387 simulated selections,
`+52.65` units, and `+1.20%` ROI. Treat threshold sensitivity as diagnostic,
not a selection rule: the highest-EV buckets have small samples.

Rebuild historical odds before training the separate full-game standard
run-line artifact: training fails closed unless the persisted event mappings and
audit are identity version 2. The current priced run-line shadow benchmark is
negative (`-3.55%` ROI across 3,633 selected sides at the default edge, with a
95% game-date bootstrap interval of `-6.82%` to `-0.38%`). It therefore remains
watchlist-only with zero stakes despite passing predictive-quality checks. See
[the full run-line model design](docs/full-game-runline-model.md).

Tighten daily cards with the active paper-gate policy and source freshness
snapshots:

```bash
mlb-bot calibrate-ev-policy --min-roi-pct 0 --min-bets 100
mlb-bot ingest-odds-snapshot --date 2026-06-09 --write
mlb-bot ingest-weather-forecast --date 2026-06-09 --write

# Refresh weather, official lineups, transactions, and recent bullpen context
# automatically before scoring (default for score-daily and run-daily).
mlb-bot score-daily --card-date 2026-06-09 --refresh-context
mlb-bot ingest-game-context --date 2026-06-09 --write --schedule-only
mlb-bot audit-source-health
mlb-bot odds-credit-status
mlb-bot backtest-runline
```

`odds-credit-status` reads the local Postgres ledger and never contacts an odds
provider. See the [bet-ready odds operations runbook](docs/bet-ready-odds-operations.md)
for quota controls, fallback order, promotion gates, and the active GitHub PR stack.

Nightly learning and adaptation workflow:

```bash
mlb-bot nightly-learn-report --date 2026-06-16
mlb-bot nightly-adapt --date 2026-06-16
```

Use `nightly-adapt --execute` only when you want the scheduler to actually
apply recalibration and retraining actions. The command checks recent paper and
actual results, CLV trends, policy/model cooldown windows, and whether the
underlying mart training table has newer data than the current trained model.

The active `0.2.0-calibrated-paper-gate` policy marks card recommendations as
`tracked`, `watchlist`, or `do-not-bet`. Actual ROI still reads only actual bets;
paper recommendations remain model audit evidence.

Run the optional signed local worker API:

```bash
mlb-bot serve
```

Install TypeScript dependencies and run the dashboard:

```bash
pnpm install
pnpm dashboard:dev
```

Local dashboard URL:

```text
http://127.0.0.1:3010
```

The dashboard reads local Postgres directly. Local CLI jobs create recommendation
cards, predictions, paper bets, model runs, automation logs, and Telegram logs
in that same database. Supabase env vars are also supported for the shared cloud
data log, and optional syncing writes generic rows with `source`, `event_type`,
`payload`, and `created_at`.

Dashboard troubleshooting:

- `127.0.0.1 refused to connect` means the sports dashboard dev server is not
  running. Start it with `pnpm dashboard:dev`.
- An `ERROR` status inside the dashboard means the page is running but cannot
  read Postgres. Start Docker Desktop, then run
  `docker compose --env-file .env -f infra/docker-compose.yml up -d postgres`
  and `mlb-bot migrate`.
- Port `3000` is intentionally avoided so this dashboard does not collide with
  other local dashboards.

Before the first real live card, build and run the historical ingestion and
backtesting layer. Early daily cards should still be treated as paper-mode
plumbing checks until calibration and live data freshness are reviewed over a
meaningful sample.

Historical odds gap: verified free archives currently cover MLB closing odds
through 2021. Full 2022-2025 closing-line coverage likely needs paid historical
access, such as The Odds API historical access or SportsDataIO odds products, or
our own daily odds snapshots going forward.

If the `mlb-bot` console command is not available in your current shell, run the
same commands through the module entry point:

```bash
PYTHONPATH=src python3 -m mlb_betting_bot.cli migrate
PYTHONPATH=src python3 -m mlb_betting_bot.cli run-daily --card-date 2026-06-04 --no-odds
```

## Quick Checks

```bash
python3 scripts/check_config.py
python3 -m compileall src scripts
pytest
pnpm typecheck
```

## Design Principles

- Always compare model probability to current best available price.
- Pass when projected edge is below threshold or data freshness is insufficient.
- Keep stake sizing deterministic and independent from narrative confidence.
- Track closing-line value, hit rate, EV estimate, realized P/L, and calibration.
- Build MLB well first, but keep data adapters sport-agnostic where possible.

## Current V1 Behavior

- Produces moneyline and game-total model leans plus zero-stake full-game standard
  run-line shadow projections.
- Does not place wagers.
- Uses the latest trained mart model for daily cards when available.
- Calculates EV for moneyline and totals when The Odds API prices are available.
- Skips already-started games and filters implausible MLB prices/total lines
  before surfacing a priced recommendation.
- Keeps analysis and selection runs local.
- Treats scraped content as supplemental context only.
