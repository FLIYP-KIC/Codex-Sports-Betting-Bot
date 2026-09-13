-- Phase 6 prospective protocol v0.2 binds every new cohort to an exact nflverse
-- game allowlist. Legacy v0.1 evidence remains immutable and readable.

ALTER TABLE nfl_prospective_cohorts
    ADD COLUMN IF NOT EXISTS nflverse_game_ids TEXT[] NOT NULL DEFAULT '{}';

ALTER TABLE nfl_prospective_cohorts
    DROP CONSTRAINT IF EXISTS nfl_prospective_cohorts_protocol_version_check,
    ADD CONSTRAINT nfl_prospective_cohorts_protocol_version_check CHECK (
        protocol_version IN (
            'nfl-prospective-v0.1.0',
            'nfl-prospective-v0.2.0'
        )
    );

ALTER TABLE nfl_prospective_cohorts
    DROP CONSTRAINT IF EXISTS nfl_prospective_cohorts_exact_game_scope_check,
    ADD CONSTRAINT nfl_prospective_cohorts_exact_game_scope_check CHECK (
        (
            protocol_version = 'nfl-prospective-v0.1.0'
            AND cardinality(nflverse_game_ids) = 0
        )
        OR (
            protocol_version = 'nfl-prospective-v0.2.0'
            AND cardinality(nflverse_game_ids) > 0
            AND jsonb_typeof(manifest->'nflverse_game_ids') = 'array'
            AND manifest->'nflverse_game_ids' = to_jsonb(nflverse_game_ids)
        )
    );
