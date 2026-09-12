# NFL Phase 6 prop-family readiness ledger

The Phase 6 readiness ledger gives operations one fail-closed view of all six
independent Phase 5.3 family cards. It distinguishes three states that must not be
collapsed:

- implementation is ready for zero-I/O cohort planning;
- real timestamp-matched evidence is ready for zero-stake review; and
- provider capture has a separate exact authorization.

The current September 12 audit finds six of six family implementations and 22 base
markets available for planning, but zero of six families have qualified real
evidence. The ledger authorizes no markets, has a zero credit cap, makes no network
or database calls, and cannot enable staking or wagering.

## Inputs and failure behavior

The builder reads the passing, rushing, receiving, kicking, touchdown, and
defensive readiness cards from local JSON files. For each family it verifies:

- the exact evaluator version and market set;
- accepted implementation gates;
- zero-stake operating state;
- a typed upstream dependency decision and real-evidence decision;
- the family's own readiness flag;
- a permanent no-promotion decision; and
- nonnegative provider-credit provenance.

A missing family, added/removed market, changed version, nonzero stake, unaccepted
implementation, or malformed evidence decision stops the audit. The output is
semantic-hash-bound and create-once.

## Schedule and authorization boundary

The ledger records the full fixed-cutoff protocol: `open`, `t72`, `t24`, `t90`,
`t30`, `t5`, and `close`. This does not schedule or fund those requests. A future
cohort still needs exact event IDs, market keys, roles, region/book scope, expiry,
and a separately approved positive credit cap before the existing Phase 6 transport
can run.

Public collection remains the efficient default: nflverse for schedules,
play-by-play, identities, rosters, depth/injury context, and historical labels;
Open-Meteo for venue weather. Sportsbook transport is reserved only for immutable
point-in-time prices that public sources cannot supply. Firecrawl is not needed for
these structured feeds and is not used by this audit.

## Offline command

```bash
uv run nfl-bot prop-readiness-ledger \
  --as-of 2026-09-12T01:20:00Z \
  --output-file data/artifacts/nfl-prop-readiness-v0.1.0/ledger.json
```

The command reports six implemented families, 22 markets, zero qualified real
families, zero provider requests, and zero paid credits with the currently
committed cards.

## What remains

The ledger does not repair the Phase 4 point-in-time evidence gap. It also cannot
complete Phase 6.2 before fixed-cutoff cohorts accumulate enough real outcomes,
quote availability, calibration, CLV, drawdown, and subgroup samples. Those are the
two standing critical-path items for the overall NFL model.
