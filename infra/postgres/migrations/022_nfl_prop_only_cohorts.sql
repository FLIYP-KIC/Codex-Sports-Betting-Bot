-- Permit a separately authorized prop-only cohort so a focused player-market
-- capture does not repeat the three-credit featured-market request.

ALTER TABLE nfl_prospective_cohorts
    DROP CONSTRAINT IF EXISTS nfl_prospective_cohorts_featured_markets_check,
    ADD CONSTRAINT nfl_prospective_cohorts_featured_markets_check CHECK (
        featured_markets IN (
            ARRAY['h2h','spreads','totals']::TEXT[],
            ARRAY[]::TEXT[]
        )
        AND (
            cardinality(featured_markets) > 0
            OR cardinality(player_prop_markets) > 0
        )
    );
