# NFL walk-forward benchmark contract

## Scope

Phase 4.1 evaluates NFL game distributions at immutable pregame cutoffs. It is an
offline, zero-stake research workflow. It does not fetch nflverse or sportsbook
data, spend provider credits, select bets, serialize executable models, or make a
model eligible for promotion.

The runner consumes a prepared point-in-time evaluation frame. That frame joins
the immutable `nfl-game-pregame-v0.2.0` feature snapshots to final game outcomes
only for scoring. Market inputs must come from `sports_market_quotes`; nflverse
schedule lines remain diagnostic labels and are rejected as prices or features.

## Evaluation-frame contract

There is exactly one row per canonical event, nflverse game ID, and cutoff role.
Canonical and nflverse identities must remain one-to-one. Every row carries:

- season, week, game date, canonical kickoff, home team, and away team;
- exact decision `as_of`, aggregate `source_cutoff`, and baseline, context, and
  market component cutoffs;
- v0.1 baseline and v0.2 integrated feature versions, source-manifest SHA-256, and
  feature SHA-256;
- every v0.1 and v0.2 model feature plus explicit context and market missingness;
- final home margin, total, and one-hot home/away/tie labels used only after the
  prediction is emitted;
- no-vig home moneyline, home-cover, and over probabilities; home spread, total,
  and contributing-book counts from the cutoff-role quote set.

The validator fails closed when required columns drift, hashes are malformed,
component knowledge exceeds `source_cutoff` or `as_of`, a snapshot reaches kickoff,
a fixed-role cutoff is not exact, labels disagree with the result, an event/role is
duplicated, or a market claims another source or role. A provider observation may
precede the exact cutoff; it may never follow it. Missing markets retain Phase 3's
neutral stored values and zero book counts, but their missingness flags make the
market benchmark unavailable and force the model/market blend to use the model.

## Frozen folds and benchmarks

Each cutoff role is evaluated as a separate stream. For test season `Y`:

1. seasons earlier than `Y - 1` form the expanding training set;
2. season `Y - 1` is the calibration set;
3. season `Y` is the untouched test set;
4. a configurable seven-day embargo is enforced between the train/calibration and
   calibration/test date ranges.

The split manifest freezes event IDs, season/date bounds, row counts, cutoff role,
embargo result, and hashes for all three partitions. Test outcomes are never used
to fit a model, choose a blend weight, build the empirical residual distribution,
fit a probability calibrator, or select the model/market weight.

The seven predeclared benchmarks are:

| Benchmark | Inputs and calibration |
| --- | --- |
| `elo_only` | Elo differential and neutral-site flag in a ridge model |
| `linear_only` | All pregame v0.2 model features in a ridge model |
| `tree_only` | All pregame v0.2 model features in a histogram gradient-boosted tree |
| `phase1_blend` | Phase 1 v0.1 features; calibration chooses a linear/tree weight |
| `phase3_context_blend` | Full v0.2 features; calibration chooses a linear/tree weight |
| `market_no_vig` | Stored cutoff-role consensus probabilities only |
| `model_market_blend` | Phase 3 model plus available market; calibration chooses a fixed weight |

Learned models never receive market probabilities, market lines, or book counts as
features. Empirical paired margin/total residuals from calibration produce coherent
discrete score draws, including NFL ties and spread/total pushes. Per-class isotonic
maps are then fitted only on the calibration season and renormalized within each
three-way market. A class falls back to the unmodified probability when its
calibration sample or outcome variation is inadequate.

## Metrics and gates

Every fold and aggregate report includes probability availability, multiclass Brier
score and log loss, moneyline reliability bins and ECE, margin/total MAE and RMSE,
three-quantile pinball loss, and 80% interval coverage. Subgroup reports cover
season, week, home and away team, cutoff, favorite state, spread and total range,
book coverage, QB state, and weather severity, with a minimum-sample flag.

The predeclared statistical gates check minimum test size, moneyline/spread/total
probability availability, aggregate and adequately sampled subgroup moneyline ECE,
and 80% interval coverage. They are diagnostics, not promotion authorization. Phase
4.1 always writes `eligible: false`, `zero_stake_shadow`, and `stake_units: 0`.
Economic evidence is deferred until an exact-price historical cohort can report
availability, edge, line movement, CLV, drawdown, and ROI without substituting an
nflverse closing label. ROI alone can never promote a model.

## Offline reproduction

Prepare the joined frame below an ignored local `data/` path, then run:

```bash
uv run nfl-bot walk-forward-benchmarks \
  --input-file data/nfl/evaluation/pregame-v0.2.csv \
  --output-dir data/artifacts/nfl-walk-forward-v0.1.0 \
  --test-season 2024 \
  --test-season 2025
```

The output directory must not already exist. The command writes:

- `canonical_features.csv`;
- `predictions.csv`;
- `metrics.json`;
- `split_manifest.json`;
- `provenance.json` with file hashes, source commit, zero provider requests, and
  zero paid credits.

Reordering identical input rows reproduces the input, split, and prediction hashes.
The committed synthetic fixtures test the engine and leakage barriers; they are not
real-world performance evidence. A model-card PR must independently review a real,
timestamp-matched artifact set before Phase 5 can treat any game model as a frozen
research dependency.

## Phase 4.2 independent model-card review

The `model-card-review` command reads but never executes a Phase 4.1 model artifact.
It verifies every declared file digest, reproduces the canonical feature, prediction,
and split hashes, validates event identities and embargoes, checks every benchmark's
test rows, prohibits market columns in learned models, audits the calibration
manifest, and recalculates all statistical gates from raw aggregate and subgroup
metrics. A stored pass flag cannot override the recomputed result.

The caller must explicitly classify the evidence as `synthetic_fixture` or
`real_timestamp_matched`; the tool never infers or upgrades that classification. A
synthetic artifact, fewer than two test seasons, or any failed statistical gate
blocks use as the Phase 5 game-environment dependency. Missing exact-price economic
diagnostics are reported separately. Regardless of those results, the model card
always says `do_not_promote`, disables stakes, and records zero provider requests
and credits.

The current committed readiness card is
[`docs/model-cards/nfl-game-distribution-v0.2.0-readiness.json`](model-cards/nfl-game-distribution-v0.2.0-readiness.json).
It deliberately records `not_run_no_real_timestamp_matched_artifact_set`; fixture
tests are not substituted for unavailable historical evidence.

## Phase 4.3 input assembly

The [real-evidence preparation contract](nfl-phase4-real-evidence.md) adds the
local-only bridge from immutable Postgres feature snapshots to this evaluator. It
recomputes stored hashes, verifies the canonical/nflverse join, removes schedule
lines before joining final scores, reports the empty historical inventory, and
provides a zero-I/O historical credit estimate. It does not change these folds or
gates, and Phase 4 remains unqualified until real evidence passes them.
