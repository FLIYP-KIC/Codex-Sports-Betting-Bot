ALTER TABLE paper_bets
    ADD COLUMN IF NOT EXISTS closing_odds INTEGER,
    ADD COLUMN IF NOT EXISTS closing_line DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS closing_book TEXT,
    ADD COLUMN IF NOT EXISTS closed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS clv_implied_delta_pct DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS line_clv DOUBLE PRECISION;

CREATE INDEX IF NOT EXISTS idx_paper_bets_clv
    ON paper_bets (game_date DESC, market, side, clv_implied_delta_pct);

ALTER TABLE weather_snapshots
    ADD COLUMN IF NOT EXISTS forecast_hour_local TEXT,
    ADD COLUMN IF NOT EXISTS temperature_2m_f DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS precipitation_probability DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS precipitation_in DOUBLE PRECISION;

ALTER TABLE game_context_snapshots
    ADD COLUMN IF NOT EXISTS home_catcher_id INTEGER,
    ADD COLUMN IF NOT EXISTS away_catcher_id INTEGER,
    ADD COLUMN IF NOT EXISTS home_catcher_name TEXT,
    ADD COLUMN IF NOT EXISTS away_catcher_name TEXT,
    ADD COLUMN IF NOT EXISTS home_pitchers_used INTEGER,
    ADD COLUMN IF NOT EXISTS away_pitchers_used INTEGER,
    ADD COLUMN IF NOT EXISTS home_bullpen_pitchers_used INTEGER,
    ADD COLUMN IF NOT EXISTS away_bullpen_pitchers_used INTEGER,
    ADD COLUMN IF NOT EXISTS home_bullpen_recent_pitches INTEGER,
    ADD COLUMN IF NOT EXISTS away_bullpen_recent_pitches INTEGER,
    ADD COLUMN IF NOT EXISTS transactions_count INTEGER NOT NULL DEFAULT 0;
