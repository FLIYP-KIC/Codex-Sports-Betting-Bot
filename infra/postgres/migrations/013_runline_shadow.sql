CREATE INDEX IF NOT EXISTS idx_odds_snapshots_game_market_role
    ON odds_snapshots (
        mlb_game_pk,
        market,
        snapshot_role,
        provider_snapshot_at DESC
    )
    WHERE mlb_game_pk IS NOT NULL;

COMMENT ON INDEX idx_odds_snapshots_game_market_role IS
    'Canonical pregame odds lookup for moneyline, totals, and shadow run-line CLV.';
