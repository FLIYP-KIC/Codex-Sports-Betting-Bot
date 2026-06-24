CREATE TABLE IF NOT EXISTS ev_policy_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    policy_version TEXT NOT NULL UNIQUE,
    source_backtest_run_id UUID REFERENCES backtest_runs(id) ON DELETE SET NULL,
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    thresholds JSONB NOT NULL DEFAULT '{}'::jsonb,
    metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'active',
    active BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_ev_policy_runs_one_active
    ON ev_policy_runs (active)
    WHERE active;

CREATE TABLE IF NOT EXISTS odds_snapshots (
    id BIGSERIAL PRIMARY KEY,
    provider TEXT NOT NULL,
    provider_event_id TEXT NOT NULL,
    game_date DATE,
    commence_time TIMESTAMPTZ,
    home_team TEXT,
    away_team TEXT,
    book TEXT,
    book_key TEXT,
    market TEXT NOT NULL,
    selection TEXT NOT NULL,
    line DOUBLE PRECISION,
    odds INTEGER NOT NULL,
    last_update TIMESTAMPTZ,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_payload_id BIGINT REFERENCES raw_provider_payloads(id) ON DELETE SET NULL,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_odds_snapshots_date_market
    ON odds_snapshots (game_date DESC, market, fetched_at DESC);

CREATE INDEX IF NOT EXISTS idx_odds_snapshots_event
    ON odds_snapshots (provider, provider_event_id, market, selection);

CREATE TABLE IF NOT EXISTS weather_snapshots (
    id BIGSERIAL PRIMARY KEY,
    provider TEXT NOT NULL,
    game_date DATE NOT NULL,
    mlb_game_pk INTEGER,
    venue_name TEXT,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    forecast_for DATE NOT NULL,
    temperature_max_f DOUBLE PRECISION,
    temperature_min_f DOUBLE PRECISION,
    precipitation_probability_max DOUBLE PRECISION,
    wind_speed_10m_mph DOUBLE PRECISION,
    wind_direction_10m DOUBLE PRECISION,
    roof_type TEXT,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_weather_snapshots_game_date
    ON weather_snapshots (game_date DESC, mlb_game_pk, fetched_at DESC);

CREATE TABLE IF NOT EXISTS game_context_snapshots (
    id BIGSERIAL PRIMARY KEY,
    game_date DATE NOT NULL,
    mlb_game_pk INTEGER NOT NULL,
    source TEXT NOT NULL,
    status TEXT,
    probable_home_pitcher_id INTEGER,
    probable_away_pitcher_id INTEGER,
    pitcher_confirmed BOOLEAN NOT NULL DEFAULT false,
    lineup_confirmed BOOLEAN NOT NULL DEFAULT false,
    injury_fresh BOOLEAN NOT NULL DEFAULT false,
    bullpen_risk TEXT NOT NULL DEFAULT 'unknown',
    weather_fresh BOOLEAN,
    context_confidence DOUBLE PRECISION NOT NULL DEFAULT 0,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_game_context_snapshots_game
    ON game_context_snapshots (game_date DESC, mlb_game_pk, fetched_at DESC);

CREATE TABLE IF NOT EXISTS source_health_runs (
    id BIGSERIAL PRIMARY KEY,
    source TEXT NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL,
    freshness_minutes DOUBLE PRECISION,
    metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_source_health_runs_source_checked
    ON source_health_runs (source, checked_at DESC);

CREATE TABLE IF NOT EXISTS data_source_registry (
    id BIGSERIAL PRIMARY KEY,
    source_key TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    category TEXT NOT NULL,
    access_method TEXT NOT NULL,
    base_url TEXT,
    auth_required BOOLEAN NOT NULL DEFAULT false,
    scraping_allowed BOOLEAN,
    robots_reviewed_at TIMESTAMPTZ,
    terms_reviewed_at TIMESTAMPTZ,
    enabled BOOLEAN NOT NULL DEFAULT true,
    notes TEXT,
    controls JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO data_source_registry (
    source_key, display_name, category, access_method, base_url,
    auth_required, scraping_allowed, notes, controls
)
VALUES
    (
        'mlb_stats_api', 'MLB Stats API', 'game_context', 'public_api',
        'https://statsapi.mlb.com/api/v1', false, NULL,
        'Core schedule, game feed, boxscore, linescore, transactions source.',
        '{"rate_limit":"polite_requests","raw_payloads":true}'::jsonb
    ),
    (
        'the_odds_api', 'The Odds API', 'odds', 'api_key',
        'https://api.the-odds-api.com/v4', true, NULL,
        'Current sportsbook odds; free tier can be quota constrained.',
        '{"quota_headers":true,"raw_payloads":true,"freshness_gate_minutes":120}'::jsonb
    ),
    (
        'polymarket_us', 'Polymarket US', 'prediction_market', 'public_api',
        'https://gateway.polymarket.us', false, NULL,
        'Read-only public market reference pricing.',
        '{"raw_payloads":true,"manual_bet_logging_only":true}'::jsonb
    ),
    (
        'open_meteo', 'Open-Meteo', 'weather', 'public_api',
        'https://api.open-meteo.com', false, NULL,
        'Weather forecast and historical weather; no API key required for normal use.',
        '{"attribution_required":true,"raw_payloads":true}'::jsonb
    ),
    (
        'nws_noaa', 'NOAA/NWS API', 'weather_verification', 'public_api',
        'https://api.weather.gov', false, NULL,
        'U.S. weather verification and alerts. Requires identifiable User-Agent.',
        '{"user_agent_required":true,"cache_friendly":true}'::jsonb
    ),
    (
        'scrape_fallback', 'Reviewed Scrape Fallback', 'fallback', 'scrape_after_review',
        NULL, false, false,
        'Disabled placeholder. Only enable a specific source after robots and terms review.',
        '{"requires_terms_review":true,"requires_robots_review":true,"raw_payloads":true}'::jsonb
    )
ON CONFLICT (source_key) DO UPDATE SET
    display_name = EXCLUDED.display_name,
    category = EXCLUDED.category,
    access_method = EXCLUDED.access_method,
    base_url = EXCLUDED.base_url,
    auth_required = EXCLUDED.auth_required,
    notes = EXCLUDED.notes,
    controls = EXCLUDED.controls,
    updated_at = now();
