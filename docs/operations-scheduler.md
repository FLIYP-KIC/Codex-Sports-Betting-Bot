# Scheduled Runtime Operations

The production-style local stack runs Postgres, a signed FastAPI worker, and a
single scheduler from Docker Compose. Codex is not the process manager for these
services.

## Odds API credit safety

Every actionable Odds API fetch reserves its documented cost in
`provider_credit_events` before network I/O. The current `h2h,spreads,totals`
request for one region costs three credits. Response headers reconcile that
planned cost with the subscription-wide used and remaining counters.

`OUT_OF_USAGE_CREDITS`, `INVALID_KEY`, and `DEACTIVATED_KEY` open a circuit for
the current monthly billing period. Further jobs fail locally without contacting
the provider. Inspect the current state with `uv run mlb-bot odds-credit-status`;
the command never makes a network request.

The defaults are 12 credits per day, 500 per month, and a protected 12-credit
reserve. Environment overrides are hard ceilings, not consumption targets.

Do not leave a separate host/Codex 08:00 daily-card automation enabled after
starting the container scheduler. That external automation does not share the
scheduler run key and can create a duplicate card and Telegram message. Disable
it manually only after the Docker scheduler is healthy; this repository does
not mutate user-level Codex automations.

## Daily cadence

The scheduler uses `MLB_BOT_TIMEZONE` and the actual MLB game start times stored
in Postgres:

| Phase | Default | Work |
|---|---:|---|
| Morning | 08:00 local | Refresh schedule, game context, weather, and odds; score and send the initial card |
| Lineup refresh | T-60 | Refresh context, weather, and supplemental odds; rescore without another Telegram send |
| Final card refresh | T-30 | Refresh context, weather, and supplemental odds; rescore without another Telegram send |
| Closing line | T-5 | Fetch only markets with pending tracked bets and update CLV |
| Nightly | 03:00 next day | Settle results and produce the nightly learning report |

Starts within 30 minutes are grouped into one cohort, which keeps the data
fresh while limiting odds-provider calls. T-60 and T-30 jobs catch up after a
restart only if their cohort has not begun. T-5 jobs expire at first pitch.
Morning and nightly jobs catch up later in their valid local day.

The primary Odds API is requested by the scheduler only for stages listed in
`THE_ODDS_API_SCHEDULED_STAGES` (default: `morning`). Cohort-relative T-60 and
T-30 jobs still run the supplemental provider intake. T-5 collection makes no
network request when the cohort has no paper or actual bet missing a closing
line, and otherwise requests only the necessary market families.

Every scheduled pass claims a unique Postgres run key. A second scheduler skips
the claimed job, and a crashed lease can be reclaimed. Failed work retries up to
three times with bounded exponential backoff. The dashboard continues to read
these records from `automation_runs`.

## Configuration

Defaults can be overridden without rebuilding the image:

```dotenv
MLB_BOT_MORNING_TIME=08:00
MLB_BOT_NIGHTLY_TIME=03:00
MLB_BOT_REFRESH_MINUTES=60,30
MLB_BOT_CLOSING_MINUTES=5
MLB_BOT_COHORT_MINUTES=30
MLB_BOT_SCHEDULER_POLL_SECONDS=60
MLB_BOT_SCHEDULER_LEASE_SECONDS=3600
MLB_BOT_SCHEDULER_MAX_ATTEMPTS=3
MLB_BOT_SCHEDULER_RETRY_BASE_SECONDS=60
```

The game-relative cadence uses roughly three odds requests per start-time
cohort in addition to the morning request. The exact provider credit cost
depends on the markets and regions requested. Increase
`MLB_BOT_COHORT_MINUTES`, remove a refresh minute, or disable an unneeded market
when quota pressure matters more than late-breaking accuracy.

## Start and operate

The containers require the host UID/GID so the bind-mounted model and DuckDB
files remain writable. Compose fails fast when either value is missing. On
macOS/Linux, pass those values when starting the stack:

```bash
LOCAL_UID=$(id -u) LOCAL_GID=$(id -g) \
  docker compose --env-file .env -f infra/docker-compose.yml up -d --build

docker compose --env-file .env -f infra/docker-compose.yml ps
docker compose --env-file .env -f infra/docker-compose.yml logs -f \
  worker scheduler nflverse-scheduler
```

The worker is available at `http://127.0.0.1:8000` by default. Postgres stays on
port 5432 for the host-run dashboard. Application logs rotate at five 10 MB
files per container.

Use a dry cycle to inspect due work without claiming jobs or calling providers:

```bash
docker compose --env-file .env -f infra/docker-compose.yml run --rm scheduler \
  mlb-bot run-scheduler-cycle
```

Run migrations before diagnosing an automation failure. Then inspect the
container status, scheduler logs, provider freshness, and the latest
`automation_runs` rows. Restarting the scheduler is safe because run keys are
idempotent:

```bash
docker compose --env-file .env -f infra/docker-compose.yml run --rm migrate
docker compose --env-file .env -f infra/docker-compose.yml restart scheduler
```

## NFLverse current-season refresh

The separate `nflverse-scheduler` service collects only public nflverse releases;
it does not depend on Postgres and never calls a sportsbook provider. It is disabled
by default and enters its polling loop only when `NFLVERSE_REFRESH_ENABLED=true` is
present in the container environment.

Its schedule is game-relative postgame collection at kickoff plus 270 minutes,
daily overnight refresh at 10:00 UTC, and a Thursday correction refresh at 13:00
UTC. The daily and correction jobs run only inside the active NFL season window.
Immutable run keys and reports are stored under
`data/nflverse/current_season/<season>/`; a restart cannot repeat a completed run.

```dotenv
NFLVERSE_REFRESH_ENABLED=true
NFLVERSE_REFRESH_SEASON=2026
NFLVERSE_REFRESH_OUTPUT_DIR=/app/data/nflverse
NFLVERSE_REFRESH_POLL_SECONDS=300
```

Run a network-free audit at any time with:

```bash
uv run nfl-bot audit-current-season-nflverse \
  --season 2026 \
  --output-dir data/nflverse
```

See [the NFLverse refresh runbook](nflverse-current-season-refresh.md) for feed
contracts, completeness gates, and the first live validation.

## NFL official inactive scheduler

The optional `nfl-inactives-scheduler` profile automates the licensed Sportradar
Game Roster path. It maps the weekly schedule six days before the first kickoff,
polls locally every 60 seconds, and claims exactly one T-75 roster job per game.
The provider's credential stays in a request header, raw payloads and normalized
inactive facts are append-only, and missed T-45 windows fail closed.

The service remains unavailable until production NFL API access exists. A trial
endpoint, missing key, disabled switch, partial team roster, missing team inactive
list, identity ambiguity, quota denial, or post-kickoff response produces no
accepted context.

```dotenv
SPORTRADAR_NFL_ENABLED=true
SPORTRADAR_NFL_API_KEY=<production-key>
SPORTRADAR_NFL_SEASON=2026
SPORTRADAR_NFL_DAILY_REQUEST_BUDGET=20
SPORTRADAR_NFL_RECOVERY_RESERVE=1
```

```bash
uv run nfl-bot sportradar-inactives-cycle --season 2026 --week 2
docker compose --env-file .env -f infra/docker-compose.yml \
  --profile nfl-inactives up -d nfl-inactives-scheduler
```

The first command is provider-free unless `--execute` is explicitly supplied. The
20-call daily ceiling supports one schedule request plus one roster request for a
13-game slate, with one final request held for recovery. Sportradar calls are
licensed-data requests but consume zero The Odds API credits.

## NFL public Polymarket cutoff scheduler

The optional `nfl-polymarket-scheduler` profile reuses immutable Phase 6.1 cohort
manifests to collect public main moneyline, spread, and total books at the exact
game/role cutoffs already frozen for prospective evidence. It does not accept an
account credential, call an order endpoint, or consume sportsbook credits. Each
job is claimed through `automation_runs`, so a restart or a second manifest with
the same exact event-set/role/target cannot repeat a completed public capture.

```dotenv
POLYMARKET_ENABLED=true
NFL_POLYMARKET_CAPTURE_ENABLED=true
NFL_POLYMARKET_POLL_SECONDS=30
NFL_POLYMARKET_MANIFEST_FILE=/app/data/nfl/prospective/nfl-2026-week2-det-buf-receiving-v3/cohort-manifest.json
NFL_POLYMARKET_ADDITIONAL_MANIFEST_FILES=
```

```bash
# Provider-free due-job plan.
uv run nfl-bot polymarket-nfl-cycle \
  --manifest-file data/nfl/prospective/nfl-2026-week2-det-buf-receiving-v3/cohort-manifest.json

docker compose --env-file .env -f infra/docker-compose.yml \
  --profile nfl-polymarket up -d nfl-polymarket-scheduler
```

Fixed-role jobs dispatch only inside their predeclared prospective window and are
never relabeled or backfilled. The scheduler stores raw public payloads, normalized
top-of-book prices and quantities, exact requested cutoff, observation/fetch times,
and immutable snapshot hashes.

## NFL paper-card scheduler

The optional `nfl-paper-card-scheduler` consumes only stored paper predictions and
immutable public quotes. It makes no provider request and has no account or order
client. Start it only after the exact cohort is registered, the T-90 prediction
runner is configured, and the public Polymarket cutoff scheduler is active.

```dotenv
NFL_PAPER_CARD_ENABLED=true
NFL_PAPER_CARD_POLL_SECONDS=30
NFL_PAPER_CARD_COHORT_KEY=nfl-2026-week3-moneyline-paper
```

```bash
# Provider-free dry run.
uv run nfl-bot paper-card-cycle \
  --cohort-key nfl-2026-week3-moneyline-paper

docker compose --env-file .env -f infra/docker-compose.yml \
  --profile nfl-paper up -d nfl-paper-card-scheduler
```

The scheduler waits until T-90, prefers the earliest exact-cutoff quote, and leaves
a missing quote pending for five minutes so the bounded public capture can finish.
After that grace period it appends `UNAVAILABLE`; after kickoff it reports
`expired_incomplete` and cannot backfill. Existing decisions are never re-derived,
so later quote rows cannot alter an immutable card.

## NFL paper settlement scheduler

The optional `nfl-paper-settlement-scheduler` reads only immutable NFLVerse refresh
reports, stored paper decisions, and stored public closing quotes. It makes no
provider request. Postgame or overnight results append version 1; a changed
Thursday official outcome or settlement basis appends version 2 while version 1
remains immutable. Repeated reports with the same score and close are idempotent.

```dotenv
NFL_PAPER_SETTLEMENT_ENABLED=true
NFL_PAPER_SETTLEMENT_POLL_SECONDS=300
NFL_PAPER_SETTLEMENT_COHORT_KEY=nfl-2026-week3-moneyline-paper
NFLVERSE_REFRESH_OUTPUT_DIR=/app/data/nflverse
```

```bash
# Provider-free dry run against one or more immutable refresh reports.
uv run nfl-bot paper-settlement-cycle \
  --cohort-key nfl-2026-week3-moneyline-paper \
  --refresh-report data/nflverse/current_season/2026/audits/overnight/<report>.json

docker compose --env-file .env -f infra/docker-compose.yml \
  --profile nfl-paper up -d \
  nfl-paper-card-scheduler nfl-paper-settlement-scheduler
```

The grading gate requires a completed NFLVerse schedule row plus a play-by-play
final clock whose score matches that row. The NFLVerse refresh keeps
content-addressed schedule and player-stat grading assets so a later daily download
cannot rewrite the evidence used for player-prop results. A missing or hash-drifted
asset fails closed.

Publish the weekly provider-free evaluation with:

```bash
uv run nfl-bot paper-evaluation \
  --cohort-key nfl-2026-week3-moneyline-paper \
  --output-file data/nfl/paper/evaluations/week3.json
```

The report includes the full availability denominator, contract Brier and log loss,
calibration bins, same-market/side CLV, flat and policy returns, subgroup slices,
and maximum drawdown. ROI remains descriptive and cannot promote a model alone.

Back up both the `postgres-data` volume and the host `data/` directory. Postgres
contains the audit trail; `data/` contains DuckDB and trained model artifacts.

## Secrets and weather

`.env` is injected at runtime and excluded from the image and Git. Open-Meteo
remains the default forecast source and does not require an API key. A second
weather API or Google service is not required for scheduler reliability; add a
paid weather source only as a measured fallback or verification feed.
