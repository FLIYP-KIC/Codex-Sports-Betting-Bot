CREATE TABLE IF NOT EXISTS historical_source_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    params JSONB NOT NULL DEFAULT '{}'::jsonb,
    result JSONB NOT NULL DEFAULT '{}'::jsonb,
    artifact_uri TEXT,
    error TEXT
);

CREATE INDEX IF NOT EXISTS idx_historical_source_runs_source_started
    ON historical_source_runs (source_id, started_at DESC);

CREATE TABLE IF NOT EXISTS historical_source_artifacts (
    id BIGSERIAL PRIMARY KEY,
    run_id UUID REFERENCES historical_source_runs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    artifact_role TEXT NOT NULL,
    local_path TEXT NOT NULL,
    bytes BIGINT,
    sha256 TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_historical_source_artifacts_source
    ON historical_source_artifacts (source_id, created_at DESC);
