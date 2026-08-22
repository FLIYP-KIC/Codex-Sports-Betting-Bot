CREATE TABLE IF NOT EXISTS provider_entity_mappings (
    id BIGSERIAL PRIMARY KEY,
    provider TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    provider_entity_id TEXT NOT NULL,
    mlb_entity_id TEXT,
    canonical_name TEXT,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0,
    match_status TEXT NOT NULL DEFAULT 'unmatched',
    match_reason TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (provider, entity_type, provider_entity_id)
);

CREATE INDEX IF NOT EXISTS idx_provider_entity_mappings_mlb
    ON provider_entity_mappings (entity_type, mlb_entity_id);

CREATE TABLE IF NOT EXISTS provider_game_observations (
    id BIGSERIAL PRIMARY KEY,
    provider TEXT NOT NULL,
    provider_game_id TEXT NOT NULL,
    game_date DATE NOT NULL,
    start_time TIMESTAMPTZ,
    home_team_id TEXT,
    away_team_id TEXT,
    home_team_name TEXT NOT NULL,
    away_team_name TEXT NOT NULL,
    status TEXT,
    home_score INTEGER,
    away_score INTEGER,
    mlb_game_pk INTEGER REFERENCES games(mlb_game_pk) ON DELETE SET NULL,
    mapping_status TEXT NOT NULL DEFAULT 'unmatched',
    mapping_reason TEXT,
    conflict_flags JSONB NOT NULL DEFAULT '[]'::jsonb,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_payload_id BIGINT REFERENCES raw_provider_payloads(id) ON DELETE SET NULL,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    observation_fingerprint TEXT NOT NULL UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_provider_game_observations_date
    ON provider_game_observations (game_date DESC, provider, fetched_at DESC);

CREATE INDEX IF NOT EXISTS idx_provider_game_observations_mlb
    ON provider_game_observations (mlb_game_pk, fetched_at DESC)
    WHERE mlb_game_pk IS NOT NULL;

CREATE TABLE IF NOT EXISTS supplemental_context_signals (
    id BIGSERIAL PRIMARY KEY,
    game_date DATE,
    mlb_game_pk INTEGER REFERENCES games(mlb_game_pk) ON DELETE SET NULL,
    signal_type TEXT NOT NULL,
    subject TEXT NOT NULL,
    signal_value TEXT,
    provider TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_class TEXT NOT NULL,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0,
    corroboration_count INTEGER NOT NULL DEFAULT 1,
    scoring_eligible BOOLEAN NOT NULL DEFAULT false,
    effective_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    content_hash TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    signal_fingerprint TEXT NOT NULL UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_supplemental_context_active
    ON supplemental_context_signals (game_date DESC, mlb_game_pk, signal_type, fetched_at DESC);

CREATE TABLE IF NOT EXISTS provider_request_usage (
    provider TEXT NOT NULL,
    usage_date DATE NOT NULL,
    category TEXT NOT NULL,
    requests_used INTEGER NOT NULL DEFAULT 0,
    requests_limit INTEGER NOT NULL,
    recovery_reserve INTEGER NOT NULL DEFAULT 0,
    last_requested_at TIMESTAMPTZ,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (provider, usage_date, category)
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sportsdataio_raw_payload_quarantine') THEN
        ALTER TABLE raw_provider_payloads
            ADD CONSTRAINT sportsdataio_raw_payload_quarantine CHECK (
                provider <> 'sportsdataio_trial'
                OR (
                    payload @> '{"non_production":true}'::jsonb
                    AND payload @> '{"contract_test_only":true}'::jsonb
                )
            );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sportsdataio_observation_quarantine') THEN
        ALTER TABLE provider_game_observations
            ADD CONSTRAINT sportsdataio_observation_quarantine
            CHECK (provider <> 'sportsdataio_trial');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sportsdataio_context_quarantine') THEN
        ALTER TABLE supplemental_context_signals
            ADD CONSTRAINT sportsdataio_context_quarantine
            CHECK (provider <> 'sportsdataio_trial');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sportsdataio_odds_quarantine') THEN
        ALTER TABLE odds_snapshots
            ADD CONSTRAINT sportsdataio_odds_quarantine
            CHECK (provider <> 'sportsdataio_trial');
    END IF;
END
$$;

INSERT INTO data_source_registry (
    source_key, display_name, category, access_method, base_url,
    auth_required, scraping_allowed, notes, controls
)
VALUES
    ('balldontlie', 'BALLDONTLIE', 'supplemental_game_data', 'api_key',
     'https://api.balldontlie.io/mlb/v1', true, NULL,
     'Permanent free tier is limited to teams, players, and games.',
     '{"free_tier":true,"rate_limit_per_minute":5,"scoring_role":"corroboration"}'::jsonb),
    ('api_sports', 'API-Sports Baseball', 'supplemental_game_and_odds', 'api_key',
     'https://v1.baseball.api-sports.io', true, NULL,
     'Free tier is limited to 100 requests per UTC day.',
     '{"free_tier":true,"daily_limit":100,"recovery_reserve":20,"scoring_role":"auxiliary"}'::jsonb),
    ('sharpapi', 'SharpAPI', 'supplemental_runline_odds', 'api_key',
     'https://api.sharpapi.io', true, NULL,
     'Free tier supplies 60-second delayed DraftKings and FanDuel odds at 12 requests/minute.',
     '{"free_tier":true,"rate_limit_per_minute":12,"data_delay_seconds":60,"scoring_role":"auxiliary"}'::jsonb),
    ('sportsdataio_trial', 'SportsDataIO Free Trial', 'contract_test', 'api_key',
     'https://api.sportsdata.io/v3/mlb', true, NULL,
     'Free-trial values are scrambled and quarantined from scoring.',
     '{"non_production":true,"contract_test_only":true,"scoring_role":"forbidden"}'::jsonb),
    ('firecrawl_context', 'Firecrawl Supplemental Context', 'supplemental_context', 'self_hosted',
     NULL, false, true,
     'Allowlisted public MLB and established media sources only.',
     '{"allowlist_required":true,"corroboration_required":true,"primary_crawler":true}'::jsonb),
    ('crawl4ai_context', 'Crawl4AI Supplemental Context', 'supplemental_context', 'self_hosted',
     'http://crawl4ai:11235', true, true,
     'JavaScript-rendering fallback after Firecrawl failure.',
     '{"allowlist_required":true,"corroboration_required":true,"fallback_only":true}'::jsonb)
ON CONFLICT (source_key) DO UPDATE SET
    display_name = EXCLUDED.display_name,
    category = EXCLUDED.category,
    access_method = EXCLUDED.access_method,
    base_url = EXCLUDED.base_url,
    auth_required = EXCLUDED.auth_required,
    scraping_allowed = EXCLUDED.scraping_allowed,
    notes = EXCLUDED.notes,
    controls = EXCLUDED.controls,
    updated_at = now();
