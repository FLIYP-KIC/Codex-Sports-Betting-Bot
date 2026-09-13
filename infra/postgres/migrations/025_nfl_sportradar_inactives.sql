-- Licensed, structured game-day inactive source. NFL.com scraping remains disabled.
INSERT INTO data_source_registry (
    source_key, display_name, category, access_method, base_url,
    auth_required, scraping_allowed, terms_reviewed_at, notes, controls
)
VALUES (
    'sportradar_nfl_official',
    'Sportradar Official NFL API game roster',
    'nfl_availability',
    'licensed_api',
    'https://api.sportradar.com/nfl/official/production/v7/en',
    true,
    false,
    '2026-09-13T00:00:00Z',
    'Pregame Game Roster feed for declared inactive players. Production license required; NFL.com scraping is not permitted.',
    '{"context_families":["inactive"],"automated_acquisition":true,"production_access_only":true,"credential_header_only":true,"capture_role":"t75","both_teams_required":true,"provider_request_budget":true,"raw_payloads":true,"local_capture_as_first_known_when_publication_unavailable":true}'::jsonb
)
ON CONFLICT (source_key) DO UPDATE SET
    display_name = EXCLUDED.display_name,
    category = EXCLUDED.category,
    access_method = EXCLUDED.access_method,
    base_url = EXCLUDED.base_url,
    auth_required = EXCLUDED.auth_required,
    scraping_allowed = EXCLUDED.scraping_allowed,
    terms_reviewed_at = EXCLUDED.terms_reviewed_at,
    notes = EXCLUDED.notes,
    controls = EXCLUDED.controls,
    updated_at = now();
