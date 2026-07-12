ALTER TABLE automation_runs
    ADD COLUMN IF NOT EXISTS run_key TEXT,
    ADD COLUMN IF NOT EXISTS scheduled_for TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS attempt INTEGER NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS next_retry_at TIMESTAMPTZ;

CREATE UNIQUE INDEX IF NOT EXISTS idx_automation_runs_run_key
    ON automation_runs (run_key)
    WHERE run_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_automation_runs_scheduled_status
    ON automation_runs (scheduled_for, status)
    WHERE run_key IS NOT NULL;
