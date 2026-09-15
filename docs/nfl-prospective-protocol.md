# NFL prospective evidence protocol

Phase 6.1 defines a fail-closed, zero-stake protocol for collecting evidence that
was genuinely available before an NFL game. It supplies the immutable cohort,
fixed-cutoff capture schedule, separate credit authorization, availability ledger,
and prediction record needed by a later Phase 6.2 evidence review. It does not
claim the current NFL models are qualified, contact a sportsbook provider by
itself, or add wager placement.

## Frozen cohort

`prepare-prospective-cohort` writes a create-once JSON manifest. The manifest pins:

- the source commit and `nfl-game-pregame-v0.2.0` feature contract;
- the exact Phase 4, Phase 5.1, and Phase 5.2 readiness-card file hashes;
- one or more exact nflverse game IDs;
- cohort dates, snapshot roles, featured and prop markets, regions, and books;
- whether every model dependency was eligible when the cohort was frozen;
- zero-stake operation and the permanent absence of automated wager placement.

The manifest deliberately contains no credit budget. Provider activation requires
a separate, expiring, hash-bound authorization record with a positive hard cap.
Changing a game, dependency, market, role, source commit, or collection policy
requires a new cohort key; an existing cohort is never rewritten.

Protocol `nfl-prospective-v0.2.0` makes the exact game allowlist mandatory and
checks it again inside the atomic database reservation immediately before provider
transport. A canonical event outside the manifest is rejected before any network
request. Legacy v0.1 manifests remain readable for immutable audit history, but
new v0.1 cohorts cannot be created.

The registered local `nfl-2026-prospective-v3` v0.1 cohort covers the remaining
2026 regular season from September 10, 2026 through January 11, 2027. Its manifest hash is
`1f34d7479a5e651562c3b71bf19272d8e4b72494fc36cb1ead736b304848f639`. Earlier
v1/v2 records remain immutable but predate the final manifest-bound database
validation, so they are retained only as audit history and are not active operating
cohorts. The full-season v3 cohort remains unauthorized. New operational slices use
v0.2 exact-game cohorts instead. Local artifacts live under ignored
`data/nfl/prospective/`; the sanitized decision is in
[the Phase 6.1 readiness card](model-cards/nfl-prospective-v0.1.0-readiness.json).
The separate [prop-family readiness ledger](nfl-prop-readiness-ledger.md) now unifies
all six Phase 5.3 family decisions without authorizing any new capture.

## Capture schedule

The planner reads canonical nflverse events already stored in Postgres, filters them
to the manifest's exact game allowlist, and creates requests for `open`, `t72`,
`t24`, `t90`, `t30`, `t5`, and `close`. Featured
moneyline, spread, and total requests with the same kickoff are coalesced. Prop
requests are event-specific and are planned only when one unique The Odds API event
mapping already exists.

| Role | Target | Dispatch | Expiration |
| --- | --- | --- | --- |
| `open` | kickoff minus 7 days | 2 minutes before target | kickoff minus 72 hours |
| `t72` | kickoff minus 72 hours | 2 minutes before target | target |
| `t24` | kickoff minus 24 hours | 2 minutes before target | target |
| `t90` | kickoff minus 90 minutes | 2 minutes before target | target |
| `t30` | kickoff minus 30 minutes | 2 minutes before target | target |
| `t5` | kickoff minus 5 minutes | 2 minutes before target | target |
| `close` | kickoff minus 1 minute | 2 minutes before target | kickoff |

A request that misses its immutable expiration is recorded as missed. It is never
sent late or relabeled. Capture responses are restricted to the planned canonical
event IDs; an otherwise valid event outside that scope is quarantined as
`outside_capture_scope`. Existing Phase 2 timestamp, schema, identity, raw-payload,
idempotency, and post-kickoff controls remain authoritative.

## Two credit gates

A prospective request must pass both gates before the injected provider client can
be called:

1. an immutable cohort authorization exists, has not expired, and has enough of its
   hard budget left for the request's conservative expected cost;
2. the shared provider quota ledger and persistent circuit breaker also authorize
   the request under their monthly, daily, and protected-reserve policy.

The first gate atomically reserves a request key at most once. A retry cannot make a
second provider call. Provider, response-schema, or ingestion failures create
terminal capture results with conservative credit accounting. Authorization does
not make an unqualified model eligible and does not enable stakes.

Phase 6.1 intentionally shipped without a live-execution CLI. The separate
capture-activation change adds a dry-run-first adapter and a disabled-by-default
scheduler. Neither can bypass the immutable manifest authorization or shared quota
gate, and neither creates an authorization automatically.

## Prediction and availability records

An available prediction requires all frozen Phase 4/5 dependencies to be eligible
and preserves the exact feature snapshot, quote, book, selection, line, price,
model probability, no-vig probability, push mass, and cutoff timestamps. An
unqualified cohort can record only an explicit unavailable outcome and missing
reason; it cannot manufacture a quote or price. Database constraints reject a
prediction at or after canonical kickoff and every record is append-only.

All predictions contain `stake_units = 0`, `stakes_enabled = false`, and
`wager_placement_enabled = false`.

## Local preparation and dry run

These commands do not load the provider key or make network requests:

```bash
uv run nfl-bot prepare-prospective-cohort \
  --cohort-key nfl-2026-week1-dal-nyg-passing-v1 \
  --season 2026 \
  --nflverse-game-id 2026_01_DAL_NYG \
  --starts-at 2026-09-13T00:00:00Z \
  --ends-at 2026-09-14T00:20:00Z \
  --snapshot-role t90 \
  --snapshot-role close \
  --no-featured \
  --player-prop-market player_pass_attempts \
  --player-prop-market player_pass_completions \
  --player-prop-market player_pass_yds \
  --player-prop-market player_pass_tds \
  --player-prop-market player_pass_interceptions \
  --output-file data/nfl/prospective/nfl-2026-week1-dal-nyg-passing-v1/cohort-manifest.json

uv run nfl-bot register-prospective-cohort \
  --manifest-file data/nfl/prospective/nfl-2026-week1-dal-nyg-passing-v1/cohort-manifest.json

uv run nfl-bot prospective-capture-plan \
  --manifest-file data/nfl/prospective/nfl-2026-week1-dal-nyg-passing-v1/cohort-manifest.json \
  --as-of 2026-09-13T01:00:00Z
```

After the owner approves a specific manifest, market scope, positive credit cap,
and expiry, register the approval. Registration performs no provider I/O:

```bash
uv run nfl-bot register-prospective-authorization \
  --manifest-file data/nfl/prospective/active/cohort-manifest.json \
  --hard-credit-budget 6 \
  --approved-at 2026-09-10T22:30:00Z \
  --approved-by repository-owner \
  --approval-reference task-approval \
  --valid-until 2026-09-11T00:35:00Z

# Dry run: reports only requests whose safe windows are currently open.
uv run nfl-bot run-prospective-capture-cycle \
  --manifest-file data/nfl/prospective/active/cohort-manifest.json

# Live, still bounded by both credit gates and immutable request keys.
uv run nfl-bot run-prospective-capture-cycle \
  --manifest-file data/nfl/prospective/active/cohort-manifest.json \
  --execute
```

The `nfl-scheduler` Compose service polls every 30 seconds so two-minute dispatch
windows are not missed. It exits without network access unless
`NFL_PROSPECTIVE_CAPTURE_ENABLED=true`; the manifest must be mounted from the local
data directory and already registered with its separate authorization.

One primary manifest and up to seven comma-separated additional manifests can be
polled by the same scheduler. Startup loads and validates every manifest before a
cycle begins. Duplicate paths or cohort names fail closed, as does any overlap on
exact game, snapshot role, and market. Iteration order is stable, each cohort keeps
its own immutable authorization, and all requests share the atomic provider quota
and circuit-breaker gate. A missing authorization for one due cohort is reported
without suppressing a later independent cohort.

After a prop request reaches a terminal state, the local audit verifies that every
requested market was stored, player identities are canonical, at least one usable
over/under pair exists for every market/player, timestamps are cutoff-safe, and the
stored quote count agrees with the terminal result. It does not call the provider:

```bash
uv run nfl-bot prospective-prop-collection-audit \
  --manifest-file data/nfl/prospective/nfl-2026-week1-dal-nyg-passing-v1/cohort-manifest.json
```

The September 10 v2 dry run used 271 remaining canonical regular-season games, all
seven roles, one US region, and the three featured markets. Coalescing produced 816
planned requests with a conservative ceiling of 2,448 credits. It made zero provider
requests and spent zero credits. Four request windows were already missed at the
planning timestamp and 13 early roles were explicit planning blockers. Props were
not added to this cohort because no prop-market list or corresponding hard budget
was approved.

The first passing-only SF–LA close cohort subsequently captured all five passing
markets in one five-credit request. The local audit found 126 normalized quotes,
two canonical quarterbacks, six books, and 62 usable over/under groups. Two
additional book/player groups were one-sided offers and remain visible rather than
being fabricated into pairs. The exact-game DAL–NYG expansion then completed both
`t90` and `close`: passing used 10 credits and stored 212 quotes, while rushing
used four credits and stored 140 quotes. Every requested market, cutoff, identity,
stored-count, and minimum-player check passed; all rushing groups and the required
passing groups were two-sided. See
[the passing expansion readiness card](model-cards/nfl-prospective-passing-expansion-v0.1.0-readiness.json).

The next provider-free plan isolates DET–BUF receiving props at `t90` and `close`.
It requests only receptions and receiving yards, has no planning blockers, and has
a four-credit ceiling. Exact cohort `nfl-2026-week2-det-buf-receiving-v3`, manifest
hash `6ad80852ce425d74a88b4c079282579d7c588e0f3e349c85b47bc82926952b04`,
is registered but remains unauthorized pending the owner-approved four-credit cap
and September 18 00:15 UTC expiry. The superseded v1/v2 local records are retained
only as immutable audit history and must not be activated.

## Activation checklist

Live prospective collection remains blocked until all of the following are true:

- the repository owner states an exact positive maximum credit amount, approved
  market set, and authorization expiry;
- the dry-run ceiling for the activated slice is at or below that hard cap;
- a non-expired authorization is registered for the exact cohort manifest hash;
- the shared quota ledger reports enough balance above its protected reserve and
  its circuit is closed;
- canonical events and any required provider-event/player mappings are unique;
- the execution adapter and disabled-by-default scheduler wiring are reviewed and
  deployed from their focused PR;
- fixture failure drills, migration replay, full repository checks, PR CI, and final
  `main` CI are green.

The owner can approve a smaller, explicitly bounded role/market cohort instead of
the full 2,448-credit plan. Silence, a restored account, or a successful dry run is
not authorization.

## Phase 6.2 boundary

Phase 6.2 begins only after the cohort has accumulated outcomes and genuine closing
quotes. It will compute availability, freshness, mapping coverage, calibration,
interval coverage, edge decay, CLV, realized zero-stake ROI, drawdown, and subgroup
sample counts against predeclared gates. Missing or unqualified predictions remain
in every denominator. Phase 6.2 cannot promote a model by itself. The separate
Phase 6.3 policy may emit a manual-execution-only `BET` after every model, evidence,
market, price, and risk gate passes; otherwise it emits `PASS`. It never submits an
order.
