-- Leakage-safe NFL pregame feature snapshots. The v0.2 contract is additive and
-- does not alter the Phase 1 model or its zero-stake operating state.

ALTER TABLE sports_feature_snapshots
    ADD COLUMN IF NOT EXISTS canonical_event_start TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS context_source_cutoff TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS market_source_cutoff TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS baseline_source_cutoff TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS source_manifest JSONB,
    ADD COLUMN IF NOT EXISTS source_manifest_sha256 TEXT,
    ADD COLUMN IF NOT EXISTS feature_sha256 TEXT,
    ADD COLUMN IF NOT EXISTS operating_mode TEXT;

ALTER TABLE sports_feature_snapshots
    DROP CONSTRAINT IF EXISTS sports_feature_snapshots_nfl_v02_provenance_check,
    ADD CONSTRAINT sports_feature_snapshots_nfl_v02_provenance_check CHECK (
        feature_version <> 'nfl-game-pregame-v0.2.0'
        OR (
            sport_key = 'nfl'
            AND canonical_event_start IS NOT NULL
            AND baseline_source_cutoff IS NOT NULL
            AND jsonb_typeof(features) = 'object'
            AND jsonb_typeof(missingness) = 'object'
            AND source_manifest IS NOT NULL
            AND jsonb_typeof(source_manifest) = 'object'
            AND source_manifest @> '{"nflverse_schedule_lines_used_as_prices":false}'::jsonb
            AND source_manifest_sha256 IS NOT NULL
            AND source_manifest_sha256 ~ '^[0-9a-f]{64}$'
            AND feature_sha256 IS NOT NULL
            AND feature_sha256 ~ '^[0-9a-f]{64}$'
            AND operating_mode IS NOT NULL
            AND operating_mode = 'zero_stake_shadow'
            AND leakage_safe = true
        )
    ),
    DROP CONSTRAINT IF EXISTS sports_feature_snapshots_nfl_v02_cutoff_check,
    ADD CONSTRAINT sports_feature_snapshots_nfl_v02_cutoff_check CHECK (
        feature_version <> 'nfl-game-pregame-v0.2.0'
        OR (
            cutoff_role IN ('open', 't72', 't24', 't90', 't30', 't5', 'close')
            AND as_of < canonical_event_start
            AND source_cutoff <= as_of
            AND baseline_source_cutoff <= as_of
            AND source_cutoff >= baseline_source_cutoff
            AND (context_source_cutoff IS NULL OR context_source_cutoff <= as_of)
            AND (context_source_cutoff IS NULL OR source_cutoff >= context_source_cutoff)
            AND (market_source_cutoff IS NULL OR market_source_cutoff <= as_of)
            AND (market_source_cutoff IS NULL OR source_cutoff >= market_source_cutoff)
            AND CASE cutoff_role
                WHEN 't72' THEN as_of = canonical_event_start - interval '72 hours'
                WHEN 't24' THEN as_of = canonical_event_start - interval '24 hours'
                WHEN 't90' THEN as_of = canonical_event_start - interval '90 minutes'
                WHEN 't30' THEN as_of = canonical_event_start - interval '30 minutes'
                WHEN 't5' THEN as_of = canonical_event_start - interval '5 minutes'
                ELSE true
            END
        )
    );

CREATE INDEX IF NOT EXISTS idx_sports_feature_snapshots_nfl_role
    ON sports_feature_snapshots (
        canonical_event_id, cutoff_role, as_of DESC, feature_version
    )
    WHERE sport_key = 'nfl';

CREATE OR REPLACE FUNCTION validate_nfl_feature_snapshot_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    event_record canonical_sports_events%ROWTYPE;
BEGIN
    IF NEW.sport_key = 'nfl'
       AND NEW.feature_version = 'nfl-game-pregame-v0.2.0' THEN
        SELECT * INTO event_record
        FROM canonical_sports_events
        WHERE id = NEW.canonical_event_id;

        IF event_record.sport_key <> 'nfl'
           OR event_record.scheduled_start IS NULL
           OR NEW.canonical_event_start <> event_record.scheduled_start THEN
            RAISE EXCEPTION 'NFL feature snapshot must match the canonical event schedule';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_validate_nfl_feature_snapshot_insert
    ON sports_feature_snapshots;
CREATE TRIGGER trg_validate_nfl_feature_snapshot_insert
    BEFORE INSERT ON sports_feature_snapshots
    FOR EACH ROW EXECUTE FUNCTION validate_nfl_feature_snapshot_insert();

CREATE OR REPLACE FUNCTION reject_nfl_feature_snapshot_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.sport_key = 'nfl'
       OR (TG_OP = 'UPDATE' AND NEW.sport_key = 'nfl') THEN
        RAISE EXCEPTION 'NFL feature snapshots are immutable';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_reject_nfl_feature_snapshot_mutation
    ON sports_feature_snapshots;
CREATE TRIGGER trg_reject_nfl_feature_snapshot_mutation
    BEFORE UPDATE OR DELETE ON sports_feature_snapshots
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_feature_snapshot_mutation();
