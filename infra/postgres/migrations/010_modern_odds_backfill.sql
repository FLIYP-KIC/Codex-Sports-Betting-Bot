ALTER TABLE odds_snapshots
    ADD COLUMN IF NOT EXISTS mlb_game_pk INTEGER,
    ADD COLUMN IF NOT EXISTS provider_snapshot_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS requested_snapshot_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS snapshot_role TEXT,
    ADD COLUMN IF NOT EXISTS mapping_status TEXT NOT NULL DEFAULT 'unmapped',
    ADD COLUMN IF NOT EXISTS mapping_reason TEXT,
    ADD COLUMN IF NOT EXISTS record_fingerprint TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_odds_snapshots_record_fingerprint
    ON odds_snapshots (record_fingerprint)
    WHERE record_fingerprint IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_odds_snapshots_game_role
    ON odds_snapshots (mlb_game_pk, snapshot_role, provider_snapshot_at DESC)
    WHERE mlb_game_pk IS NOT NULL;

CREATE TABLE IF NOT EXISTS odds_backfill_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider TEXT NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    status TEXT NOT NULL,
    execute BOOLEAN NOT NULL DEFAULT false,
    markets TEXT[] NOT NULL DEFAULT '{}',
    regions TEXT[] NOT NULL DEFAULT '{}',
    snapshot_roles TEXT[] NOT NULL DEFAULT '{}',
    projected_credits INTEGER NOT NULL DEFAULT 0,
    max_credits INTEGER NOT NULL DEFAULT 0,
    credits_spent INTEGER NOT NULL DEFAULT 0,
    requests_planned INTEGER NOT NULL DEFAULT 0,
    requests_completed INTEGER NOT NULL DEFAULT 0,
    records_written INTEGER NOT NULL DEFAULT 0,
    unmatched_events INTEGER NOT NULL DEFAULT 0,
    ambiguous_events INTEGER NOT NULL DEFAULT 0,
    checkpoint_uri TEXT,
    manifest JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_odds_backfill_runs_provider_started
    ON odds_backfill_runs (provider, started_at DESC);
