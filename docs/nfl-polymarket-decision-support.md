# NFL Polymarket BET/PASS decision support

This layer uses only Polymarket US public market data. It does not accept account
credentials, call an authenticated account or order endpoint, or submit, change,
or cancel a wager. A `BET` is a model decision for the owner to review and enter
manually; `PASS` always carries zero recommended risk.

## Efficient public collection

`collect-polymarket-nfl` is provider-free by default. Its dry run reads canonical
NFL events from local Postgres and reports the maximum request count without
contacting Polymarket. `--execute` makes one public league-events request, matches
events to nflverse by the exact pair of canonical teams and kickoff within 15
minutes, and selects at most one full-game contract in each supported family:

- moneyline (`football_team_full_game_winner`);
- spread (`football_team_full_game_spread`);
- game total (`football_team_full_game_total`).

When an exact model/reference line is supplied, the closest spread or total is
selected. Otherwise, the most nearly at-the-money contract is selected. Period,
team-total, alternate, future, and unmatched markets are excluded from price
evidence. This reduces a slate containing hundreds of alternate contracts to at
most three book requests per game. A failed book request may make one lightweight
BBO fallback request. These public requests consume no sportsbook credits and do
not require Firecrawl.

The long/YES side uses the public book's best bid and ask. The short/NO side is
normalized as `NO bid = 1 - YES ask` and `NO ask = 1 - YES bid`. Only the ask is
treated as an immediately executable buy price. Top-of-book quantity, provider
observation time, local fetch time, exact requested cutoff, canonical kickoff, raw
payload reference, and a content hash accompany every stored NFL snapshot.
Migration `025_nfl_polymarket_decisions.sql` makes those NFL snapshots append-only.

```bash
# Zero-network request plan.
uv run nfl-bot collect-polymarket-nfl \
  --start-at 2026-09-17T00:00:00Z \
  --end-at 2026-09-19T00:00:00Z \
  --snapshot-role t24 \
  --requested-snapshot-at 2026-09-17T00:15:00Z

# Public capture. Omit --write to inspect sanitized coverage without persistence.
uv run nfl-bot collect-polymarket-nfl \
  --start-at 2026-09-17T00:00:00Z \
  --end-at 2026-09-19T00:00:00Z \
  --snapshot-role t24 \
  --requested-snapshot-at 2026-09-17T00:15:00Z \
  --execute --write
```

Fixed roles retain the existing NFL cutoff definitions. `manual` is available for
an explicitly timed research observation, but it does not substitute for a missing
prospective role or closing quote.

### Exact-cutoff scheduler

`polymarket-nfl-cycle` loads one or more immutable Phase 6.1 cohort manifests and
derives public main-market jobs from their exact game allowlists, roles, targets,
and no-backfill windows. It does not need the cohort's separate Odds API credit
authorization because it cannot contact that provider. Durable `automation_runs`
claims make each exact event-set/role/target scope at-most-once across restarts and
across manifests that happen to reference the same cutoff.

```bash
# Zero-network view of jobs due at an explicit clock.
uv run nfl-bot polymarket-nfl-cycle \
  --manifest-file data/nfl/prospective/nfl-2026-week2-det-buf-receiving-v3/cohort-manifest.json \
  --as-of 2026-09-17T22:43:00Z

# Execute only jobs currently inside their frozen window.
uv run nfl-bot polymarket-nfl-cycle \
  --manifest-file data/nfl/prospective/nfl-2026-week2-det-buf-receiving-v3/cohort-manifest.json \
  --execute
```

The optional Compose profile polls every 30 seconds. It remains disabled unless
`NFL_POLYMARKET_CAPTURE_ENABLED=true`; the primary manifest path and optional
comma-separated additional manifests are supplied through
`NFL_POLYMARKET_MANIFEST_FILE` and `NFL_POLYMARKET_ADDITIONAL_MANIFEST_FILES`.
An unmatched game or an incomplete priced side set marks the durable job as an
error and permits only bounded retry attempts inside the original window.

## BET/PASS policy

The `nfl-polymarket-bet-pass-v0.1.0` policy fails closed. `BET` requires all of:

- the specific model and its prospective evidence are promotion-eligible;
- the exact market rules have been reviewed and the event/selection identity is
  matched;
- the quote is pre-kickoff, no more than three minutes old, two-sided, no wider
  than the configured spread ceiling, and has sufficient top-of-book quantity;
- model probability exceeds executable price plus the configured slippage buffer,
  the current Polymarket taker-fee estimate, and the minimum net-edge margin;
- fractional Kelly sizing remains above the minimum useful size after the bankroll,
  per-decision, bankroll-fraction, and visible-liquidity caps.

The fee estimate uses `fee = 0.05 × contracts × price × (1 - price)` and banker's
rounding to five decimal places. The decision records the current executable price, the maximum
price that still clears the edge gate, expiry, estimated fee, net edge, reasons,
and policy-capped exposure. Any failed or missing condition returns `PASS` with
zero contracts and zero dollars.

```bash
uv run nfl-bot bet-pass-decision \
  --candidate-file data/nfl/decisions/candidate.json \
  --quote-file data/nfl/decisions/polymarket-quote.json \
  --maximum-risk-usd 10
```

`--write` appends the decision to `nfl_bet_pass_decisions`. The database rejects a
`BET` whose gates, price, edge, positive exposure, manual-execution flag, or
no-order-submission flag are inconsistent. It also rejects edits and deletes.

## Current state and next activation steps

The interface can represent `BET` or `PASS`, but the current NFL model cards and
prospective cohorts are still statistically unqualified. Operational decisions
therefore remain `PASS`/zero-stake until Phase 6.2 completes the predeclared sample,
calibration, CLV, drawdown, availability, and subgroup gates.

Public snapshots can now be scheduled at the same approved NFL cutoffs. The next
implementation steps are to attach verified settlement/rules evidence, generate
candidate/quote inputs directly from immutable model predictions and snapshots,
and expose the resulting manual decision ticket and user-reported fill
reconciliation in the dashboard. Authenticated order submission remains out of
scope.
