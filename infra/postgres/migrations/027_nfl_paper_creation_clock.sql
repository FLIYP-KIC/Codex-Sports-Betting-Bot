-- Close the wall-clock backfill gap left by the immutable NFL paper ledger.
-- Exact idempotent replays remain allowed after kickoff; a new run or prediction
-- identity can only be created while its canonical event is still pregame.

CREATE OR REPLACE FUNCTION validate_nfl_paper_run_creation_clock()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    event_record canonical_sports_events%ROWTYPE;
    cohort_game_ids TEXT[];
BEGIN
    IF EXISTS (
        SELECT 1 FROM nfl_paper_runs WHERE run_key = NEW.run_key
    ) THEN
        RETURN NEW;
    END IF;

    SELECT * INTO event_record
    FROM canonical_sports_events
    WHERE id::TEXT = NEW.run_manifest->>'canonical_event_id';
    SELECT nflverse_game_ids INTO cohort_game_ids
    FROM nfl_prospective_cohorts
    WHERE cohort_key = NEW.cohort_key;

    IF event_record.id IS NULL
       OR cohort_game_ids IS NULL
       OR event_record.sport_key <> 'nfl'
       OR event_record.provider <> 'nflverse'
       OR event_record.provider_event_id <> NEW.run_manifest->>'nflverse_game_id'
       OR NOT event_record.provider_event_id = ANY(cohort_game_ids)
       OR event_record.scheduled_start IS NULL THEN
        RAISE EXCEPTION 'paper run creation event provenance is invalid';
    END IF;
    IF statement_timestamp() >= event_record.scheduled_start THEN
        RAISE EXCEPTION 'new paper runs cannot be created at or after kickoff';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION validate_nfl_paper_prediction_creation_clock()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    kickoff TIMESTAMPTZ;
BEGIN
    IF EXISTS (
        SELECT 1
        FROM nfl_paper_predictions
        WHERE prediction_key = NEW.prediction_key
    ) THEN
        RETURN NEW;
    END IF;

    SELECT scheduled_start INTO kickoff
    FROM canonical_sports_events
    WHERE id = NEW.canonical_event_id;
    IF kickoff IS NULL THEN
        RAISE EXCEPTION 'paper prediction creation event is invalid';
    END IF;
    IF statement_timestamp() >= kickoff THEN
        RAISE EXCEPTION 'new paper predictions cannot be created at or after kickoff';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_nfl_paper_run_creation_clock ON nfl_paper_runs;
CREATE TRIGGER trg_nfl_paper_run_creation_clock
BEFORE INSERT ON nfl_paper_runs
FOR EACH ROW EXECUTE FUNCTION validate_nfl_paper_run_creation_clock();

DROP TRIGGER IF EXISTS trg_nfl_paper_prediction_creation_clock
    ON nfl_paper_predictions;
CREATE TRIGGER trg_nfl_paper_prediction_creation_clock
BEFORE INSERT ON nfl_paper_predictions
FOR EACH ROW EXECUTE FUNCTION validate_nfl_paper_prediction_creation_clock();
