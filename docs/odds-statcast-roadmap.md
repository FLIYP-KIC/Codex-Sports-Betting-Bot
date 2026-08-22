# Modern Odds and Statcast Roadmap

## Current Evidence

- The outcome/feature mart contains 22,764 MLB games from 2016-2025.
- Verified priced history contains 183,585 rows but ends on November 2, 2021.
- Postgres had 15,140 live odds rows across 353 events and nine books when this
  work was scoped, but only 30 distinct collection timestamps from June 9 to
  July 10, 2026. Most collection days had one snapshot.
- The repository had a pybaseball download connector but no materialized
  Statcast pitch, plate-appearance, or rolling pregame feature layer.

That means the model can be evaluated on recent game outcomes, but its market
blend and EV gates cannot yet be evaluated on a recent priced holdout.

## Phase 5A: Modern Odds Foundation

Implemented without making a paid historical request:

- `backfill-modern-odds` plans morning, T-60, T-30, and prestart snapshots. It
  is a dry run unless `--execute` is explicitly passed, calculates the provider
  credit ceiling before execution, and requires a positive `--max-credits`
  hard cap.
- The cap is enforced before every provider attempt, including retries. Attempt
  cost is counted conservatively even when a provider request fails; retries
  happen only when the explicit cap contains extra headroom.
- Requests at clustered MLB start times are deduplicated. Event rows receive a
  snapshot role only when the requested timestamp is the correct decision time
  for that event.
- Backfills are checkpointed and resumable. Raw normalized artifacts preserve
  requested time, provider time, market update time, provider event, book,
  selection, line, price, and mapping status.
- MLB event matching uses home team, away team, and start-time proximity. A
  date-only fallback is deliberately not used because it can misjoin
  doubleheaders. Unmatched and ambiguous events remain quarantined.
- Record fingerprints make Postgres and DuckDB imports idempotent.
- `materialize-modern-odds` creates a canonical DuckDB stage and a separate
  leakage-safe decision-price mart. The mart rejects post-start updates,
  requires two-sided book markets, calculates no-vig probabilities, and exposes
  consensus, dispersion, best price, book count, and a coverage status.

Example safe planning flow:

```bash
mlb-bot ingest-mlb --start-date 2022-04-01 --end-date 2025-11-01
mlb-bot backfill-modern-odds \
  --start-date 2022-04-01 \
  --end-date 2025-11-01 \
  --dry-run
```

The output is the exact request and credit estimate. Do not add `--execute`
until the account has historical entitlement and the estimate fits the
purchased plan.

## Phase 5B: Paid Backfill and Policy Validation

This phase is intentionally deferred.

The recommended first source is The Odds API because the code and credential
already exist. Its official historical documentation says MLB featured-market
history begins in June 2020, with ten-minute snapshots initially and five-minute
snapshots from September 2022. Historical access is paid; the listed plans at
the time of review were $30 for 20,000 credits, $59 for 100,000, and $119 for
five million. Historical league snapshots cost ten credits per region per
market. The five-million-credit plan is the likely one-month backfill tier, but
the dry-run estimate is the purchasing authority—not this estimate.

Backfill 2022-2025 h2h and totals only after approval. Require at least 95%
scheduled-game matching, at least 90% two-sided coverage at T-60/T-30, and zero
post-commence leakage. Use 2022-2023 for inner development, 2024 for policy
validation, and 2025 once as an untouched priced holdout. Report Brier score,
log loss, calibration, CLV, ROI confidence intervals, drawdown, recommendation
count, and coverage before changing market weights or EV gates.

SportsDataIO is the best vendor to quote if a single paid contract should also
cover projected/confirmed lineups, injuries, props, every line movement, and
closing prices. It requires a new sales-gated credential and adapter. It is a
broader consolidated product, not the cheapest way to close only the odds gap.
Sportradar is unnecessary at the current scale.

### Conservative Credit Plan (verified July 12, 2026)

The official MLB Stats API returned 9,882 schedule rows when queried in four
bounded regular-season windows spanning April 7, 2022 through September 28,
2025. The estimate deliberately retains postponement/reschedule rows, dedupes
requests at the five-minute timestamp, and prices each snapshot at 20 credits
(one U.S. region, two markets, ten credits per region/market):

| Historical roles | Requests | Conservative credits |
| --- | ---: | ---: |
| Morning + T-60 + T-30 + T-5 | 18,498 | 369,960 |
| T-60 + T-30 + T-5 | 17,773 | 355,460 |
| Morning + T-30 + T-5 | 13,637 | 272,740 |
| T-30 + T-5 | 12,912 | 258,240 |

The earlier single-range estimate of 3,131 schedule rows and 119,360 credits is
invalid. The MLB schedule response was incomplete when requested over one
overlong multi-season range. Use the four-window 369,960-credit full-role figure
for purchase planning, then rely on the CLI dry run as the final authority.

## Phase 6A: Statcast Feature Foundation

Implemented without downloading the full 2017-2025 archive or changing the
champion model:

- `materialize-statcast-cache` accepts only already-cached CSV files and creates
  canonical pitch and plate-appearance tables plus source SHA-256 manifests.
  It replaces the canonical cache with exactly the `--file` inputs supplied in
  that invocation, so every cached chunk intended for training must be passed
  together.
- Pure shared builders use a strict `game_date < as_of` cutoff for historical
  and live scoring. Same-date results are excluded, preserving the current
  conservative doubleheader convention.
- Starting-pitcher features include 30/90/365-day xwOBA allowed, K-BB%, whiff,
  called-strike-plus-whiff rate, barrel/hard-hit rate, fastball velocity,
  recent workload, rest, sample size, and missingness.
- Ordered-lineup features include weighted xwOBA, K%, BB%, barrel rate, platoon
  xwOBA, known-batter count, and separate projected/confirmed state.
- Bullpen features use prior-game 1/3/7-day workload, unavailable/high-leverage
  arm counts, and available-reliever quality. They do not use the current
  game's empty pregame boxscore as workload evidence.
- A parity contract fails when historical and live feature names or numeric
  types differ. Every bundle carries source cutoff, sample, age, and missingness
  metadata.

Example bounded materialization:

```bash
mlb-bot materialize-statcast-cache \
  --file data/historical/pybaseball/statcast/2025-03-27_2025-03-31.csv
```

## Later Accuracy Gates

Phase 6B adds travel/fatigue, shrinkage-based umpire tendencies, and catcher
framing. Catcher work must include a 2026 measurement-era indicator because
the official Statcast field documentation notes a plate-location definition
change in 2026. Phase 6C then runs family-by-family ablations: starter,
starter+lineup, bullpen, travel, umpire, and catcher. A family enters the
champion only if it improves validation and does not materially regress the
untouched holdout; market performance is evaluated only after Phase 5B.

No new baseball statistics API is required for Phase 6A. MLB Stats API,
Baseball Savant/pybaseball, Retrosheet, and Chadwick supply the necessary data.
Google is not needed for odds or baseball features, and Google Sheets should not
be used as the model's system of record.

References:

- The Odds API historical data: <https://the-odds-api.com/historical-odds-data/>
- SportsDataIO MLB workflow: <https://sportsdata.io/developers/workflow-guide/mlb>
- Baseball Savant Statcast fields: <https://baseballsavant.mlb.com/csv-docs>
