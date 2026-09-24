# NFLverse current-season refresh

The current-season refresh keeps public NFL outcome and participation labels current
without consuming sportsbook API credits. It downloads checksum-manifested nflverse
release assets, creates immutable run reports, and audits every finalized game for
play-by-play, player-stat, and snap-count completeness.

This pipeline is data collection only. It does not produce picks, price props, place
wagers, or enable staking.

## Source contract

The importer uses the public
[nflverse-data releases](https://github.com/nflverse/nflverse-data/releases):

| Internal dataset | Release tag and filename | Purpose |
| --- | --- | --- |
| `schedules` | `schedules/games.parquet` | Canonical games, kickoffs, teams, and final scores |
| `pbp` | `pbp/play_by_play_<season>.parquet` | Per-game play sequence and final-score verification |
| `player_stats` | `stats_player/stats_player_week_<season>.parquet` | Unified weekly offensive, defensive, and kicking player totals |
| `snap_counts` | `snap_counts/snap_counts_<season>.parquet` | Per-player offensive and defensive participation |

The unified player-stat asset exposes `team`; the historical opportunity pipeline
normalizes that field to its existing internal `recent_team` contract. The legacy
`player_stats/player_stats_<season>.parquet` path is not used.

The overnight role also refreshes weekly rosters, seasonal rosters, injuries, and
depth charts so downstream opportunity inputs advance with the label feeds.

## Scheduled roles

| Role | Default schedule | Catch-up | Public assets |
| --- | --- | --- | --- |
| `postgame` | Kickoff + 270 minutes, coalesced by kickoff | 30 hours | schedules, PBP, player stats, snap counts |
| `overnight` | Daily at 10:00 UTC | 24 hours | all postgame assets plus weekly rosters, rosters, injuries, and depth charts |
| `thursday_correction` | Thursday at 13:00 UTC | 72 hours | schedules, PBP, player stats, snap counts |

Daily and Thursday jobs are planned only from seven days before the first scheduled
game through seven days after the last scheduled game. Each role has a deterministic
run key. Completed keys are saved in
`data/nflverse/current_season/<season>/refresh-state.json`, and immutable reports
are written under `data/nflverse/current_season/<season>/audits/`.

Each refresh also copies the schedule and unified player-stat assets into
content-addressed paths under
`data/nflverse/current_season/<season>/grading_assets/`. The immutable report stores
those paths and hashes. This prevents the next daily download from replacing the
exact result bytes needed to reproduce moneyline and player-prop grading; identical
assets are deduplicated by SHA-256.

## Per-game completeness gates

Only games with final scores in the schedule are audited. Each game must pass all
of the following:

- PBP has at least 50 rows, both scheduled teams, a zero final clock, and a final
  score matching the schedule.
- Player stats have at least 10 identified player rows and both scheduled teams.
  Null-player team aggregate rows are counted and reported separately, but do not
  satisfy the identified-player threshold.
- Snap counts have at least 10 rows, both scheduled teams, and positive aggregate
  offensive and defensive snaps for each team.

An incomplete game is `pending_within_grace` through 36 hours after its estimated
finish, then becomes `incomplete_overdue`. Schema drift, null game identities, and
inconsistent state fail closed instead of producing a passing report.

## Operations

Run a public refresh and completeness audit:

```bash
uv run nfl-bot refresh-current-season-nflverse \
  --season 2026 \
  --role postgame \
  --output-dir data/nflverse
```

Audit the already-downloaded files without network access:

```bash
uv run nfl-bot audit-current-season-nflverse \
  --season 2026 \
  --output-dir data/nflverse
```

Run a single scheduler cycle for inspection:

```bash
NFLVERSE_REFRESH_ENABLED=true uv run nfl-bot current-season-nflverse-scheduler \
  --season 2026 \
  --output-dir data/nflverse \
  --once
```

The Docker service polls every five minutes when explicitly enabled. Transient
network failures are retried by a later poll; data-contract failures stop the
service for investigation.

## September 12, 2026 live validation

The accepted postgame audit downloaded four public nflverse assets and used zero
sportsbook requests, zero paid credits, and zero stake. Both available Week 1
finals passed all three feed gates:

| Game | PBP rows | Player-stat rows | Snap rows | Result |
| --- | ---: | ---: | ---: | --- |
| NE at SEA | 166 | 67 (66 identified, 1 team aggregate) | 93 | Complete |
| SF at LA | 157 | 68 identified | 94 | Complete |

The immutable local report hash is
`331aa04b6bce7f69f7db7ab63f2f6a18d79d85edb0e43e9b14b977788f611b08`.
The local report and downloaded data remain ignored because provider payloads and
runtime data do not belong in Git. The committed
[readiness record](model-cards/nflverse-current-season-v0.1.0-readiness.json)
retains the audit summary and source hashes.
