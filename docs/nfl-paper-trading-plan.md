# NFL paper-trading implementation plan

Status: active implementation

Owner: repository owner

Current implementation branch: `codex/nfl-paper-settlement`

Plan version: `nfl-paper-plan-v0.1.0`

Approved: 2026-09-21

## Objective

Build a prospective, zero-dollar NFL paper-trading workflow that can evaluate the
current research models without weakening the promotion gates used by the production
`BET`/`PASS` decision layer.

The workflow must preserve every planned observation. Each declared event, cutoff,
market, participant, and selection produces exactly one of:

- `PAPER_BET`: point-in-time prediction and price evidence passed the paper policy;
- `PASS`: the opportunity was modelled and priced, but failed an edge or risk gate;
- `UNAVAILABLE`: a required model, feature, identity, price, rule, or context input
  was absent or invalid.

All three states remain in the prospective denominator. A missing observation is
never dropped, backfilled with future information, or relabelled after kickoff.

## Safety boundary

Paper evaluation and production decision support are separate release states.

- A research model may emit a zero-dollar `PAPER_BET` before model promotion.
- A `PAPER_BET` is permanently `live_action_eligible = false`.
- Cash stake and cash profit are always zero.
- Order submission is always disabled.
- No venue credentials, custody fields, funding path, or order transport belongs in
  this workflow.
- The existing production decision policy remains unchanged: an actionable `BET`
  still requires all model, prospective-evidence, market, price, and risk gates.
- Historical paper records never become production `BET` records retroactively.

The existing `nfl_prospective_predictions` contract remains fail-closed. It will not
be relaxed to admit unqualified available predictions. Research-only predictions
will use a separate immutable paper namespace.

## Initial policy

The first cohort uses a 100-unit virtual bankroll and records two parallel views:

1. a flat one-unit stake for comparable ROI across models and markets;
2. a quarter-Kelly policy stake capped at one unit for risk analysis.

Both are hypothetical units. `cash_stake_usd`, `cash_profit_usd`, and every real-order
field remain zero or false.

The first activated family is full-game moneyline. Public Polymarket snapshots are
the preferred first price source because they consume no paid sportsbook credits.
Sportsbook and prop cohorts remain subject to the exact-game manifest, expiring
authorization, and hard provider-credit budget already defined by the prospective
protocol.

For Polymarket NFL moneylines, a tie settles each team contract to $0.50 rather
than behaving like a sportsbook push. Paper value is therefore
`P(win) + 0.5 * P(tie)`. The frozen policy applies the public sports taker-fee
formula at five-decimal precision, a one-cent slippage reserve, and a 2.5-cent
minimum net edge. Rules must also be present in the immutable market payload and
match the frozen winner, overtime, and tie phrases. The reference semantics were
verified against an [official NFL market](https://polymarket.us/sports/nfl/nfl-phi-ten-2026-09-20)
and the [official fee schedule](https://help.polymarket.com/en/articles/13364478-trading-fees)
on 2026-09-22. Missing rule text fails closed to `PASS`.

## Immutable evidence chain

Every paper decision must be reproducible from this chain:

```text
frozen exact-game cohort
  -> paper run manifest and policy hash
  -> point-in-time feature snapshot
  -> research-only model prediction
  -> exact pregame quote or explicit missing reason
  -> PAPER_BET / PASS / UNAVAILABLE
  -> independent closing quote
  -> versioned official-result settlement
```

Each layer stores its own deterministic key and SHA-256 digest. References use the
canonical NFL event ID and immutable source rows. Database triggers reject
post-kickoff creation, cross-event provenance, conflicting market identity, nonzero
cash values, and updates or deletes.

## Pull-request sequence

### 1. Immutable ledger and storage

Branch: `codex/nfl-paper-ledger`

Deliverables:

- paper run, prediction, decision, and settlement tables;
- database validation and append-only triggers;
- explicit `PAPER_BET`, `PASS`, and `UNAVAILABLE` constraints;
- versioned corrections through appended settlement versions;
- idempotent storage and read APIs;
- migration replay and contract tests;
- this official plan.

No model scoring, provider call, scheduler, dashboard, or order path is in scope.

### 2. Research-only prediction runner

Branch: `codex/nfl-shadow-predictions`

Deliverables:

- materialize the frozen point-in-time feature contract;
- load only a trusted artifact whose digest matches the run manifest;
- produce an available or unavailable prediction before kickoff;
- record model probability, push mass, eligibility flags, and missing reasons;
- adversarial tests for future records, mismatched events, and artifact drift.

The current challenger remains research-only even when it can generate a paper
prediction.

The runner is provider-free and operates once per exact game at T-90. It projects
the frozen baseline columns from the immutable v0.2 feature snapshot into the
reviewed v0.1 distribution artifact, verifies the artifact bytes against the
policy-pinned SHA-256 before deserialization, and then applies the locked 90/10
calibration challenger. Home and away are both declared in advance; tie probability
is stored as push mass.

The reviewed executable artifact is not committed and is not present in a default
checkout. That state produces two `UNAVAILABLE` predictions with
`model_artifact_missing`; it never triggers a fallback score. Supplying the artifact
requires the exact digest pinned in
`docs/model-policies/nfl-paper-moneyline-v0.1.0.json`.

Provider-free preview:

```bash
uv run nfl-bot paper-shadow-predictions \
  --manifest-file /path/to/frozen-cohort.json \
  --nflverse-game-id 2026_03_SEA_LA \
  --observed-at 2026-09-27T18:35:00Z
```

Add `--model-artifact /trusted/path/model.joblib` to score when the exact reviewed
artifact is present, and add `--write` only at the predeclared cutoff to append the
run and its two predictions.

### 3. Automatic paper-card engine

Branch: `codex/nfl-paper-cards`

Deliverables:

- deterministic prediction/quote matching;
- paper edge, freshness, spread, liquidity, rule, and sizing policy;
- one terminal decision for every manifest selection;
- dry-run-first CLI and idempotent scheduled execution;
- T-90 decision creation and close-only CLV collection;
- provider-free fixture and failure tests.

The engine cannot import or call an authenticated order client.

The implemented engine uses the earliest structurally valid quote tied to the
prediction's exact event, selection, market, line, role, and requested timestamp.
It never selects a later quote because its price is better. A priced opportunity
becomes `PASS` when freshness, spread, liquidity, rule, fee-adjusted edge, or sizing
gates fail. A missing or invalid quote remains pending through the five-minute
capture grace period and then becomes `UNAVAILABLE`. Available model predictions
can therefore terminate honestly without weakening the immutable prediction row.

Sizing records both the fixed one-unit view and an exact win/tie/loss expected-log
Kelly solution, quarter-sized and capped at one unit from the 100-unit virtual
bankroll. All cash and order fields remain zero or false.

Dry-run one stored model run, then append its terminal decisions:

```bash
uv run nfl-bot paper-card --run-key <immutable-run-key>
uv run nfl-bot paper-card --run-key <immutable-run-key> --write
```

The cohort cycle and scheduler are also dry-run/disabled by default:

```bash
uv run nfl-bot paper-card-cycle --cohort-key <frozen-cohort-key>

NFL_PAPER_CARD_ENABLED=true \
NFL_PAPER_CARD_COHORT_KEY=<frozen-cohort-key> \
uv run nfl-bot paper-card-scheduler --cohort-key <frozen-cohort-key>
```

The public Polymarket scheduler must capture `t90` before this scheduler runs.
Include `close` in the frozen cohort so the existing public scheduler captures the
same venue/market/side at T-1 minute. A close snapshot is reserved for Phase 4 CLV
and can never replace or revise the T-90 entry decision.

### 4. Settlement and evaluation

Branch: `codex/nfl-paper-settlement`

Deliverables:

- official NFL outcome and player-stat grading;
- win, loss, push, void, and unavailable handling;
- venue-rule versioning;
- same-venue, same-market closing-line comparison;
- flat and policy-sized hypothetical returns;
- Brier score, log loss, calibration, CLV, availability, subgroup, and drawdown
  reporting;
- appended Thursday correction settlements without editing prior evidence.

ROI is descriptive evidence and cannot promote a model by itself.

The initial moneyline implementation consumes the immutable reports already emitted
by the current-season NFLVerse postgame, overnight, and Thursday correction jobs.
Final schedule scores are accepted only when play-by-play independently reaches a
final clock and matches the schedule score. The report, schedule asset, official
observation, settlement policy, complete settlement basis, and resulting row are all
SHA-256 bound.

Polymarket ties are recorded as `tie` with a $0.50 contract payout. They are not
mislabelled as zero-profit sportsbook pushes. Hypothetical return uses the exact
T-90 decision's slippage-adjusted contract cost and rounded fee. Closing-line value
uses the earliest structurally valid T-1 `best_ask` for the same Polymarket market
and side; a missing close remains explicit and never blocks outcome grading.

The NFLVerse refresh now preserves content-addressed schedule and player-stat assets
for reproducible grading. The player-stat grader covers the passing, rushing,
receiving, kicking, touchdown, and defensive market keys already declared by the
repository. Prop settlement remains dormant until each corresponding family reaches
the paper-card rollout; the grader does not manufacture prop decisions.

Dry-run one stored run, then append its settlements:

```bash
uv run nfl-bot paper-settlement \
  --run-key <immutable-run-key> \
  --refresh-report data/nflverse/current_season/2026/audits/overnight/<report>.json

uv run nfl-bot paper-settlement \
  --run-key <immutable-run-key> \
  --refresh-report data/nflverse/current_season/2026/audits/overnight/<report>.json \
  --write
```

The cohort cycle is also dry-run first. The disabled-by-default scheduler scans only
stored NFLVerse reports and makes no provider request:

```bash
uv run nfl-bot paper-settlement-cycle \
  --cohort-key <frozen-cohort-key> \
  --refresh-report <report.json>

NFL_PAPER_SETTLEMENT_ENABLED=true \
NFL_PAPER_SETTLEMENT_COHORT_KEY=<frozen-cohort-key> \
uv run nfl-bot paper-settlement-scheduler \
  --cohort-key <frozen-cohort-key> \
  --nflverse-output-dir data/nflverse
```

Weekly evaluation is derived from the latest appended settlement version while
retaining every `PAPER_BET`, `PASS`, and `UNAVAILABLE` in the denominator:

```bash
uv run nfl-bot paper-evaluation \
  --cohort-key <frozen-cohort-key> \
  --output-file data/nfl/paper/evaluations/<immutable-report>.json
```

### 5. Dashboard and operations

Branch: `codex/nfl-paper-dashboard`

Deliverables:

- scheduled, open, and settled paper cohorts;
- decision and missing-reason counts;
- provenance and eligibility badges;
- CLV, calibration, returns, subgroup, and capture-health views;
- provider-credit usage with zero-credit public captures distinguished from paid
  sportsbook requests.

## Operating schedule

| Window | Operation |
| --- | --- |
| Monday | Settle prior games; audit schedule, PBP, player-stat, and snap completeness |
| Tuesday | Freeze exact games, market family, model, policy, rules, and artifact hashes |
| Wednesday / T-24 | Build preliminary features and publish an availability report |
| T-90 | Refresh inputs and create immutable paper decisions |
| Pregame close | Capture a closing quote for CLV; never revise the T-90 decision |
| Postgame / overnight | Refresh NFLVerse and append provisional settlements |
| Thursday | Apply official stat corrections and append corrected settlement versions |
| Weekly review | Publish calibration, CLV, availability, subgroup, and risk results |

If an implementation or capture job misses its predeclared window, it records
`UNAVAILABLE`. It does not create a late paper ticket.

## Family rollout

Families activate one at a time:

1. moneyline;
2. spread;
3. total;
4. passing props;
5. rushing props;
6. receiving props;
7. kicking props;
8. touchdown props;
9. defensive props.

Operational stability requires two consecutive prospective cohorts with:

- zero leakage, timestamp, identity, or cross-event provenance violations;
- 100% reproducible settlements for recorded decisions;
- at least 90% of planned observations captured or explicitly unavailable;
- no unexplained provider-credit or market-rule discrepancies.

Operational stability permits the next family to start collecting. It does not
promote the current family for production decision support. Promotion continues to
use the predeclared Phase 6 sample, calibration, subgroup, artifact-provenance, and
prospective-evidence gates.

## Pilot timing

Week 3 may be used as a public-moneyline pilot only if the ledger, prediction runner,
and paper-card engine merge before the frozen cohort's first cutoff. Otherwise Week
3 is an infrastructure and availability rehearsal and Week 4 is the first official
cohort. No Week 3 decision will be backfilled.

The first public pilot needs no provider credentials or paid credits. Any later
Sportsbook or prop activation requires a separate owner approval naming the exact
manifest hash, games, roles, markets, positive credit cap, and expiration.

## Completion ledger

| Deliverable | State |
| --- | --- |
| Official plan and safety boundary | Merged in PR 74 |
| Immutable paper ledger | Merged and release-tested in PR 74 |
| Research prediction runner | Merged in PR 75 |
| Paper-card engine and scheduler | Merged in PR 76 |
| Settlement and evaluation | Implemented on `codex/nfl-paper-settlement`; PR pending |
| Dashboard and operations | Planned |
| First official cohort | Not started |
| Any model promotion | Blocked pending prospective evidence |
