-- Additive cross-sport foundation. Existing MLB tables remain authoritative until
-- their callers are migrated to these sport-neutral contracts.

ALTER TABLE model_runs
    ADD COLUMN IF NOT EXISTS sport_key TEXT NOT NULL DEFAULT 'mlb';

ALTER TABLE recommendation_cards
    ADD COLUMN IF NOT EXISTS sport_key TEXT NOT NULL DEFAULT 'mlb';

CREATE INDEX IF NOT EXISTS idx_model_runs_sport_created
    ON model_runs (sport_key, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_recommendation_cards_sport_date
    ON recommendation_cards (sport_key, card_date DESC, as_of DESC);

CREATE TABLE IF NOT EXISTS canonical_sports_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sport_key TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_event_id TEXT NOT NULL,
    season INTEGER,
    season_phase TEXT,
    week INTEGER,
    event_date DATE NOT NULL,
    scheduled_start TIMESTAMPTZ,
    home_participant_key TEXT NOT NULL,
    away_participant_key TEXT NOT NULL,
    venue_key TEXT,
    neutral_site BOOLEAN NOT NULL DEFAULT false,
    status TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (home_participant_key <> away_participant_key),
    UNIQUE (sport_key, provider, provider_event_id)
);

CREATE INDEX IF NOT EXISTS idx_canonical_sports_events_sport_date
    ON canonical_sports_events (sport_key, event_date, scheduled_start);

CREATE TABLE IF NOT EXISTS canonical_sports_participants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sport_key TEXT NOT NULL,
    participant_type TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    display_name TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (sport_key, participant_type, canonical_key)
);

CREATE TABLE IF NOT EXISTS sports_provider_identity_mappings (
    id BIGSERIAL PRIMARY KEY,
    sport_key TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    mapping_status TEXT NOT NULL DEFAULT 'matched',
    valid_from TIMESTAMPTZ,
    valid_to TIMESTAMPTZ,
    evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
    UNIQUE (sport_key, entity_type, provider, provider_id, canonical_key)
);

CREATE INDEX IF NOT EXISTS idx_sports_identity_canonical
    ON sports_provider_identity_mappings (sport_key, entity_type, canonical_key);

CREATE TABLE IF NOT EXISTS sports_availability_snapshots (
    id BIGSERIAL PRIMARY KEY,
    sport_key TEXT NOT NULL,
    canonical_event_id UUID REFERENCES canonical_sports_events(id) ON DELETE CASCADE,
    participant_key TEXT NOT NULL,
    team_key TEXT,
    provider TEXT NOT NULL,
    roster_status TEXT,
    practice_status TEXT,
    game_status TEXT,
    active_probability DOUBLE PRECISION,
    observed_at TIMESTAMPTZ NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_provider_payload_id BIGINT REFERENCES raw_provider_payloads(id) ON DELETE SET NULL,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    CHECK (active_probability IS NULL
           OR active_probability BETWEEN 0::DOUBLE PRECISION AND 1::DOUBLE PRECISION)
);

CREATE INDEX IF NOT EXISTS idx_sports_availability_event_observed
    ON sports_availability_snapshots
    (sport_key, canonical_event_id, participant_key, observed_at DESC);

CREATE TABLE IF NOT EXISTS sports_depth_chart_snapshots (
    id BIGSERIAL PRIMARY KEY,
    sport_key TEXT NOT NULL,
    team_key TEXT NOT NULL,
    participant_key TEXT NOT NULL,
    position_key TEXT NOT NULL,
    depth_rank INTEGER,
    provider TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_provider_payload_id BIGINT REFERENCES raw_provider_payloads(id) ON DELETE SET NULL,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    CHECK (depth_rank IS NULL OR depth_rank > 0)
);

CREATE INDEX IF NOT EXISTS idx_sports_depth_chart_team_observed
    ON sports_depth_chart_snapshots
    (sport_key, team_key, position_key, observed_at DESC);

CREATE TABLE IF NOT EXISTS sports_market_quotes (
    id BIGSERIAL PRIMARY KEY,
    sport_key TEXT NOT NULL,
    canonical_event_id UUID REFERENCES canonical_sports_events(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    provider_event_id TEXT NOT NULL,
    bookmaker TEXT NOT NULL,
    market_key TEXT NOT NULL,
    period_key TEXT NOT NULL DEFAULT 'full_game',
    participant_key TEXT,
    selection_key TEXT NOT NULL,
    line DOUBLE PRECISION,
    american_odds INTEGER NOT NULL,
    snapshot_role TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_provider_payload_id BIGINT REFERENCES raw_provider_payloads(id) ON DELETE SET NULL,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    CHECK (american_odds <> 0),
    CHECK (snapshot_role IN ('open', 't72', 't24', 't90', 't30', 't5', 'close'))
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_sports_market_quotes_identity
    ON sports_market_quotes (
        sport_key, provider, provider_event_id, bookmaker, market_key,
        period_key, COALESCE(participant_key, ''), selection_key,
        COALESCE(line, -999999), observed_at
    );

CREATE INDEX IF NOT EXISTS idx_sports_market_quotes_event_role
    ON sports_market_quotes
    (sport_key, canonical_event_id, market_key, snapshot_role, observed_at DESC);

CREATE TABLE IF NOT EXISTS sports_feature_snapshots (
    id BIGSERIAL PRIMARY KEY,
    sport_key TEXT NOT NULL,
    canonical_event_id UUID NOT NULL REFERENCES canonical_sports_events(id) ON DELETE CASCADE,
    feature_version TEXT NOT NULL,
    cutoff_role TEXT NOT NULL,
    as_of TIMESTAMPTZ NOT NULL,
    source_cutoff TIMESTAMPTZ NOT NULL,
    features JSONB NOT NULL,
    missingness JSONB NOT NULL DEFAULT '{}'::jsonb,
    leakage_safe BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (source_cutoff <= as_of),
    UNIQUE (sport_key, canonical_event_id, feature_version, cutoff_role, as_of)
);

CREATE INDEX IF NOT EXISTS idx_sports_feature_snapshots_event_asof
    ON sports_feature_snapshots
    (sport_key, canonical_event_id, as_of DESC);

CREATE TABLE IF NOT EXISTS sports_predictions (
    id BIGSERIAL PRIMARY KEY,
    sport_key TEXT NOT NULL,
    canonical_event_id UUID NOT NULL REFERENCES canonical_sports_events(id) ON DELETE CASCADE,
    model_run_id UUID REFERENCES model_runs(id) ON DELETE SET NULL,
    market_key TEXT NOT NULL,
    period_key TEXT NOT NULL DEFAULT 'full_game',
    participant_key TEXT,
    selection_key TEXT NOT NULL,
    line DOUBLE PRECISION,
    base_model_probability DOUBLE PRECISION,
    calibrated_model_probability DOUBLE PRECISION,
    market_consensus_probability DOUBLE PRECISION,
    decision_probability DOUBLE PRECISION,
    push_probability DOUBLE PRECISION NOT NULL DEFAULT 0,
    prediction JSONB NOT NULL DEFAULT '{}'::jsonb,
    as_of TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (base_model_probability IS NULL
           OR base_model_probability BETWEEN 0::DOUBLE PRECISION AND 1::DOUBLE PRECISION),
    CHECK (calibrated_model_probability IS NULL
           OR calibrated_model_probability BETWEEN 0::DOUBLE PRECISION AND 1::DOUBLE PRECISION),
    CHECK (market_consensus_probability IS NULL
           OR market_consensus_probability BETWEEN 0::DOUBLE PRECISION AND 1::DOUBLE PRECISION),
    CHECK (decision_probability IS NULL
           OR decision_probability BETWEEN 0::DOUBLE PRECISION AND 1::DOUBLE PRECISION),
    CHECK (push_probability BETWEEN 0::DOUBLE PRECISION AND 1::DOUBLE PRECISION)
);

CREATE INDEX IF NOT EXISTS idx_sports_predictions_event_market
    ON sports_predictions
    (sport_key, canonical_event_id, market_key, as_of DESC);

INSERT INTO data_source_registry (
    source_key, display_name, category, access_method, base_url,
    auth_required, scraping_allowed, notes, controls
)
VALUES (
    'nflverse', 'nflverse', 'historical_nfl', 'public_release_assets',
    'https://github.com/nflverse/nflverse-data/releases', false, NULL,
    'Versioned NFL schedules, play-by-play, rosters, player statistics, and identifiers.',
    '{"raw_payloads":false,"artifact_hashes":true,"attribution_required":true,"live_injuries":false}'::jsonb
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
