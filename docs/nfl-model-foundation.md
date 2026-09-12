# NFL model foundation

## Decision and operating mode

This slice establishes the reusable multi-sport core and the first NFL research
model. It does not promote NFL recommendations or enable staking. Every NFL output
is `zero_stake_shadow` with `stake_units = 0` until timestamp-aligned market prices,
point-in-time availability data, subgroup calibration, CLV, and prospective 2026
evidence pass an explicit model-policy review.

The implementation follows the platform research principles of probability-first
output, sport-specialized features, hybrid models, coherent simulation, chronological
evaluation, calibration-aware review, and model promotion independent of headline
ROI.

## Data source and provenance

Historical schedules and play-by-play come from public
[nflverse-data releases](https://github.com/nflverse/nflverse-data/releases):

- schedules: `schedules/games.parquet`;
- play-by-play: `pbp/play_by_play_{season}.parquet`;
- registered future adapters: weekly player stats, seasonal rosters, and player IDs.

The downloader accepts only HTTPS GitHub asset URLs from an explicit dataset
registry. It streams to an atomic temporary file, enforces a 750 MB limit, records
SHA-256, source URL, byte count, season, and UTC fetch time in a local manifest, and
writes an attribution note. Raw data, DuckDB files, predictions, and serialized
models live below ignored `data/` paths and are never committed.

`nflverse` is a historical/statistical source, not a sportsbook price or reliable
real-time inactive feed. Current-week odds, injuries, practice participation,
official inactives, depth-chart changes, projected usage, and weather forecasts must
be captured separately with their actual publication and observation timestamps.

## Data flow

```mermaid
flowchart LR
    A["nflverse Parquet releases"] --> B["checksum-manifested local files"]
    B --> C["DuckDB raw_nflverse tables"]
    C --> D["stg_nfl_games"]
    C --> E["strict-prior rolling team state"]
    D --> F["mart_nfl_game_backtest"]
    E --> F
    F --> G["Elo + ridge + histogram GBM"]
    G --> H["empirical joint residual simulation"]
    H --> I["moneyline probabilities"]
    H --> J["spread win/push/loss probabilities"]
    H --> K["total over/push/under probabilities"]
```

## Canonical platform contracts

Migration `015_sports_platform_foundation.sql` adds sport-aware canonical storage
without replacing the operating MLB schema:

- events and participants, keyed by sport;
- provider identity mappings with validity windows;
- timestamped availability and depth-chart snapshots;
- open/intermediate/close market quotes with explicit line and price;
- immutable feature snapshots with `as_of` and source-cutoff timestamps;
- distribution-oriented predictions with model, feature, cutoff, and artifact
  provenance.

The shared Python core defines `Sport`, `MarketKind`, `SnapshotRole`, `EventRef`,
`MarketQuote`, and `SportAdapter`. MLB's existing odds math now imports from the
shared pricing implementation through a backward-compatible module, so existing
callers do not change.

Migration `018_nfl_context_snapshots.sql` adds the Phase 3 point-in-time context
contract. It reuses canonical events, teams, players, provider mappings, source
registry entries, and raw-payload provenance. Accepted records are append-only and
carry provider publication/update, local observation/fetch, validity, canonical
event, team/player/venue identity, raw record hash, and family-specific facts.
Ambiguous identity, future-relative-to-fetch timestamps, and post-kickoff knowledge
are quarantined. A cutoff reader requires every knowledge timestamp to precede the
decision time and applies validity at the event time; missing families remain gaps.

The implemented adapters are injected-only. NFL and club publications remain manual
reviewed captures, NWS acquisition is not wired to HTTP, and no paid context source
or sportsbook request is made by this layer.

## Pregame feature contracts

### Historical baseline v0.1

Feature version: `nfl-game-pregame-v0.1.0`.

The backtest mart contains completed regular-season games only. For a target game,
team state is computed only from games with `game_date` strictly before the target
date. Same-day and future games never contribute. Exponentially weighted features
use a span of eight prior games, and each raw team-game observation is shifted before
the rolling calculation.

Feature families include:

- dynamic Elo with offseason regression and explicit home advantage;
- rest differential, neutral site, roof, and surface;
- prior offense and defense EPA and success rate;
- prior pass/rush EPA, explosive-play, turnover, and sack rates;
- neutral-situation pass rate, play/drive volume, and points for/against.

Final injury status, official inactives, realized game weather, closing outcomes,
same-game statistics, and finalized starting-QB fields are not features. Games with
no prior team history are marked by `prior_games = 0` and use documented neutral
priors; no missing value is filled from a later game.

### Point-in-time integration v0.2

Feature version: `nfl-game-pregame-v0.2.0`. Migration
`019_nfl_pregame_feature_snapshots.sql` adds immutable provenance and exact-cutoff
checks to the shared feature table. Each v0.2 row records the canonical kickoff,
baseline/context/market/source cutoffs, explicit missingness, deterministic feature
and source-manifest hashes, and `zero_stake_shadow` operating mode.

The builder starts from the exact v0.1 nflverse baseline and adds only records
knowable at the requested role. It integrates QB/starter probabilities, roster and
availability counts, depth-chart and offensive-line continuity, prior-only coaching
tendencies, venue and forecast weather, canonical-schedule travel/rest, and complete
per-book moneyline/spread/total pairs. Game-market probabilities are normalized
without vig and aggregated across books. Mismatched teams, non-approved price
providers, wrong roles, future timestamps, incomplete pairs, realized weather,
future schedule changes, and postgame-corrected baselines are excluded or rejected.

Missing families receive documented neutral values and explicit flags. Nflverse
schedule spread and total fields are never market features or entry prices. The
fixture command reproduces a snapshot without credentials or network access:

```bash
nfl-bot build-pregame-feature-fixture \
  --fixture-file tests/fixtures/nfl_features/pregame_t24_minimal.json
```

## Model and markets

The v0.1 game model predicts home margin and game total with two components per
target:

1. ridge regression supplies a stable small-sample linear baseline;
2. histogram gradient boosting supplies nonlinear tabular interactions.

Component weights are selected on the calibration season from a fixed candidate
grid. The later holdout is touched once. Calibration residual pairs retain empirical
margin/total correlation and are sampled to create a joint home/away score
distribution. The same simulated draws produce:

- `ML`: home, tie, and away probability;
- `SP`: home cover, push, and away cover probability at the supplied line;
- `O/U`: over, push, and under probability at the supplied total.

This preserves pushes and NFL ties instead of silently forcing every market into a
binary result. Price conversion, no-vig normalization, EV, and fractional Kelly are
available in the shared core, but this model does not select or size bets without a
timestamp-matched quote dataset.

Player props require a different target layer. The next prop slice should model
opportunity first (active probability, starter probability, routes/snaps/carries or
attempts), then efficiency and a count/yardage/reception distribution. Those draws
must be coupled to the game environment before pricing QB, rush, receiving, and TD
markets. A thin point estimate is not sufficient.

## Evaluation evidence

Phase 4.1 adds the offline `nfl-walk-forward-v0.1.0` evaluator for immutable v0.2
cutoff frames. It isolates every cutoff role, freezes expanding train/calibration/
test manifests with seven-day embargoes, compares Elo, linear, tree, Phase 1,
Phase 3, market, and model/market benchmarks, and records calibration, interval,
and subgroup evidence. Market columns are excluded from learned model features;
missing markets remain unavailable rather than becoming artificial prices. The
full contract and reproduction command are in
[`docs/nfl-walk-forward-benchmarks.md`](nfl-walk-forward-benchmarks.md).

The committed Phase 4.1 fixture is an implementation test, not performance evidence.
A real timestamp-matched v0.2 artifact set and independent Phase 4.2 model-card
review are still required. The evaluator therefore always reports ineligible,
zero-stake output.

Phase 4.2 adds that independent verifier and a fail-closed readiness card. It
reproduces file and canonical-data hashes, reviews one-to-one identities and frozen
embargoed folds, verifies model features and calibration provenance, and recalculates
the predeclared gates instead of trusting stored booleans. The current card remains
blocked because no real timestamp-matched v0.2 artifact set exists. It loads no
serialized model, spends no provider credits, and cannot authorize staking.

Phase 4.3 adds the missing local evidence assembler. It reads immutable v0.2 feature
snapshots with canonical nflverse identities from Postgres, recomputes their hashes,
joins final scores without reading nflverse schedule lines, and writes a create-once
input for Phase 4.1. The current inventory has no historical v0.2 snapshots, so the
game-environment dependency remains unqualified. The separate dry-run calculator
shows that even the 2024–2025 test-season `t24` featured-odds lower bound exceeds the
current provider balance. A complete 2020–2025 evaluator cohort costs more and also
requires historically timestamped context inputs.

Phase 5.1 adds a separate nflverse-first player opportunity layer. Weekly rosters
provide the player-game candidate set; the players release bridges GSIS and PFR
identities; snap counts and weekly player/kicking statistics provide participation,
primary-role, opportunity-count, and team-volume outcome labels. Ambiguous or
missing identity joins are quarantined. The complete versioned contract is in
[the NFL player opportunity document](nfl-player-opportunity-models.md).

The v0.1 opportunity baseline uses earlier seasons only and reports hierarchical
participation/role probabilities plus nonnegative discrete count distributions for
pass attempts, rush attempts, targets, receptions, field-goal attempts, PAT
attempts, and matching team volumes. It reports availability and error separately
from efficiency and game-environment status. It does not use market prices, infer
routes, price props, load an executable model, or authorize staking.

The hash-pinned 2022–2024 public-data evaluation is recorded in
[the Phase 5.1 readiness card](model-cards/nfl-player-opportunity-v0.1.0-readiness.json).
Its 2023 and 2024 expanding holdouts pass the predeclared opportunity research
checks, but the card keeps Phase 5.2 blocked on the unqualified Phase 4 game
environment, conditional efficiency, and joint simulation.

The defensive Phase 5.1 extension uses weekly defender candidates, unique PFR-to-
GSIS snap identity, and accepted PBP labels to predict participation, primary role,
defensive snaps, and per-snap rates for interceptions, sacks, solo tackles, and
tackles plus assists. Its hash-pinned 2023–2024 expanding holdouts pass the
implementation gates across 41,543 rows. The result is an offline research input,
not a coupled draw or priced prop; see
[the defensive opportunity readiness card](model-cards/nfl-defensive-opportunity-v0.1.0-readiness.json).

The defensive Phase 5.2 extension binds that allowlisted prediction projection to
the existing offensive draws. Defender snaps respond to opponent play exposure,
interceptions conserve opponent thrown interceptions, sacks preserve half credits,
and solo/combined tackles remain bounded by tackle exposure. Its synthetic
implementation invariants pass, but it does not remove the Phase 4 or pricing
blocks; see
[the defensive coupling readiness card](model-cards/nfl-defensive-coupling-v0.1.0-readiness.json).

Phase 5.2 adds a conditional-efficiency hierarchy and deterministic joint player
simulation. It consumes only allowlisted Phase 5.1 prediction fields and explicit
Phase 4 score draws hash-bound to a model card. Simulated pace, margin, and total
condition team volume; player allocations retain exact team attempt, target,
passing/receiving, touchdown, kick, and score identities through visible residual
buckets. The complete contract is in
[the NFL coupled-simulation document](nfl-player-coupled-simulation.md).

The implementation can be exercised with injected synthetic draws, but the current
Phase 4.2 readiness card remains blocked. A real timestamp-matched run therefore
fails closed, no prop family is priced or promoted, and all Phase 5.2 outputs retain
zero stake.

Phase 6.1 adds the prospective operating contract without claiming prospective
evidence. A create-once cohort binds the source commit, feature version, all seven
snapshot roles, markets, and Phase 4/5 readiness-card hashes. Its scheduler planner
coalesces featured markets by kickoff and requires unique provider-event mappings
for event-level props. An expiring human credit authorization and the existing
shared quota/circuit ledger are independent pre-transport gates. Captures,
predictions, and explicit unavailable outcomes are immutable and reject late data;
all predictions remain zero-stake with no wager-placement path.

The active locally frozen 2026 cohort is observation-only because Phase 4 and Phase
5.2 remain unqualified. Its remaining-regular-season featured-market dry run
contains 816 requests with a conservative 2,448-credit ceiling, but it is not
authorized and has
made zero provider requests. See
[the NFL prospective protocol](nfl-prospective-protocol.md).

### Phase 1 smoke evidence

The reproducible 2016–2025 smoke run used:

- training: seasons through 2023, 2,095 games;
- calibration: 2024, 272 games;
- untouched holdout: 2025, 272 games;
- joint residual simulation: 3,000 samples per game for the recorded run.

| Metric | 2024 calibration | 2025 holdout |
|---|---:|---:|
| Margin MAE | 9.904 | 9.875 |
| Margin RMSE | 12.960 | 12.580 |
| Total MAE | 9.803 | 10.678 |
| Total RMSE | 12.723 | 13.407 |
| Moneyline multiclass Brier | 0.417 | 0.431 |
| Moneyline log loss | 0.638 | 0.656 |
| Moneyline home ECE (10 bins) | 0.070 | 0.094 |
| Spread multiclass Brier | 0.532 | 0.514 |
| Total multiclass Brier | 0.523 | 0.531 |

These are predictive diagnostics, not evidence of a betting edge. The schedule's
closing spread and total are labels for diagnostic scoring only and never model
features. There is no ROI claim in this slice because using a final line as if it
were the price observed at the decision cutoff would be an invalid backtest.

The sanitized artifact manifest is stored at
[`docs/model-artifacts/nfl-game-distribution-v0.1.0.json`](model-artifacts/nfl-game-distribution-v0.1.0.json).

A September 11 rerun expanded the local nflverse play-by-play inventory to
2016–2026 and independently repeated 2024 and 2025 as chronological holdouts. The
2025 fold's moneyline home ECE was `0.094`, above the `0.08` research ceiling, so
the additional seasons strengthen the baseline audit but do not qualify Phase 4.
Exact input/output hashes and both fold metrics are recorded in the
[multi-season baseline audit](model-cards/nfl-v0.1-multiseason-baseline-audit.json).

## Reproduction

Run the commands in the README's NFL section. The final training command writes:

- `model.joblib`;
- `metrics.json`;
- `holdout_predictions.csv`;
- `provenance.json` with model and input-table hashes.

Inspect `metrics.promotion` before any downstream use. V0.1 always reports
`eligible: false`, `stake_units: 0`, and its unresolved blockers.

## Phased route to the complete NFL system

The detailed implementation sequence and acceptance gates for phases 2–6 are in
[`docs/nfl-phases-2-6-roadmap.md`](nfl-phases-2-6-roadmap.md).

1. Add scheduled nflverse refresh jobs, schema-drift alerts, provider identity
   mappings, and per-season checksum inventory.
2. Capture open, 72h, 24h, 90m, 30m, 5m, and close odds snapshots for NFL ML,
   spreads, totals, and supported props without using live requests in tests.
3. Add point-in-time QB, practice, injury, inactive, depth-chart, weather, coaching,
   travel, and offensive-line inputs with cutoff audits.
4. Run expanding walk-forward folds and benchmark against Elo-only, market no-vig,
   linear-only, tree-only, and blended challengers. Add calibration bins, ECE,
   prediction-interval coverage, and team/week/line-range subgroups.
5. Build opportunity-first player distributions and couple them to the game
   simulation. Validate every prop family independently.
6. Start prospective 2026 paper tracking at fixed decision cutoffs; measure
   availability, calibration, edge decay, CLV, drawdown, and realized ROI.
7. Propose model/policy promotion in a separate reviewed PR only after sample-size,
   calibration, provenance, and prospective-evidence gates pass.

No phase adds automatic wager placement. Human-reviewed simulated tracking is the
repository boundary.
