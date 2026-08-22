CREATE TABLE IF NOT EXISTS paper_bets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dedupe_key TEXT NOT NULL UNIQUE,
    recommendation_card_id UUID REFERENCES recommendation_cards(id) ON DELETE SET NULL,
    model_run_id UUID REFERENCES model_runs(id) ON DELETE SET NULL,
    game_date DATE NOT NULL,
    mlb_game_pk INTEGER NOT NULL,
    commence_time TIMESTAMPTZ,
    home_team TEXT NOT NULL,
    away_team TEXT NOT NULL,
    market TEXT NOT NULL,
    selection TEXT NOT NULL,
    display_line TEXT NOT NULL,
    side TEXT,
    book TEXT,
    book_key TEXT,
    odds INTEGER NOT NULL,
    line DOUBLE PRECISION,
    model_probability DOUBLE PRECISION,
    implied_probability DOUBLE PRECISION,
    fair_line INTEGER,
    play_to_odds INTEGER,
    ev_pct DOUBLE PRECISION,
    threshold_pct DOUBLE PRECISION,
    stake DOUBLE PRECISION NOT NULL DEFAULT 0,
    stake_units DOUBLE PRECISION NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'open',
    result TEXT,
    actual_home_score INTEGER,
    actual_away_score INTEGER,
    actual_total_runs DOUBLE PRECISION,
    profit_units DOUBLE PRECISION NOT NULL DEFAULT 0,
    recommendation JSONB NOT NULL DEFAULT '{}'::jsonb,
    settled_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_paper_bets_date_status
    ON paper_bets (game_date DESC, status);

CREATE INDEX IF NOT EXISTS idx_paper_bets_game
    ON paper_bets (mlb_game_pk, market);
