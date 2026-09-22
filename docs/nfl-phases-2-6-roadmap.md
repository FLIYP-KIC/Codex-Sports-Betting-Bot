# NFL phases 2–6 execution roadmap

## Operating boundary

This roadmap continues the zero-stake NFL foundation merged in PR #22. It does not
promote an NFL model, claim a betting edge, place a wager, or add a wager-placement
path. Every prediction remains `zero_stake_shadow` with `stake_units = 0` through
these phases. Promotion, if ever justified, is a later policy PR with explicit human
approval.

The source and time rules are fixed:

- nflverse is the primary historical, schedule, play, player-stat, roster, and
  cross-provider identity source;
- nflverse schedule spread and total fields are diagnostic labels only and are not
  timestamp-matched entry prices;
- every market, availability, depth-chart, injury, inactive, weather, and lineup
  input must carry the time at which it was knowable;
- tests, CI, audits, builds, and health checks use injected fixtures and never call
  a sports provider;
- every live The Odds API cohort requires an exact market/event/role scope, an
  expiring hard credit cap, and enough shared quota beyond the protected reserve.

## Delivery sequence

| Phase | Recommended PR sequence | Outcome | Promotion state |
| --- | --- | --- | --- |
| 2 | One focused odds-snapshot PR | Immutable, point-in-time NFL markets and identities | Zero-stake shadow |
| 3 | Context contracts/acquisition, then audited feature integration | Point-in-time QB, availability, weather, and situational inputs | Zero-stake shadow |
| 4 | Walk-forward benchmark/evaluation PR, then model-card evidence PR | Calibrated champion/challenger evidence at fixed cutoffs | Zero-stake shadow |
| 5 | Opportunity layer, coupled simulation, then prop-family validation PRs | Player-stat distributions and independently gated prop families | Zero-stake shadow |
| 6 | Prospective collector/monitoring PR, then completed-season evidence PR | Fixed-cutoff 2026 paper record with CLV and calibration | Paper tracking only |

The implementation contract for the paper record is maintained in the
[NFL paper-trading implementation plan](nfl-paper-trading-plan.md). It keeps
research-only `PAPER_BET` decisions separate from the promoted `BET`/`PASS` policy
and preserves `PASS` and `UNAVAILABLE` observations in the prospective denominator.

Each PR starts from the latest `origin/main`, uses a `codex/` branch, remains
independently revertible, and reports provider contacts and credits. Phase N+1 does
not merge until Phase N's contract, provenance, and CI gates are green.

### Planned PR ledger

| Order | Proposed branch | Tracked deliverable | Required evidence before merge |
| --- | --- | --- | --- |
| 2.1 | `codex/nfl-phase2-odds-snapshots` | Current featured/prop provider contracts, nflverse identities, immutable quotes, quarantine, credit estimate | Fixture tests, migration replay, quota/circuit tests, zero provider calls |
| 3.1 | `codex/nfl-phase3-context-contracts` | Source registry decisions plus raw QB, practice, injury, inactive, depth, weather, coaching, and venue contracts | Licensing review, injected source fixtures, identity quarantine, timestamp completeness |
| 3.2 | `codex/nfl-phase3-pregame-features` | Versioned cutoff joins, missingness, travel/rest, line and QB context | Adversarial future-record tests and point-in-time feature reproduction |
| 4.1 | `codex/nfl-phase4-walk-forward-benchmarks` | Expanding folds and Elo/linear/tree/Phase-1/market challengers | Frozen split manifest, embargo audit, calibration and subgroup reports |
| 4.2 | `codex/nfl-phase4-model-card` | Reproducible metrics, artifact hashes, residual-risk decision | Independent holdout review; no promotion based on ROI alone |
| 4.3 | `codex/nfl-phase4-real-evidence` | Stored-snapshot assembler, evidence inventory, and historical credit planning | Hash/identity drift tests, migration replay, zero provider calls |
| 5.1 | `codex/nfl-phase5-opportunity-models` | Active/starter/play-volume and opportunity distributions | Position-specific coverage and error decomposition |
| 5.2 | `codex/nfl-phase5-coupled-simulation` | Player draws coupled to game pace, margin, total, and team constraints | Joint-coherence invariants and reproducible simulation hashes |
| 5.3+ | `codex/nfl-phase5-props-<family>` | Passing, rushing, receiving, kicking, TD, then defensive pricing | One independently reviewed scorecard per family and line range |
| 6.1 | `codex/nfl-phase6-prospective-protocol` | Frozen cohort, scheduler, availability ledger, monitoring, zero-stake paper records | Failure drills, immutable cohort manifest, zero provider calls; explicit budget is required only before activation |
| 6.2 | `codex/nfl-phase6-evidence` | Completed prospective calibration, CLV, drawdown, availability, and ROI report | Predeclared sample gates completed; separate policy decision remains required |

Source acquisition and model evaluation stay in separate PRs so a provider or
licensing decision can be reverted without rewriting statistical evidence. Additive
database migrations are rolled back operationally by disabling their writer and
reverting application code; immutable audit rows are retained rather than deleted.
Any paid context source in Phase 3 or provider spend in Phase 6 is a deliberate
pause point for credentials, terms, and a hard budget.

### Current Week 1 closeout status — September 14, 2026

| Phase | Implementation | Real evidence / operating status |
| --- | --- | --- |
| 2 | Complete | Immutable featured and prop capture proved live; broader recurring capture still requires a new exact cap. |
| 3 | Source implementations complete | Full 2026 venue registry, nflverse injury/depth, Open-Meteo weather, and a production-only Sportradar official-inactive scheduler are implemented. Official inactive live coverage remains 0 until a licensed production key is configured. |
| 4 | Evaluation stack and retrospective calibration challenger complete; qualifying v0.2 model incomplete | A locked 90/10 prior-season base-rate shrinkage rule clears the development-only ECE and non-inferiority checks on 2024–2025, but it was selected after those seasons were inspected. Historical point-in-time prices/context still do not exist, and prospective confirmation has not completed. |
| 5.1 | Historical baselines accepted; current-season refresh active | Real 2022–2024 offensive and defensive opportunity research passes its implementation gates. Of 16 Week 1 finals, 15 currently pass PBP, player-stat, and snap-count completeness; DEN–KC has complete PBP/player stats and is still within the declared grace period for snap counts. |
| 5.2 | Offensive and defensive coupled simulator implementations complete | Defensive conservation checks pass on synthetic evidence; real qualification remains blocked by the Phase 4 game-environment card. |
| 5.3 | All six base-family pricing contracts complete | DAL–NYG passing and rushing both completed `t90`/`close` with 352 total quotes and every collection audit gate passing. DET–BUF receiving is the next isolated two-role plan; all six families remain zero-stake and statistically unqualified on real timestamp-matched draws. |
| 6.1 | Complete and activated for bounded micro-cohorts | The Week 1 SF–LA and DAL–NYG micro-cohorts completed seven requests for 25 credits. Protocol v0.2 enforces exact game allowlists and separate caps. DET–BUF receiving is registered with a four-credit ceiling but is not authorized; the full-season cohort also remains unauthorized. |
| 6.2 | In progress through the season | Calibration, CLV, availability, drawdown, and outcome gates need prospective samples across weeks; they cannot be completed before the cohort matures. |
| 6.3 | BET/PASS and exact-cutoff public collection scaffolds complete; activation blocked by 6.2 | Public NFL Polymarket main-market snapshots can be claimed at-most-once from exact Phase 6.1 game/role manifests, and immutable manual decision tickets are implemented. Current model/evidence gates force `PASS`; no order submission path exists. |

The six-family [Phase 6 readiness ledger](nfl-prop-readiness-ledger.md) now verifies
that all 22 base prop markets have implementation contracts while zero families
have qualifying real timestamp-matched evidence. It is planning-only and cannot
authorize provider spend.

### Sportsbook price collection status

The NFL sportsbook-price transport is The Odds API. Phase 2 stores immutable
featured-market and player-prop quotes with provider capture/update timestamps,
book, line, price, exact event/player identity, snapshot role, and raw payload
provenance. NFLverse lines are never treated as actionable prices.

Collection is intentionally cohort-bound rather than a full-Sunday sweep. The
current Week 1 price authorization covers only the exact DAL–NYG passing and rushing
`t90`/`close` cohorts. Any Week 2 collection must freeze exact games, markets, roles,
expiry, and a positive credit cap before the scheduler can contact The Odds API.
Official-inactive requests use the separate Sportradar budget and consume no Odds
API credits.

### Week 2 operating plan

| Window | Required operation | Acceptance gate |
| --- | --- | --- |
| Monday–Tuesday | Complete Week 1 NFLverse postgame/overnight pulls; audit every final for PBP, player stats, and snaps | Each final is `complete`, `pending` inside the 36-hour grace window, or explicitly `overdue` |
| Wednesday | Refresh schedules, player identity, weekly roster/injury/depth assets; review venue/weather coverage | Exact Week 2 canonical games and context gaps are known before cohort selection |
| Wednesday–Friday | Freeze a small representative Week 2 price cohort, exact prop families, roles, and hard The Odds API cap | Immutable manifest, no game/role/market overlap, authorization expires after the final capture |
| Thursday 13:00 UTC | Run the NFLverse correction refresh for prior finals | Corrections are hash/version tracked; no postgame value enters a pregame cutoff |
| Friday | Persist the final public injury/depth refresh and run zero-I/O price/inactive plans | Missing player/event identities or insufficient shared quota block activation |
| Game day T-75 | Capture one complete licensed Sportradar Game Roster per game | Both teams, complete roster surface, declared `deactivated` players, exact kickoff identity, pre-T-45 arrival |
| Selected games T-90/close | Capture only the authorized The Odds API featured/prop markets | Exact manifest scope, durable reservation, credit ceiling, pre-kickoff quote, zero stake |
| Postgame +270m / overnight / Thursday | Refresh NFLverse PBP, unified player stats, and snap counts, then audit per game | No model evidence is promoted until all three feeds pass completeness |

This is the recurring in-season Phase 6 operating loop, not a one-time preseason
task. Week 2 should expand price evidence by one stable prop family/cohort at a time;
it should not spend the limited quota on an unaudited full slate.

## Phase 2 — timestamped NFL market snapshots

### Goal

Build the market-data truth layer needed for honest backtests and prospective
comparison. The layer captures NFL moneyline, spread, total, and provider-supported
player prop quotes without treating any quote as actionable.

### Reused platform services

Phase 2 extends rather than replaces:

- the injected The Odds API client and redacted HTTP error handling;
- the atomic `provider_credit_events` preflight ledger and persistent terminal-error
  circuit breaker;
- `raw_provider_payloads` for immutable source provenance;
- `canonical_sports_events`, `canonical_sports_participants`, and
  `sports_provider_identity_mappings` for sport-scoped identity;
- `sports_market_quotes` and the shared `SnapshotRole` contract;
- nflverse schedule and player-ID assets for canonical event/player spines.

### Snapshot contract

| Role | Target meaning | Required time rule |
| --- | --- | --- |
| `open` | First captured pregame quote after a market is first observed | Capture and all provider updates precede kickoff |
| `t72` | Requested 72 hours before scheduled kickoff | Same fixed-cutoff rule |
| `t24` | Requested 24 hours before scheduled kickoff | Same fixed-cutoff rule |
| `t90` | Requested 90 minutes before scheduled kickoff | Same fixed-cutoff rule |
| `t30` | Requested 30 minutes before scheduled kickoff | Same fixed-cutoff rule |
| `t5` | Requested 5 minutes before scheduled kickoff | Same fixed-cutoff rule |
| `close` | Last accepted pregame observation | Strictly before kickoff; never an in-play quote |

For fixed roles, `requested_snapshot_at` is the exact kickoff-relative cutoff and
`provider_snapshot_at` is when the response was captured. The capture must be at or
before the requested cutoff. A job that reaches the provider after its cutoff is
quarantined as `missed_snapshot_cutoff`; it cannot silently become that role. For
`open` and `close`, the request timestamp is the capture timestamp because those
roles describe first/last scheduled collection rather than a fixed offset.

The scheduler may coalesce games with the same kickoff cluster into one featured
market request. The capture record still assigns roles per event. A delayed job does
not relabel a later quote as an earlier cutoff. Missed roles remain missing and are
reported as coverage gaps.

Every accepted row preserves:

- canonical and provider event identity;
- canonical player identity for props;
- provider sport/event, bookmaker key/title, provider market, canonical market,
  selection, participant, period, line, and American price;
- provider event start, exact requested cutoff, response capture time, bookmaker
  update time, market update time, and the selected observation time;
- snapshot role, raw payload foreign key and per-outcome SHA-256;
- quota-ledger request foreign key and provider-reported or conservatively estimated
  request credit cost.

The idempotency key includes role, price, line, and provider observation time. An
unchanged quote may therefore be retained once at each required role, while replaying
the same fixture for the same role inserts no duplicate. NFL quote updates and
deletes are rejected by the database.

### Identity and quarantine rules

1. nflverse schedule rows seed canonical teams and events. Schedule prices are not
   copied into the quote layer.
2. Provider events resolve by an existing validity-window mapping or by one unique
   home/away/kickoff candidate within the documented tolerance.
3. A successful event match writes reusable evidence to
   `sports_provider_identity_mappings`.
4. nflverse `gsis_id` is the canonical player key. Normalized player-name aliases
   seed provider mappings; duplicate names remain `ambiguous`.
5. Zero or multiple event/player candidates are written to
   `sports_market_ingest_quarantine`; they never create a market quote.
6. A capture at/after kickoff, a fixed-role capture after its requested cutoff, a
   provider update at/after kickoff, or a provider update later than the response
   capture time is quarantined and rejected.

### Provider and credit contract

The provider's featured `/odds` endpoint is used for `h2h`, `spreads`, and `totals`.
Player props use the event-specific `/events/{eventId}/odds` endpoint. The current
official cost is one credit per returned market per region for both current
endpoints. Because event props multiply by games, roles, and requested markets, the
planner reports a ceiling before any future execution path is considered.

The fixture contracts mirror the endpoint difference documented by the provider:
featured responses require a bookmaker `last_update`, while event-level prop
responses may omit that field and instead require `last_update` on every market.

The dry-run command needs no key and performs no network I/O:

```bash
uv run nfl-bot odds-credit-estimate \
  --event-count 16 \
  --kickoff-clusters 4 \
  --player-prop-market player_pass_yds \
  --player-prop-market player_rush_yds
```

For 16 games, four kickoff clusters, seven roles, one U.S. region, three featured
markets, and two prop markets, the ceiling is:

- featured: `7 × 4 × 3 = 84` credits;
- props: `7 × 16 × 2 = 224` credits;
- combined: `308` credits;
- uncoalesced featured worst case: `7 × 16 × 3 = 336` credits before props.

This estimate is not approval to spend credits. The catalog can expand, so execution
must use the requested market set, provider-reported `x-requests-last`, the existing
monthly/daily/reserve checks, and an explicitly approved hard cap.

Official references:

- [The Odds API v4 guide](https://the-odds-api.com/liveapi/guides/v4/)
- [The Odds API market catalog](https://the-odds-api.com/sports-odds-data/betting-markets.html)

### Phase 2 acceptance gates

- All seven roles survive fixture replay as distinct immutable observations.
- Same-role fixture replay is idempotent.
- NFL featured and event-level prop fixtures normalize without network access.
- Raw payload, request, credit, identity, book, line, price, selection, and provider
  timestamps, including the exact requested cutoff, are queryable from every
  accepted quote.
- Ambiguous event and player mappings are quarantined.
- Post-kickoff and future-relative-to-capture timestamps create no quotes.
- A delayed fixed-role request is quarantined and cannot be relabeled as an earlier
  cutoff.
- Missing required provider or nflverse identity columns fail schema-contract tests.
- A quota or circuit preflight rejection makes zero injected transport calls.
- The dry-run estimator reports zero provider calls and a conservative ceiling.
- Migrations apply twice; database uniqueness and immutability checks pass.
- Python, dashboard, supply-chain, Compose, runtime-image, and secret checks pass.

## Phase 3 — point-in-time NFL context

### Goal

Add the information that moves NFL prices most sharply while preserving publication,
observation, and decision cutoffs. This phase changes features, not staking.

### Inputs and ownership

| Family | Primary source/derivation | Stored point-in-time facts |
| --- | --- | --- |
| QB and roster identity | nflverse players, rosters, weekly stats | Canonical player/team IDs, roster windows, prior usage |
| Practice/injury | Reviewed official or licensed source adapter | Report status, body area, participation, publication and fetch times |
| Official inactives | Reviewed official or licensed source adapter | Active/inactive state and publication time |
| Depth chart/projected role | Timestamped source plus nflverse identity | Position, depth rank, starter probability, source confidence |
| Weather | Venue coordinates plus forecast snapshots | Forecast issue time, valid time, wind, precipitation, temperature |
| Coaching/scheme | Versioned manual/open source history | Coordinator/head coach validity windows and prior-only tendencies |
| Travel/rest | Canonical schedule and venue geography | Days rest, time-zone displacement, distance, short-week flags |
| Offensive line | Prior games plus timestamped availability | Expected starters, continuity, prior pressure/run-block proxies |

### Implementation PRs

1. `codex/nfl-phase3-context-contracts`: additive source registry, adapters,
   immutable raw/context tables, canonical mappings, and injected fixtures.
2. `codex/nfl-phase3-pregame-features`: cutoff joins into versioned snapshots,
   source-cutoff audits, missingness indicators, and leakage adversarial tests.

### Gates

- Every record has provider `observed_at`, local `fetched_at`, and publication/valid
  times where available.
- Fixed roles reproduce from raw snapshots with no later record visible.
- Final inactives never enter a 24h or 90m feature snapshot unless actually published
  by that cutoff.
- Realized weather, final participation, postgame stat corrections, and future
  depth-chart changes fail leakage tests.
- QB/team/player mappings are unique or quarantined; manual overrides are versioned
  and evidenced.
- Missing sources degrade to explicit missingness, never forward-fill from the future.

### Phase 3.1 delivered contract

The context-contract PR implements the first Phase 3 slice without changing model
features:

- additive immutable storage for accepted context, mapping quarantines, and
  versioned manual identity overrides;
- reviewed source contracts for nflverse rosters, manual official NFL personnel
  reports, manual club depth charts, NWS forecasts, and version-controlled
  coaching/venue facts;
- separate publication, observation, provider-update, local-fetch, validity, provider
  event-start, and canonical event-start timestamps;
- canonical team/event/player/venue resolution through the shared identity spine,
  with GSIS IDs as player truth and ambiguous mappings quarantined;
- an injected-only adapter, strict schema-drift checks before persistence, raw payload
  and per-record SHA-256 provenance, replay idempotency, and database immutability;
- a cutoff-audit primitive that excludes every record with later knowledge and
  reports missing families explicitly.

No live context transport is included. Travel/rest, offensive-line continuity,
missingness features, and cutoff-specific feature snapshots are delivered in the
separate `codex/nfl-phase3-pregame-features` PR below.

### Phase 3.2 delivered contract

The pregame-feature PR completes Phase 3 without changing staking or acquiring new
data:

- versioned `nfl-game-pregame-v0.2.0` snapshots join the Phase 1 nflverse baseline
  to cutoff-visible context, exact-role game-market consensus, and prior schedule;
- fixed roles enforce their exact kickoff offsets, while open and close require an
  explicit pre-kickoff decision time;
- QB, roster, practice, injury, inactive, depth-chart, offensive-line, weather,
  coaching, venue, travel, rest, and market features degrade to explicit
  missingness and documented neutral values;
- deterministic feature/source hashes and manifests preserve every selected input
  identity while affirming that nflverse schedule lines were not used as prices;
- realized weather, future updates, mismatched market identities, incomplete book
  pairs, unapproved price providers, and postgame-corrected baselines cannot enter a
  snapshot;
- database constraints enforce cutoff order, canonical kickoff identity, zero-stake
  operation, exact replay idempotency, and append-only NFL feature history;
- a committed injected fixture and CLI command reproduce a snapshot with zero
  credentials, provider requests, or paid credits.

### Phase 3.3 live-weather contract

The focused `codex/nfl-phase3-live-weather` change begins operational context
collection without scraping or paid-provider usage:

- Open-Meteo supplies global hourly temperature, wind, and precipitation forecasts,
  including international NFL venues outside NWS coverage;
- a version-controlled venue registry is required for coordinates, roof, surface,
  timezone, validity, and source evidence; unknown venue IDs remain missing;
- the generic API's local capture time is conservatively recorded as the first-known
  issue time because its response does not publish a model-run issue timestamp;
- the upstream response is retained in raw provenance and every normalized record
  passes the existing event/team/venue, pre-kickoff, and append-only checks;
- dry run is the default, and live collection reports requests separately from paid
  credits, which remain zero.

This delivers live venue/weather collection for reviewed stadiums. Practice,
injury, inactive, and depth-chart acquisition remain manual pending a permitted
official or licensed transport; they are not currently automated.

### Phase 3.4 nflverse context and full venue coverage

The current prospective context slice adds all 38 unique 2026 regular-season venue
IDs plus structured nflverse acquisition for practice/injury and dated depth-chart
records. Injury releases do not expose publication time, so local capture is the
conservative first-known time and historical rows downloaded later are not
backdated. Depth charts preserve both upstream `dt` and local capture time. GSIS
IDs resolve directly through the canonical nflverse player namespace; ambiguous
name-only rows still quarantine.

Firecrawl is not required for these structured feeds. It may be considered only
for a specific official publication after terms, timestamp, parser, and fixture
review. Official game-day inactives remain an explicit missing family until that
separate source contract is approved.

## Phase 4 — walk-forward evaluation and market benchmarks

### Goal

Determine whether the game distribution model adds stable, calibrated information
over simple and market baselines at each real decision cutoff.

### Evaluation design

- Expanding chronological folds with season/week boundaries and an embargo where
  feature/label windows overlap.
- Separate train, calibrate, and later untouched test intervals in every fold.
- Identical raw snapshot and feature cutoff for champion and challengers.
- Benchmarks: Elo-only, linear-only, tree-only, Phase 1 blend, market no-vig, and a
  documented model/market blend.
- Outcomes: margin and total MAE/RMSE, pinball loss, interval coverage, multiclass
  Brier/log loss, ECE and reliability bins.
- Subgroups: season, week, team, home/away, favorite/underdog, spread range, total
  range, book coverage, QB-status state, weather severity, and cutoff role.
- Economic diagnostics use the exact stored quote only: edge distribution, price
  availability, line movement, CLV, drawdown, and ROI. They do not drive promotion
  by themselves.

### Gates

- One command reproduces folds, features, predictions, metrics, and sanitized hashes.
- No nflverse diagnostic line is used as an entry price or market feature.
- Calibration does not use a holdout later reported as untouched.
- Prediction interval coverage and subgroup calibration meet predeclared tolerances.
- Results remain zero-stake if coverage, calibration, stability, or provenance is
  inadequate, regardless of headline ROI.

### Phase 4.1 delivered contract

The walk-forward benchmark PR delivers the statistical evaluation engine without
claiming real-world performance:

- one offline command validates a prepared v0.2 evaluation frame and writes hashed
  canonical features, predictions, metrics, split manifests, and provenance;
- each cutoff role has independent expanding train/calibration/test streams and a
  frozen seven-day embargo audit;
- Elo-only, linear-only, tree-only, Phase 1 blend, Phase 3 context blend, market
  no-vig, and calibration-selected model/market blend benchmarks are evaluated;
- empirical paired residual simulation preserves coherent scores, NFL ties, and
  spread/total pushes;
- per-class isotonic calibration is fitted only on the calibration season, uses an
  explicit identity fallback for inadequate classes, and never sees test outcomes;
- metrics include probability availability, Brier/log loss, ECE/reliability bins,
  point and pinball error, interval coverage, and minimum-sample subgroup reports;
- adversarial tests prove that test-season outcomes cannot alter predictions,
  cutoff streams cannot mix, missing markets cannot become prices, and schema or
  provenance drift fails closed;
- learned models exclude all market columns, nflverse diagnostic lines remain
  prohibited, all tests use synthetic/injected data, and artifacts record zero
  provider requests, zero paid credits, and zero stake.

The fixture evidence validates implementation only. Phase 4.2 must independently
review a real timestamp-matched artifact set, document economic evidence only where
exact stored prices exist, and issue a model-card decision that remains ineligible
unless every predeclared provenance, calibration, coverage, stability, and sample
gate passes.

### Phase 4.2 delivered contract

The model-card PR adds an independent artifact and governance review without
manufacturing a performance result:

- every artifact file, canonical feature frame, prediction frame, and split manifest
  is re-hashed and cross-checked through provenance;
- frozen event identities, cutoff-role isolation, test rows, season boundaries, and
  both embargo gaps are independently verified;
- learned model features are rechecked for prohibited market inputs and every
  calibration family/class must declare isotonic or an evidenced identity fallback;
- all aggregate, availability, subgroup-calibration, and interval gates are
  recalculated from raw metrics, so stored gate flags cannot self-approve;
- evidence must be explicitly classified as synthetic or real timestamp-matched,
  and model-card outputs are create-once, zero-stake, and load no executable model;
- exact-price economics remain separate, and missing economic evidence is reported
  as missing rather than replaced by an nflverse schedule line;
- the committed readiness card records that no real v0.2 artifact set is currently
  available and therefore selects no benchmark and approves no game model.

Phase 5.1 can proceed with nflverse-based player opportunity research because it
does not require market prices or an approved coupled game environment. Phase 5.2
must not claim a validated Phase 4 game dependency until the model card is regenerated
from real timestamp-matched evidence and its predeclared gates pass.

### Phase 4.3 delivered preparation contract

The real-evidence preparation PR adds the deterministic bridge from immutable
Postgres feature snapshots to the existing walk-forward evaluator:

- canonical event and nflverse outcome identities must agree exactly;
- stored source-manifest and feature hashes are independently recomputed;
- schedule lines are removed before final-score labels are joined;
- schema, cutoff, missingness, and market provenance reuse the Phase 4.1 validator;
- create-once inputs and manifests record zero stake and zero provider usage;
- a zero-I/O inventory command reports absent seasons and markets explicitly;
- a historical calculator applies the provider's ten-times cost multiplier before
  any request;
- legacy nflverse rows without kickoff times are counted and skipped, while all
  other identity drift still fails closed;
- migration 017 upgrades earlier quarantine tables idempotently.

The September 9, 2026 inventory contains no historical v0.2 snapshots. The 7,530-
credit estimate for 2024–2025 `t24` featured markets is only the untouched test-season
lower bound. The evaluator also requires 2023 calibration and earlier training data;
the 2020–2025 `t24` featured-market floor is 21,510 credits across 717 kickoff
timestamps, before resolving historical context availability. Both exceed the locally
reported 491-credit balance. Phase 4 remains blocked; no gate or evidence
classification is relaxed. See
[the Phase 4 real-evidence document](nfl-phase4-real-evidence.md).

### Phase 4 nflverse multi-season baseline audit

The public nflverse baseline has now been expanded and materialized locally across
2016–2026 play-by-play. The completed regular-season v0.1 feature mart contains
2,639 games from 2016–2025. Two independent expanding folds were run:

| Holdout | Train through | Calibration | Games | Margin MAE | Total MAE | ML Brier | ML ECE |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2024 | 2022 | 2023 | 272 | 9.929 | 9.947 | 0.419 | 0.071 |
| 2025 | 2023 | 2024 | 272 | 9.882 | 10.677 | 0.431 | 0.094 |

This answers the season-coverage question but does not complete Phase 4. The 2025
moneyline ECE exceeds the predeclared 0.08 ceiling, and nflverse schedule prices are
closing diagnostic labels rather than decision-time sportsbook observations.
Likewise, injury/depth records first fetched in 2026 cannot be backdated. The
hash-bound [multi-season audit](model-cards/nfl-v0.1-multiseason-baseline-audit.json)
therefore classifies both folds as baseline diagnostics only and keeps Phase 4
ineligible.

### Phase 4 retrospective calibration challenger

The v0.1 baseline now has a deterministic moneyline calibration challenger. For
each holdout it refits the base model using seasons through `Y - 2`, estimates the
home-win base rate using only calibration season `Y - 1`, and shrinks the raw home
probability 10% toward that prior-season rate. The remaining probability mass
preserves the raw conditional away/tie ratio. Holdout outcomes never affect that
holdout's predictions.

| Holdout | Raw home ECE | Challenger home ECE | Brier delta | Log-loss delta | Development gates |
| --- | ---: | ---: | ---: | ---: | --- |
| 2024 | 0.07097 | 0.07079 | +0.00287 | +0.00287 | Pass |
| 2025 | 0.09416 | 0.07401 | +0.00114 | +0.00228 | Pass |

Both 272-game folds clear the 0.08 home-ECE ceiling and remain within the 0.01
Brier and 0.02 log-loss non-inferiority limits. This is useful model-development
evidence, not an independent confirmation result: the 90/10 weight was chosen
after reviewing 2024–2025. The rule is now frozen for the next prospective cohort,
where it must be evaluated without retuning.

The challenger uses no sportsbook prices, does not repair the missing historical
v0.2 context/market artifact set, and cannot qualify Phase 4 or unlock Phase 5.2.
Its [readiness record](model-cards/nfl-phase4-calibration-challenger-v0.1.0-readiness.json)
and [evaluation contract](nfl-phase4-calibration-challenger.md) remain zero-stake.

## Phase 5 — opportunity-first player distributions

### Goal

Produce coherent player-stat distributions rather than thin point estimates, then
price prop families independently from the same game environment.

### Model layers

1. Active probability and official-inactive override at the decision cutoff.
2. Starter/package probability and team play-volume distribution.
3. Opportunity distributions: QB attempts; rush attempts; targets, routes and
   receptions; kicking attempts; defensive snaps/tackles where data quality permits.
4. Conditional efficiency distributions with hierarchical shrinkage by player,
   position, team, opponent, and role.
5. Coupling to the Phase 4 margin/total/pace simulation so player and team outcomes
   remain coherent.
6. Market pricing with pushes and discrete mass preserved.

### Family rollout

Validate in separate PRs: passing, rushing, receiving, kicking, touchdown, then
defensive props. Alternate lines are a later extension of a passing base family, not
evidence that the base family is valid.

### Gates

- Opportunity, efficiency, and game-environment errors are reported separately.
- CRPS/pinball loss, interval coverage, calibration, and tail behavior are reviewed
  per market family and line range.
- Player identity, active status, and team assignment are correct at the cutoff.
- Sparse or unsupported families remain unavailable rather than borrowing another
  family's promotion result.
- Same-game dependencies are simulated; independent marginal draws are not presented
  as a coherent joint distribution.

### Phase 5.1 delivered contract

The opportunity-model PR establishes the first player layer without claiming prop
pricing or a coupled game simulation:

- schedules, weekly rosters, the player identity spine, weekly player/kicking
  statistics, and snap counts are explicit local nflverse inputs with schema and
  content hashes;
- weekly rosters define regular-season player-game candidates, canonical GSIS
  player and nflverse event identities are preserved, and ambiguous or unmatched
  source rows are quarantined;
- observed participation and primary-role probabilities are separated from
  position-specific count distributions and team play-volume distributions;
- expanding season holdouts use strictly earlier seasons, freeze partition hashes,
  and prove with adversarial tests that changed test outcomes cannot alter
  predictions;
- availability, Brier/log loss, MAE/RMSE, pinball loss, 80% interval coverage,
  zero rates, identity coverage, and season/position/team subgroups are reported;
- routes, official active-list truth, efficiency, and Phase 4 coupling remain
  explicitly unavailable rather than inferred;
- artifacts are create-once, zero-stake, contain no executable model, use no
  sportsbook prices, and record zero evaluator provider requests and paid credits.

Passing the Phase 5.1 research gates does not unlock Phase 5.2 by itself. The Phase
4.2 game-environment readiness card is still blocked, and efficiency plus joint
simulation require their own reviewed change.

The committed Phase 5.1 readiness record pins public nflverse 2022–2024 inputs and
two expanding holdouts. Its opportunity-only checks pass across 28,102 player rows
and 1,088 team rows while retaining zero stake, zero sportsbook prices, and zero
paid credits. That evidence accepts this baseline's research contract only; it does
not qualify the Phase 4 dependency or authorize prop pricing.

The current-season extension now consumes nflverse's unified
`stats_player/stats_player_week_<season>.parquet` release, preserving the historical
`recent_team` contract internally. An idempotent scheduler refreshes public PBP,
player stats, and snap counts after each kickoff cohort, overnight at 10:00 UTC, and
again Thursday at 13:00 UTC for upstream corrections. Every finalized game is
classified as complete, pending within a 36-hour grace period, or overdue against
all three feeds. The September 12 live audit found both available 2026 Week 1 finals
complete. See [the current-season refresh runbook](nflverse-current-season-refresh.md).

The separate defensive opportunity extension uses the same chronological boundary with weekly
roster candidates, player identity, defensive snaps, and the accepted PBP labels.
Its 2023 and 2024 holdouts pass every predeclared implementation gate across 41,543
player-game rows. It emits active/primary-role probabilities, snap distributions,
and per-snap rates for all four audited markets. The result is accepted only as an
offline Phase 5.2 input; timestamped official inactives, coupled defensive draws,
and pricing remain unavailable. See
[the defensive opportunity model](nfl-defensive-opportunity-model.md).

The Phase 5.2 defensive extension then binds the saved opportunity projection to
the existing offensive draws. It conserves opponent interceptions, defensive snap
slots, sack credits including halves, and bounded solo/combined tackle credits
through explicit residuals. Its 500-draw synthetic contract passes every invariant,
but real coupling remains blocked by Phase 4. See
[the defensive coupled simulation](nfl-defensive-coupled-simulation.md).

### Phase 5.2 delivered implementation contract

The coupled-simulation PR delivers the engine and fail-closed dependency boundary
without manufacturing missing Phase 4 evidence:

- a strict allowlist consumes Phase 5.1 player/team prediction fields while ignoring
  realized outcome columns and requiring every training season to precede its target;
- local nflverse weekly player/kicking rows produce conditional completion, yardage,
  touchdown, interception, catch, and kick-efficiency estimates with hierarchical
  player, position/role, team, and opponent shrinkage;
- immutable Phase 4 home/away score draws are semantically hash-bound to their model
  card, must be pre-kickoff at the declared role, and cannot contain realized score,
  label, market-line, or market-price columns;
- pace and pass/rush tendencies respond to each simulated total and margin before
  team opportunities are allocated through sampled player availability and role;
- explicit residual buckets preserve exact team attempts, targets, score, passing/
  receiving yards, and passing/receiving touchdown identities when the supported
  player surface is incomplete;
- conditional-efficiency error and end-to-end CRPS, pinball, interval, MAE, and RMSE
  diagnostics remain separate from upstream opportunity and game-environment status;
- deterministic seeds, canonical input/output hashes, create-once artifacts, and
  adversarial test-season mutations prove reproduction and leakage isolation;
- all prop families remain independently blocked, artifacts contain no executable
  model or sportsbook prices, and provider requests, paid credits, and stakes are
  zero.

The current readiness record is an implementation and nflverse-schema acceptance,
not validated coupling evidence. The committed Phase 4.2 card still reports the
game environment unavailable, so `real_timestamp_matched` execution fails closed.
See [the Phase 5.2 contract](nfl-player-coupled-simulation.md).

### Phase 5.3 passing-family implementation contract

The first individual-player prop family is implemented for full-game passing
attempts, completions, yards, touchdowns, and interceptions. Exact local quote rows
are paired by canonical event/player, book, line, role, and provider timestamp;
discrete push mass is preserved; and the zero-stake output records fair odds,
no-vig probabilities, edges, and push-aware expected value. Each market is scored
independently for CRPS, pinball loss, interval coverage, calibration, tails, line
ranges, sample size, and identity availability.

This is an implementation milestone, not completed validation evidence. The
committed Phase 5.2 card lacks qualifying real game-environment draws, and the live
featured-market authorization does not include props. `real_timestamp_matched`
passing evaluation therefore fails closed, all other prop families remain blocked,
and no stake or wager-placement path exists. See
[the Phase 5.3 passing contract](nfl-passing-props.md).

### Phase 5.3 rushing-family implementation contract

The second independently gated prop family prices full-game player rushing
attempts and rushing yards from the same immutable Phase 5.2 draws. It preserves
integer-line push mass, requires exact event/player/book/line/role/time quote pairs,
and evaluates each market separately for distribution quality, line calibration,
tails, sample size, and identity coverage.

This is also an implementation milestone rather than completed validation evidence.
The Phase 5.2 real dependency remains unqualified and no real timestamp-matched
rushing-price cohort has completed. Rushing touchdowns remain in the future
touchdown family, and longest rush remains unsupported because the simulator does
not emit that statistic. See [the Phase 5.3 rushing contract](nfl-rushing-props.md).

### Phase 5.3 receiving-family implementation contract

The third independently gated prop family prices full-game receptions and receiving
yards. It applies the same exact quote/time/player contract and independently scores
both simulated statistics for distribution quality, line calibration, tails,
coverage, and missingness.

The implementation remains blocked from real-family qualification by the Phase 4/
5.2 dependency and the absence of a completed receiving-price cohort. Receiving
touchdowns remain in the touchdown family, while longest reception is unsupported
because no matching Phase 5.2 draw exists. See
[the Phase 5.3 receiving contract](nfl-receiving-props.md).

### Phase 5.3 kicking-family implementation contract

The fourth independently gated prop family prices field goals made, PATs made, and
total kicking points. Kicking points are derived per simulation draw as exactly
three times field goals made plus PATs made; inconsistent supplied totals are
rejected. All three markets retain independent distribution, calibration, tail,
line-range, sample, and identity gates.

This contract is implementation-complete but real-family qualification remains
blocked by the same Phase 4/5.2 evidence boundary and the absence of a prospective
kicking-price cohort. See [the Phase 5.3 kicking contract](nfl-kicking-props.md).

### Phase 5.3 touchdown-family implementation contract

The fifth independently gated prop family prices six simulation-supported
touchdown markets: receiving, rushing, rushing-plus-receiving, and
passing-plus-rushing-plus-receiving counts, plus the provider's over-only and
anytime touchdown shapes. Combined counts are derived exactly from the three
Phase 5.2 components. One-sided offers retain fair-price and quoted-side expected
value outputs without fabricating a no-vig comparison.

First and last scorer markets remain unsupported because the coupled simulator
does not emit scoring order. Return and defensive touchdowns are also not inferred.
The implementation remains blocked from real-family qualification by the Phase
4/5.2 dependency and the absence of a completed timestamp-matched touchdown-price
cohort. See [the Phase 5.3 touchdown contract](nfl-touchdown-props.md).

### Phase 5.3 defensive-family source boundary

All four base defensive provider markets now have an audited postgame label
contract. nflverse 2024 play-by-play reproduces published defender sacks and
interceptions exactly and clears predeclared agreement/error gates for solo tackles
and tackles plus assists once special-teams tackles are excluded.

The source-quality review is now followed by an accepted historical defensive
opportunity baseline, a synthetic defensive coupling contract, and a four-market
pricing evaluator. The pricing implementation preserves half-sack and integer push
mass and gates every market independently, but no real timestamp-matched defensive
quote cohort exists. See
[the defensive label source audit](nfl-defensive-labels.md) and
[the defensive opportunity model](nfl-defensive-opportunity-model.md), plus
[the defensive coupling contract](nfl-defensive-coupled-simulation.md) and
[the defensive pricing contract](nfl-defensive-props.md).

## Phase 6 — prospective 2026 evidence and decision policy

### Goal

Create the first evidence that was genuinely available prospectively, with frozen
models and decision policies. Phase 6.1 and 6.2 remain zero-stake evidence work;
Phase 6.3 may issue manual-execution-only `BET` or `PASS` tickets after every gate.

### Protocol

- Freeze model artifacts, feature versions, source contracts, calibration maps, and
  cutoff policy before the tracked cohort.
- Emit signed/hash-manifested zero-stake predictions at selected fixed roles.
- Record offered book/line/price, availability, missing reasons, provider cost, model
  probability, no-vig market probability, and later closing comparison.
- Never rewrite a prediction, quote, feature, or unavailable-market outcome after the
  cutoff.
- Monitor data freshness, mapping coverage, quote coverage, latency, calibration,
  edge decay, CLV, realized ROI, peak-to-trough drawdown, and subgroup counts.
- Version any operational/model change as a new cohort; do not splice it into the
  prior cohort.

### Gates

- Predeclared minimum overall and subgroup sample sizes are complete.
- No quota overrun, unexplained ledger drift, post-kickoff input, or unresolved
  identity ambiguity reaches a prediction.
- Availability and missingness are reported alongside outcome metrics.
- Calibration, interval coverage, CLV, drawdown, and realized results are stable
  enough for review across weeks and key subgroups.
- A separate human-reviewed policy PR is required for any state beyond zero-stake
  shadow/paper tracking. A later policy layer may promote a qualified candidate to
  `BET`, but Phase 6 cannot transmit or automate a wager.

### Phase 6.1 delivered implementation contract

The prospective-protocol PR delivers the fail-closed implementation while leaving
provider activation for a separately budgeted PR:

- create-once cohorts bind the source commit, feature version, roles, market scope,
  exact nflverse game allowlist, and exact Phase 4, Phase 5.1, and Phase 5.2
  readiness-card hashes;
- the full seven-role request schedule coalesces featured markets by kickoff and
  plans props only for uniquely mapped provider events;
- immutable missed windows and planning blockers stay visible instead of being sent
  late, relabeled, or backfilled;
- a separate expiring human authorization atomically reserves a positive hard
  credit cap, while the shared monthly/daily/reserve ledger and persistent circuit
  breaker remain a second pre-transport gate;
- retries cannot make a second provider call, and failure drills record terminal
  results with conservative credit accounting;
- accepted provider rows reuse Phase 2 raw-payload provenance, canonical identity,
  quote immutability, timestamp, and leakage controls; out-of-cohort events are
  quarantined;
- available predictions require every frozen model dependency plus exact feature
  and quote provenance, while unqualified cohorts can record only explicit
  unavailability;
- database constraints reject post-kickoff predictions and all cohort,
  authorization, request, result, and prediction records are append-only;
- all tests use injected clients, and no live capture command or automated wager
  path exists.

The active registered local 2026 regular-season cohort is observation-only. Its dry
run plans 816 coalesced featured-market requests with a 2,448-credit ceiling. It has
no credit authorization, made zero provider requests, and spent zero credits. The
separate Week 1 SF–LA micro-cohorts later proved activation with two featured
requests (6 credits) and one passing-prop request (5 credits). Those expired caps do
not authorize another game or the full-season plan. See
[the prospective protocol](nfl-prospective-protocol.md).

### Capture-activation implementation contract

The focused `codex/nfl-phase6-capture-activation` change adds the operational
adapter without weakening Phase 6.1:

- authorization registration is a provider-free command and persists only the
  manifest-bound positive cap, approver/reference, approval time, and expiry;
- the capture-cycle command is provider-free by default and reports the currently
  due request ceiling before `--execute` is accepted;
- live requests load the stored authorization and then pass the cohort reservation,
  shared quota/reserve ledger, and persistent circuit breaker before transport;
- terminal results are re-read from durable storage for sanitized usage reporting;
- a 30-second Compose scheduler is disabled by default and retains zero-stake,
  no-wager operation.

Activation still requires an exact bounded cohort and owner-approved cap. The
2,448-credit full-season ceiling is not implicitly authorized.

The six-family readiness audit is now an additional zero-I/O Phase 6.1 control. It
hashes the six Phase 5.3 cards, rejects family or market drift, and reports capture
planning separately from real-evidence readiness and provider authorization.

The first passing close request is now independently audited for requested-market
coverage, canonical player identity, two-sided price availability, cutoff safety,
and stored-result agreement. The exact-game v0.2 protocol narrows the next passing
cohort to DAL–NYG only; a broad time window can no longer sweep unrelated games at
the same kickoff. The planned `t90` and `close` requests add the first within-game
passing line-movement sample while retaining the separate 10-credit authorization,
shared quota reserve, zero-stake state, and no-wager boundary.

The next independently bounded family is rushing attempts and yards for the same
DAL–NYG cutoffs. Its two requests have a four-credit ceiling and require at least
four canonical players in each market during the provider-free completeness audit.
The scheduler can now poll both exact manifests in stable order while rejecting any
duplicate game/role/market intersection. Passing and rushing still retain separate
authorizations; the shared provider gate remains the final concurrency-safe limit.

### Phase 6.3 BET/PASS decision-support contract

The first Phase 6.3 scaffold adds an NFL adapter for the public, unauthenticated
Polymarket US API and an immutable BET/PASS record. It selects at most one main
moneyline, spread, and total contract per game; requires exact canonical teams and
kickoff; stores side-correct executable BBO/book evidence at an explicit cutoff;
and accounts for current taker fees, slippage, freshness, spread, and visible
liquidity. The decision can return `BET` only after the model, prospective evidence,
rules, identity, price, and risk gates pass. The present model cards do not pass
those prospective gates, so current output remains `PASS` with zero exposure.

This repository never receives account custody credentials and does not call the
authenticated Polymarket account or order APIs. See
[the NFL Polymarket decision-support contract](nfl-polymarket-decision-support.md).

## Phase 5.3 handoff dependency

Phase 5.2's implementation may merge because its unqualified and synthetic modes
cannot promote, price a prop, or hide the missing Phase 4 dependency. Running a real
family evaluation still requires a regenerated Phase 4.2 model card backed by
qualifying timestamp-matched game evidence and matching immutable score draws.

Passing, rushing, receiving, kicking, touchdown, and defensive pricing contracts
are now implemented independently. The defensive source audit accepts PBP-derived
outcome labels for all four base provider markets, the chronological defensive
opportunity baseline passes its real implementation gates, and defensive coupling
passes its synthetic conservation contract. Every family must independently review
calibration, CRPS/pinball loss, interval coverage, tails,
identity/availability, and line-range behavior. No family may acquire prices without
an approved provider budget, infer a missing price from nflverse, generalize another
family's result, emit `BET` before its evidence gates pass, or add wager placement.
