# MLB Prediction Model v0.3

## Decision

The production model is now a probability-first, market-anchored hybrid rather
than a standalone logistic/ridge model. The independent model estimates the
baseball outcome; the no-vig sportsbook consensus supplies the strongest public
prior; the pricing layer recommends a bet only when the model's residual signal
moves the consensus probability far enough to clear an explicit EV gate.

This follows the research report's strongest conclusions: calibration matters
more than classification accuracy for wagering, market odds are a benchmark and
useful feature, structured tabular ensembles are a better fit than premature deep
learning, and the prediction layer must be separated from the decision layer.

## Architecture

- Moneyline baseball model: 30% regularized logistic regression plus 70%
  histogram gradient boosting. This blend was selected on 2024 validation data
  and then checked once on the untouched 2025 holdout.
- Totals mean model: 45% ridge regression plus 55% Poisson-loss histogram
  gradient boosting.
- Totals distribution: negative binomial with dispersion learned from 2024-2025
  out-of-sample residuals. Over, under, and push probabilities are priced
  separately; integer-line pushes are no longer treated as losses.
- Market anchor: the decision probability uses 20% independent model and 80%
  median no-vig book consensus for moneylines; totals use 30% model conditional
  probability and 70% no-vig consensus.
- Selection: 3% EV creates a watchlist candidate. Promotion gates are 5% for
  moneylines and 7.5% for totals. Stale odds and context/CLV guardrails can
  downgrade a promoted candidate.
- Moneyline price ceiling: odds longer than +150 are diagnostic-only and cannot
  enter the tracked paper ledger, regardless of modeled EV. This bounds the
  low-win-probability tail while prospective calibration and CLV evidence mature.
- Sizing: quarter Kelly, capped by the existing per-ticket, per-game, and daily
  bankroll limits.
- Deployment: evaluation remains fixed at train through 2023, validation 2024,
  and holdout 2025. After metrics are recorded, the deployable artifact is refit
  on all 22,764 completed games through 2025.

## Evidence

| Metric | v0.2 validation | v0.3 validation | v0.2 holdout | v0.3 holdout |
|---|---:|---:|---:|---:|
| Moneyline Brier | 0.2449 | 0.2441 | 0.2460 | 0.2450 |
| Moneyline log loss | 0.6829 | 0.6812 | 0.6852 | 0.6830 |
| Moneyline accuracy | 56.61% | 56.57% | 54.81% | 55.47% |
| Totals MAE | 3.4172 | 3.4136 | 3.6002 | 3.6012 |

The important improvement is probability quality, not a large accuracy jump.
Totals point-error improvement is negligible; the substantive totals change is
the coherent probability distribution and correct handling of pushes.

The cleaned 2017-2021 closing-line walk-forward backtest produced:

| Gate | Bets | ROI |
|---|---:|---:|
| All candidates at EV >= 3% | 4,580 | +1.56% |
| Moneyline EV >= 5% | 1,202 | +4.43% |
| Totals EV >= 7.5% | 503 | +1.57% |

These results are research evidence, not a profit claim. The archive ends in
2021, uses closing prices as entry prices, and has no priced 2022-2025 holdout.
Thresholds therefore remain paper-trading gates until modern forward results and
closing-line value confirm them.

## Gap Status After This Build

1. **Pregame context: implemented.** Every scoring path now refreshes weather,
   official lineups, probable pitchers, transactions, and bullpen workload.
   Started games are excluded, same-day doubleheader workload is included, and
   a refresh failure forces diagnostic-only, zero-stake watchlist output.
2. **Game-relative automation: implemented, rollout pending.** The scheduler
   plans morning, T-60, T-30, T-5, and nightly jobs with durable run keys,
   leases, bounded retries, cohort-specific closing lines, and at-most-once
   scheduled Telegram delivery. Do not enable it until the separate host 08:00
   automation is disabled.
3. **Docker runtime: implemented and verified.** Postgres, migrations, worker,
   and scheduler are defined in Compose with explicit timezone, host UID/GID,
   persistent data, rotating logs, schema health checks, and worker readiness
   against the trained v0.3 artifact.
4. **Live lineup and weather depth: partially implemented.** Fresh weather now
   fills the existing live mart fields, while confirmed lineup IDs and bullpen
   state are stored and enforced as context guardrails. Statcast lineup and
   bullpen feature builders exist, but they are not promoted into the champion
   until point-in-time history and ablation tests demonstrate improvement.
5. **Modern historical odds: foundation implemented; data purchase pending.**
   The resumable, quota-capped pipeline now targets the same morning/T-60/T-30/
   T-5 decisions as production and builds a leakage-safe no-vig price mart.
   The remaining blocker is acquiring the 2022-2025 paid snapshots and running
   the recent priced holdout.
6. **Statcast feature depth: foundation implemented; backfill and promotion
   pending.** Cached-file materialization and strict-cutoff starter, lineup, and
   bullpen features are ready. Travel, umpire, catcher, and park/weather
   interactions remain challenger families and must earn promotion out of
   sample—not be added merely because they are available.
7. **Policy selection needs nested validation.** Model weights and EV gates must
   be chosen in an inner walk-forward window and evaluated once in an outer
   priced holdout. The current archive cannot fully support that split.
8. **Telegram lifecycle is only partly complete.** The message exposes hybrid,
   raw-model, and market probabilities plus guardrail reasons, and scheduled
   morning delivery is now at-most-once. The next step is editing or
   superseding that message when a later refresh changes a pitcher, lineup,
   price, or recommendation status.
9. **Monitoring still needs model-level service objectives.** Runtime health,
   schema readiness, and durable job results now exist. Alerts are still needed
   for missing games, stale odds/context, unmatched events, feature drift,
   calibration by probability bin, CLV by market/side, recommendation coverage,
   job duration, and consecutive failed schedules.

## Recommended Build Order

1. Obtain timestamped 2022-2025 odds and run nested walk-forward selection with
   a true recent priced holdout before changing market weights or EV gates.
2. Materialize the bounded Statcast archive and run starter, lineup, and bullpen
   feature families through historical/live parity and leakage tests.
3. Add each feature family as a challenger and promote it only when it improves
   calibration and does not regress the untouched priced holdout or CLV.
4. Add champion/challenger promotion, rollback, drift alerts, and a model card
   tied to exact data, code, policy, and artifact versions.
5. Add Telegram card supersession plus model/data service-level alerts, then
   cut over from the host automation to the verified Docker scheduler.

Deep learning should wait until pitch-, plate-appearance-, or tracking-level
sequence data is reliably available. On the current tabular dataset, the tested
tree/linear ensemble is stronger, easier to calibrate, and easier to audit.
