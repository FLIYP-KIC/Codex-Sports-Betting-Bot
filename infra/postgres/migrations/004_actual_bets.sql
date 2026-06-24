CREATE TABLE IF NOT EXISTS actual_bets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dedupe_key TEXT NOT NULL UNIQUE,
    source_type TEXT NOT NULL DEFAULT 'manual',
    source_card_id UUID REFERENCES recommendation_cards(id) ON DELETE SET NULL,
    source_paper_bet_id UUID REFERENCES paper_bets(id) ON DELETE SET NULL,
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
    entry_odds INTEGER NOT NULL,
    entry_line DOUBLE PRECISION,
    model_probability DOUBLE PRECISION,
    implied_probability DOUBLE PRECISION,
    fair_line INTEGER,
    play_to_odds INTEGER,
    ev_pct DOUBLE PRECISION,
    threshold_pct DOUBLE PRECISION,
    stake DOUBLE PRECISION NOT NULL DEFAULT 15,
    stake_units DOUBLE PRECISION NOT NULL DEFAULT 1,
    closing_odds INTEGER,
    closing_line DOUBLE PRECISION,
    closing_book TEXT,
    closed_at TIMESTAMPTZ,
    clv_implied_delta_pct DOUBLE PRECISION,
    line_clv DOUBLE PRECISION,
    status TEXT NOT NULL DEFAULT 'open',
    result TEXT,
    actual_home_score INTEGER,
    actual_away_score INTEGER,
    actual_total_runs DOUBLE PRECISION,
    profit_units DOUBLE PRECISION NOT NULL DEFAULT 0,
    profit_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    notes TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    settled_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_actual_bets_date_status
    ON actual_bets (game_date DESC, status);

CREATE INDEX IF NOT EXISTS idx_actual_bets_game
    ON actual_bets (mlb_game_pk, market);

CREATE INDEX IF NOT EXISTS idx_actual_bets_source_card
    ON actual_bets (source_card_id);

CREATE TABLE IF NOT EXISTS actual_bet_events (
    id BIGSERIAL PRIMARY KEY,
    actual_bet_id UUID NOT NULL REFERENCES actual_bets(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_actual_bet_events_bet_created
    ON actual_bet_events (actual_bet_id, created_at DESC);
