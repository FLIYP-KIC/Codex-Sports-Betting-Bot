# NFL Phase 5.3 receiving props

Phase 5.3 now has a third independently gated family: full-game player receptions
and receiving yards. The implementation
converts immutable Phase 5.2 player draws into player/line-specific over, under, and
push probabilities. It is an offline, zero-stake research surface; it does not fetch
odds, emit a bet, size a stake, or place a wager.

## Dependency boundary

The committed Phase 5.2 readiness record accepts its implementation contract but
does not contain qualifying real Phase 4 game-environment draws. Therefore this PR
can accept synthetic fixtures and unqualified historical research, but it must fail
closed when either is labeled `real_timestamp_matched`. Receiving-family readiness
cannot become true until a later card supplies accepted, integrity-verified real
coupled evidence and every receiving-market gate passes.

This restriction is independent of implementation completeness. The pricing and
evaluation code exists; the missing item is prospective evidence, not an inferred
or backfilled approval.

## Inputs

The evaluator consumes local files only:

- Phase 5.2 player draws with canonical event/player identities, cutoff role,
  first-known `as_of`, environment-card hash, simulated availability, receptions, and
  receiving yards;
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

## Independent receiving gates

Receptions and receiving yards each receive their own:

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

Receiving touchdowns are intentionally deferred to the touchdown family so all
anytime/first/last/two-or-more touchdown markets share one scoring contract.
`player_reception_longest` is also excluded because Phase 5.2 does not currently
emit a longest-reception draw. Neither market may be inferred from receptions or
receiving yards.

## Offline command

```bash
nfl-bot receiving-prop-evaluation \
  --player-draws-file data/artifacts/nfl-player-coupled-simulation-v0.1.0/player_draws.csv \
  --market-quotes-file data/artifacts/nfl-receiving-props-v0.1.0/market_quotes.csv \
  --outcomes-file data/artifacts/nfl-receiving-props-v0.1.0/outcomes.parquet \
  --phase5-2-readiness-card-file docs/model-cards/nfl-player-coupled-simulation-v0.1.0-readiness.json \
  --output-dir data/artifacts/nfl-receiving-props-v0.1.0/evaluation \
  --evidence-kind real_nflverse_unqualified
```

The output directory is create-once and contains the price table, metrics, input
manifest, and provenance hashes. The command makes zero provider requests and uses
zero paid credits.

## Next evidence boundary

The completed Week 1 passing and rushing captures did not include receiving
markets. The next isolated slice is `2026_02_DET_BUF` at `t90` and `close`, with
only `player_receptions` and `player_reception_yds`. Its provider-free plan has two
requests, no mapping blockers, and a four-credit ceiling. Cohort
`nfl-2026-week2-det-buf-receiving-v3` is registered with manifest hash
`6ad80852ce425d74a88b4c079282579d7c588e0f3e349c85b47bc82926952b04`.
It must remain unauthorized until this exact manifest, market set, four-credit cap,
and the September 18 00:15 UTC expiry are explicitly approved and wired into the
scheduler. The superseded local v1/v2 manifests are audit history only and must
never be authorized. No prior authorization is broadened implicitly.

A prop-only cohort uses `prepare-prospective-cohort --no-featured` so the two
receiving markets consume two market-region credits per event and role for one
region without repeating the h2h/spreads/totals request. An empty
featured-and-prop market scope fails closed.
