-- Register the approved, free nflverse injury/practice and dated depth-chart
-- release assets for prospective Phase 3 context collection. No new mutable
-- tables are required; normalized rows continue through the immutable context
-- contract introduced in migration 018.

UPDATE data_source_registry
SET access_method = 'checksum_manifested_release',
    terms_reviewed_at = '2026-09-11T00:00:00Z',
    notes =
        'Historical/current NFL data plus prospective injury, practice, and dated depth-chart context. Not an official inactive source.',
    controls = controls ||
        '{"context_families":["qb_status","roster","practice","injury","depth_chart"],"automated_acquisition":true,"fixture_only_in_tests":true,"attribution_required":true,"artifact_sha256":true,"gsis_identity":true,"provider_timestamp_when_available":true,"local_capture_as_first_known_when_unavailable":true,"official_inactives_available":false}'::jsonb,
    updated_at = now()
WHERE source_key = 'nflverse';
