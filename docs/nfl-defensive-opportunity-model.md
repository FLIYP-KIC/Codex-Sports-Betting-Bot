# NFL defensive opportunity model

Phase 5.1 now has an offline defensive participation and opportunity baseline for
DB, DL, and LB player-game candidates. It is a zero-stake research input for the
next coupled-simulation change, not a defensive prop model or wagering signal.

## Source and label contract

The candidate spine comes from nflverse weekly rosters. Player IDs are required to
resolve through the nflverse player registry, and PFR snap IDs must map uniquely to
GSIS IDs. Regular-season schedules provide the canonical event and opponent. Only
games present in the supplied play-by-play and snap-count inputs are eligible.

Labels are:

- active: mapped defensive snaps greater than zero;
- primary role: defensive snap share at least 0.50;
- opportunity: defensive snaps and defensive snap share; and
- outcomes: accepted PBP-derived defensive interceptions, sacks, solo tackles, and
  tackles plus assists.

Every rostered defender produces a candidate row, including inactive and zero-stat
games. Ambiguous identities, defender outcomes missing from the roster, and
positive defensive statistics paired with zero mapped defensive snaps are
quarantined. Offensive players making tackles after turnovers are outside this
defender contract and are not mislabeled as identity failures.

## Chronological baseline

Each season holdout is fit only from earlier seasons. The model uses smoothed
player history backed by DB/DL/LB group priors for active probability, primary-role
probability, defensive-snap distributions, defensive-snap share, market-count
distributions, and per-defensive-snap market rates. The per-snap rates and predicted
snap means are explicit coupling keys for Phase 5.2.

Tests mutate test-season snap and market outcomes and require every prediction to
remain unchanged. Artifacts are create-once, hash-manifested, contain no serialized
model, and record zero provider requests, zero paid credits, and zero stake.

## Real 2022–2024 evidence

Two expanding holdouts cover 41,543 defender-game rows in 2023 and 2024. All
predeclared implementation gates pass:

- prediction availability is 100%;
- identity quarantine is 0.55% against a 2% maximum;
- active Brier score is 0.208 against a 0.25 maximum;
- primary-role Brier score is 0.156 against a 0.25 maximum; and
- the nominal 80% defensive-snap interval covers 74.2%, inside the 65–95% gate.

Count errors remain material: defensive snaps have 16.65 MAE, solo tackles 0.99
MAE, and tackles plus assists 1.66 MAE. Rare sack and interception intervals are
conservative. Those diagnostics accept only the historical opportunity input; they
do not establish prop-price calibration.

The exact evidence and artifact hashes are recorded in
[the readiness card](model-cards/nfl-defensive-opportunity-v0.1.0-readiness.json).

## Reproduce locally

```bash
uv run nfl-bot defensive-opportunity-benchmarks \
  --schedules-file data/nflverse/schedules/games.parquet \
  --weekly-rosters-file data/nflverse/weekly_rosters/2022/roster_weekly_2022.parquet \
  --weekly-rosters-file data/nflverse/weekly_rosters/2023/roster_weekly_2023.parquet \
  --weekly-rosters-file data/nflverse/weekly_rosters/2024/roster_weekly_2024.parquet \
  --players-file data/nflverse/players/players.parquet \
  --snap-counts-file data/nflverse/snap_counts/2022/snap_counts_2022.parquet \
  --snap-counts-file data/nflverse/snap_counts/2023/snap_counts_2023.parquet \
  --snap-counts-file data/nflverse/snap_counts/2024/snap_counts_2024.parquet \
  --pbp-file data/nflverse/pbp/2022/play_by_play_2022.parquet \
  --pbp-file data/nflverse/pbp/2023/play_by_play_2023.parquet \
  --pbp-file data/nflverse/pbp/2024/play_by_play_2024.parquet \
  --output-dir data/artifacts/nfl-defensive-opportunity-v0.1.0 \
  --evidence-kind real_nflverse \
  --test-season 2023 \
  --test-season 2024
```

The historical weekly-roster files are not timestamped official inactive reports.
They are suitable for this research candidate spine, but prospective deployment
still needs a cutoff-bound active/inactive source. The separately reviewed Phase
5.2 defensive extension now supplies coupled implementation draws, but real use
remains blocked by Phase 4.2 readiness. Defensive pricing must still be reviewed
independently.
