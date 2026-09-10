-- Phase 6 prospective NFL evidence controls. All domain records are append-only,
-- zero-stake, and separate cohort activation from provider credit authorization.

ALTER TABLE sports_market_ingest_quarantine
    DROP CONSTRAINT IF EXISTS sports_market_ingest_quarantine_reason_code_check,
    ADD CONSTRAINT sports_market_ingest_quarantine_reason_code_check CHECK (
        reason_code IN (
            'ambiguous_event', 'unmatched_event',
            'ambiguous_player', 'unmatched_player',
            'post_kickoff', 'future_provider_timestamp',
            'missed_snapshot_cutoff', 'outside_capture_scope',
            'unsupported_market', 'unmatched_selection'
        )
    );

CREATE TABLE IF NOT EXISTS nfl_prospective_cohorts (
    cohort_key TEXT PRIMARY KEY,
    protocol_version TEXT NOT NULL,
    season INTEGER NOT NULL,
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NOT NULL,
    source_commit TEXT NOT NULL,
    feature_version TEXT NOT NULL,
    snapshot_roles TEXT[] NOT NULL,
    featured_markets TEXT[] NOT NULL,
    player_prop_markets TEXT[] NOT NULL DEFAULT '{}',
    regions TEXT NOT NULL,
    bookmakers TEXT[] NOT NULL DEFAULT '{}',
    dependencies JSONB NOT NULL,
    dependency_ready BOOLEAN NOT NULL,
    prediction_policy TEXT NOT NULL,
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL UNIQUE,
    operating_mode TEXT NOT NULL,
    stakes_enabled BOOLEAN NOT NULL DEFAULT false,
    stake_units DOUBLE PRECISION NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (cohort_key ~ '^[a-z0-9][a-z0-9._-]{2,63}$'),
    CHECK (protocol_version = 'nfl-prospective-v0.1.0'),
    CHECK (season >= 1999),
    CHECK (ends_at > starts_at),
    CHECK (source_commit ~ '^[0-9a-f]{40}$'),
    CHECK (feature_version = 'nfl-game-pregame-v0.2.0'),
    CHECK (cardinality(snapshot_roles) > 0),
    CHECK (snapshot_roles <@ ARRAY['open','t72','t24','t90','t30','t5','close']::TEXT[]),
    CHECK (featured_markets = ARRAY['h2h','spreads','totals']::TEXT[]),
    CHECK (jsonb_typeof(dependencies) = 'object'),
    CHECK (prediction_policy IN ('observation_only_unqualified', 'zero_stake_shadow')),
    CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK (operating_mode = 'zero_stake_shadow'),
    CHECK (stakes_enabled = false),
    CHECK (stake_units = 0)
);

CREATE TABLE IF NOT EXISTS nfl_prospective_credit_authorizations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cohort_key TEXT NOT NULL UNIQUE
        REFERENCES nfl_prospective_cohorts(cohort_key) ON DELETE RESTRICT,
    cohort_manifest_sha256 TEXT NOT NULL
        REFERENCES nfl_prospective_cohorts(manifest_sha256) ON DELETE RESTRICT,
    authorization_sha256 TEXT NOT NULL UNIQUE,
    hard_credit_budget INTEGER NOT NULL,
    approved_at TIMESTAMPTZ NOT NULL,
    approved_by TEXT NOT NULL,
    approval_reference TEXT NOT NULL,
    valid_until TIMESTAMPTZ NOT NULL,
    operating_mode TEXT NOT NULL DEFAULT 'zero_stake_shadow',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (cohort_key, authorization_sha256),
    CHECK (authorization_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK (hard_credit_budget > 0),
    CHECK (btrim(approved_by) <> ''),
    CHECK (btrim(approval_reference) <> ''),
    CHECK (valid_until > approved_at),
    CHECK (operating_mode = 'zero_stake_shadow')
);

-- Upgrade databases that exercised an earlier unmerged revision of this migration.
DROP TRIGGER IF EXISTS trg_reject_nfl_prospective_authorization_mutation
    ON nfl_prospective_credit_authorizations;
ALTER TABLE nfl_prospective_credit_authorizations
    ADD COLUMN IF NOT EXISTS cohort_manifest_sha256 TEXT;
UPDATE nfl_prospective_credit_authorizations AS authorization
SET cohort_manifest_sha256 = cohort.manifest_sha256
FROM nfl_prospective_cohorts AS cohort
WHERE authorization.cohort_key = cohort.cohort_key
  AND authorization.cohort_manifest_sha256 IS NULL;
ALTER TABLE nfl_prospective_credit_authorizations
    ALTER COLUMN cohort_manifest_sha256 SET NOT NULL,
    DROP CONSTRAINT IF EXISTS nfl_prospective_authorizations_manifest_fkey,
    ADD CONSTRAINT nfl_prospective_authorizations_manifest_fkey
        FOREIGN KEY (cohort_manifest_sha256)
        REFERENCES nfl_prospective_cohorts(manifest_sha256) ON DELETE RESTRICT;

CREATE TABLE IF NOT EXISTS nfl_prospective_capture_reservations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cohort_key TEXT NOT NULL
        REFERENCES nfl_prospective_cohorts(cohort_key) ON DELETE RESTRICT,
    request_key TEXT NOT NULL,
    request_kind TEXT NOT NULL,
    snapshot_role TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    provider_event_id TEXT,
    markets TEXT[] NOT NULL,
    regions TEXT NOT NULL,
    bookmakers TEXT[] NOT NULL DEFAULT '{}',
    canonical_event_ids UUID[] NOT NULL,
    dispatch_at TIMESTAMPTZ NOT NULL,
    target_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    expected_credits INTEGER NOT NULL,
    authorization_sha256 TEXT NOT NULL,
    reserved_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (cohort_key, request_key),
    FOREIGN KEY (cohort_key, authorization_sha256)
        REFERENCES nfl_prospective_credit_authorizations(cohort_key, authorization_sha256)
        ON DELETE RESTRICT,
    CHECK (request_key ~ '^[0-9a-f]{64}$'),
    CHECK (request_kind IN ('featured', 'player_props')),
    CHECK (
        (request_kind = 'featured' AND provider_event_id IS NULL)
        OR (request_kind = 'player_props' AND btrim(provider_event_id) <> '')
    ),
    CHECK (snapshot_role IN ('open','t72','t24','t90','t30','t5','close')),
    CHECK (cardinality(markets) > 0),
    CHECK (cardinality(canonical_event_ids) > 0),
    CHECK (expected_credits > 0),
    CHECK (authorization_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK (dispatch_at <= target_at),
    CHECK (target_at <= expires_at),
    CHECK (reserved_at <= expires_at)
);

ALTER TABLE nfl_prospective_capture_reservations
    ADD COLUMN IF NOT EXISTS provider_event_id TEXT;
ALTER TABLE nfl_prospective_capture_reservations
    DROP CONSTRAINT IF EXISTS nfl_prospective_capture_provider_event_check,
    ADD CONSTRAINT nfl_prospective_capture_provider_event_check CHECK (
        (request_kind = 'featured' AND provider_event_id IS NULL)
        OR (request_kind = 'player_props' AND btrim(provider_event_id) <> '')
    );

CREATE INDEX IF NOT EXISTS idx_nfl_prospective_reservations_due
    ON nfl_prospective_capture_reservations (cohort_key, dispatch_at, expires_at);

CREATE TABLE IF NOT EXISTS nfl_prospective_capture_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cohort_key TEXT NOT NULL,
    request_key TEXT NOT NULL,
    status TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    expected_credits INTEGER NOT NULL,
    actual_credits INTEGER NOT NULL,
    provider_credit_event_id UUID
        REFERENCES provider_credit_events(id) ON DELETE RESTRICT,
    raw_provider_payload_id BIGINT
        REFERENCES raw_provider_payloads(id) ON DELETE RESTRICT,
    events_seen INTEGER NOT NULL DEFAULT 0,
    quotes_seen INTEGER NOT NULL DEFAULT 0,
    quotes_inserted INTEGER NOT NULL DEFAULT 0,
    quarantined INTEGER NOT NULL DEFAULT 0,
    duplicate_quotes INTEGER NOT NULL DEFAULT 0,
    reason_code TEXT,
    result_sha256 TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (cohort_key, request_key),
    FOREIGN KEY (cohort_key, request_key)
        REFERENCES nfl_prospective_capture_reservations(cohort_key, request_key)
        ON DELETE RESTRICT,
    CHECK (status IN (
        'success', 'quarantined', 'blocked_shared_quota', 'provider_error',
        'client_response_error', 'ingest_error'
    )),
    CHECK (expected_credits > 0),
    CHECK (actual_credits >= 0),
    CHECK (events_seen >= 0 AND quotes_seen >= 0 AND quotes_inserted >= 0),
    CHECK (quarantined >= 0 AND duplicate_quotes >= 0),
    CHECK (result_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK (
        (status = 'success'
         AND provider_credit_event_id IS NOT NULL
         AND raw_provider_payload_id IS NOT NULL
         AND quotes_inserted > 0)
        OR status <> 'success'
    )
);

CREATE TABLE IF NOT EXISTS nfl_prospective_predictions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cohort_key TEXT NOT NULL
        REFERENCES nfl_prospective_cohorts(cohort_key) ON DELETE RESTRICT,
    canonical_event_id UUID NOT NULL
        REFERENCES canonical_sports_events(id) ON DELETE RESTRICT,
    snapshot_role TEXT NOT NULL,
    market_key TEXT NOT NULL,
    participant_key TEXT,
    selection_key TEXT NOT NULL,
    bookmaker TEXT,
    line DOUBLE PRECISION,
    american_odds INTEGER,
    model_probability DOUBLE PRECISION,
    market_no_vig_probability DOUBLE PRECISION,
    push_probability DOUBLE PRECISION NOT NULL DEFAULT 0,
    feature_snapshot_id BIGINT
        REFERENCES sports_feature_snapshots(id) ON DELETE RESTRICT,
    market_quote_id BIGINT
        REFERENCES sports_market_quotes(id) ON DELETE RESTRICT,
    as_of TIMESTAMPTZ NOT NULL,
    feature_as_of TIMESTAMPTZ,
    quote_observed_at TIMESTAMPTZ,
    availability_status TEXT NOT NULL,
    missing_reason TEXT,
    prediction JSONB NOT NULL DEFAULT '{}'::jsonb,
    prediction_sha256 TEXT NOT NULL,
    operating_mode TEXT NOT NULL DEFAULT 'zero_stake_shadow',
    stakes_enabled BOOLEAN NOT NULL DEFAULT false,
    stake_units DOUBLE PRECISION NOT NULL DEFAULT 0,
    wager_placement_enabled BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (snapshot_role IN ('open','t72','t24','t90','t30','t5','close')),
    CHECK (market_key IN ('moneyline', 'spread', 'total', 'player_prop')),
    CHECK (american_odds IS NULL OR american_odds <> 0),
    CHECK (model_probability IS NULL OR model_probability BETWEEN 0 AND 1),
    CHECK (market_no_vig_probability IS NULL OR market_no_vig_probability BETWEEN 0 AND 1),
    CHECK (push_probability BETWEEN 0 AND 1),
    CHECK (feature_as_of IS NULL OR feature_as_of <= as_of),
    CHECK (quote_observed_at IS NULL OR quote_observed_at <= as_of),
    CHECK (availability_status IN ('available', 'unavailable')),
    CHECK (market_key <> 'player_prop' OR btrim(participant_key) <> ''),
    CHECK (availability_status <> 'available' OR market_key = 'moneyline' OR line IS NOT NULL),
    CHECK (
        (availability_status = 'available'
         AND missing_reason IS NULL
         AND bookmaker IS NOT NULL
         AND american_odds IS NOT NULL
         AND model_probability IS NOT NULL
         AND market_no_vig_probability IS NOT NULL
         AND feature_snapshot_id IS NOT NULL
         AND market_quote_id IS NOT NULL)
        OR
        (availability_status = 'unavailable'
         AND missing_reason IS NOT NULL
         AND bookmaker IS NULL
         AND american_odds IS NULL
         AND market_quote_id IS NULL)
    ),
    CHECK (jsonb_typeof(prediction) = 'object'),
    CHECK (prediction_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK (operating_mode = 'zero_stake_shadow'),
    CHECK (stakes_enabled = false),
    CHECK (stake_units = 0),
    CHECK (wager_placement_enabled = false)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_nfl_prospective_prediction_identity
    ON nfl_prospective_predictions (
        cohort_key, canonical_event_id, snapshot_role, market_key,
        COALESCE(participant_key, ''), selection_key, COALESCE(bookmaker, ''),
        COALESCE(line, -999999), as_of
    );

CREATE INDEX IF NOT EXISTS idx_nfl_prospective_prediction_cohort
    ON nfl_prospective_predictions (cohort_key, as_of, canonical_event_id);

CREATE OR REPLACE FUNCTION validate_nfl_prospective_prediction_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    event_record canonical_sports_events%ROWTYPE;
    cohort_record nfl_prospective_cohorts%ROWTYPE;
    feature_record sports_feature_snapshots%ROWTYPE;
    quote_record sports_market_quotes%ROWTYPE;
BEGIN
    SELECT * INTO event_record
    FROM canonical_sports_events
    WHERE id = NEW.canonical_event_id;

    SELECT * INTO cohort_record
    FROM nfl_prospective_cohorts
    WHERE cohort_key = NEW.cohort_key;

    IF event_record.sport_key <> 'nfl'
       OR event_record.scheduled_start IS NULL
       OR NEW.as_of >= event_record.scheduled_start THEN
        RAISE EXCEPTION 'prospective NFL prediction must precede canonical kickoff';
    END IF;
    IF event_record.season <> cohort_record.season
       OR event_record.scheduled_start < cohort_record.starts_at
       OR event_record.scheduled_start > cohort_record.ends_at
       OR NOT NEW.snapshot_role = ANY(cohort_record.snapshot_roles) THEN
        RAISE EXCEPTION 'prospective NFL prediction is outside the frozen cohort';
    END IF;
    IF NEW.availability_status = 'available'
       AND (cohort_record.dependency_ready IS NOT TRUE
            OR cohort_record.prediction_policy <> 'zero_stake_shadow') THEN
        RAISE EXCEPTION 'available prediction requires eligible frozen dependencies';
    END IF;
    IF NEW.feature_snapshot_id IS NOT NULL THEN
        SELECT * INTO feature_record
        FROM sports_feature_snapshots
        WHERE id = NEW.feature_snapshot_id;
        IF feature_record.sport_key <> 'nfl'
           OR feature_record.canonical_event_id <> NEW.canonical_event_id
           OR feature_record.feature_version <> cohort_record.feature_version
           OR feature_record.cutoff_role <> NEW.snapshot_role
           OR feature_record.as_of <> NEW.feature_as_of
           OR feature_record.as_of > NEW.as_of
           OR feature_record.leakage_safe IS NOT TRUE THEN
            RAISE EXCEPTION 'prospective feature provenance does not match prediction';
        END IF;
    END IF;
    IF NEW.market_quote_id IS NOT NULL THEN
        SELECT * INTO quote_record
        FROM sports_market_quotes
        WHERE id = NEW.market_quote_id;
        IF quote_record.sport_key <> 'nfl'
           OR quote_record.canonical_event_id <> NEW.canonical_event_id
           OR quote_record.snapshot_role <> NEW.snapshot_role
           OR quote_record.observed_at <> NEW.quote_observed_at
           OR quote_record.observed_at > NEW.as_of
           OR quote_record.bookmaker <> NEW.bookmaker
           OR quote_record.american_odds <> NEW.american_odds
           OR quote_record.market_key <> NEW.market_key
           OR quote_record.selection_key <> NEW.selection_key
           OR quote_record.line IS DISTINCT FROM NEW.line THEN
            RAISE EXCEPTION 'prospective quote provenance does not match prediction';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_validate_nfl_prospective_prediction_insert
    ON nfl_prospective_predictions;
CREATE TRIGGER trg_validate_nfl_prospective_prediction_insert
    BEFORE INSERT ON nfl_prospective_predictions
    FOR EACH ROW EXECUTE FUNCTION validate_nfl_prospective_prediction_insert();

CREATE OR REPLACE FUNCTION reject_nfl_prospective_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'NFL prospective evidence is immutable';
END;
$$;

DROP TRIGGER IF EXISTS trg_reject_nfl_prospective_cohort_mutation
    ON nfl_prospective_cohorts;
CREATE TRIGGER trg_reject_nfl_prospective_cohort_mutation
    BEFORE UPDATE OR DELETE ON nfl_prospective_cohorts
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_prospective_mutation();

DROP TRIGGER IF EXISTS trg_reject_nfl_prospective_authorization_mutation
    ON nfl_prospective_credit_authorizations;
CREATE TRIGGER trg_reject_nfl_prospective_authorization_mutation
    BEFORE UPDATE OR DELETE ON nfl_prospective_credit_authorizations
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_prospective_mutation();

DROP TRIGGER IF EXISTS trg_reject_nfl_prospective_reservation_mutation
    ON nfl_prospective_capture_reservations;
CREATE TRIGGER trg_reject_nfl_prospective_reservation_mutation
    BEFORE UPDATE OR DELETE ON nfl_prospective_capture_reservations
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_prospective_mutation();

DROP TRIGGER IF EXISTS trg_reject_nfl_prospective_result_mutation
    ON nfl_prospective_capture_results;
CREATE TRIGGER trg_reject_nfl_prospective_result_mutation
    BEFORE UPDATE OR DELETE ON nfl_prospective_capture_results
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_prospective_mutation();

DROP TRIGGER IF EXISTS trg_reject_nfl_prospective_prediction_mutation
    ON nfl_prospective_predictions;
CREATE TRIGGER trg_reject_nfl_prospective_prediction_mutation
    BEFORE UPDATE OR DELETE ON nfl_prospective_predictions
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_prospective_mutation();
