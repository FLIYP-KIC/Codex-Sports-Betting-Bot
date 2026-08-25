# Supplemental Daily Providers

The supplemental provider layer improves operational confidence without changing
the trained model coefficients. It runs in shadow mode by default and records
source coverage, reconciliation results, quota use, and errors on each card.

## Provider roles

| Provider | Permanent-free role | Never used for |
| --- | --- | --- |
| MLB Stats API | Canonical game identity, schedule, status, scores, settlement | — |
| The Odds API | Primary sportsbook prices | Supplemental identity |
| BALLDONTLIE | Daily teams, a bounded player page, and game corroboration | Injuries, lineups, stats, or odds on the free tier |
| API-Sports | Schedule/status corroboration, standings snapshot, auxiliary odds | Canonical scores or silent primary-odds fallback |
| SharpAPI | 60-second delayed DraftKings/FanDuel full-game main-market shadow pricing | Closing history or actionable fallback before promotion |
| SportsGameOdds | Object-metered independent full-game main-market shadow pricing | Actionable fallback before promotion |
| SportsDataIO trial | Authentication and response-shape contract test | Any real observation, feature, recommendation, or display value |
| Firecrawl | Primary crawler for allowlisted public context | Authenticated, paywalled, robots-disallowed, or sportsbook pages |
| Crawl4AI | JavaScript-rendering fallback after Firecrawl failure | Broad discovery or unreviewed domains |
| Polymarket US | Reference market | Sportsbook replacement |

## Configuration

Copy the supplemental variables from `.env.example`. Keep
`SUPPLEMENTAL_PROVIDER_SHADOW_MODE=true` for at least 14 completed slates.
API-Sports uses a persistent UTC-day quota ledger with the default allocation:

- discovery and health: 10 requests;
- morning ingestion: 20 requests;
- T-60/T-30 refreshes: 50 requests;
- protected recovery reserve: 20 requests.

The morning intake normally spends four API-Sports requests: league/season
discovery, games, standings, and odds. The resolved MLB league/season mapping is
persisted and reused by pregame refreshes, which spend two requests on games and
odds. The store claims quota before network calls, so concurrent scheduler
processes cannot overspend. API-Sports allows one bounded retry, and the quota
ledger conservatively reserves both attempts before the call. BALLDONTLIE uses
no same-loop retry so its three-request morning refresh cannot cross the free
five-request-per-minute limit; the next scheduled refresh is its retry path.
BALLDONTLIE and SportsDataIO contract checks use the same persistent ledger with
configurable daily caps (`BALLDONTLIE_DAILY_BUDGET` and
`SPORTSDATAIO_DAILY_BUDGET`). The capability probe tests only the approved
free/contract endpoints and charges every attempted request to that ledger.
SharpAPI requests the bounded `main` market group with cursor pagination capped
by `SHARPAPI_MAX_PAGES`. It filters out live, alternate, stale, and non-full-game
rows; run lines must be exactly ±1.5. Moneyline, total, and run-line markets must
have complete complementary outcomes before they can price a shadow card. Its
delay and per-minute quota headers are recorded. SharpAPI-priced recommendations
are forcibly zero-stake watchlist entries until a separate promotion policy passes.

SportsGameOdds is disabled by the absence of `SPORTSGAMEODDS_API_KEY`. When
configured, it makes at most three bounded event requests per day and reserves up
to 30 returned events before each request against the 2,500-object monthly free
allowance. It requests only MLB full-game moneyline, standard spread, and total
odd IDs with alternate lines disabled. A response cursor is reported as
truncation rather than automatically spending another page. SportsGameOdds is
tertiary to SharpAPI and also forces every priced recommendation to zero-stake
watchlist status.

## Reconciliation and safety

MLB Stats remains authoritative. Supplemental games match on normalized home and
away team names plus local game date. Doubleheaders additionally require a unique
start-time match within 90 minutes. Status conflicts, probable-pitcher conflicts,
and start-time differences over 15 minutes are retained as game-specific review
flags; ambiguous observations never map to a canonical MLB game.

Complete API responses are retained in `raw_provider_payloads`. Normalized
observations preserve provider IDs, raw-payload references, timestamps, mapping
reasons, and conflict flags. SportsDataIO is the exception: only recursive type
shape and contract metadata are stored, with `non_production=true`.

## Supplemental crawling

Set `MLB_CONTEXT_SOURCE_URLS` to a comma-separated list of public HTTPS pages.
Accepted domains are MLB/team pages under `mlb.com`, ESPN, and CBS Sports. A
single media report is diagnostic only. An official source or two independent
media URLs is required before a signal is marked scoring-eligible. In shadow mode
even eligible signals remain diagnostic.

Authenticated Firecrawl is attempted first. If it is unavailable, enable the
authenticated Crawl4AI service by setting these values in `.env` (shell-only exports
do not configure the worker container):

```dotenv
CRAWL4AI_ENABLED=true
CRAWL4AI_API_TOKEN=<long random token>
```

Then start the separately guarded Compose profile:

```bash
docker compose --env-file .env -f infra/docker-compose.yml \
  -f infra/docker-compose.crawl4ai.yml \
  --profile supplemental-crawler up -d crawl4ai
```

The service uses a pinned image, loopback host port, a dedicated network shared only
with the worker, dropped Linux capabilities, a read-only filesystem, bounded
processes and memory, private temporary storage, and a health check. Keep the profile
disabled until Chromium user-namespace/seccomp behavior is reviewed for the host;
these controls do not make the embedded browser fully sandboxed. Firecrawl requests
its one-hour URL cache and complete crawler
responses are retained with URL/content hashes; unchanged content is not
re-extracted or duplicated in normalized signals.

Every recommendation includes canonical/primary-odds freshness, game-specific
provider agreement, pitcher and lineup confirmation, scraped-signal
corroboration, and quota diagnostics. Stale canonical data or stale primary odds
always zero the simulated stake and downgrade the pick to watchlist. Supplemental
provider conflicts remain decision-neutral during shadow mode, then downgrade
only the affected game after promotion.

## Promotion checklist

After at least 14 shadow slates, review mapping coverage, provider disagreements,
quota exhaustion, crawler accuracy, and missing-source behavior. Promoting shadow
mode only enables the existing confidence/watchlist guardrail; it does not add
new model coefficients. A new statistical feature still requires leakage-safe
historical materialization, champion/challenger backtesting, calibration and CLV
improvement, and no material holdout regression.
