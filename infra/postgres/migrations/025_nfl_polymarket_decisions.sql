-- Extend the existing public Polymarket catalog for cutoff-safe NFL research.
-- Market metadata remains refreshable; NFL price snapshots and decisions are
-- append-only evidence. No credential or order-submission schema is introduced.

ALTER TABLE polymarket_markets
    ADD COLUMN IF NOT EXISTS sport_key TEXT NOT NULL DEFAULT 'mlb';

ALTER TABLE polymarket_game_links
    ADD COLUMN IF NOT EXISTS sport_key TEXT NOT NULL DEFAULT 'mlb',
    ADD COLUMN IF NOT EXISTS canonical_event_id UUID
        REFERENCES canonical_sports_events(id) ON DELETE RESTRICT;

ALTER TABLE polymarket_price_snapshots
    ADD COLUMN IF NOT EXISTS sport_key TEXT NOT NULL DEFAULT 'mlb',
    ADD COLUMN IF NOT EXISTS canonical_event_id UUID
        REFERENCES canonical_sports_events(id) ON DELETE RESTRICT,
    ADD COLUMN IF NOT EXISTS snapshot_role TEXT,
    ADD COLUMN IF NOT EXISTS observed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS requested_snapshot_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS canonical_event_start TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS best_bid_quantity DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS best_ask_quantity DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS raw_provider_payload_id BIGINT
        REFERENCES raw_provider_payloads(id) ON DELETE RESTRICT,
    ADD COLUMN IF NOT EXISTS snapshot_sha256 TEXT;

ALTER TABLE polymarket_price_snapshots
    DROP CONSTRAINT IF EXISTS polymarket_nfl_snapshot_provenance_check,
    ADD CONSTRAINT polymarket_nfl_snapshot_provenance_check CHECK (
        sport_key <> 'nfl'
        OR (
            canonical_event_id IS NOT NULL
            AND snapshot_role IN ('open', 't72', 't24', 't90', 't30', 't5', 'close', 'manual')
            AND observed_at IS NOT NULL
            AND requested_snapshot_at IS NOT NULL
            AND canonical_event_start IS NOT NULL
            AND raw_provider_payload_id IS NOT NULL
            AND snapshot_sha256 ~ '^[0-9a-f]{64}$'
            AND observed_at <= fetched_at
            AND observed_at < canonical_event_start
            AND fetched_at < canonical_event_start
            AND requested_snapshot_at < canonical_event_start
            AND CASE snapshot_role
                WHEN 't72' THEN requested_snapshot_at = canonical_event_start - interval '72 hours'
                WHEN 't24' THEN requested_snapshot_at = canonical_event_start - interval '24 hours'
                WHEN 't90' THEN requested_snapshot_at = canonical_event_start - interval '90 minutes'
                WHEN 't30' THEN requested_snapshot_at = canonical_event_start - interval '30 minutes'
                WHEN 't5' THEN requested_snapshot_at = canonical_event_start - interval '5 minutes'
                WHEN 'close' THEN requested_snapshot_at = canonical_event_start - interval '1 minute'
                ELSE true
            END
        )
    ),
    DROP CONSTRAINT IF EXISTS polymarket_nfl_price_bounds_check,
    ADD CONSTRAINT polymarket_nfl_price_bounds_check CHECK (
        sport_key <> 'nfl'
        OR (
            (price IS NULL OR price BETWEEN 0 AND 1)
            AND (best_bid IS NULL OR best_bid BETWEEN 0 AND 1)
            AND (best_ask IS NULL OR best_ask BETWEEN 0 AND 1)
            AND (best_bid IS NULL OR best_ask IS NULL OR best_bid <= best_ask)
            AND (best_bid_quantity IS NULL OR best_bid_quantity >= 0)
            AND (best_ask_quantity IS NULL OR best_ask_quantity >= 0)
        )
    );

CREATE UNIQUE INDEX IF NOT EXISTS idx_polymarket_nfl_snapshot_sha256
    ON polymarket_price_snapshots (snapshot_sha256)
    WHERE snapshot_sha256 IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_polymarket_nfl_event_snapshot
    ON polymarket_price_snapshots (
        canonical_event_id, snapshot_role, fetched_at DESC
    )
    WHERE sport_key = 'nfl';

CREATE INDEX IF NOT EXISTS idx_polymarket_nfl_game_links
    ON polymarket_game_links (canonical_event_id, market_type)
    WHERE sport_key = 'nfl';

CREATE TABLE IF NOT EXISTS nfl_bet_pass_decisions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    decision_key TEXT NOT NULL UNIQUE CHECK (decision_key ~ '^[0-9a-f]{64}$'),
    canonical_event_id UUID NOT NULL
        REFERENCES canonical_sports_events(id) ON DELETE RESTRICT,
    polymarket_market_id TEXT NOT NULL
        REFERENCES polymarket_markets(market_id) ON DELETE RESTRICT,
    polymarket_side_id TEXT NOT NULL
        REFERENCES polymarket_market_sides(side_id) ON DELETE RESTRICT,
    market_slug TEXT NOT NULL,
    market_key TEXT NOT NULL CHECK (market_key IN ('moneyline', 'spread', 'total')),
    selection_key TEXT NOT NULL,
    line DOUBLE PRECISION,
    model_probability DOUBLE PRECISION NOT NULL CHECK (model_probability BETWEEN 0 AND 1),
    executable_price DOUBLE PRECISION CHECK (executable_price BETWEEN 0 AND 1),
    limit_price_ceiling DOUBLE PRECISION CHECK (limit_price_ceiling BETWEEN 0 AND 1),
    fee_per_contract DOUBLE PRECISION,
    slippage_buffer_per_contract DOUBLE PRECISION,
    net_edge_per_contract DOUBLE PRECISION,
    decision TEXT NOT NULL CHECK (decision IN ('BET', 'PASS')),
    reasons JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(reasons) = 'array'),
    model_eligible BOOLEAN NOT NULL,
    prospective_evidence_eligible BOOLEAN NOT NULL,
    rules_verified BOOLEAN NOT NULL,
    quote_observed_at TIMESTAMPTZ NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    recommended_risk_usd DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (recommended_risk_usd >= 0),
    recommended_contracts DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (recommended_contracts >= 0),
    manual_execution_required BOOLEAN NOT NULL DEFAULT true,
    order_submission_enabled BOOLEAN NOT NULL DEFAULT false,
    policy_version TEXT NOT NULL,
    operating_mode TEXT NOT NULL,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (quote_observed_at <= decided_at),
    CHECK (decided_at < expires_at),
    CHECK (manual_execution_required),
    CHECK (NOT order_submission_enabled),
    CHECK (
        decision <> 'BET'
        OR (
            model_eligible
            AND prospective_evidence_eligible
            AND rules_verified
            AND executable_price IS NOT NULL
            AND limit_price_ceiling IS NOT NULL
            AND executable_price <= limit_price_ceiling
            AND net_edge_per_contract > 0
            AND recommended_risk_usd > 0
            AND recommended_contracts > 0
            AND operating_mode = 'decision_support'
        )
    ),
    CHECK (
        decision <> 'PASS'
        OR (recommended_risk_usd = 0 AND recommended_contracts = 0)
    )
);

CREATE INDEX IF NOT EXISTS idx_nfl_bet_pass_event_decided
    ON nfl_bet_pass_decisions (canonical_event_id, decided_at DESC);

CREATE OR REPLACE FUNCTION reject_nfl_polymarket_evidence_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'NFL Polymarket evidence is immutable';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS polymarket_nfl_snapshot_immutable
    ON polymarket_price_snapshots;
CREATE TRIGGER polymarket_nfl_snapshot_immutable
    BEFORE UPDATE OR DELETE ON polymarket_price_snapshots
    FOR EACH ROW
    WHEN (OLD.sport_key = 'nfl')
    EXECUTE FUNCTION reject_nfl_polymarket_evidence_mutation();

DROP TRIGGER IF EXISTS nfl_bet_pass_decisions_immutable
    ON nfl_bet_pass_decisions;
CREATE TRIGGER nfl_bet_pass_decisions_immutable
    BEFORE UPDATE OR DELETE ON nfl_bet_pass_decisions
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_polymarket_evidence_mutation();
