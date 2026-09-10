-- Extend the existing free Open-Meteo registration for global, point-in-time NFL
-- forecasts. The collector remains zero-stake and stores every response as raw
-- provenance before the normalized context row is accepted.

INSERT INTO data_source_registry (
    source_key, display_name, category, access_method, base_url,
    auth_required, scraping_allowed, terms_reviewed_at, notes, controls
)
VALUES (
    'open_meteo', 'Open-Meteo global forecast API', 'weather', 'public_api',
    'https://api.open-meteo.com', false, false, '2026-09-10T00:00:00Z',
    'Global pregame forecasts, including international NFL venues; no sportsbook data.',
    '{"context_families":["weather"],"automated_acquisition":true,"fixture_only_in_tests":true,"reviewed_venue_coordinates":true,"capture_time_is_first_known_time":true,"forecast_valid_time_required":true,"raw_payloads":true}'::jsonb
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
    controls = data_source_registry.controls || EXCLUDED.controls,
    updated_at = now();
