CREATE TABLE IF NOT EXISTS provider_object_usage (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider TEXT NOT NULL,
    consumer_id TEXT NOT NULL,
    category TEXT NOT NULL,
    billing_period DATE NOT NULL,
    expected_objects INTEGER NOT NULL CHECK (expected_objects > 0),
    actual_objects INTEGER CHECK (actual_objects >= 0),
    monthly_object_limit INTEGER NOT NULL CHECK (monthly_object_limit > 0),
    daily_request_limit INTEGER NOT NULL CHECK (daily_request_limit > 0),
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'success', 'error')),
    error_code TEXT,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_provider_object_usage_period
    ON provider_object_usage (provider, billing_period, requested_at DESC);

INSERT INTO data_source_registry (
    source_key, display_name, category, access_method, base_url,
    auth_required, scraping_allowed, notes, controls
)
VALUES (
    'sportsgameodds', 'SportsGameOdds', 'supplemental_main_market_odds',
    'api_key', 'https://api.sportsgameodds.com/v2', true, NULL,
    'Free Amateur tier is a delayed, object-metered MLB shadow odds source.',
    '{
        "free_tier": true,
        "monthly_object_limit": 2500,
        "request_limit_per_minute": 10,
        "update_delay_minutes": 10,
        "complete_pairs_required": true,
        "scoring_role": "shadow_pricing",
        "actionable": false
    }'::jsonb
)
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
