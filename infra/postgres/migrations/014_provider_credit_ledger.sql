CREATE TABLE IF NOT EXISTS provider_credit_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider TEXT NOT NULL,
    consumer_id TEXT NOT NULL,
    category TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    markets TEXT[] NOT NULL DEFAULT '{}',
    regions TEXT,
    bookmakers TEXT[] NOT NULL DEFAULT '{}',
    expected_credits INTEGER NOT NULL CHECK (expected_credits > 0),
    reported_last INTEGER,
    reported_used INTEGER,
    reported_remaining INTEGER,
    monthly_limit INTEGER NOT NULL CHECK (monthly_limit > 0),
    daily_limit INTEGER NOT NULL CHECK (daily_limit > 0),
    protected_reserve INTEGER NOT NULL DEFAULT 0 CHECK (protected_reserve >= 0),
    billing_period DATE NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'success', 'error')),
    http_status INTEGER,
    error_code TEXT,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_provider_credit_events_provider_time
    ON provider_credit_events (provider, requested_at DESC);

CREATE INDEX IF NOT EXISTS idx_provider_credit_events_daily
    ON provider_credit_events (provider, consumer_id, requested_at DESC);

CREATE TABLE IF NOT EXISTS provider_credit_circuits (
    provider TEXT NOT NULL,
    billing_period DATE NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('open', 'closed')),
    reason_code TEXT,
    opened_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (provider, billing_period)
);

INSERT INTO provider_credit_events (
    provider, consumer_id, category, endpoint, markets, regions,
    expected_credits, reported_last, reported_used, reported_remaining,
    monthly_limit, daily_limit, protected_reserve, billing_period, status, http_status,
    requested_at, finished_at, metadata
)
SELECT
    'the_odds_api', 'legacy-unattributed', 'migration_seed',
    '/v4/sports/baseball_mlb/odds', ARRAY[]::TEXT[], 'us',
    GREATEST(1, (metrics->'usage'->>'requests_last')::INTEGER),
    (metrics->'usage'->>'requests_last')::INTEGER,
    (metrics->'usage'->>'requests_used')::INTEGER,
    (metrics->'usage'->>'requests_remaining')::INTEGER,
    GREATEST(1,
        (metrics->'usage'->>'requests_used')::INTEGER
        + (metrics->'usage'->>'requests_remaining')::INTEGER
    ),
    12, 12, date_trunc('month', checked_at)::DATE, 'success', 200, checked_at, checked_at,
    '{"seeded_from":"source_health_runs"}'::jsonb
FROM source_health_runs
WHERE id = (
    SELECT id
    FROM source_health_runs
    WHERE source = 'the_odds_api'
      AND metrics->'usage'->>'requests_used' IS NOT NULL
    ORDER BY checked_at DESC
    LIMIT 1
)
AND NOT EXISTS (
    SELECT 1 FROM provider_credit_events WHERE provider = 'the_odds_api'
);
