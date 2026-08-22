# Buildout Implementation Notes

This repo now contains the first implementation pass for the larger local-first
MLB betting bot plan.

## Implemented

- Local Postgres schema for raw payloads, games, features, model runs,
  predictions, recommendation cards, automation runs, Telegram messages, and
  scrape tracking.
- Python worker API with signed endpoints:
  - `POST /jobs/ingest/mlb`
  - `POST /jobs/backtest`
  - `POST /jobs/score/daily`
  - `GET /cards/latest`
  - `POST /notifications/telegram/test`
- Baseline moneyline/totals model that produces recommendation-only model leans.
- Mart-backed `mart-logistic-ridge` model training from
  `mart_mlb_game_backtest`, with saved artifacts and calibration metrics.
- Expanded mart feature layer with Retrosheet starter pitcher history, lineup
  continuity, park run environment, roof/altitude context, and optional
  Open-Meteo weather columns.
- Daily scoring now auto-loads the latest trained mart model from Postgres and
  falls back to the transparent baseline only when no artifact is available.
- The Odds API integration for MLB `h2h` and `totals`, including best-price
  selection, EV%, fair line, implied probability, and stake suggestions.
- Historical odds ingestion for Kaggle MLB Vegas odds and the Sportsbook Reviews
  Online MLB XLSX archive.
- Closing-line historical EV backtest for moneyline and totals, with run-line
  odds stored but excluded from simulation until a run-margin model exists.
- `mart_mlb_priced_backtest` with hit rate, ROI, unit P/L, EV bucket, market
  split, and PASS diagnostics.
- Priced recommendation cards with direct line labels, current book/odds, EV
  score, model probability, fair line, and play-to price.
- Pregame odds filters that skip already-started games, reject implausible MLB
  prices/totals, and de-duplicate total recommendations to the best available
  book for each side/line.
- Local CLI pipeline via `mlb-bot run-daily` for analysis, card creation, and
  dashboard upload.
- Open-Meteo historical archive weather staging via
  `mlb-bot ingest-open-meteo-game-weather`; no API key is required.
- Historical source registry, source reachability checks, artifact downloads,
  manifest writing, and DuckDB raw CSV materialization for Retrosheet, Chadwick
  GitHub sources, Kaggle datasets, and pybaseball Statcast ranges.
- Local Next.js dashboard under `apps/dashboard`.
- Supabase env/config support for a shared cloud data log used by multiple bots.
- Authenticated Firecrawl client support for a separately managed, version-pinned
  loopback/internal deployment; unsafe upstream bootstrapping is intentionally absent.

## Supabase Shared Log

- Env/config support is enabled for `SUPABASE_URL`, `SUPABASE_KEY`,
  `SUPABASE_LOG_TABLE`, and `SUPABASE_SYNC_ENABLED`.
- `mlb-bot run-daily --sync-supabase` writes a generic log row with `source`,
  `event_type`, `payload`, and `created_at`.
- Run `infra/supabase/bot_data_log.sql` in Supabase SQL editor to create the
  shared log table and anon insert policy for Codex/Claude bot logs.
- Keep `SUPABASE_SYNC_ENABLED=false` until that table exists, or pass
  `--sync-supabase` only when you want a specific run mirrored.

## Not Yet Enabled

- Player props, alternate lines, and SGPs.
- Automatic wager placement. This project is recommendation-only.
- Cloud scheduling. Analysis and selection runs are local for this repo.
- Full 2022-2025 historical closing-line odds. Verified free archives cover
  2016-2021; newer seasons likely need paid historical access or future
  self-collected snapshots.
- Full dashboard design concept pass. The current dashboard is operational and
  intentionally restrained.

## Recommended First Run

```bash
python3 scripts/local_secrets.py init
docker compose --env-file .env -f infra/docker-compose.yml up -d postgres
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
mlb-bot migrate
mlb-bot historical-sources
mlb-bot check-historical-source retrosheet_season_csvs --season 2025
mlb-bot check-historical-source retrosheet_game_logs --season 2016
mlb-bot check-historical-source retrosheet_game_logs --season 2025
mlb-bot check-historical-source kaggle_umpire_scorecards
mlb-bot ingest-historical chadwick_register
mlb-bot ingest-historical kaggle_umpire_scorecards
mlb-bot ingest-historical-range retrosheet_game_logs --start-season 2016 --end-season 2025
mlb-bot stage-retrosheet-game-logs --start-season 2016 --end-season 2025
# Optional full weather backfill; use --max-requests for a smoke test first.
mlb-bot ingest-open-meteo-game-weather --start-season 2016 --end-season 2025
mlb-bot build-backtest-mart --start-season 2016 --end-season 2025
mlb-bot train-mart-model
mlb-bot ingest-historical kaggle_mlb_vegas_odds --record-db
mlb-bot ingest-historical-range sbro_mlb_odds_archive \
  --start-season 2016 \
  --end-season 2021 \
  --no-extract \
  --no-materialize \
  --record-db
mlb-bot build-historical-odds --start-season 2016 --end-season 2025
mlb-bot historical-odds-backtest
mlb-bot run-daily \
  --card-date 2026-06-04 \
  --ingest-start-date 2026-03-01 \
  --ingest-end-date 2026-06-04 \
  --no-odds
pnpm install
pnpm dashboard:dev
```

The sports-betting dashboard defaults to `http://127.0.0.1:3010` to avoid
colliding with other local dashboards on port `3000`.

The latest proven odds-enabled paper run ingested 1,305 MLB schedule rows,
loaded the trained mart artifact, fetched 15 odds events, skipped already-started
games, persisted one recommendation card, and generated 3 priced +EV candidates
without placing a wager.

The latest `0.2.0` historical closing-line backtest covered 2017-2021 priced
recommendations from the free odds archives: 18,220 simulated recommendations,
46.57% hit rate, -505.48 units, and -2.77% ROI at the default threshold. The
feature layer improved validation accuracy, but the default EV threshold is too
loose; retrospective EV >= 40% and EV >= 50% filters were positive in this
sample and should drive the next calibration step.
