-- Permit an available model prediction to terminate honestly as UNAVAILABLE when
-- its exact quote is absent or structurally invalid. The immutable prediction FK
-- retains the model output; the unavailable decision intentionally has no quote
-- or copied probability. Also close the decision wall-clock backfill gap and bind
-- Polymarket evidence to the prediction's exact requested cutoff.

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
       OR (NEW.decision <> 'UNAVAILABLE'
           AND prediction_record.model_probability IS DISTINCT FROM NEW.model_probability)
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
           OR polymarket_record.requested_snapshot_at <> prediction_record.as_of
           OR polymarket_record.observed_at <> NEW.quote_observed_at
           OR polymarket_record.observed_at > NEW.decided_at
           OR polymarket_record.fetched_at > NEW.decided_at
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

CREATE OR REPLACE FUNCTION validate_nfl_paper_decision_creation_clock()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    kickoff TIMESTAMPTZ;
BEGIN
    IF EXISTS (
        SELECT 1
        FROM nfl_paper_decisions
        WHERE decision_key = NEW.decision_key
    ) THEN
        RETURN NEW;
    END IF;

    SELECT scheduled_start INTO kickoff
    FROM canonical_sports_events
    WHERE id = NEW.canonical_event_id;
    IF kickoff IS NULL THEN
        RAISE EXCEPTION 'paper decision creation event is invalid';
    END IF;
    IF statement_timestamp() >= kickoff THEN
        RAISE EXCEPTION 'new paper decisions cannot be created at or after kickoff';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_nfl_paper_decision_creation_clock
    ON nfl_paper_decisions;
CREATE TRIGGER trg_nfl_paper_decision_creation_clock
BEFORE INSERT ON nfl_paper_decisions
FOR EACH ROW EXECUTE FUNCTION validate_nfl_paper_decision_creation_clock();
