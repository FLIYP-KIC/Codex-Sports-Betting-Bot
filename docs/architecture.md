# Architecture

## Goal

Build an MLB bet-selection system that can later support other sports through
adapters. The first production-quality target is a daily MLB card with model
probabilities, market prices, EV, risk sizing, and an audit trail.

## Layers

1. Ingestion
   - Pull schedules, teams, players, probable pitchers, lineups, odds, weather,
     and historical play data.
   - Store raw payloads with provider, timestamp, and request parameters.

2. Normalization
   - Map teams, players, games, books, markets, and timestamps into stable IDs.
   - Resolve player IDs across MLBAM, Retrosheet, FanGraphs, Baseball Reference,
     and sportsbook naming.

3. Feature Store
   - Maintain DuckDB tables for game, team, pitcher, batter, bullpen, weather,
     park, umpire, and market features.
   - Keep feature timestamps to prevent lookahead leakage.

4. Modeling
   - Start with calibrated classification/regression models for game markets.
   - Track Brier score, log loss, calibration curves, CLV, and ROI by market.
   - Add player props only after player-level distributions are validated.

5. Market Engine
   - Convert American odds to implied probability.
   - Compare best available price with model probability.
   - Apply market-specific EV thresholds.

6. Risk Engine
   - Apply bankroll-relative ticket limits.
   - Enforce per-game, daily, drawdown, and Spring Training caps.
   - Keep correlation-aware exposure accounting.

7. Recommendation Output
   - Produce auditable recommended tickets, rejects, and PASS decisions.
   - Include model p, implied p, fair line, EV, stake, book, and timestamp.

## Cross-Sport Shape

Each sport should eventually implement the same adapter contract:

- `fetch_schedule(date_range)`
- `fetch_participants()`
- `fetch_market_odds(markets, books)`
- `build_features(game_id, as_of)`
- `score_markets(candidates, as_of)`
- `format_recommendation(card)`

MLB-specific logic should stay in MLB feature builders, not in the shared EV or
risk modules.

