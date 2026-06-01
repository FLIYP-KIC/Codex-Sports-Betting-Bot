# MLB Strategist Prompt Evaluation

## Bottom Line

The prompt has the right betting discipline: positive EV first, pass when there is
no edge, line shopping, game-level exposure caps, and separate treatment for
props/SGPs. I would not use it verbatim as the production bot spec because it
contains date errors, mixes human research language with machine requirements,
and lets the strategist "execute" without an audited approval layer.

## Adopt

- Positive-EV gate before every recommendation.
- Explicit implied probability, fair line, and EV math.
- Bankroll-relative sizing rather than flat dollars.
- Per-ticket, per-game, and per-day exposure caps.
- Separate treatment for F5 versus full-game markets.
- Data freshness checks for lineups, probable pitchers, weather, and price moves.
- PASS as a valid output.

## Change

- Fix the date window. The prompt says `6-1-2026 through 3-4-2024`, which is
  backwards. The intended locked window appears to be June 1, 2026 through
  March 4, 2027.
- Fix the Spring Training year. The guardrail says Feb-Mar 4, 2026, but the
  locked future window points to Feb-Mar 4, 2027.
- Replace "build and execute" with "select and recommend." Actual wager placement
  should require a separate user-approved execution system.
- Start without live betting. Live betting adds latency, stale-price, and API
  reliability problems that can invalidate EV faster than a prototype can react.
- Treat parlays/SGPs as advanced only. They need explicit joint-probability and
  correlation modeling, not multiplication of marginal edges.
- Make model probabilities come from calibrated models, not LLM reasoning.
- Add closing-line-value tracking as a core evaluation metric.
- Add data leakage rules before any model work.
- Lower early-stage risk until calibration is proven. A daily cap of 8% is
  aggressive for an unvalidated model; the MVP should default to 3%-5%.

## Production Interpretation

The prompt is best used as the narrative/output layer, not as the core engine.
The bot should produce:

- Candidate markets from odds feeds.
- Model probabilities from a trained/calibrated model.
- EV and fair-line calculations from deterministic functions.
- Risk limits from deterministic bankroll policy.
- A final human-readable recommendation generated from those facts.

## MVP Market Order

1. Full-game moneyline, run line, and totals.
2. F5 moneyline/spread/totals once probable starter features are reliable.
3. Team totals and NRFI/YRFI after run environment calibration.
4. Pitcher props after pitcher workload, leash, opponent K%, and lineup features
   are strong.
5. Batter props and SGPs only after player-level distributions are validated.

