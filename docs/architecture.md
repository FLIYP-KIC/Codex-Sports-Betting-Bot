# Architecture

## Goal

Build a multi-sport prediction and simulated-selection platform with shared
contracts and sport-owned modeling logic. MLB is the operating sport and NFL is the
first proof that the platform can add a second sport without copying pricing,
identity, audit, or promotion policy.

## Package Shape

```text
src/
├── sports_betting_core/  # sport-neutral domain and pricing contracts
├── mlb_betting_bot/      # MLB sources, features, models, cards, and operations
└── nfl_betting_bot/      # NFL sources, features, models, and simulations
```

Postgres remains the transactional/audit store. Additive `sports_*` tables hold
canonical events, participants, provider identities, point-in-time availability,
depth charts, market quotes, feature snapshots, and prediction distributions.
Existing MLB tables remain intact while adapters migrate to the shared contracts.
DuckDB remains the local analytical store; every sport owns separate raw, staging,
mart, and artifact namespaces under ignored `data/` paths.

## Layers

1. Ingestion
   - Pull sport-specific schedules, participants, availability, odds, weather, and
     historical event/play data through provider adapters.
   - Store raw payloads with provider, timestamp, and request parameters.

2. Normalization
   - Map teams, players, games, books, markets, and timestamps into stable IDs.
   - Resolve provider identities to sport-scoped canonical participants and events.

3. Feature Store
   - Maintain sport-owned DuckDB marts for team, player, availability, context, and
     market features.
   - Keep feature timestamps to prevent lookahead leakage.

4. Modeling
   - Start with calibrated classification/regression models for game markets.
   - Track Brier score, log loss, calibration curves, CLV, and ROI by market.
   - Add player props only after opportunity and player-level distributions are
     validated.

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

Each sport implements the `SportAdapter` contract:

- `fetch_events(start, end)`
- `fetch_participants(season)`
- `build_features(event, as_of)`
- `score_markets(event, features, quotes)`

Canonical `EventRef` and `MarketQuote` records keep sport, provider, timestamp,
market, participant, line, and price semantics explicit. MLB- and NFL-specific
logic stays in their own feature builders and models; probability, no-vig, EV, and
Kelly math lives in the shared core.

The NFL game model produces a single coherent simulated joint distribution of home
and away scores. Moneyline, spread, and total probabilities are derived from the
same draws, preventing independently trained market outputs from contradicting one
another. Props will join that simulation only after point-in-time roster, depth
chart, injury, inactive, and usage inputs are available.
