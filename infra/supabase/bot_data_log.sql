CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS public.bot_data_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_bot_data_log_created_at
    ON public.bot_data_log (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_bot_data_log_source_event
    ON public.bot_data_log (source, event_type, created_at DESC);

ALTER TABLE public.bot_data_log ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "bot_data_log_insert_anon" ON public.bot_data_log;
CREATE POLICY "bot_data_log_insert_anon"
    ON public.bot_data_log
    FOR INSERT
    TO anon
    WITH CHECK (
        source IN ('codex_mlb_betting_bot', 'claude_sports_bot')
        AND event_type <> ''
    );

