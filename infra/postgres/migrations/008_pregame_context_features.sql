ALTER TABLE weather_snapshots
    ADD COLUMN IF NOT EXISTS relative_humidity_2m DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS surface_pressure_hpa DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS wind_gusts_10m_mph DOUBLE PRECISION;

ALTER TABLE game_context_snapshots
    ADD COLUMN IF NOT EXISTS probable_pitchers_available BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS home_lineup JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS away_lineup JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS home_bullpen_pitches_1d INTEGER,
    ADD COLUMN IF NOT EXISTS home_bullpen_pitches_2d INTEGER,
    ADD COLUMN IF NOT EXISTS home_bullpen_pitches_3d INTEGER,
    ADD COLUMN IF NOT EXISTS away_bullpen_pitches_1d INTEGER,
    ADD COLUMN IF NOT EXISTS away_bullpen_pitches_2d INTEGER,
    ADD COLUMN IF NOT EXISTS away_bullpen_pitches_3d INTEGER,
    ADD COLUMN IF NOT EXISTS home_bullpen_availability TEXT NOT NULL DEFAULT 'unknown',
    ADD COLUMN IF NOT EXISTS away_bullpen_availability TEXT NOT NULL DEFAULT 'unknown',
    ADD COLUMN IF NOT EXISTS weather_review_reason TEXT,
    ADD COLUMN IF NOT EXISTS refresh_metadata JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE INDEX IF NOT EXISTS idx_weather_snapshots_latest_game
    ON weather_snapshots (game_date DESC, mlb_game_pk, fetched_at DESC)
    WHERE mlb_game_pk IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_game_context_snapshots_latest_game
    ON game_context_snapshots (game_date DESC, mlb_game_pk, fetched_at DESC);
