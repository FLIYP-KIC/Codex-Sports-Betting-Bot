# Project Status

Last updated: 2026-06-09

## Current Work

- The pitcher/lineup/park/weather feature expansion is implemented.
- The daily preview, paper-bet ledger, and default Telegram daily-card posting
  layer is implemented.
- The EV paper-gate, odds/weather/game-context freshness snapshots, source-health
  audit, and run-line diagnostics layer is implemented.

## Current State

- Local Postgres, dashboard, Telegram config, Supabase config, and baseline MLB
  model scaffold exist.
- Daily cards can now upgrade from model leans to priced +EV candidates when odds
  are available.
- Historical source connectors now exist for Retrosheet season CSVs,
  Retrosheet game logs, Chadwick GitHub sources, Kaggle Statcast/umpire
  datasets, and pybaseball Statcast ranges.
- The requested 2016-2025 Retrosheet game-log backtest window has been
  ingested locally: 10 ZIPs downloaded, 10 `.txt` files extracted, and 10 raw
  DuckDB game-log tables created.
- `stg_retrosheet_game_logs` now exists in DuckDB with 22,764 staged games,
  named Retrosheet fields, and derived labels for moneyline and totals
  backtesting.
- `mart_mlb_game_backtest` now exists in DuckDB with 22,764 model-ready rows
  and leakage-safe team form, starter pitcher history, lineup continuity, park
  run environment, roof/altitude context, optional weather, moneyline label, and
  totals label features.
- The latest mart-backed model has been trained from `mart_mlb_game_backtest`
  and recorded in Postgres as `mart-logistic-ridge` version `0.2.0`.
- Saved latest model artifacts exist under
  `data/artifacts/models/mart-logistic-ridge/20260605T170148Z/`:
  `model.joblib`, `metrics.json`, and `predictions.csv`.
- Latest trained-model metrics:
  - Train 2016-2023: 17,905 games, Brier 0.2424, log loss 0.6777,
    moneyline accuracy 0.5751.
  - Validation 2024: 2,429 games, Brier 0.2449, log loss 0.6829,
    moneyline accuracy 0.5661.
  - Holdout 2025: 2,430 games, Brier 0.2460, log loss 0.6852,
    moneyline accuracy 0.5481.
- Model comparison note: validation accuracy improved from 54.67% to 56.61%;
  holdout accuracy improved slightly from 54.65% to 54.81%.
- `run-daily` now auto-loads the latest trained mart model from Postgres when
  an artifact is present, and falls back to the transparent baseline model when
  no trained artifact exists.
- `calibrate-ev-policy` created active policy `0.2.0-calibrated-paper-gate`
  from the latest historical odds backtest: moneyline tracked threshold 30% EV,
  totals tracked threshold 40% EV, and watchlist threshold 1.5% for both.
- Daily cards now label recommendations as `tracked`, `watchlist`, or
  `do-not-bet`; the June 9 fresh run produced 1 tracked pick and 2 watchlist
  picks, with no Telegram post sent.
- Migration `006_data_freshness_calibration.sql` adds EV policies, odds
  snapshots, weather snapshots, game-context snapshots, source-health runs, and
  a governed data source registry.
- The June 9 source-health audit is fresh for The Odds API, Open-Meteo,
  MLB Stats API game context, and Polymarket US. The Odds API snapshot wrote
  360 line rows across 10 events and 9 books, with 316 requests remaining.
- June 9 Open-Meteo forecast ingestion wrote 14 weather snapshots from 15 games;
  3 outdoor games had rain-risk flags. June 9 schedule-only game context wrote
  15 snapshots with all probable pitchers present.
- `backtest-runline` now records runline coverage diagnostics while keeping
  runlines disabled from cards until a run-margin model exists.
- Odds-enabled cards now use direct betting-line labels, current book price,
  EV score, model probability, fair line, and play-to price. Example format:
  `Boston Red Sox ML -105`, `Over 8.5 runs -110`, with book and EV attached.
- Historical odds connectors now exist for Kaggle
  `christophertreasure/major-league-baseball-vegas-data` and the Sportsbook
  Reviews Online MLB XLSX archive.
- `stg_mlb_historical_odds` now exists in DuckDB with 183,642 normalized odds
  rows covering 2016-2021 from the free verified sources:
  - Kaggle MLB Vegas odds: 104,360 rows.
  - Sportsbook Reviews Online archive: 79,282 rows.
  - Markets staged: 52,518 moneyline rows, 78,608 totals rows, and 52,516 run
    line rows.
- `mart_mlb_priced_backtest` now exists in DuckDB. It joins walk-forward model
  predictions, game outcomes, and closing prices for historical moneyline and
  totals evaluation. Run line prices are stored but not simulated until a
  run-margin model exists.
- The historical closing-line EV backtest has been recorded in Postgres as
  `historical_odds_closing_line`.
- Latest closing-line backtest result for model feature set `0.2.0`:
  - Default threshold benchmark: 18,220 simulated recommendations, 46.57% hit
    rate, -505.48 units, -2.77% ROI.
  - Moneyline: 8,890 bets, 43.09% hit rate, -173.96 units, -1.96% ROI.
  - Totals: 9,330 bets, 50.04% hit rate, -331.52 units, -3.55% ROI, with 427
    pushes.
  - Retrospective threshold sensitivity: EV >= 40% produced 2,172 bets at
    +2.27% ROI; EV >= 50% produced 980 bets at +9.47% ROI.
  - Interpretation: the new features improved classification accuracy, but the
    default EV threshold is too loose. We should tune/calibrate selection before
    scheduling automated picks.
- Historical odds artifacts are saved under
  `data/artifacts/backtests/historical_odds_closing_line/20260605T170434Z/`:
  `summary.json` and `priced_bets.csv`.
- Open-Meteo historical weather archive support exists with no API key required.
  A smoke fetch created `stg_open_meteo_game_weather_smoke` with 81 rows for one
  2016 park request. The production mart currently used neutral weather defaults
  because the full `stg_open_meteo_game_weather` backfill has not been run.
- Historical odds data gap: the verified free sources cover MLB closing odds
  through 2021. Full 2022-2025 closing-line coverage still needs paid
  historical odds access or future self-collected daily snapshots.
- The pricing layer now skips already-started games, filters implausible MLB
  moneyline prices and totals, and de-duplicates totals by side/line so only the
  best book price is surfaced.
- A paper-mode daily smoke run for 2026-06-04 succeeded with `--no-odds`:
  1,305 MLB schedule rows ingested, 1 card persisted, 4 model leans generated,
  and predictions attached to the trained model run.
- An odds-enabled paper run for 2026-06-04 succeeded: 15 odds events fetched,
  5 pregame events matched after live-game filtering, 3 priced +EV candidates
  persisted, and no wager was placed.
- `preview-daily` now fetches the live MLB schedule and optional odds without
  writing raw provider payloads, recommendation cards, predictions, or paper
  bets. It still reads prior local games for model feature context.
- `paper_bets` now exists in local Postgres. `run-daily` inserts passing priced
  recommendations idempotently, and `settle-paper-bets --date YYYY-MM-DD`
  refreshes final scores and settles open paper bets as win/loss/push/void with
  unit P/L.
- Daily cards now include paper-tracking metadata and Telegram card text shows
  eligible/new tracked paper bets plus stake context for each recommendation.
- `run-daily` now posts to Telegram by default when Telegram env vars are
  configured; use `--no-send-telegram` for local-only runs. The local worker
  `/jobs/score/daily` follows the same default unless payload
  `send_telegram=false`.
- A read-only June 5, 2026 odds preview succeeded: 15 games found, 14 eligible,
  1 final excluded, 1,292 context games read, 28 odds events fetched, 14 events
  matched, and 3 priced +EV candidates found. Preview did not update the latest
  dashboard card and paper-bet count remained 0.
- A persisted June 5, 2026 run succeeded after enabling default posting:
  15 games ingested, 28 odds events fetched, latest card `PRICED_EV`, 3 paper
  bets inserted, and Telegram message id `2` recorded as sent.
- The latest dashboard inspection shows `CONNECTED`, 2 model runs, 5 automation
  runs, 51 stored predictions, 3 paper bets, 1 Telegram message, the latest
  2026-06-05 `PRICED_EV` card, model `0.2.0`, default ROI/high-EV threshold ROI
  diagnostics, and the paper-bet ledger panel.
- Latest dashboard verification screenshot:
  `/tmp/codex-sports-betting-bot/dashboard-model-0-2-thresholds.png`.
- GitHub and Kaggle historical ingestion were smoke-tested locally:
  `chadwick_register` and `kaggle_umpire_scorecards` both downloaded,
  extracted, wrote manifests, and materialized raw DuckDB tables.
- The sports-betting dashboard should be opened at `http://127.0.0.1:3010`.
- The dashboard now loads the repo-root `.env` from the Next.js server process.
- The dashboard route is forced dynamic so production builds read current DB
  state instead of freezing a stale build-time snapshot.
- If the dashboard is reachable but shows `ERROR`, the most likely local blocker
  is stopped or unmigrated Postgres; start Docker Desktop, then run
  `docker compose --env-file .env -f infra/docker-compose.yml up -d postgres`
  and `PYTHONPATH=src python3 -m mlb_betting_bot.cli migrate`.
- Local Postgres is currently running and migrated in this session.
- `run-daily` fetches The Odds API `h2h` and `totals` markets by default when
  `THE_ODDS_API_KEY` is configured; use `--no-odds` for model-only cards.
- Use `preview-daily --card-date YYYY-MM-DD --use-odds` for read-only slate
  checks that consume odds quota but avoid dashboard writes.
- Daily card posting is automatic for configured Telegram; if a card does not
  appear, check the dashboard Telegram Messages panel and `telegram_messages`
  table for sent/failed records.
- Recommendation: next run the full Open-Meteo historical backfill into the mart,
  then compare weather-on/off backtests before enabling weather-sensitive stake
  sizing or totals filtering.
- Latest validation: 71 Python tests passed, Python compile passed, Ruff passed,
  dashboard typecheck/build passed, migrations applied, and Browser QA verified
  `/`, `/model-audit`, `/market-review`, and `/cards/2026-06-09` at
  `http://127.0.0.1:3010`.
