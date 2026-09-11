# NFL Phase 5.3 touchdown props

Phase 5.3 now has a fifth independently gated family for aggregate player
touchdown counts. The evaluator converts immutable Phase 5.2 player draws into
player/line-specific over, under, and push probabilities. It is an offline,
zero-stake research surface; it does not fetch odds, emit a bet, size a stake, or
place a wager.

## Supported market semantics

The implementation follows the current
[The Odds API market catalog](https://the-odds-api.com/sports-odds-data/betting-markets.html)
and supports only statistics already emitted by the coupled simulator:

- `player_reception_tds` uses receiving touchdowns;
- `player_rush_tds` uses rushing touchdowns;
- `player_rush_reception_tds` uses rushing plus receiving touchdowns;
- `player_pass_rush_reception_tds` uses passing plus rushing plus receiving
  touchdowns;
- `player_tds_over` uses rushing plus receiving touchdowns and accepts the
  provider's over-only quote shape;
- `player_anytime_td` uses rushing plus receiving touchdowns at a canonical 0.5
  line and accepts either a Yes-only offer or a complete Yes/No offer.

Passing touchdowns do not make a quarterback an anytime touchdown scorer. Return
and defensive touchdowns are not inferred because Phase 5.2 does not allocate
them to player draws. The evaluator derives both combined statistics exactly and
rejects caller-supplied totals that differ from their components.

`player_1st_td` and `player_last_td` are deliberately excluded. Phase 5.2 has
aggregate touchdown counts but no scoring sequence, so pricing first or last
scorer would manufacture information. Those markets require a future ordered
scoring simulation before they can enter this family.

## Dependency boundary

The committed Phase 5.2 readiness record accepts its implementation contract but
does not contain qualifying real Phase 4 game-environment draws. This evaluator
can accept synthetic fixtures and explicitly unqualified research, but it fails
closed when unqualified inputs are labeled `real_timestamp_matched`. Touchdown
readiness cannot become true until an integrity-verified real coupled artifact
exists and every touchdown-market gate passes.

## Inputs and pricing

The evaluator consumes local files only:

- Phase 5.2 player draws with canonical identities, cutoff role, first-known
  `as_of`, environment-card hash, simulated availability, and the three component
  touchdown counts;
- normalized `sports_market_quotes` rows at an exact event, player, book, line,
  role, and provider timestamp;
- optional realized player outcomes for chronological scoring;
- the exact Phase 5.2 readiness card.

For ordinary count markets, both over and under must exist at the same line. The
over-only catalog market and a Yes-only anytime offer remain explicitly
one-sided. Their model probability, fair price, and quoted-side expected value can
be computed, but no no-vig probability or model-versus-market edge is invented
without a second price. Missing draws and invalid quote shapes remain visible as
unavailable rows.

The model preserves discrete push mass. Fair American odds condition on action
when a push is possible, while expected value retains the push probability. All
outputs have `operating_mode=zero_stake_shadow` and `stake_units=0`. nflverse
schedule lines are never accepted as sportsbook prices.

## Independent gates

All six markets receive independent distribution, calibration, tail, line-range,
sample-size, priced-quote, and identity-coverage gates. Defaults require 200
outcome rows, 20 players, 200 priced quote groups, 98% identity coverage, ECE no
higher than 0.08, 80% interval coverage between 0.72 and 0.88, and tail error no
higher than 0.08 per market. These are research gates, not wagering authority.

## Offline command

```bash
nfl-bot touchdown-prop-evaluation \
  --player-draws-file data/artifacts/nfl-player-coupled-simulation-v0.1.0/player_draws.csv \
  --market-quotes-file data/artifacts/nfl-touchdown-props-v0.1.0/market_quotes.csv \
  --outcomes-file data/artifacts/nfl-touchdown-props-v0.1.0/outcomes.parquet \
  --phase5-2-readiness-card-file docs/model-cards/nfl-player-coupled-simulation-v0.1.0-readiness.json \
  --output-dir data/artifacts/nfl-touchdown-props-v0.1.0/evaluation \
  --evidence-kind real_nflverse_unqualified
```

The create-once output contains prices, metrics, an input manifest, and provenance
hashes. The command makes zero provider requests and uses zero paid credits.

## Next evidence boundary

The completed Week 1 cohorts did not include touchdown markets. Live touchdown
collection needs its own exact event/market/role scope and hard paid-credit cap;
earlier featured or passing authorizations are not broadened. The six-market scope
costs six market-region credits per event and role for one region. A smaller first
cohort should prefer the exact supported market subset actually offered for the
reviewed players.
