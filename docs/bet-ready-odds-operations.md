# Bet-ready odds operations

This repository remains simulated tracking only. In this document, "bet-ready"
means eligible to produce a non-zero paper recommendation under the active policy;
it never means automated wager placement.

## Current state on 2026-08-24

The last provider-reported The Odds API counter stored locally is 498 used and 2
remaining out of 500. The protected reserve is 12 credits, so new paid pulls fail
closed before the network call. Reading the CLI status, dashboard, database, or this
runbook does not contact The Odds API.

That exhaustion can explain missing priced recommendations when no current-day raw
primary payload is cached. It does not by itself prove why every prior card contained
no selection; canonical freshness, market availability, model edge, reconciliation,
and policy gates can independently downgrade a card.

The run-line model is implemented but not paper-promotion ready. Its locked 2025
predictive confirmation beat the logistic baseline and empirical prior by a small
log-loss margin, while its 2019-2021 closing-price diagnostic lost 129.13 units at
the default 3% edge (-3.55% ROI; 95% game-date bootstrap interval -6.82% to -0.38%).
It also lacks timestamp-aligned historical entry prices and has not passed the
current doubleheader subgroup or prospective CLV gates. Run-line output must remain
zero-stake watchlist data.

## Provider order and safety boundary

1. MLB Stats remains authoritative for game identity, schedule, scores, and settlement.
2. The Odds API remains the only primary actionable sportsbook feed.
3. A cached same-day The Odds API payload may preserve context, but stale prices
   force watchlist status.
4. SharpAPI is the first shadow fallback for complete full-game main-market pairs.
5. SportsGameOdds is the independent, object-metered tertiary shadow fallback.
6. API-Sports odds remain auxiliary disagreement evidence when the free entitlement
   permits the endpoint.
7. SportsDataIO trial values remain quarantined and can never price a card.
8. Firecrawl and Crawl4AI are context collectors only. Sportsbook pages are not an
   approved scraping fallback.

SharpAPI and SportsGameOdds fallback prices are deliberately non-actionable. Every
recommendation priced by either source is marked watchlist and assigned zero stake.
Provider availability must never silently relax model, freshness, or identity gates.

## Credit controls

- The Odds API cost is predicted from requested regions, markets, and historical
  windows before a request is claimed.
- A Postgres claim serializes concurrent consumers, enforces monthly and daily
  limits, and protects the configured reserve before any HTTP call.
- Returned `x-requests-last`, `x-requests-used`, and `x-requests-remaining` values
  reconcile local estimates after success or error.
- Terminal quota/authentication responses open a persistent circuit for the current
  billing period. Tests and health checks use injected transports and never probe the
  live endpoint.
- Scheduled paid pulls default to the morning stage only. T-60 and T-30 collect
  supplemental diagnostics, while T-5 requests only market families required by an
  open tracked position that lacks a closing line.
- SportsGameOdds reserves objects before calling the provider and is locally capped
  at three event requests per day and 2,500 objects per month.

Inspect local state without using credits:

```bash
uv run mlb-bot odds-credit-status
```

The Automation dashboard shows current-period usage, reserve, remaining balance,
last cost, and circuit state using only Postgres records.

## Promotion path

### Daily moneyline and total fallback

Collect at least 14 completed shadow slates before proposing an auxiliary-price
promotion PR. The review must establish:

- stable canonical matching, including zero doubleheader mismatches;
- complete complementary outcomes and exact line normalization;
- acceptable event and book coverage at the morning decision time;
- bounded staleness and documented delay behavior;
- no quota overruns or unexplained ledger drift;
- price disagreement and no-vig comparison against fresh The Odds API snapshots;
- successful primary-outage drills with every fallback card still forced to zero;
- settlement and closing-line identity remaining tied to the canonical game.

Promotion requires a separate policy PR. Start with paper tracking only, a provider
allowlist, per-market coverage minimums, hard stale-price rejection, and an immediate
rollback switch. Do not promote a fallback solely because the primary quota is empty.

### Full-game standard run line

Run-line paper promotion additionally requires the gates in
`docs/full-game-runline-model.md`: 30 completed 2026 shadow slates, 100 priced
candidates, at least 90% exact closing-line coverage, zero doubleheader mismatches,
25 completed prospective doubleheader games, zero provider quota overruns, stable
prospective calibration, and positive mean selected-team no-vig CLV. A newly trained
artifact must also pass the current locked-holdout subgroup gate. Passing those gates
authorizes an explicit paper-policy PR only.

## GitHub delivery stack

Merge in order and retarget each child to `main` after its parent merges:

1. PR #17 — primary quota ledger, reserve, error accounting, and circuit breaker.
2. PR #18 — scheduled refresh coalescing, cached payload reuse, and selective T-5 closes.
3. PR #19 — SharpAPI full-game main-market shadow fallback.
4. PR #20 — SportsGameOdds independent object-metered shadow fallback.
5. PR #21 — provider quota/circuit dashboard and this operational runbook.

All future tracked changes follow the repository's branch-and-PR contract in
`AGENTS.md` and `docs/engineering-workflow.md`. Never write directly to `main`.
