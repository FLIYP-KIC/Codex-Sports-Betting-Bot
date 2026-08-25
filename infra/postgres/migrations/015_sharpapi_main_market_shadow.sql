UPDATE data_source_registry
SET category = 'supplemental_main_market_odds',
    notes = 'Free tier supplies delayed DraftKings and FanDuel full-game main-market odds.',
    controls = controls || '{
        "data_delay_seconds": 60,
        "markets": ["h2h", "spreads", "totals"],
        "complete_pairs_required": true,
        "scoring_role": "shadow_pricing",
        "actionable": false
    }'::jsonb,
    updated_at = now()
WHERE source_key = 'sharpapi';
