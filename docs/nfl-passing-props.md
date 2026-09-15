# NFL Phase 5.3 passing props

Phase 5.3 starts with one independently gated family: full-game quarterback passing
attempts, completions, yards, touchdowns, and interceptions. The implementation
converts immutable Phase 5.2 player draws into player/line-specific over, under, and
push probabilities. It is an offline, zero-stake research surface; it does not fetch
odds, emit a bet, size a stake, or place a wager.

## Dependency boundary

The committed Phase 5.2 readiness record accepts its implementation contract but
does not contain qualifying real Phase 4 game-environment draws. Therefore this PR
can accept synthetic fixtures and unqualified historical research, but it must fail
closed when either is labeled `real_timestamp_matched`. Passing-family readiness
cannot become true until a later card supplies accepted, integrity-verified real
coupled evidence and every passing-market gate passes.

This restriction is independent of implementation completeness. The pricing and
evaluation code exists; the missing item is prospective evidence, not an inferred
or backfilled approval.

## Inputs

The evaluator consumes local files only:

- Phase 5.2 player draws with canonical event/player identities, cutoff role,
  first-known `as_of`, environment-card hash, simulated availability, and the five
  passing outcomes;
- normalized `sports_market_quotes` rows, paired by exact event, player, book, line,
  role, and provider timestamp;
- optional realized player outcomes for after-the-fact chronological scoring;
- the exact Phase 5.2 readiness card.

Real quote rows must retain The Odds API provenance already enforced by the storage
schema. Both sides must be present at the same line. Missing player draws or a
missing side remains an explicit unavailable price instead of being imputed.
Provider, market, participant, kickoff, requested cutoff, observed time, and raw
outcome hashes are all validated before a price is computed. nflverse schedule
lines are never accepted as prices.

## Pricing semantics

For each exact player/market/line pair, empirical draw mass is separated into:

- `P(over)` for values strictly above the line;
- `P(under)` for values strictly below the line;
- `P(push)` for values exactly equal to an integer line.

Fair American odds use the action probability conditional on no push. Expected
value retains the push mass and compares each side with its exact stored American
price. The output also records proportional no-vig market probabilities and model
edges. Every row has `operating_mode=zero_stake_shadow` and `stake_units=0`.

## Independent passing gates

Attempts, completions, yards, touchdowns, and interceptions each receive their own:

- empirical CRPS, mean pinball loss, MAE, and RMSE;
- 80% interval coverage and upper/lower tail calibration;
- offered-line Brier score and expected calibration error;
- low, standard, and high line-range diagnostics;
- outcome/player sample counts, priced-quote counts, and identity coverage.

Default thresholds require 200 outcome rows, 20 players, 200 priced quotes, 98%
identity coverage, ECE no higher than 0.08, 80% interval coverage between 0.72 and
0.88, and tail error no higher than 0.08 for every market. These are research gates,
not a wagering policy. Phase 6 prospective evidence and a separate human-reviewed
policy would still be required after they pass.

## Offline command

```bash
nfl-bot passing-prop-evaluation \
  --player-draws-file data/artifacts/nfl-player-coupled-simulation-v0.1.0/player_draws.csv \
  --market-quotes-file data/artifacts/nfl-passing-props-v0.1.0/market_quotes.csv \
  --outcomes-file data/artifacts/nfl-passing-props-v0.1.0/outcomes.parquet \
  --phase5-2-readiness-card-file docs/model-cards/nfl-player-coupled-simulation-v0.1.0-readiness.json \
  --output-dir data/artifacts/nfl-passing-props-v0.1.0/evaluation \
  --evidence-kind real_nflverse_unqualified
```

The output directory is create-once and contains the price table, metrics, input
manifest, and provenance hashes. The command makes zero provider requests and uses
zero paid credits.

## Prospective evidence boundary

The first separately authorized passing-only SF–LA close cohort completed on
September 10. It captured all five markets in one five-credit request: 126
normalized quotes for two canonically identified quarterbacks across six books.
The local audit found 62 usable over/under groups and retained two one-sided
completion offers as explicit unpaired availability. This proves the collection
and identity contract, not passing-model calibration or profitability.

The exact `2026_01_DAL_NYG` `t90` and `close` slice also completed. Its two
five-credit requests stored 106 quotes apiece for both canonical quarterbacks; all
five markets, cutoff, identity, quote-count, and two-sided-pairing checks passed.
This adds the first passing line-movement comparison, but the cohort remains
observation-only because its Phase 4 and Phase 5.2 model dependencies are
unqualified. No featured-market authorization was broadened implicitly.

A prop-only cohort uses `prepare-prospective-cohort --no-featured` so the five
passing markets cost five credits per event and role without repeating the
h2h/spreads/totals request. An empty featured-and-prop market scope fails closed.
Protocol v0.2 also requires the exact nflverse game ID in the immutable manifest and
rechecks that allowlist at the final database reservation before provider I/O.
