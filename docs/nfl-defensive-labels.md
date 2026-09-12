# NFL defensive prop label source audit

The defensive prop family now has an accepted postgame label source, but it does
not yet have a pregame opportunity model, coupled player draws, or a pricing
contract. This milestone deliberately separates those concerns so reliable
outcomes are established before a simulator is built around them.

## Provider market boundary

The current
[The Odds API NFL player-prop catalog](https://the-odds-api.com/sports-odds-data/betting-markets.html)
lists four base defensive markets:

- `player_defensive_interceptions`;
- `player_sacks`;
- `player_solo_tackles`;
- `player_tackles_assists`.

All four are postgame-derivable from nflverse play-by-play. Full sacks count as
one and each credited half sack counts as 0.5. Solo tackles use the two solo-tackle
attribution fields. Tackles plus assists include solo tackles, the primary tackle
on assisted tackles, and all credited tackle assists.

Special-teams tackle plays are excluded. That boundary is material: including
them creates a systematic overcount relative to nflverse's published defensive
weekly table. Player/team attribution comes from each credited tackle field, while
sacks and interceptions use the defensive team on the play.

## Real 2024 cross-validation

The source audit compares local 2024 nflverse play-by-play with the separate
`player_stats_def_2024.parquet` release for DB, DL, and LB rows. It evaluates only
rows where either source has a nonzero market outcome, so shared zero rows cannot
inflate agreement.

| Market | Nonzero rows | Exact match | MAE | Aggregate relative error |
| --- | ---: | ---: | ---: | ---: |
| Defensive interceptions | 386 | 100.0000% | 0.000000 | 0.000000% |
| Sacks | 1,282 | 100.0000% | 0.000000 | 0.000000% |
| Solo tackles | 7,444 | 99.7582% | 0.002418 | 0.021559% |
| Tackles plus assists | 9,109 | 99.6926% | 0.003074 | 0.017215% |

Every market passes the predeclared source gates: at least 250 comparable nonzero
rows, at least 99.5% exact agreement, MAE no greater than 0.005, and aggregate
relative error no greater than 0.1%. Sacks and interceptions reproduce the
published totals exactly. Small tackle differences remain visible rather than
being rewritten.

The published weekly defensive-stat asset currently ends at the 2024 season. It
is therefore a historical cross-check, not the ongoing source. Current-season
postgame labels come from the already scheduled nflverse play-by-play refresh and
use the same audited attribution rules. No scraper or paid API is needed.

## Offline command

```bash
nfl-bot fetch-nflverse player_stats_def --season 2024 --output-dir data/nflverse

nfl-bot defensive-source-audit \
  --pbp-file data/nflverse/pbp/2024/play_by_play_2024.parquet \
  --published-defensive-stats-file data/nflverse/player_stats_def/2024/player_stats_def_2024.parquet \
  --output-dir data/artifacts/nfl-defensive-source-audit-v0.1.0/real-2024
```

The audit command reads only local files, writes create-once hashes and metrics,
uses zero paid credits, and cannot enable wagering. The one explicit nflverse
release download is public and unauthenticated.

## Remaining defensive path

The chronological defensive opportunity extension now uses defensive snap
participation and these accepted labels; its real 2023–2024 holdouts pass the
predeclared implementation gates. The Phase 5.2 defensive extension also couples
interceptions to opponent pass-interception draws, sacks to opponent pass volume,
and tackle volume to simulated plays and defensive participation. The independently
gated four-market pricing evaluator now exists, but only synthetic implementation
evidence is accepted and no timestamp-matched defensive quote cohort exists.

Until real coupling, calibration, and prospective price evidence exist, defensive
family readiness and promotion remain false. Neither a label audit nor an
opportunity baseline is a betting model.
