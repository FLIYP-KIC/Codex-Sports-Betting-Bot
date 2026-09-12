# NFL player opportunity models

Phase 5.1 builds an offline, zero-stake player-opportunity research layer from
nflverse release assets. It does not price sportsbook props, load a serialized
model, couple player draws to the Phase 4 game simulation, or place wagers.

## Source contract

The label builder reads local copies of these public nflverse tables:

- schedules for the regular-season game and opponent spine;
- weekly rosters for the player-game candidate set and GSIS identity;
- players for the GSIS-to-PFR bridge;
- weekly player statistics for pass attempts, rush attempts, targets, and
  receptions;
- snap counts for observed participation and primary-role labels;
- weekly kicking statistics for field-goal and extra-point attempts.

Every input frame is schema-validated and hashed. Team aliases reuse the canonical
NFL identity layer. Canonical events use the nfl:nflverse:<game_id> namespace and
canonical players use nfl:player:<gsis_id>. Ambiguous PFR mappings, conflicting
weekly roster rows, source rows without a weekly-roster candidate, and missing
identities are quarantined rather than guessed.

Only regular-season rows are in the v0.1 contract. Bye-week roster snapshots are
not player-game candidates and are skipped. Postseason support is deferred because
nflverse weekly-stat POST labels need an explicit, reviewed mapping to the
schedule's WC, DIV, CON, and SB phases.

The active label is deliberately documented as an observed-participation proxy: a
player is positive when a snap-count, weekly-stat, or kicking-stat row is observed.
It is not an official game-day active-list label. Primary role is defined as at
least 50% of offensive snaps, or corresponding special-teams/kicking evidence for
kickers. A missing snap-count mapping leaves primary role unavailable; it does not
silently become a negative label.

Routes and defensive opportunities remain explicitly unavailable because the
approved original v0.1 offensive sources do not establish those labels at
acceptable quality. The later, separately reviewed
[defensive opportunity extension](nfl-defensive-opportunity-model.md) closes the
historical defensive gap without changing this artifact or supplying official
pregame inactive truth.

## Baseline distributions

The versioned baseline produces:

- hierarchical player/position probabilities for observed participation and
  primary role;
- shrinkage count distributions for QB pass attempts, RB/FB rush attempts and
  targets, WR/TE targets and receptions, and kicker field-goal/PAT attempts;
- team-level pass-attempt, rush-attempt, target, field-goal-attempt, and PAT-attempt
  distributions.

Team play volume is aggregated independently from all valid weekly-stat rows for
the team-game. It is not reconstructed from the narrower position-specific player
targets, so quarterback and receiver carries and trick-play attempts remain in the
team totals.

Count forecasts preserve nonnegative discrete support and report mean, variance,
and 10th/50th/90th percentiles. Player history shrinks to its position distribution;
team history shrinks to the league-wide team distribution. Sparse positions remain
unavailable instead of borrowing another position's result.

This baseline is unconditional on a Phase 4 game environment. Efficiency,
game-environment, and market-pricing errors are not mixed into the opportunity
scorecard.

## Chronological evaluation

Each requested test season is an untouched holdout. Training rows must come from
strictly earlier seasons, and the split manifest records train/test identities,
date boundaries, counts, hashes, and test_outcomes_used_for_fit = false.

The scorecard reports:

- Brier score and log loss for participation and primary-role probabilities;
- MAE, RMSE, pinball loss, 80% interval coverage, availability, mean bias, and zero
  rate for every supported player target;
- the same count metrics for team play volume;
- season, position, and team subgroups;
- test-cohort identity quarantine rate and reason counts.

Predeclared gates cover participation and primary-role Brier scores, prediction
availability, player and team-volume sample sizes, player and team-volume 80%
interval coverage, and identity quarantine rate. They are research diagnostics,
not promotion authorization.

The implementation tests mutate every 2024 opportunity outcome while holding
2022–2023 fixed and require all 2024 predictions to remain equivalent. All tests
use constructed frames or temporary local files and perform no network I/O.

## Offline command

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

The output directory is create-once and contains canonical player/team labels,
quarantines, player/team predictions, metrics, a frozen split manifest, and
provenance with hashes. It records zero stakes, zero paid credits, no sportsbook
prices, and no serialized model.

The committed
[Phase 5.1 readiness record](model-cards/nfl-player-opportunity-v0.1.0-readiness.json)
pins the public nflverse asset hashes, exact implementation commit, immutable
artifact hashes, and expanding 2023/2024 holdout results. The two holdouts contain
28,102 player rows and 1,088 team rows; all predeclared Phase 5.1 research checks
pass. This accepts the opportunity baseline only and does not remove the Phase 5.2
or promotion blockers below.

## Promotion boundary

Passing Phase 5.1's research gates is not a promotion decision. The current Phase
4.2 game-environment card is blocked, player efficiency is not modeled, the joint
simulation is absent, and no prop family has been priced or prospectively tracked.
Phase 5.2 therefore remains blocked until its game-environment dependency is
qualified in a separate reviewed PR.
