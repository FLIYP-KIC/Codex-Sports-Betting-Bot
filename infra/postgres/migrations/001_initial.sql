CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS raw_provider_payloads (
    id BIGSERIAL PRIMARY KEY,
    provider TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    params JSONB NOT NULL DEFAULT '{}'::jsonb,
    payload JSONB NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_raw_provider_payloads_provider_fetched
    ON raw_provider_payloads (provider, fetched_at DESC);

CREATE TABLE IF NOT EXISTS teams (
    id BIGSERIAL PRIMARY KEY,
    mlb_team_id INTEGER UNIQUE,
    abbreviation TEXT,
    name TEXT NOT NULL,
    league TEXT,
    division TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS players (
    id BIGSERIAL PRIMARY KEY,
    mlb_player_id INTEGER UNIQUE,
    full_name TEXT NOT NULL,
    primary_position TEXT,
    bat_side TEXT,
    pitch_hand TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS games (
    id BIGSERIAL PRIMARY KEY,
    mlb_game_pk INTEGER UNIQUE,
    game_date DATE NOT NULL,
    start_time TIMESTAMPTZ,
    venue_name TEXT,
    status TEXT NOT NULL,
    home_team_id INTEGER,
    away_team_id INTEGER,
    home_team_name TEXT NOT NULL,
    away_team_name TEXT NOT NULL,
    home_score INTEGER,
    away_score INTEGER,
    probable_home_pitcher_id INTEGER,
    probable_away_pitcher_id INTEGER,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_games_game_date ON games (game_date);
CREATE INDEX IF NOT EXISTS idx_games_status ON games (status);

CREATE TABLE IF NOT EXISTS features_game_daily (
    id BIGSERIAL PRIMARY KEY,
    game_id BIGINT REFERENCES games(id) ON DELETE CASCADE,
    mlb_game_pk INTEGER NOT NULL,
    as_of TIMESTAMPTZ NOT NULL,
    feature_version TEXT NOT NULL,
    features JSONB NOT NULL,
    leakage_safe BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (mlb_game_pk, as_of, feature_version)
);

CREATE INDEX IF NOT EXISTS idx_features_game_daily_as_of
    ON features_game_daily (as_of DESC);

CREATE TABLE IF NOT EXISTS model_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    target TEXT NOT NULL,
    train_start DATE,
    train_end DATE,
    validation_start DATE,
    validation_end DATE,
    holdout_start DATE,
    holdout_end DATE,
    metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    artifact_uri TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS predictions (
    id BIGSERIAL PRIMARY KEY,
    model_run_id UUID REFERENCES model_runs(id) ON DELETE SET NULL,
    mlb_game_pk INTEGER NOT NULL,
    market TEXT NOT NULL,
    selection TEXT NOT NULL,
    probability DOUBLE PRECISION,
    expected_value DOUBLE PRECISION,
    expected_total DOUBLE PRECISION,
    prediction JSONB NOT NULL DEFAULT '{}'::jsonb,
    as_of TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_predictions_game_market
    ON predictions (mlb_game_pk, market, as_of DESC);

CREATE TABLE IF NOT EXISTS backtest_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    model_run_id UUID REFERENCES model_runs(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'running'
);

CREATE TABLE IF NOT EXISTS recommendation_cards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    card_date DATE NOT NULL,
    as_of TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL,
    card JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_recommendation_cards_date
    ON recommendation_cards (card_date DESC, as_of DESC);

CREATE TABLE IF NOT EXISTS automation_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source TEXT NOT NULL,
    task_id TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    request JSONB NOT NULL DEFAULT '{}'::jsonb,
    result JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT
);

CREATE INDEX IF NOT EXISTS idx_automation_runs_task_started
    ON automation_runs (task_id, started_at DESC);

CREATE TABLE IF NOT EXISTS telegram_messages (
    id BIGSERIAL PRIMARY KEY,
    chat_id TEXT NOT NULL,
    message_type TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL,
    telegram_message_id TEXT,
    error TEXT,
    sent_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scrape_sources (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    url TEXT NOT NULL,
    category TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    cadence_cron TEXT,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scrape_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scrape_source_id BIGINT REFERENCES scrape_sources(id) ON DELETE SET NULL,
    url TEXT NOT NULL,
    status TEXT NOT NULL,
    output JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT,
    scraped_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

