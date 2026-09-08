-- Immutable, point-in-time NFL context contracts. Acquisition is intentionally
-- fixture/manual only in this phase; no migration or application path contacts a
-- paid provider.

INSERT INTO data_source_registry (
    source_key, display_name, category, access_method, base_url,
    auth_required, scraping_allowed, terms_reviewed_at, notes, controls
)
VALUES
    (
        'nfl_official_reports', 'NFL official personnel reports',
        'nfl_availability', 'manual_reviewed_publication',
        'https://operations.nfl.com', false, false, '2026-09-07T00:00:00Z',
        'Practice, injury, game-status, and inactive publications. Automated scraping is disabled.',
        '{"raw_payloads":true,"automated_acquisition":false,"publication_time_required":true,"fixture_only_in_tests":true}'::jsonb
    ),
    (
        'nfl_team_publications', 'NFL club publications',
        'nfl_depth_chart', 'manual_reviewed_publication',
        NULL, false, false, '2026-09-07T00:00:00Z',
        'Club depth charts and roster notices; each captured document must retain its source URL.',
        '{"raw_payloads":true,"automated_acquisition":false,"source_url_required":true,"fixture_only_in_tests":true}'::jsonb
    ),
    (
        'nfl_context_manual', 'Versioned NFL context registry',
        'nfl_coaching_venue', 'version_controlled_manual',
        NULL, false, false, '2026-09-07T00:00:00Z',
        'Reviewed coaching and venue validity windows with append-only evidence.',
        '{"raw_payloads":true,"automated_acquisition":false,"validity_window_required":true,"fixture_only_in_tests":true}'::jsonb
    )
ON CONFLICT (source_key) DO UPDATE SET
    display_name = EXCLUDED.display_name,
    category = EXCLUDED.category,
    access_method = EXCLUDED.access_method,
    base_url = EXCLUDED.base_url,
    auth_required = EXCLUDED.auth_required,
    scraping_allowed = EXCLUDED.scraping_allowed,
    terms_reviewed_at = EXCLUDED.terms_reviewed_at,
    notes = EXCLUDED.notes,
    controls = EXCLUDED.controls,
    updated_at = now();

UPDATE data_source_registry
SET controls = controls ||
        '{"context_families":["roster"],"fixture_only_in_tests":true,"attribution_required":true}'::jsonb,
    terms_reviewed_at = COALESCE(terms_reviewed_at, '2026-09-07T00:00:00Z'),
    updated_at = now()
WHERE source_key = 'nflverse';

UPDATE data_source_registry
SET controls = controls ||
        '{"context_families":["weather"],"fixture_only_in_tests":true,"forecast_issue_time_required":true,"forecast_valid_time_required":true}'::jsonb,
    terms_reviewed_at = COALESCE(terms_reviewed_at, '2026-09-07T00:00:00Z'),
    updated_at = now()
WHERE source_key = 'nws_noaa';

CREATE TABLE IF NOT EXISTS nfl_context_snapshots (
    id BIGSERIAL PRIMARY KEY,
    sport_key TEXT NOT NULL DEFAULT 'nfl',
    source_key TEXT NOT NULL REFERENCES data_source_registry(source_key),
    context_family TEXT NOT NULL,
    provider_record_id TEXT NOT NULL,
    canonical_event_id UUID NOT NULL
        REFERENCES canonical_sports_events(id) ON DELETE RESTRICT,
    provider_event_id TEXT NOT NULL,
    provider_event_start TIMESTAMPTZ NOT NULL,
    canonical_event_start TIMESTAMPTZ NOT NULL,
    team_key TEXT,
    participant_key TEXT,
    venue_key TEXT,
    provider_team_id TEXT,
    provider_team_name TEXT,
    provider_participant_id TEXT,
    provider_participant_name TEXT,
    provider_venue_id TEXT,
    provider_venue_name TEXT,
    published_at TIMESTAMPTZ NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL,
    provider_updated_at TIMESTAMPTZ,
    valid_from TIMESTAMPTZ,
    valid_to TIMESTAMPTZ,
    source_confidence DOUBLE PRECISION,
    raw_provider_payload_id BIGINT NOT NULL
        REFERENCES raw_provider_payloads(id) ON DELETE RESTRICT,
    raw_record_sha256 TEXT NOT NULL,
    facts JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (sport_key = 'nfl'),
    CHECK (context_family IN (
        'qb_status', 'roster', 'practice', 'injury', 'inactive',
        'depth_chart', 'weather', 'coaching', 'venue'
    )),
    CHECK (team_key IS NULL OR team_key LIKE 'nfl:team:%'),
    CHECK (participant_key IS NULL OR participant_key LIKE 'nfl:player:%'),
    CHECK ((provider_participant_id IS NULL) = (provider_participant_name IS NULL)),
    CHECK ((provider_venue_id IS NULL) = (provider_venue_name IS NULL)),
    CHECK (published_at <= observed_at),
    CHECK (observed_at <= fetched_at),
    CHECK (provider_updated_at IS NULL OR provider_updated_at <= fetched_at),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
    CHECK (source_confidence IS NULL OR source_confidence BETWEEN 0 AND 1),
    CHECK (raw_record_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK (jsonb_typeof(facts) = 'object')
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_nfl_context_snapshot_identity
    ON nfl_context_snapshots (
        source_key, context_family, provider_record_id, canonical_event_id,
        observed_at, raw_record_sha256
    );

CREATE INDEX IF NOT EXISTS idx_nfl_context_event_cutoff
    ON nfl_context_snapshots (
        canonical_event_id, context_family, fetched_at DESC, observed_at DESC
    );

CREATE TABLE IF NOT EXISTS nfl_context_ingest_quarantine (
    id BIGSERIAL PRIMARY KEY,
    sport_key TEXT NOT NULL DEFAULT 'nfl',
    source_key TEXT NOT NULL REFERENCES data_source_registry(source_key),
    context_family TEXT NOT NULL,
    provider_record_id TEXT NOT NULL,
    provider_event_id TEXT,
    provider_entity_id TEXT,
    provider_entity_name TEXT,
    reason_code TEXT NOT NULL,
    published_at TIMESTAMPTZ,
    observed_at TIMESTAMPTZ NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL,
    provider_event_start TIMESTAMPTZ,
    raw_provider_payload_id BIGINT NOT NULL
        REFERENCES raw_provider_payloads(id) ON DELETE RESTRICT,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (sport_key = 'nfl'),
    CHECK (context_family IN (
        'qb_status', 'roster', 'practice', 'injury', 'inactive',
        'depth_chart', 'weather', 'coaching', 'venue'
    )),
    CHECK (reason_code IN (
        'ambiguous_event', 'unmatched_event',
        'ambiguous_player', 'unmatched_player',
        'ambiguous_venue', 'unmatched_venue',
        'unmatched_team', 'event_team_mismatch',
        'future_observation', 'future_publication',
        'future_provider_timestamp', 'publication_after_observation',
        'post_kickoff'
    )),
    CHECK (jsonb_typeof(details) = 'object')
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_nfl_context_quarantine_identity
    ON nfl_context_ingest_quarantine (
        source_key, context_family, provider_record_id, reason_code,
        observed_at, fetched_at, raw_provider_payload_id
    );

CREATE TABLE IF NOT EXISTS nfl_context_identity_overrides (
    id BIGSERIAL PRIMARY KEY,
    source_key TEXT NOT NULL REFERENCES data_source_registry(source_key),
    entity_type TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    mapping_status TEXT NOT NULL,
    valid_from TIMESTAMPTZ,
    valid_to TIMESTAMPTZ,
    published_at TIMESTAMPTZ NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL,
    evidence JSONB NOT NULL,
    raw_provider_payload_id BIGINT REFERENCES raw_provider_payloads(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (entity_type IN ('player', 'venue', 'coach')),
    CHECK (mapping_status IN ('matched', 'ambiguous', 'rejected')),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
    CHECK (published_at <= observed_at AND observed_at <= fetched_at),
    CHECK (jsonb_typeof(evidence) = 'object' AND evidence <> '{}'::jsonb)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_nfl_context_identity_override_version
    ON nfl_context_identity_overrides (
        source_key, entity_type, provider_id, canonical_key, observed_at
    );

CREATE INDEX IF NOT EXISTS idx_nfl_context_identity_override_lookup
    ON nfl_context_identity_overrides (
        source_key, entity_type, provider_id, observed_at DESC
    );

CREATE OR REPLACE FUNCTION validate_nfl_context_snapshot_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    event_record canonical_sports_events%ROWTYPE;
BEGIN
    SELECT * INTO event_record
    FROM canonical_sports_events
    WHERE id = NEW.canonical_event_id;

    IF event_record.sport_key <> 'nfl' THEN
        RAISE EXCEPTION 'NFL context must reference an NFL event';
    END IF;
    IF event_record.scheduled_start IS NULL
       OR NEW.canonical_event_start <> event_record.scheduled_start THEN
        RAISE EXCEPTION 'NFL context canonical event start must match the schedule';
    END IF;
    IF abs(extract(epoch FROM (NEW.provider_event_start - event_record.scheduled_start))) > 5400 THEN
        RAISE EXCEPTION 'NFL context provider event start exceeds mapping tolerance';
    END IF;
    IF NEW.published_at >= NEW.canonical_event_start
       OR NEW.observed_at >= NEW.canonical_event_start
       OR NEW.fetched_at >= NEW.canonical_event_start
       OR (NEW.provider_updated_at IS NOT NULL
           AND NEW.provider_updated_at >= NEW.canonical_event_start) THEN
        RAISE EXCEPTION 'NFL context knowledge timestamps must precede kickoff';
    END IF;
    IF NEW.team_key IS NOT NULL
       AND NEW.team_key <> event_record.home_participant_key
       AND NEW.team_key <> event_record.away_participant_key THEN
        RAISE EXCEPTION 'NFL context team must participate in the canonical event';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_validate_nfl_context_snapshot_insert
    ON nfl_context_snapshots;

CREATE TRIGGER trg_validate_nfl_context_snapshot_insert
    BEFORE INSERT ON nfl_context_snapshots
    FOR EACH ROW EXECUTE FUNCTION validate_nfl_context_snapshot_insert();

CREATE OR REPLACE FUNCTION reject_nfl_context_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'NFL context records are immutable';
END;
$$;

DROP TRIGGER IF EXISTS trg_reject_nfl_context_snapshot_mutation
    ON nfl_context_snapshots;
CREATE TRIGGER trg_reject_nfl_context_snapshot_mutation
    BEFORE UPDATE OR DELETE ON nfl_context_snapshots
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_context_mutation();

DROP TRIGGER IF EXISTS trg_reject_nfl_context_quarantine_mutation
    ON nfl_context_ingest_quarantine;
CREATE TRIGGER trg_reject_nfl_context_quarantine_mutation
    BEFORE UPDATE OR DELETE ON nfl_context_ingest_quarantine
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_context_mutation();

DROP TRIGGER IF EXISTS trg_reject_nfl_context_override_mutation
    ON nfl_context_identity_overrides;
CREATE TRIGGER trg_reject_nfl_context_override_mutation
    BEFORE UPDATE OR DELETE ON nfl_context_identity_overrides
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_context_mutation();
