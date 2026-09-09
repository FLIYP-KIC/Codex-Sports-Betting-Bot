# NFL Phase 4 real-evidence preparation

Phase 4.3 closes the offline gap between immutable Postgres feature snapshots and
the Phase 4.1 walk-forward evaluator. It does not acquire sportsbook data, relax a
statistical gate, or mark the game model ready.

## Evidence path

The `assemble-phase4-evidence` command reads stored
`nfl-game-pregame-v0.2.0` snapshots joined to canonical nflverse events, then joins
only nflverse schedule identity and final-score fields. It deliberately never reads
the schedule spread or total columns. Before writing a create-once local artifact,
the assembler:

- recomputes the feature and source-manifest SHA-256 values;
- requires the canonical event, nflverse game, season, week, date, home team, away
  team, and kickoff identities to agree;
- requires available market features to retain The Odds API quote provenance;
- flattens the stored model features and explicit missingness flags;
- derives margin, total, and moneyline labels only from final scores;
- reuses the full Phase 4.1 cutoff, schema, finite-value, and leakage validator;
- records zero provider requests, zero paid credits, zero stake, and a canonical
  input hash.

```bash
nfl-bot phase4-evidence-status --start-season 2020 --end-season 2025

nfl-bot assemble-phase4-evidence \
  --schedules-file data/nflverse/schedules/games.parquet \
  --output-dir data/nfl/evaluation/phase4-real-v0.1.0 \
  --start-season 2020 \
  --end-season 2025
```

The output `pregame-v0.2.csv` can be passed directly to
`walk-forward-benchmarks`. The adjacent manifest pins its file and canonical frame
hashes. Both commands are local-only.

## Schedule and migration readiness

Current nflverse schedules contain 259 legacy 1999 rows without announced kickoff
times. Identity sync now skips those unschedulable rows and reports the count instead
of aborting the full import. Unknown teams, malformed nonblank times, and schema
drift still fail closed.

Migration 017 now upgrades an early Phase 2 quarantine table that predates
`requested_snapshot_at`. Existing quarantine rows retain their provider observation
time as an explicitly annotated backfill before the current non-null constraint is
enforced. Applying all migrations twice is supported.

## September 9, 2026 preflight

The local, ignored operational refresh used public nflverse assets only:

| Item | Result |
| --- | ---: |
| Schedule SHA-256 | `eb8e74db8cb55c675731627cd7bf8c45d6c11b9b2f3a90ae5eb2383ccebe0210` |
| 2025 play-by-play SHA-256 | `c6ecedd6d678cc37ed316b23ef84ee1ec6abb69c514bb11868a7ebd5a367df29` |
| Player identity SHA-256 | `f502cf01ecba4e2cedff0b598ce9dde6c64823b4c8946efdc551a619d26eba06` |
| Canonical scheduled events | 7,289 |
| Rows skipped without kickoff | 259 |
| Canonical players | 24,826 |
| Name aliases | 30,577 |
| Ambiguous player aliases | 1,302 |
| 2024/2025 stored v0.2 snapshots | 0 |
| Provider requests / paid credits | 0 / 0 |

The current schedule includes New England at Seattle on September 9 with canonical
kickoff `2026-09-10T00:20:00Z`. The canonical event exists, but it has no stored
quote or feature snapshot yet.

## Historical cost boundary

The provider documents historical odds at ten credits per region per market
returned. The two untouched 2024 and 2025 test seasons contain 544 regular-season
games across 251 distinct kickoff timestamps. Their featured-market cost is only a
lower bound: the frozen evaluator also needs 2023 calibration rows and enough
earlier training rows. The current minimum 2020--2025 evaluator cohort contains
1,615 schedulable regular-season games across 717 kickoff timestamps. With one US
region and the three featured markets:

| Coverage | Estimated credits | Provider calls made |
| --- | ---: | ---: |
| 2024--2025 test-season `t24` lower bound | 7,530 | 0 |
| 2020--2025 evaluator `t24` floor | 21,510 | 0 |
| 2020--2025 evaluator, all seven roles | 150,570 | 0 |
| 2020--2025 event-specific all-role worst case | 339,150 | 0 |

Use the local calculator to change the proposed cohort. It never loads credentials
or contacts the provider:

```bash
nfl-bot historical-odds-credit-estimate \
  --event-count 1615 \
  --kickoff-clusters 717 \
  --snapshot-role t24
```

The locally reported balance of 491 credits cannot fund even the test-season lower
bound, much less the full evaluator cohort. Odds alone are also insufficient: every
row still needs point-in-time v0.2 baseline and context inputs. Phase 4 therefore
remains blocked unless a sufficiently funded/licensed timestamped odds and context
archive is supplied, or the project explicitly chooses a slower prospective evidence
cohort. Reducing the two-season gate would be a material policy change and is not
part of this PR.

## Immediate safe next step

After an explicit hard credit cap is approved, capture current featured markets in
one US region to start the prospective cohort. The expected cost of one sport-level
`h2h,spreads,totals` request is three credits. Props must have a separate explicit
market list and budget. Every capture remains pre-kickoff, immutable, and zero-stake.
