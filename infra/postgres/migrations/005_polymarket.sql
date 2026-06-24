CREATE TABLE IF NOT EXISTS polymarket_markets (
    market_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    question TEXT NOT NULL,
    event_id TEXT,
    event_slug TEXT,
    event_title TEXT,
    category TEXT,
    sports_market_type TEXT NOT NULL,
    line DOUBLE PRECISION,
    game_start_time TIMESTAMPTZ,
    start_date TIMESTAMPTZ,
    end_date TIMESTAMPTZ,
    active BOOLEAN NOT NULL DEFAULT false,
    closed BOOLEAN NOT NULL DEFAULT false,
    archived BOOLEAN NOT NULL DEFAULT false,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_polymarket_markets_event
    ON polymarket_markets (event_slug, sports_market_type);

CREATE TABLE IF NOT EXISTS polymarket_market_sides (
    side_id TEXT PRIMARY KEY,
    market_id TEXT NOT NULL REFERENCES polymarket_markets(market_id) ON DELETE CASCADE,
    identifier TEXT,
    description TEXT,
    side_label TEXT,
    long_side BOOLEAN,
    team_id INTEGER,
    team_name TEXT,
    latest_price DOUBLE PRECISION,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_polymarket_sides_market
    ON polymarket_market_sides (market_id);

CREATE TABLE IF NOT EXISTS polymarket_price_snapshots (
    id BIGSERIAL PRIMARY KEY,
    market_id TEXT NOT NULL REFERENCES polymarket_markets(market_id) ON DELETE CASCADE,
    side_id TEXT NOT NULL REFERENCES polymarket_market_sides(side_id) ON DELETE CASCADE,
    market_slug TEXT NOT NULL,
    side_label TEXT,
    price DOUBLE PRECISION,
    implied_probability DOUBLE PRECISION,
    american_odds INTEGER,
    best_bid DOUBLE PRECISION,
    best_ask DOUBLE PRECISION,
    current_price DOUBLE PRECISION,
    last_trade_price DOUBLE PRECISION,
    bid_depth DOUBLE PRECISION,
    ask_depth DOUBLE PRECISION,
    book JSONB NOT NULL DEFAULT '{}'::jsonb,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_polymarket_snapshots_side_fetched
    ON polymarket_price_snapshots (side_id, fetched_at DESC);

CREATE INDEX IF NOT EXISTS idx_polymarket_snapshots_market_fetched
    ON polymarket_price_snapshots (market_id, fetched_at DESC);

CREATE TABLE IF NOT EXISTS polymarket_game_links (
    id BIGSERIAL PRIMARY KEY,
    market_id TEXT NOT NULL REFERENCES polymarket_markets(market_id) ON DELETE CASCADE,
    side_id TEXT NOT NULL REFERENCES polymarket_market_sides(side_id) ON DELETE CASCADE,
    market_slug TEXT NOT NULL,
    game_date DATE NOT NULL,
    mlb_game_pk INTEGER,
    market_type TEXT NOT NULL,
    selection TEXT,
    side_label TEXT,
    line DOUBLE PRECISION,
    match_status TEXT NOT NULL,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0,
    match_reason TEXT,
    raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_polymarket_game_links_unique_side
    ON polymarket_game_links (market_id, side_id, game_date);

CREATE INDEX IF NOT EXISTS idx_polymarket_game_links_date_status
    ON polymarket_game_links (game_date DESC, match_status);

CREATE INDEX IF NOT EXISTS idx_polymarket_game_links_game
    ON polymarket_game_links (mlb_game_pk, market_type);
