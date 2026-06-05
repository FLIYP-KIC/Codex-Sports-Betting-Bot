# Historical Data Pipeline

This layer builds the local raw historical data lake used before model training
and backtesting. Raw artifacts land under `data/historical/`, run manifests are
written beside each pull, and CSV artifacts can be materialized into DuckDB at
`MLB_BOT_DUCKDB_PATH`.

## Connected Sources

| Source ID | Provider | Use | Status |
| --- | --- | --- | --- |
| `retrosheet_season_csvs` | Retrosheet | Season-level game, player, team, pitching, fielding, and play-by-play CSVs | URL check passed for 2025 season. |
| `retrosheet_game_logs` | Retrosheet | Lightweight season game logs with 161 fields per game | URL checks passed for 2016 and 2025; 2016-2025 downloaded and materialized. |
| `retrosheet_regular_games` | Retrosheet | Full regular-season historical game set | Connected, but large; use season CSVs first. |
| `chadwick_register` | GitHub | Player/person ID mapping across MLBAM, Retrosheet, Baseball Reference, FanGraphs | Download, extract, and DuckDB materialization passed. |
| `chadwick_retrosheet` | GitHub | Enhanced Retrosheet mirror | Connected for reproducible GitHub snapshots. |
| `chadwick_retrosplits` | GitHub | Retrosheet-derived split data | Connected for fast historical baselines. |
| `kaggle_umpire_scorecards` | Kaggle | Umpire accuracy, run impact, and strike-zone tendencies | Credential check, download, extract, and DuckDB materialization passed. |
| `kaggle_mlb_statcast_snapshot` | Kaggle | Supplemental Statcast snapshot | Credential check and file listing passed. |
| `kaggle_mlb_vegas_odds` | Kaggle | Free historical MLB moneyline, totals, and run-line odds | Credential check, download, and historical odds staging passed. |
| `sbro_mlb_odds_archive` | Sportsbook Reviews Online | Free season XLSX archive with MLB opening/closing odds | URL checks and 2016-2021 downloads passed. |
| `pybaseball_statcast_range` | pybaseball | Primary reproducible Statcast pull by date range | Connector implemented; install project dependencies before pulling. |

## Commands

List all configured connectors:

```bash
mlb-bot historical-sources
```

Check source reachability without downloading:

```bash
mlb-bot check-historical-source chadwick_register
mlb-bot check-historical-source retrosheet_season_csvs --season 2025
mlb-bot check-historical-source retrosheet_game_logs --season 2016
mlb-bot check-historical-source retrosheet_game_logs --season 2025
mlb-bot check-historical-source kaggle_umpire_scorecards
mlb-bot check-historical-source kaggle_mlb_statcast_snapshot
mlb-bot check-historical-source kaggle_mlb_vegas_odds
mlb-bot check-historical-source sbro_mlb_odds_archive --season 2021
```

Ingest source artifacts into `data/historical/` and materialize CSVs into DuckDB:

```bash
mlb-bot ingest-historical chadwick_register
mlb-bot ingest-historical kaggle_umpire_scorecards
mlb-bot ingest-historical retrosheet_season_csvs --season 2025
mlb-bot ingest-historical-range retrosheet_game_logs --start-season 2016 --end-season 2025
mlb-bot ingest-historical kaggle_mlb_vegas_odds --record-db
mlb-bot ingest-historical-range sbro_mlb_odds_archive \
  --start-season 2016 \
  --end-season 2021 \
  --no-extract \
  --no-materialize \
  --record-db
```

Build the normalized Retrosheet game-log staging table:

```bash
mlb-bot stage-retrosheet-game-logs --start-season 2016 --end-season 2025
```

This creates `stg_retrosheet_game_logs` in DuckDB with named columns for all
161 Retrosheet game-log fields plus derived backtest fields:

- `game_date`
- `season`
- `retrosheet_game_key`
- `total_runs`
- `home_win`
- `away_win`
- `home_run_differential`
- `is_extra_innings`
- `is_doubleheader_game`
- `is_day_game`
- `is_night_game`
- `source_file`

Build the model-ready backtest mart:

```bash
mlb-bot build-backtest-mart --start-season 2016 --end-season 2025
```

This creates `mart_mlb_game_backtest` in DuckDB with leakage-safe pregame
features. Same-day games are not treated as prior games, which avoids leaking
doubleheader game-one results into game two.

Current mart feature groups:

- season-to-date games, win rate, runs for/allowed per game, run differential
- last-10 games, win rate, runs for/allowed per game, run differential
- last-30 games, win rate, runs for/allowed per game, run differential
- rest days and rest-day differential
- starting pitcher prior starts, win rate, runs allowed, run support, total
  runs, and starter rest
- lineup continuity versus the team's previous game
- park prior run environment, home win rate, run factor, roof type, and altitude
- optional Open-Meteo weather fields with neutral defaults when weather has not
  been backfilled
- home/away labels for moneyline and actual total runs

Optionally smoke-test or backfill Open-Meteo historical weather before building
the mart:

```bash
mlb-bot ingest-open-meteo-game-weather \
  --start-season 2016 \
  --end-season 2025
```

Open-Meteo does not require an API key for the historical archive endpoint. Use
`--max-requests` for a smoke test. The latest smoke test used a non-production
table:

```bash
mlb-bot ingest-open-meteo-game-weather \
  --start-season 2016 \
  --end-season 2016 \
  --max-requests 1 \
  --table-name stg_open_meteo_game_weather_smoke
```

That created 81 rows from one 2016 park request. The production mart currently
uses neutral weather defaults because full `stg_open_meteo_game_weather`
backfill has not been run.

Train and record the first mart-backed model:

```bash
mlb-bot train-mart-model
```

The latest trained artifact is `mart-logistic-ridge` version `0.2.0`, with a
logistic moneyline model and ridge totals model. It saves `model.joblib`,
`metrics.json`, and `predictions.csv` under `data/artifacts/models/`, and writes
the model run to Postgres when local migrations have been applied.

Build the normalized historical odds stage:

```bash
mlb-bot build-historical-odds --start-season 2016 --end-season 2025
```

This creates:

- `raw_historical_odds_import`
- `stg_mlb_historical_odds`

Current local historical odds staging result:

- 183,642 normalized odds rows.
- Date range: 2016-04-03 through 2021-11-02.
- Source counts:
  - Kaggle MLB Vegas odds: 104,360 rows.
  - Sportsbook Reviews Online archive: 79,282 rows.
- Market counts:
  - Moneyline: 52,518 rows.
  - Totals: 78,608 rows.
  - Run line: 52,516 rows.

Run the historical closing-line EV backtest:

```bash
mlb-bot historical-odds-backtest
```

This creates `mart_mlb_priced_backtest` and writes summary artifacts under
`data/artifacts/backtests/historical_odds_closing_line/<timestamp>/`.

The latest artifact set is:

- `data/artifacts/backtests/historical_odds_closing_line/20260605T170434Z/summary.json`
- `data/artifacts/backtests/historical_odds_closing_line/20260605T170434Z/priced_bets.csv`

The backtest uses prior-season walk-forward predictions, one-unit flat staking,
and closing price as the simulated entry benchmark. It evaluates moneyline and
totals only. Run-line prices are ingested and preserved, but every run-line row
is marked unsupported for simulation until a run-margin model exists.

Pull pitch-level Statcast through pybaseball in bounded date ranges:

```bash
mlb-bot ingest-historical pybaseball_statcast_range \
  --start-date 2025-03-27 \
  --end-date 2025-03-31
```

Record a historical ingestion run in Postgres after migrations are applied:

```bash
mlb-bot ingest-historical chadwick_register --record-db
```

## V1 Backtest Ingestion Order

1. Pull `chadwick_register` first for ID mapping.
2. Pull `retrosheet_game_logs` for 2016-2025 as the first game-level backtest
   label and schedule source.
3. Pull `retrosheet_season_csvs` for 2016-2025 when we need richer team,
   player, pitching, fielding, and play-by-play CSVs.
4. Pull 2026 Retrosheet CSVs once Retrosheet publishes the completed season
   files; until then, use MLB Stats API schedules/results for 2026.
5. Pull `pybaseball_statcast_range` in small chunks for modern pitch and
   batted-ball features.
6. Pull `kaggle_umpire_scorecards` as supplemental totals/run-environment
   context.
7. Pull `kaggle_mlb_vegas_odds` and `sbro_mlb_odds_archive` for the free
   2016-2021 closing-line benchmark.
8. Use `kaggle_mlb_statcast_snapshot` as a secondary snapshot for comparison,
   not as the primary source of truth.

## Backtest Window

The default walk-forward split is now:

- Train: 2016-2023
- Validate: 2024
- Holdout: 2025

Current local staging result:

- `stg_retrosheet_game_logs`
- 22,764 games
- Date range: 2016-04-03 through 2025-09-28
- 10 complete source seasons: 2016-2025
- `mart_mlb_game_backtest`
- 22,764 model-ready rows
- Home win rate: 53.26%
- Average total runs: 9.05

Current `0.2.0` model result:

- Train 2016-2023: 17,905 games, Brier 0.2424, log loss 0.6777,
  moneyline accuracy 0.5751.
- Validate 2024: 2,429 games, Brier 0.2449, log loss 0.6829,
  moneyline accuracy 0.5661.
- Holdout 2025: 2,430 games, Brier 0.2460, log loss 0.6852,
  moneyline accuracy 0.5481.

Compared with `0.1.0`, validation accuracy improved from 54.67% to 56.61% and
holdout accuracy improved from 54.65% to 54.81%.

Current historical closing-line result:

- Default threshold benchmark: 18,220 simulated recommendations, 46.57% hit
  rate, -505.48 units, -2.77% ROI.
- Moneyline: 8,890 bets, 43.09% hit rate, -173.96 units, -1.96% ROI.
- Totals: 9,330 bets, 50.04% hit rate, -331.52 units, -3.55% ROI, with 427
  pushes.
- Retrospective threshold sensitivity: EV >= 40% produced 2,172 bets at +2.27%
  ROI; EV >= 50% produced 980 bets at +9.47% ROI.
- Validation and holdout priced windows are empty because the verified free
  historical odds sources stop at 2021.

Historical odds data gap:

- Free verified odds coverage is usable through 2021.
- Full 2022-2025 closing-line coverage likely requires a paid historical feed,
  such as The Odds API historical access or SportsDataIO odds products, or
  self-collected daily odds snapshots going forward.

Daily cards now use the latest trained mart artifact when available. They should
remain paper-mode until calibration, odds freshness, and live data freshness are
reviewed over a meaningful sample.
