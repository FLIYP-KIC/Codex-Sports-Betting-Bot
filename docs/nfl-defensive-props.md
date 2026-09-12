# NFL Phase 5.3 defensive props

Phase 5.3 now has a sixth independently gated pricing family. The evaluator turns
immutable defensive coupled draws into prices for the four base defensive markets
registered by the provider contract:

- defensive interceptions;
- sacks;
- solo tackles; and
- tackles plus assists.

This is an offline, zero-stake research surface. It reads local files, makes no
provider request, emits no recommendation or stake, and cannot place a wager.

## Dependency and integrity boundary

The evaluator requires the accepted defensive coupling readiness record and checks
the exact allowlisted draw projection against the hash in that record. Event,
player, team, opponent, cutoff, model, and Phase 4 card identities must remain
constant across simulations. Simulation IDs must be contiguous and every player
must appear in every event draw.

Real timestamp-matched mode is rejected until the coupling record contains all of:

- an eligible Phase 4 game-environment dependency;
- accepted real timestamp-matched coupling evidence; and
- verified artifact integrity.

The current record intentionally lacks those approvals. Synthetic implementation
evidence can therefore prove the pricing mechanics without claiming that the
defensive family is statistically qualified.

## Defensive-stat semantics

Interceptions, solo tackles, and tackles plus assists are nonnegative integer
counts. Sacks support nonnegative half-unit increments. Solo tackles may not exceed
tackles plus assists. An inactive simulated defender must have zero snaps and zero
production.

For each exact event/player/book/market/line/cutoff pair, draw mass is split into
strict over, strict under, and exact push probabilities. Fair American prices are
conditional on action when push mass exists; expected value retains push mass.
That preserves integer-line pushes and half-sack pushes instead of smoothing them
away.

Incomplete two-way quotes and missing player draws remain explicit unavailable
rows. Quotes must carry canonical player IDs, exact pre-kickoff knowledge times,
raw-record hashes, and matching provider/canonical market keys. Real rows must be
stored The Odds API records. nflverse schedule lines are never treated as prices.

## Independent family gates

Each of the four markets has separate CRPS, pinball, MAE, RMSE, 80% interval,
tail, offered-line Brier/ECE, identity coverage, sample-size, and low/standard/high
line-range checks. Defaults require 200 matched outcomes, 20 players, 200 priced
quotes, 98% identity coverage, ECE at most 0.08, interval coverage from 0.72 to
0.88, and maximum tail error at most 0.08 for every market.

Those are evidence gates, not wagering rules. Even a future passing result only
makes the family eligible for zero-stake prospective review. Phase 6 evidence and a
separate reviewed policy decision would still be required.

## Offline command

```bash
nfl-bot defensive-prop-evaluation \
  --defensive-player-draws-file data/artifacts/nfl-defensive-coupling-v0.1.0/defensive_player_draws.csv \
  --market-quotes-file data/artifacts/nfl-defensive-props-v0.1.0/market_quotes.csv \
  --outcomes-file data/artifacts/nfl-defensive-props-v0.1.0/outcomes.parquet \
  --defensive-coupling-readiness-card-file docs/model-cards/nfl-defensive-coupling-v0.1.0-readiness.json \
  --output-dir data/artifacts/nfl-defensive-props-v0.1.0/evaluation \
  --evidence-kind real_nflverse_unqualified
```

The output directory is create-once and contains defensive prices, metrics, an
input manifest, and provenance hashes. The command makes zero provider requests
and uses zero paid credits.

## Prospective boundary

No existing Week 1 provider cohort included defensive props. Any live defensive
capture needs a new exact event/market/role manifest and explicit credit cap. Prior
featured or passing authorization is not broadened. Phase 6 should now unify the
six family readiness records and create the prospective evidence ledger while
leaving paid transport disabled until such a bounded authorization exists.
