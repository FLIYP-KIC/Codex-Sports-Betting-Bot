-- Immutable NFL paper-trading evidence. This namespace is intentionally separate
-- from production BET/PASS decisions and from the fail-closed prospective model
-- qualification tables. It contains no cash stake or order-submission path.

CREATE TABLE IF NOT EXISTS nfl_paper_runs (
    run_key TEXT PRIMARY KEY CHECK (run_key ~ '^[0-9a-f]{64}$'),
    protocol_version TEXT NOT NULL DEFAULT 'nfl-paper-v0.1.0',
    cohort_key TEXT NOT NULL
        REFERENCES nfl_prospective_cohorts(cohort_key) ON DELETE RESTRICT,
    cohort_manifest_sha256 TEXT NOT NULL CHECK (cohort_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    source_commit TEXT NOT NULL CHECK (source_commit ~ '^[0-9a-f]{40}$'),
    snapshot_role TEXT NOT NULL,
    scheduled_for TIMESTAMPTZ NOT NULL,
    policy_version TEXT NOT NULL,
    policy_sha256 TEXT NOT NULL CHECK (policy_sha256 ~ '^[0-9a-f]{64}$'),
    model_version TEXT NOT NULL,
    model_artifact_sha256 TEXT NOT NULL CHECK (model_artifact_sha256 ~ '^[0-9a-f]{64}$'),
    feature_version TEXT NOT NULL,
    run_manifest JSONB NOT NULL,
    run_manifest_sha256 TEXT NOT NULL UNIQUE
        CHECK (run_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    operating_mode TEXT NOT NULL DEFAULT 'zero_stake_paper',
    cash_stakes_enabled BOOLEAN NOT NULL DEFAULT false,
    order_submission_enabled BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (protocol_version = 'nfl-paper-v0.1.0'),
    CHECK (snapshot_role IN ('open', 't72', 't24', 't90', 't30', 't5', 'close')),
    CHECK (btrim(policy_version) <> ''),
    CHECK (btrim(model_version) <> ''),
    CHECK (jsonb_typeof(run_manifest) = 'object'),
    CHECK (operating_mode = 'zero_stake_paper'),
    CHECK (cash_stakes_enabled = false),
    CHECK (order_submission_enabled = false)
);

CREATE INDEX IF NOT EXISTS idx_nfl_paper_runs_cohort_schedule
    ON nfl_paper_runs (cohort_key, scheduled_for, snapshot_role);

CREATE TABLE IF NOT EXISTS nfl_paper_predictions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    prediction_key TEXT NOT NULL UNIQUE CHECK (prediction_key ~ '^[0-9a-f]{64}$'),
    run_key TEXT NOT NULL REFERENCES nfl_paper_runs(run_key) ON DELETE RESTRICT,
    canonical_event_id UUID NOT NULL
        REFERENCES canonical_sports_events(id) ON DELETE RESTRICT,
    source_prospective_prediction_id UUID
        REFERENCES nfl_prospective_predictions(id) ON DELETE RESTRICT,
    feature_snapshot_id BIGINT
        REFERENCES sports_feature_snapshots(id) ON DELETE RESTRICT,
    snapshot_role TEXT NOT NULL,
    market_family TEXT NOT NULL,
    market_key TEXT NOT NULL,
    period_key TEXT NOT NULL DEFAULT 'full_game',
    participant_key TEXT,
    selection_key TEXT NOT NULL,
    line DOUBLE PRECISION,
    model_probability DOUBLE PRECISION,
    push_probability DOUBLE PRECISION NOT NULL DEFAULT 0,
    as_of TIMESTAMPTZ NOT NULL,
    availability_status TEXT NOT NULL,
    missing_reason TEXT,
    model_eligible BOOLEAN NOT NULL DEFAULT false,
    prediction JSONB NOT NULL DEFAULT '{}'::jsonb,
    prediction_sha256 TEXT NOT NULL UNIQUE CHECK (prediction_sha256 ~ '^[0-9a-f]{64}$'),
    operating_mode TEXT NOT NULL DEFAULT 'zero_stake_paper',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (snapshot_role IN ('open', 't72', 't24', 't90', 't30', 't5', 'close')),
    CHECK (market_family IN (
        'moneyline', 'spread', 'total', 'passing', 'rushing', 'receiving',
        'kicking', 'touchdown', 'defensive'
    )),
    CHECK (btrim(market_key) <> ''),
    CHECK (btrim(period_key) <> ''),
    CHECK (btrim(selection_key) <> ''),
    CHECK (model_probability IS NULL OR model_probability BETWEEN 0 AND 1),
    CHECK (push_probability BETWEEN 0 AND 1),
    CHECK (availability_status IN ('available', 'unavailable')),
    CHECK (
        (availability_status = 'available'
         AND missing_reason IS NULL
         AND feature_snapshot_id IS NOT NULL
         AND model_probability IS NOT NULL)
        OR
        (availability_status = 'unavailable'
         AND missing_reason IS NOT NULL
         AND btrim(missing_reason) <> ''
         AND model_probability IS NULL)
    ),
    CHECK (jsonb_typeof(prediction) = 'object'),
    CHECK (operating_mode = 'zero_stake_paper')
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_nfl_paper_prediction_identity
    ON nfl_paper_predictions (
        run_key, canonical_event_id, snapshot_role, market_key, period_key,
        COALESCE(participant_key, ''), selection_key, COALESCE(line, -999999)
    );

CREATE INDEX IF NOT EXISTS idx_nfl_paper_predictions_event_asof
    ON nfl_paper_predictions (canonical_event_id, as_of, market_family);

CREATE TABLE IF NOT EXISTS nfl_paper_decisions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    decision_key TEXT NOT NULL UNIQUE CHECK (decision_key ~ '^[0-9a-f]{64}$'),
    run_key TEXT NOT NULL REFERENCES nfl_paper_runs(run_key) ON DELETE RESTRICT,
    paper_prediction_id UUID NOT NULL
        REFERENCES nfl_paper_predictions(id) ON DELETE RESTRICT,
    canonical_event_id UUID NOT NULL
        REFERENCES canonical_sports_events(id) ON DELETE RESTRICT,
    sports_market_quote_id BIGINT
        REFERENCES sports_market_quotes(id) ON DELETE RESTRICT,
    polymarket_price_snapshot_id BIGINT
        REFERENCES polymarket_price_snapshots(id) ON DELETE RESTRICT,
    snapshot_role TEXT NOT NULL,
    market_family TEXT NOT NULL,
    market_key TEXT NOT NULL,
    period_key TEXT NOT NULL DEFAULT 'full_game',
    participant_key TEXT,
    selection_key TEXT NOT NULL,
    line DOUBLE PRECISION,
    venue_type TEXT NOT NULL,
    venue_key TEXT,
    model_probability DOUBLE PRECISION,
    entry_probability DOUBLE PRECISION,
    american_odds INTEGER,
    decimal_odds DOUBLE PRECISION,
    edge_probability DOUBLE PRECISION,
    decision TEXT NOT NULL,
    reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    model_eligible BOOLEAN NOT NULL DEFAULT false,
    prospective_evidence_eligible BOOLEAN NOT NULL DEFAULT false,
    rules_verified BOOLEAN NOT NULL DEFAULT false,
    live_action_eligible BOOLEAN NOT NULL DEFAULT false,
    quote_observed_at TIMESTAMPTZ,
    decided_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    flat_stake_units DOUBLE PRECISION NOT NULL DEFAULT 0,
    policy_stake_units DOUBLE PRECISION NOT NULL DEFAULT 0,
    cash_stake_usd DOUBLE PRECISION NOT NULL DEFAULT 0,
    policy_version TEXT NOT NULL,
    decision_sha256 TEXT NOT NULL UNIQUE CHECK (decision_sha256 ~ '^[0-9a-f]{64}$'),
    operating_mode TEXT NOT NULL DEFAULT 'zero_stake_paper',
    paper_only BOOLEAN NOT NULL DEFAULT true,
    order_submission_enabled BOOLEAN NOT NULL DEFAULT false,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (snapshot_role IN ('open', 't72', 't24', 't90', 't30', 't5', 'close')),
    CHECK (market_family IN (
        'moneyline', 'spread', 'total', 'passing', 'rushing', 'receiving',
        'kicking', 'touchdown', 'defensive'
    )),
    CHECK (btrim(market_key) <> ''),
    CHECK (btrim(period_key) <> ''),
    CHECK (btrim(selection_key) <> ''),
    CHECK (venue_type IN ('sportsbook', 'prediction_market', 'none')),
    CHECK (model_probability IS NULL OR model_probability BETWEEN 0 AND 1),
    CHECK (entry_probability IS NULL OR entry_probability BETWEEN 0 AND 1),
    CHECK (american_odds IS NULL OR american_odds <> 0),
    CHECK (decimal_odds IS NULL OR decimal_odds > 1),
    CHECK (edge_probability IS NULL OR edge_probability BETWEEN -1 AND 1),
    CHECK (decision IN ('PAPER_BET', 'PASS', 'UNAVAILABLE')),
    CHECK (jsonb_typeof(reasons) = 'array'),
    CHECK (quote_observed_at IS NULL OR quote_observed_at <= decided_at),
    CHECK (decided_at < expires_at),
    CHECK (flat_stake_units >= 0),
    CHECK (policy_stake_units >= 0 AND policy_stake_units <= 1),
    CHECK (cash_stake_usd = 0),
    CHECK (live_action_eligible = false),
    CHECK (operating_mode = 'zero_stake_paper'),
    CHECK (paper_only = true),
    CHECK (order_submission_enabled = false),
    CHECK (jsonb_typeof(raw) = 'object'),
    CHECK (
        decision <> 'PAPER_BET'
        OR (
            (sports_market_quote_id IS NOT NULL)
                <> (polymarket_price_snapshot_id IS NOT NULL)
            AND venue_type <> 'none'
            AND venue_key IS NOT NULL
            AND btrim(venue_key) <> ''
            AND model_probability IS NOT NULL
            AND entry_probability IS NOT NULL
            AND decimal_odds IS NOT NULL
            AND edge_probability IS NOT NULL
            AND edge_probability > 0
            AND rules_verified
            AND quote_observed_at IS NOT NULL
            AND flat_stake_units = 1
            AND policy_stake_units > 0
        )
    ),
    CHECK (
        decision <> 'PASS'
        OR (
            (sports_market_quote_id IS NOT NULL)
                <> (polymarket_price_snapshot_id IS NOT NULL)
            AND venue_type <> 'none'
            AND venue_key IS NOT NULL
            AND btrim(venue_key) <> ''
            AND model_probability IS NOT NULL
            AND entry_probability IS NOT NULL
            AND decimal_odds IS NOT NULL
            AND quote_observed_at IS NOT NULL
            AND jsonb_array_length(reasons) > 0
            AND flat_stake_units = 0
            AND policy_stake_units = 0
        )
    ),
    CHECK (
        decision <> 'UNAVAILABLE'
        OR (
            sports_market_quote_id IS NULL
            AND polymarket_price_snapshot_id IS NULL
            AND venue_type = 'none'
            AND venue_key IS NULL
            AND model_probability IS NULL
            AND entry_probability IS NULL
            AND american_odds IS NULL
            AND decimal_odds IS NULL
            AND edge_probability IS NULL
            AND quote_observed_at IS NULL
            AND jsonb_array_length(reasons) > 0
            AND flat_stake_units = 0
            AND policy_stake_units = 0
        )
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_nfl_paper_decision_identity
    ON nfl_paper_decisions (paper_prediction_id);

CREATE INDEX IF NOT EXISTS idx_nfl_paper_decisions_run_decided
    ON nfl_paper_decisions (run_key, decided_at, decision);

CREATE INDEX IF NOT EXISTS idx_nfl_paper_decisions_event_market
    ON nfl_paper_decisions (canonical_event_id, market_family, market_key, decided_at);

CREATE TABLE IF NOT EXISTS nfl_paper_settlements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    settlement_key TEXT NOT NULL UNIQUE CHECK (settlement_key ~ '^[0-9a-f]{64}$'),
    decision_key TEXT NOT NULL
        REFERENCES nfl_paper_decisions(decision_key) ON DELETE RESTRICT,
    settlement_version INTEGER NOT NULL,
    supersedes_settlement_key TEXT
        REFERENCES nfl_paper_settlements(settlement_key) ON DELETE RESTRICT,
    result TEXT NOT NULL,
    outcome_value DOUBLE PRECISION,
    official_result_source TEXT NOT NULL,
    official_result_observed_at TIMESTAMPTZ NOT NULL,
    rules_version TEXT NOT NULL,
    closing_sports_market_quote_id BIGINT
        REFERENCES sports_market_quotes(id) ON DELETE RESTRICT,
    closing_polymarket_price_snapshot_id BIGINT
        REFERENCES polymarket_price_snapshots(id) ON DELETE RESTRICT,
    closing_probability DOUBLE PRECISION,
    closing_american_odds INTEGER,
    clv_probability DOUBLE PRECISION,
    flat_profit_units DOUBLE PRECISION NOT NULL DEFAULT 0,
    policy_profit_units DOUBLE PRECISION NOT NULL DEFAULT 0,
    cash_profit_usd DOUBLE PRECISION NOT NULL DEFAULT 0,
    settled_at TIMESTAMPTZ NOT NULL,
    settlement_sha256 TEXT NOT NULL UNIQUE CHECK (settlement_sha256 ~ '^[0-9a-f]{64}$'),
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (decision_key, settlement_version),
    CHECK (settlement_version > 0),
    CHECK (
        (settlement_version = 1 AND supersedes_settlement_key IS NULL)
        OR (settlement_version > 1 AND supersedes_settlement_key IS NOT NULL)
    ),
    CHECK (result IN ('win', 'loss', 'push', 'void', 'unavailable')),
    CHECK (btrim(official_result_source) <> ''),
    CHECK (btrim(rules_version) <> ''),
    CHECK (closing_probability IS NULL OR closing_probability BETWEEN 0 AND 1),
    CHECK (closing_american_odds IS NULL OR closing_american_odds <> 0),
    CHECK (clv_probability IS NULL OR clv_probability BETWEEN -1 AND 1),
    CHECK (official_result_observed_at <= settled_at),
    CHECK (cash_profit_usd = 0),
    CHECK (jsonb_typeof(raw) = 'object'),
    CHECK (
        (closing_sports_market_quote_id IS NULL
         AND closing_polymarket_price_snapshot_id IS NULL
         AND closing_probability IS NULL
         AND closing_american_odds IS NULL
         AND clv_probability IS NULL)
        OR
        (((closing_sports_market_quote_id IS NOT NULL)
            <> (closing_polymarket_price_snapshot_id IS NOT NULL))
         AND closing_probability IS NOT NULL)
    ),
    CHECK (
        result <> 'win'
        OR (flat_profit_units >= 0 AND policy_profit_units >= 0)
    ),
    CHECK (
        result <> 'loss'
        OR (flat_profit_units <= 0 AND policy_profit_units <= 0)
    ),
    CHECK (
        result NOT IN ('push', 'void', 'unavailable')
        OR (flat_profit_units = 0 AND policy_profit_units = 0)
    )
);

CREATE INDEX IF NOT EXISTS idx_nfl_paper_settlements_decision_version
    ON nfl_paper_settlements (decision_key, settlement_version DESC);

CREATE OR REPLACE FUNCTION validate_nfl_paper_run_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    cohort_record nfl_prospective_cohorts%ROWTYPE;
BEGIN
    SELECT * INTO cohort_record
    FROM nfl_prospective_cohorts
    WHERE cohort_key = NEW.cohort_key;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'paper run requires a registered prospective cohort';
    END IF;
    IF cohort_record.protocol_version <> 'nfl-prospective-v0.2.0'
       OR cardinality(cohort_record.nflverse_game_ids) = 0 THEN
        RAISE EXCEPTION 'paper run requires an exact-game prospective cohort';
    END IF;
    IF NEW.cohort_manifest_sha256 <> cohort_record.manifest_sha256
       OR NEW.source_commit <> cohort_record.source_commit
       OR NEW.feature_version <> cohort_record.feature_version
       OR NOT NEW.snapshot_role = ANY(cohort_record.snapshot_roles) THEN
        RAISE EXCEPTION 'paper run provenance does not match the frozen cohort';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION validate_nfl_paper_prediction_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    run_record nfl_paper_runs%ROWTYPE;
    cohort_record nfl_prospective_cohorts%ROWTYPE;
    event_record canonical_sports_events%ROWTYPE;
    feature_record sports_feature_snapshots%ROWTYPE;
    prospective_record nfl_prospective_predictions%ROWTYPE;
BEGIN
    SELECT * INTO run_record FROM nfl_paper_runs WHERE run_key = NEW.run_key;
    SELECT * INTO cohort_record
    FROM nfl_prospective_cohorts WHERE cohort_key = run_record.cohort_key;
    SELECT * INTO event_record
    FROM canonical_sports_events WHERE id = NEW.canonical_event_id;

    IF event_record.sport_key <> 'nfl'
       OR event_record.provider <> 'nflverse'
       OR event_record.scheduled_start IS NULL
       OR NOT event_record.provider_event_id = ANY(cohort_record.nflverse_game_ids) THEN
        RAISE EXCEPTION 'paper prediction is outside the exact NFL cohort';
    END IF;
    IF NEW.snapshot_role <> run_record.snapshot_role
       OR NEW.as_of >= event_record.scheduled_start THEN
        RAISE EXCEPTION 'paper prediction must match its run and precede kickoff';
    END IF;
    IF NOT (CASE NEW.snapshot_role
        WHEN 'open' THEN NEW.as_of = event_record.scheduled_start - interval '7 days'
        WHEN 't72' THEN NEW.as_of = event_record.scheduled_start - interval '72 hours'
        WHEN 't24' THEN NEW.as_of = event_record.scheduled_start - interval '24 hours'
        WHEN 't90' THEN NEW.as_of = event_record.scheduled_start - interval '90 minutes'
        WHEN 't30' THEN NEW.as_of = event_record.scheduled_start - interval '30 minutes'
        WHEN 't5' THEN NEW.as_of = event_record.scheduled_start - interval '5 minutes'
        WHEN 'close' THEN NEW.as_of = event_record.scheduled_start - interval '1 minute'
        ELSE false
    END) THEN
        RAISE EXCEPTION 'paper prediction timestamp does not match its cutoff role';
    END IF;

    IF NEW.feature_snapshot_id IS NOT NULL THEN
        SELECT * INTO feature_record
        FROM sports_feature_snapshots WHERE id = NEW.feature_snapshot_id;
        IF feature_record.sport_key <> 'nfl'
           OR feature_record.canonical_event_id <> NEW.canonical_event_id
           OR feature_record.feature_version <> run_record.feature_version
           OR feature_record.cutoff_role <> NEW.snapshot_role
           OR feature_record.as_of > NEW.as_of
           OR feature_record.leakage_safe IS NOT TRUE THEN
            RAISE EXCEPTION 'paper feature provenance does not match prediction';
        END IF;
    END IF;

    IF NEW.source_prospective_prediction_id IS NOT NULL THEN
        SELECT * INTO prospective_record
        FROM nfl_prospective_predictions WHERE id = NEW.source_prospective_prediction_id;
        IF prospective_record.cohort_key <> run_record.cohort_key
           OR prospective_record.canonical_event_id <> NEW.canonical_event_id
           OR prospective_record.snapshot_role <> NEW.snapshot_role
           OR prospective_record.market_key <> NEW.market_key
           OR prospective_record.participant_key IS DISTINCT FROM NEW.participant_key
           OR prospective_record.selection_key <> NEW.selection_key
           OR prospective_record.line IS DISTINCT FROM NEW.line
           OR prospective_record.as_of > NEW.as_of THEN
            RAISE EXCEPTION 'prospective source does not match paper prediction';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION validate_nfl_paper_decision_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    run_record nfl_paper_runs%ROWTYPE;
    event_record canonical_sports_events%ROWTYPE;
    prediction_record nfl_paper_predictions%ROWTYPE;
    quote_record sports_market_quotes%ROWTYPE;
    polymarket_record polymarket_price_snapshots%ROWTYPE;
BEGIN
    SELECT * INTO run_record FROM nfl_paper_runs WHERE run_key = NEW.run_key;
    SELECT * INTO event_record
    FROM canonical_sports_events WHERE id = NEW.canonical_event_id;
    SELECT * INTO prediction_record
    FROM nfl_paper_predictions WHERE id = NEW.paper_prediction_id;

    IF prediction_record.run_key <> NEW.run_key
       OR prediction_record.canonical_event_id <> NEW.canonical_event_id
       OR prediction_record.snapshot_role <> NEW.snapshot_role
       OR prediction_record.market_family <> NEW.market_family
       OR prediction_record.market_key <> NEW.market_key
       OR prediction_record.period_key <> NEW.period_key
       OR prediction_record.participant_key IS DISTINCT FROM NEW.participant_key
       OR prediction_record.selection_key <> NEW.selection_key
       OR prediction_record.line IS DISTINCT FROM NEW.line
       OR prediction_record.model_probability IS DISTINCT FROM NEW.model_probability
       OR prediction_record.model_eligible <> NEW.model_eligible THEN
        RAISE EXCEPTION 'paper decision does not match its prediction';
    END IF;
    IF NEW.policy_version <> run_record.policy_version
       OR NEW.decided_at < prediction_record.as_of
       OR NEW.decided_at >= event_record.scheduled_start
       OR NEW.expires_at <> event_record.scheduled_start THEN
        RAISE EXCEPTION 'paper decision violates frozen policy or kickoff timing';
    END IF;
    IF NEW.decision IN ('PAPER_BET', 'PASS')
       AND prediction_record.availability_status <> 'available' THEN
        RAISE EXCEPTION 'priced paper decision requires an available prediction';
    END IF;
    IF NEW.decision = 'UNAVAILABLE'
       AND prediction_record.availability_status <> 'unavailable' THEN
        RAISE EXCEPTION 'unavailable paper decision requires an unavailable prediction';
    END IF;

    IF NEW.sports_market_quote_id IS NOT NULL THEN
        SELECT * INTO quote_record
        FROM sports_market_quotes WHERE id = NEW.sports_market_quote_id;
        IF quote_record.sport_key <> 'nfl'
           OR quote_record.canonical_event_id <> NEW.canonical_event_id
           OR quote_record.snapshot_role <> NEW.snapshot_role
           OR quote_record.market_key <> NEW.market_key
           OR quote_record.period_key <> NEW.period_key
           OR quote_record.participant_key IS DISTINCT FROM NEW.participant_key
           OR quote_record.selection_key <> NEW.selection_key
           OR quote_record.line IS DISTINCT FROM NEW.line
           OR quote_record.american_odds IS DISTINCT FROM NEW.american_odds
           OR quote_record.observed_at <> NEW.quote_observed_at
           OR quote_record.observed_at > NEW.decided_at
           OR NEW.venue_type <> 'sportsbook'
           OR NEW.venue_key <> quote_record.bookmaker THEN
            RAISE EXCEPTION 'sportsbook quote provenance does not match paper decision';
        END IF;
    END IF;

    IF NEW.polymarket_price_snapshot_id IS NOT NULL THEN
        SELECT * INTO polymarket_record
        FROM polymarket_price_snapshots WHERE id = NEW.polymarket_price_snapshot_id;
        IF polymarket_record.sport_key <> 'nfl'
           OR polymarket_record.canonical_event_id <> NEW.canonical_event_id
           OR polymarket_record.snapshot_role <> NEW.snapshot_role
           OR polymarket_record.observed_at <> NEW.quote_observed_at
           OR polymarket_record.observed_at > NEW.decided_at
           OR polymarket_record.best_ask IS DISTINCT FROM NEW.entry_probability
           OR (NEW.american_odds IS NOT NULL
               AND polymarket_record.american_odds IS DISTINCT FROM NEW.american_odds)
           OR NEW.venue_type <> 'prediction_market'
           OR NEW.venue_key <> 'polymarket'
           OR NOT EXISTS (
               SELECT 1
               FROM polymarket_game_links AS game_link
               WHERE game_link.market_id = polymarket_record.market_id
                 AND game_link.side_id = polymarket_record.side_id
                 AND game_link.canonical_event_id = NEW.canonical_event_id
                 AND game_link.market_type = NEW.market_key
                 AND game_link.line IS NOT DISTINCT FROM NEW.line
                 AND game_link.raw->>'selection_key' = NEW.selection_key
                 AND game_link.match_status = 'matched'
           ) THEN
            RAISE EXCEPTION 'Polymarket quote provenance does not match paper decision';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION validate_nfl_paper_settlement_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    decision_record nfl_paper_decisions%ROWTYPE;
    event_record canonical_sports_events%ROWTYPE;
    previous_record nfl_paper_settlements%ROWTYPE;
    quote_record sports_market_quotes%ROWTYPE;
    polymarket_record polymarket_price_snapshots%ROWTYPE;
    entry_polymarket_record polymarket_price_snapshots%ROWTYPE;
BEGIN
    SELECT * INTO decision_record
    FROM nfl_paper_decisions WHERE decision_key = NEW.decision_key;
    SELECT * INTO event_record
    FROM canonical_sports_events WHERE id = decision_record.canonical_event_id;

    IF NEW.official_result_observed_at < event_record.scheduled_start
       OR NEW.settled_at < event_record.scheduled_start THEN
        RAISE EXCEPTION 'paper settlement cannot precede kickoff';
    END IF;
    IF decision_record.decision <> 'PAPER_BET'
       AND (NEW.flat_profit_units <> 0 OR NEW.policy_profit_units <> 0) THEN
        RAISE EXCEPTION 'PASS and UNAVAILABLE settlements cannot have profit';
    END IF;
    IF decision_record.decision = 'UNAVAILABLE' AND NEW.result <> 'unavailable' THEN
        RAISE EXCEPTION 'UNAVAILABLE decisions require unavailable settlements';
    END IF;
    IF decision_record.decision = 'UNAVAILABLE'
       AND (NEW.closing_sports_market_quote_id IS NOT NULL
            OR NEW.closing_polymarket_price_snapshot_id IS NOT NULL) THEN
        RAISE EXCEPTION 'UNAVAILABLE decisions cannot have a closing quote';
    END IF;

    IF NEW.settlement_version > 1 THEN
        SELECT * INTO previous_record
        FROM nfl_paper_settlements
        WHERE settlement_key = NEW.supersedes_settlement_key;
        IF previous_record.decision_key <> NEW.decision_key
           OR previous_record.settlement_version <> NEW.settlement_version - 1 THEN
            RAISE EXCEPTION 'paper settlement correction must supersede the prior version';
        END IF;
    END IF;

    IF NEW.closing_sports_market_quote_id IS NOT NULL THEN
        SELECT * INTO quote_record
        FROM sports_market_quotes WHERE id = NEW.closing_sports_market_quote_id;
        IF quote_record.sport_key <> 'nfl'
           OR quote_record.canonical_event_id <> decision_record.canonical_event_id
           OR quote_record.snapshot_role <> 'close'
           OR quote_record.market_key <> decision_record.market_key
           OR quote_record.period_key <> decision_record.period_key
           OR quote_record.participant_key IS DISTINCT FROM decision_record.participant_key
           OR quote_record.selection_key <> decision_record.selection_key
           OR quote_record.line IS DISTINCT FROM decision_record.line
           OR quote_record.bookmaker <> decision_record.venue_key
           OR quote_record.american_odds IS DISTINCT FROM NEW.closing_american_odds THEN
            RAISE EXCEPTION 'closing sportsbook quote does not match paper decision';
        END IF;
    END IF;

    IF NEW.closing_polymarket_price_snapshot_id IS NOT NULL THEN
        SELECT * INTO polymarket_record
        FROM polymarket_price_snapshots WHERE id = NEW.closing_polymarket_price_snapshot_id;
        SELECT * INTO entry_polymarket_record
        FROM polymarket_price_snapshots WHERE id = decision_record.polymarket_price_snapshot_id;
        IF polymarket_record.sport_key <> 'nfl'
           OR polymarket_record.canonical_event_id <> decision_record.canonical_event_id
           OR polymarket_record.snapshot_role <> 'close'
           OR polymarket_record.market_id <> entry_polymarket_record.market_id
           OR polymarket_record.side_id <> entry_polymarket_record.side_id
           OR polymarket_record.best_ask IS DISTINCT FROM NEW.closing_probability THEN
            RAISE EXCEPTION 'closing Polymarket quote does not match paper decision';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION reject_nfl_paper_ledger_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'NFL paper ledger is immutable';
END;
$$;

DROP TRIGGER IF EXISTS trg_validate_nfl_paper_run_insert ON nfl_paper_runs;
CREATE TRIGGER trg_validate_nfl_paper_run_insert
    BEFORE INSERT ON nfl_paper_runs
    FOR EACH ROW EXECUTE FUNCTION validate_nfl_paper_run_insert();

DROP TRIGGER IF EXISTS trg_validate_nfl_paper_prediction_insert ON nfl_paper_predictions;
CREATE TRIGGER trg_validate_nfl_paper_prediction_insert
    BEFORE INSERT ON nfl_paper_predictions
    FOR EACH ROW EXECUTE FUNCTION validate_nfl_paper_prediction_insert();

DROP TRIGGER IF EXISTS trg_validate_nfl_paper_decision_insert ON nfl_paper_decisions;
CREATE TRIGGER trg_validate_nfl_paper_decision_insert
    BEFORE INSERT ON nfl_paper_decisions
    FOR EACH ROW EXECUTE FUNCTION validate_nfl_paper_decision_insert();

DROP TRIGGER IF EXISTS trg_validate_nfl_paper_settlement_insert ON nfl_paper_settlements;
CREATE TRIGGER trg_validate_nfl_paper_settlement_insert
    BEFORE INSERT ON nfl_paper_settlements
    FOR EACH ROW EXECUTE FUNCTION validate_nfl_paper_settlement_insert();

DROP TRIGGER IF EXISTS trg_reject_nfl_paper_run_mutation ON nfl_paper_runs;
CREATE TRIGGER trg_reject_nfl_paper_run_mutation
    BEFORE UPDATE OR DELETE ON nfl_paper_runs
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_paper_ledger_mutation();

DROP TRIGGER IF EXISTS trg_reject_nfl_paper_prediction_mutation ON nfl_paper_predictions;
CREATE TRIGGER trg_reject_nfl_paper_prediction_mutation
    BEFORE UPDATE OR DELETE ON nfl_paper_predictions
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_paper_ledger_mutation();

DROP TRIGGER IF EXISTS trg_reject_nfl_paper_decision_mutation ON nfl_paper_decisions;
CREATE TRIGGER trg_reject_nfl_paper_decision_mutation
    BEFORE UPDATE OR DELETE ON nfl_paper_decisions
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_paper_ledger_mutation();

DROP TRIGGER IF EXISTS trg_reject_nfl_paper_settlement_mutation ON nfl_paper_settlements;
CREATE TRIGGER trg_reject_nfl_paper_settlement_mutation
    BEFORE UPDATE OR DELETE ON nfl_paper_settlements
    FOR EACH ROW EXECUTE FUNCTION reject_nfl_paper_ledger_mutation();
