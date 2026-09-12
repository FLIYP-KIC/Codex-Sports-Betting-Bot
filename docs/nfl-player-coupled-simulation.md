# NFL conditional efficiency and coupled player simulation

Phase 5.2 adds a local, zero-stake engine that turns Phase 5.1 opportunity
distributions and explicit Phase 4 score draws into coherent player-stat draws. It
does not price props, contact a sportsbook, select recommendations, serialize an
executable model, or enable wagering.

## Delivery and readiness boundary

The implementation contract can be tested with injected synthetic score draws while
the real game-environment dependency remains blocked. A run may be classified as
`real_timestamp_matched` only when its hash-bound Phase 4 model card says the Phase 5
dependency is eligible, identifies real timestamp-matched evidence, verifies artifact
integrity, and records passing statistical gates. The committed Phase 4.2 readiness
card does not meet those conditions.

This separation is deliberate:

- `synthetic_fixture` proves schemas, chronology, determinism, and conservation;
- `real_nflverse_unqualified` may evaluate nflverse efficiency labels while retaining
  the blocked game-environment decision;
- `real_timestamp_matched` fails closed unless a qualifying Phase 4 card is supplied.

No classification can authorize staking. Every row and artifact remains
`zero_stake_shadow` with `stake_units = 0`.

## Inputs

### Phase 5.1 opportunity predictions

The engine consumes the existing player and team holdout prediction frames, not
their realized labels. Both full frames must match the semantic hashes in an
accepted, zero-stake Phase 5.1 readiness card. The engine then selects a strict
allowlist containing canonical event, player, team, opponent, season/week,
training-season boundary, participation/role probabilities, and predicted
opportunity means. Extra outcome columns in a Phase 5.1 artifact are ignored by the
simulation. Training must end before the target season.

### nflverse efficiency history

Local nflverse weekly player and kicking statistics provide conditional efficiency
labels:

- completions, passing yards, passing touchdowns, and interceptions per attempt;
- rushing yards and touchdowns per carry;
- receptions per target and receiving yards/touchdowns per reception;
- field goals and extra points made per attempt.

Team aliases reuse the canonical NFL identity map. Player-week rows that resolve to
more than one team fail closed. Negative weekly yardage is retained as a valid
historical observation; counts must be finite and nonnegative. nflverse remains the
primary statistical source and its schedule lines are never read as prices.

Each target-season prediction uses only rows through its recorded
`training_season_max`. Position/role priors are adjusted by prior team and opponent
results, then player history shrinks toward that contextual prior. Sparse targets
remain unavailable instead of borrowing a different statistic's result.

### Phase 4 game-environment draws

The environment frame contains one row per event and simulation ID with simulated
home/away scores, canonical identities, kickoff, cutoff role, `as_of`, environment
version, explicit `synthetic_fixture` or `real_timestamp_matched` evidence kind, and
the semantic SHA-256 of the reviewed Phase 4 card. It must contain the exact
configured number of contiguous draws per event. Real-labeled draws require the
eligible card, and a real-labeled run cannot consume synthetic draws.

The validator rejects:

- any `as_of` at or after kickoff;
- a fixed-role observation after its 72h, 24h, 90m, 30m, or 5m boundary;
- realized score/label columns or market line/price columns;
- duplicate or missing draws, mismatched teams/opponents, unsupported environment
  versions, changed fields within an event, or a different model-card hash;
- nonzero stakes or any operating mode other than `zero_stake_shadow`.

`open` and `close` remain explicitly pre-kickoff roles. The upstream snapshot layer
owns their immutable role assignment.

## Joint simulation

For each supplied Phase 4 score draw, the engine:

1. derives a bounded pace factor from simulated total points and pass/rush tendency
   adjustments from simulated margin;
2. samples team pass, rush, target, field-goal, and PAT opportunities from the Phase
   5.1 team means;
3. samples participation and allocates opportunities using player opportunity and
   primary-role probabilities;
4. samples catches, interceptions, yardage, kicks, and touchdowns from the
   chronologically fitted efficiency parameters;
5. reconciles quarterback and receiver completions, passing yards, and passing/
   receiving touchdowns;
6. retains explicit `other_*` buckets when the approved Phase 5.1 player surface
   cannot represent a team opportunity or score component.

The residual buckets are not hidden player projections. They keep team totals
coherent when, for example, a quarterback carry is absent from the Phase 5.1
position contract or every modeled player samples inactive.

Every completed run proves these invariants:

- player allocations plus residual buckets equal team attempts and targets;
- targets do not exceed pass attempts, receptions do not exceed targets, and
  completions do not exceed quarterback attempts;
- made kicks do not exceed attempts;
- aggregate passing yards equal aggregate receiving yards;
- aggregate passing touchdowns equal aggregate receiving touchdowns;
- modeled scoring plus explicit other points exactly equals each Phase 4 team score;
- event/player/team draw identities are unique and every stake is zero.

The seed is derived from the version, configured seed, canonical event, simulation
ID, and team. Canonical sorting and input hashes make shuffled input rows reproduce
the same draws.

## Evaluation and artifacts

The scorecard separates:

- upstream opportunity status;
- conditional-efficiency MAE/RMSE using realized opportunities only for after-the-
  fact scoring;
- coupled end-to-end MAE/RMSE, empirical CRPS, mean pinball loss, and 80% interval
  coverage;
- Phase 4 game-environment qualification;
- team-constraint invariants.

Passing the Phase 5.2 research-contract checks is not family promotion. Passing,
rushing, receiving, kicking, touchdown, and defensive families all remain
ineligible until separate Phase 5.3 evaluations review calibration, tails, line
ranges, identity/availability coverage, and sufficient chronological samples.

The create-once output directory contains player draws, team draws, conditional-
efficiency predictions, metrics, input manifest, and provenance. Every file is
hashed. Provenance records zero provider requests, zero paid credits, no sportsbook
prices, no executable model, no nflverse line prices, and no staking.

The committed
[Phase 5.2 readiness record](model-cards/nfl-player-coupled-simulation-v0.1.0-readiness.json)
pins the implementation commit, upstream card hashes, a 500-draw synthetic contract
run, and the real 2022–2024 nflverse efficiency-schema smoke. Its implementation
checks pass, but it explicitly does not accept the unavailable real Phase 4
dependency or any prop family.

## Offline command

```bash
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
```

The command reads local files only. With the currently committed blocked Phase 4
card, `real_nflverse_unqualified` is the strongest truthful classification and the
output remains unavailable for prop pricing.

## Defensive extension

A separately reviewed extension now couples defensive player snaps, interceptions,
sacks, solo tackles, and tackles plus assists to these offensive draws. It preserves
cross-team interception identity, half sacks, snap capacity, tackle bounds, and
explicit residuals without changing this original artifact. The accepted evidence
is synthetic implementation evidence only; see
[the defensive coupling contract](nfl-defensive-coupled-simulation.md).

## Phase 5.3 boundary

Passing, rushing, receiving, kicking, touchdown, and defensive pricing contracts
now exist. All keep real qualification blocked until a qualifying Phase 4 artifact
and exact stored timestamp-matched quotes exist. The next implementation boundary
is the unified Phase 6 prospective readiness ledger; see
[the defensive pricing contract](nfl-defensive-props.md).
