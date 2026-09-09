-- NFL point-in-time odds capture. This migration is additive except for replacing
-- the market-quote identity index so unchanged prices can be retained once per
-- requested snapshot role.

ALTER TABLE sports_market_quotes
    ADD COLUMN IF NOT EXISTS provider_sport_key TEXT,
    ADD COLUMN IF NOT EXISTS provider_market_key TEXT,
    ADD COLUMN IF NOT EXISTS provider_selection_name TEXT,
    ADD COLUMN IF NOT EXISTS provider_participant_id TEXT,
    ADD COLUMN IF NOT EXISTS provider_participant_name TEXT,
    ADD COLUMN IF NOT EXISTS bookmaker_title TEXT,
    ADD COLUMN IF NOT EXISTS provider_event_start TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS provider_snapshot_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS requested_snapshot_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS provider_bookmaker_updated_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS provider_market_updated_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS provider_credit_event_id UUID
        REFERENCES provider_credit_events(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS provider_credit_cost INTEGER,
    ADD COLUMN IF NOT EXISTS raw_outcome_sha256 TEXT;

ALTER TABLE sports_market_quotes
    DROP CONSTRAINT IF EXISTS sports_market_quotes_nfl_provenance_check,
    ADD CONSTRAINT sports_market_quotes_nfl_provenance_check CHECK (
        sport_key <> 'nfl'
        OR (
            canonical_event_id IS NOT NULL
            AND provider_sport_key = 'americanfootball_nfl'
            AND provider_market_key IS NOT NULL
            AND provider_selection_name IS NOT NULL
            AND provider_event_start IS NOT NULL
            AND provider_snapshot_at IS NOT NULL
            AND requested_snapshot_at IS NOT NULL
            AND provider_credit_event_id IS NOT NULL
            AND raw_provider_payload_id IS NOT NULL
            AND raw_outcome_sha256 IS NOT NULL
            AND raw_outcome_sha256 ~ '^[0-9a-f]{64}$'
            AND provider_credit_cost IS NOT NULL
            AND provider_credit_cost > 0
            AND (provider_participant_id IS NULL)
                = (provider_participant_name IS NULL)
            AND (participant_key IS NULL OR provider_participant_id IS NOT NULL)
        )
    ),
    DROP CONSTRAINT IF EXISTS sports_market_quotes_nfl_pregame_check,
    ADD CONSTRAINT sports_market_quotes_nfl_pregame_check CHECK (
        sport_key <> 'nfl'
        OR (
            observed_at < provider_event_start
            AND provider_snapshot_at < provider_event_start
            AND requested_snapshot_at < provider_event_start
            AND observed_at <= provider_snapshot_at
            AND provider_snapshot_at <= requested_snapshot_at
            AND (provider_bookmaker_updated_at IS NULL
                 OR (provider_bookmaker_updated_at < provider_event_start
                     AND provider_bookmaker_updated_at <= provider_snapshot_at))
            AND (provider_market_updated_at IS NULL
                 OR (provider_market_updated_at < provider_event_start
                     AND provider_market_updated_at <= provider_snapshot_at))
        )
    ),
    DROP CONSTRAINT IF EXISTS sports_market_quotes_nfl_role_cutoff_check,
    ADD CONSTRAINT sports_market_quotes_nfl_role_cutoff_check CHECK (
        sport_key <> 'nfl'
        OR CASE snapshot_role
            WHEN 't72' THEN requested_snapshot_at = provider_event_start - interval '72 hours'
            WHEN 't24' THEN requested_snapshot_at = provider_event_start - interval '24 hours'
            WHEN 't90' THEN requested_snapshot_at = provider_event_start - interval '90 minutes'
            WHEN 't30' THEN requested_snapshot_at = provider_event_start - interval '30 minutes'
            WHEN 't5' THEN requested_snapshot_at = provider_event_start - interval '5 minutes'
            ELSE requested_snapshot_at = provider_snapshot_at
        END
    );

DROP INDEX IF EXISTS idx_sports_market_quotes_identity;

CREATE UNIQUE INDEX IF NOT EXISTS idx_sports_market_quotes_identity
    ON sports_market_quotes (
        sport_key, provider, provider_event_id, bookmaker, market_key,
        period_key, COALESCE(participant_key, ''), selection_key,
        COALESCE(line, -999999), observed_at
    )
    WHERE sport_key <> 'nfl';

CREATE UNIQUE INDEX IF NOT EXISTS idx_sports_market_quotes_nfl_identity
    ON sports_market_quotes (
        sport_key, provider, provider_event_id, bookmaker, market_key,
        period_key, COALESCE(participant_key, ''), selection_key,
        COALESCE(line, -999999), american_odds, snapshot_role, observed_at
    )
    WHERE sport_key = 'nfl';

CREATE INDEX IF NOT EXISTS idx_sports_market_quotes_nfl_cutoff
    ON sports_market_quotes (
        canonical_event_id, snapshot_role, provider_snapshot_at DESC
    )
    WHERE sport_key = 'nfl';

CREATE TABLE IF NOT EXISTS sports_market_ingest_quarantine (
    id BIGSERIAL PRIMARY KEY,
    sport_key TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_event_id TEXT,
    entity_type TEXT NOT NULL,
    provider_entity_id TEXT,
    provider_entity_name TEXT,
    reason_code TEXT NOT NULL,
    snapshot_role TEXT NOT NULL,
    provider_snapshot_at TIMESTAMPTZ NOT NULL,
    requested_snapshot_at TIMESTAMPTZ NOT NULL,
    provider_event_start TIMESTAMPTZ,
    raw_provider_payload_id BIGINT NOT NULL
        REFERENCES raw_provider_payloads(id) ON DELETE RESTRICT,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (sport_key = 'nfl'),
    CHECK (entity_type IN ('event', 'player', 'quote', 'payload')),
    CHECK (reason_code IN (
        'ambiguous_event', 'unmatched_event',
        'ambiguous_player', 'unmatched_player',
        'post_kickoff', 'future_provider_timestamp',
        'missed_snapshot_cutoff',
        'unsupported_market', 'unmatched_selection'
    )),
    CHECK (snapshot_role IN ('open', 't72', 't24', 't90', 't30', 't5', 'close'))
);

-- Early Phase 2 development databases may already contain this table without the
-- requested cutoff. Preserve those quarantine rows explicitly before enforcing
-- the current non-null provenance contract.
ALTER TABLE sports_market_ingest_quarantine
    ADD COLUMN IF NOT EXISTS requested_snapshot_at TIMESTAMPTZ;

UPDATE sports_market_ingest_quarantine
SET requested_snapshot_at = provider_snapshot_at,
    details = details || '{"requested_snapshot_at_backfilled_from_provider_snapshot_at":true}'::jsonb
WHERE requested_snapshot_at IS NULL;

ALTER TABLE sports_market_ingest_quarantine
    ALTER COLUMN requested_snapshot_at SET NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_sports_market_quarantine_identity
    ON sports_market_ingest_quarantine (
        sport_key, provider, COALESCE(provider_event_id, ''), entity_type,
        COALESCE(provider_entity_id, ''), COALESCE(provider_entity_name, ''),
        reason_code, snapshot_role, provider_snapshot_at, requested_snapshot_at,
        raw_provider_payload_id
    );

CREATE OR REPLACE FUNCTION reject_nfl_market_snapshot_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.sport_key = 'nfl'
       OR (TG_OP = 'UPDATE' AND NEW.sport_key = 'nfl') THEN
        RAISE EXCEPTION 'NFL market snapshots are immutable';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_reject_nfl_market_snapshot_mutation
    ON sports_market_quotes;

CREATE TRIGGER trg_reject_nfl_market_snapshot_mutation
    BEFORE UPDATE OR DELETE ON sports_market_quotes
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_market_snapshot_mutation();
