-- Freeze Phase 4 settlement provenance, distinguish Polymarket's 50-cent tie
-- payout from a zero-profit sportsbook push, and close the postgame creation-clock
-- gap. Existing immutable rows remain readable; every new row must carry the
-- outcome, policy, and full settlement-basis hashes.

ALTER TABLE nfl_paper_settlements
    ADD COLUMN IF NOT EXISTS settlement_policy_sha256 TEXT,
    ADD COLUMN IF NOT EXISTS outcome_observation_sha256 TEXT,
    ADD COLUMN IF NOT EXISTS settlement_basis_sha256 TEXT;

ALTER TABLE nfl_paper_settlements
    DROP CONSTRAINT IF EXISTS nfl_paper_settlements_result_check,
    DROP CONSTRAINT IF EXISTS nfl_paper_settlements_result_v2_check,
    ADD CONSTRAINT nfl_paper_settlements_result_v2_check CHECK (
        result IN ('win', 'loss', 'tie', 'push', 'void', 'unavailable')
    ),
    DROP CONSTRAINT IF EXISTS nfl_paper_settlements_phase4_hashes_check,
    ADD CONSTRAINT nfl_paper_settlements_phase4_hashes_check CHECK (
        (settlement_policy_sha256 IS NULL
         OR settlement_policy_sha256 ~ '^[0-9a-f]{64}$')
        AND (outcome_observation_sha256 IS NULL
             OR outcome_observation_sha256 ~ '^[0-9a-f]{64}$')
        AND (settlement_basis_sha256 IS NULL
             OR settlement_basis_sha256 ~ '^[0-9a-f]{64}$')
    ),
    DROP CONSTRAINT IF EXISTS nfl_paper_settlements_phase4_raw_hashes_check,
    ADD CONSTRAINT nfl_paper_settlements_phase4_raw_hashes_check CHECK (
        settlement_policy_sha256 IS NULL
        OR (
            raw->>'settlement_policy_sha256' = settlement_policy_sha256
            AND raw->>'outcome_observation_sha256' = outcome_observation_sha256
            AND raw->>'settlement_basis_sha256' = settlement_basis_sha256
        )
    ),
    DROP CONSTRAINT IF EXISTS nfl_paper_settlements_phase4_outcome_check,
    ADD CONSTRAINT nfl_paper_settlements_phase4_outcome_check CHECK (
        (result = 'win' AND outcome_value = 1)
        OR (result = 'loss' AND outcome_value = 0)
        OR (result = 'tie' AND outcome_value = 0.5)
        OR (result IN ('push', 'void') AND outcome_value IS NULL)
        OR (result = 'unavailable' AND outcome_value IS NULL)
    );

CREATE INDEX IF NOT EXISTS idx_nfl_paper_settlements_basis
    ON nfl_paper_settlements (decision_key, settlement_basis_sha256)
    WHERE settlement_basis_sha256 IS NOT NULL;

CREATE OR REPLACE FUNCTION validate_nfl_paper_settlement_phase4_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    decision_record nfl_paper_decisions%ROWTYPE;
    event_record canonical_sports_events%ROWTYPE;
    latest_record nfl_paper_settlements%ROWTYPE;
    close_record polymarket_price_snapshots%ROWTYPE;
    close_payload_fetched_at TIMESTAMPTZ;
BEGIN
    -- Preserve exact idempotent replays after kickoff. The storage layer verifies
    -- that a key replay has the same immutable record hash.
    IF EXISTS (
        SELECT 1 FROM nfl_paper_settlements
        WHERE settlement_key = NEW.settlement_key
    ) THEN
        RETURN NEW;
    END IF;

    SELECT * INTO decision_record
    FROM nfl_paper_decisions
    WHERE decision_key = NEW.decision_key;
    SELECT * INTO event_record
    FROM canonical_sports_events
    WHERE id = decision_record.canonical_event_id;

    IF decision_record.id IS NULL OR event_record.id IS NULL THEN
        RAISE EXCEPTION 'paper settlement decision or event is invalid';
    END IF;
    IF statement_timestamp() < event_record.scheduled_start THEN
        RAISE EXCEPTION 'new paper settlements cannot be created before kickoff';
    END IF;
    IF NEW.official_result_observed_at > statement_timestamp() + interval '5 minutes'
       OR NEW.settled_at > statement_timestamp() + interval '5 minutes' THEN
        RAISE EXCEPTION 'paper settlement timestamps cannot be future-dated';
    END IF;
    IF NEW.settlement_policy_sha256 IS NULL
       OR NEW.outcome_observation_sha256 IS NULL
       OR NEW.settlement_basis_sha256 IS NULL THEN
        RAISE EXCEPTION 'paper settlement requires Phase 4 evidence hashes';
    END IF;

    SELECT * INTO latest_record
    FROM nfl_paper_settlements
    WHERE decision_key = NEW.decision_key
    ORDER BY settlement_version DESC
    LIMIT 1;
    IF latest_record.id IS NULL THEN
        IF NEW.settlement_version <> 1
           OR NEW.supersedes_settlement_key IS NOT NULL THEN
            RAISE EXCEPTION 'first paper settlement must be version one';
        END IF;
    ELSE
        IF NEW.settlement_version <> latest_record.settlement_version + 1
           OR NEW.supersedes_settlement_key <> latest_record.settlement_key THEN
            RAISE EXCEPTION 'paper settlement must append to the latest version';
        END IF;
        IF NEW.official_result_observed_at < latest_record.official_result_observed_at
           OR NEW.settled_at < latest_record.settled_at THEN
            RAISE EXCEPTION 'paper settlement corrections cannot move time backward';
        END IF;
    END IF;

    IF NEW.result = 'tie'
       AND decision_record.venue_type <> 'prediction_market' THEN
        RAISE EXCEPTION '50-cent tie settlement requires a prediction market';
    END IF;
    IF NEW.result = 'unavailable'
       AND decision_record.decision <> 'UNAVAILABLE' THEN
        RAISE EXCEPTION 'only unavailable decisions can settle unavailable';
    END IF;
    IF decision_record.decision = 'UNAVAILABLE'
       AND NEW.result <> 'unavailable' THEN
        RAISE EXCEPTION 'unavailable paper decisions cannot receive a scored result';
    END IF;

    IF NEW.closing_polymarket_price_snapshot_id IS NOT NULL THEN
        SELECT * INTO close_record
        FROM polymarket_price_snapshots
        WHERE id = NEW.closing_polymarket_price_snapshot_id;
        SELECT fetched_at INTO close_payload_fetched_at
        FROM raw_provider_payloads
        WHERE id = close_record.raw_provider_payload_id;
        IF close_record.requested_snapshot_at
               <> event_record.scheduled_start - interval '1 minute'
           OR close_record.observed_at >= event_record.scheduled_start
           OR close_record.fetched_at >= event_record.scheduled_start
           OR close_payload_fetched_at IS NULL
           OR close_payload_fetched_at >= event_record.scheduled_start
           OR NEW.clv_probability IS DISTINCT FROM
               round((NEW.closing_probability - decision_record.entry_probability)::numeric, 8)::double precision THEN
            RAISE EXCEPTION 'closing Polymarket quote violates exact close or CLV policy';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_nfl_paper_settlement_phase4_insert
    ON nfl_paper_settlements;
CREATE TRIGGER trg_nfl_paper_settlement_phase4_insert
BEFORE INSERT ON nfl_paper_settlements
FOR EACH ROW EXECUTE FUNCTION validate_nfl_paper_settlement_phase4_insert();
