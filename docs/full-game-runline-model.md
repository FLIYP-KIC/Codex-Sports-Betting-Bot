# Full-game standard run-line model

## Scope and operating mode

This model estimates the probability distribution for the three mutually exclusive
full-game margin classes:

- `AWAY_2_PLUS`
- `ONE_RUN_GAME`
- `HOME_2_PLUS`

That distribution produces coherent standard `-1.5/+1.5` cover probabilities. It
does not price alternate run lines, first-three, first-five, or live markets. All
run-line recommendations are forced to watchlist status with zero stake. Nothing
in this path places a wager.

The design uses the local deep-research report, *Prediction Models - OpenAI Deep
Research*, as its research synthesis. Its implementation choices are also grounded
in the following primary or authoritative references:

- Gneiting and Raftery's treatment of strictly proper scoring rules motivates
  optimizing multiclass log loss and reporting Brier-family diagnostics rather
  than selecting a model from betting ROI alone:
  <https://doi.org/10.1198/016214506000001437>
- Scikit-learn's calibration guidance motivates using independent, chronologically
  later data for calibrator fitting and evaluation:
  <https://scikit-learn.org/stable/modules/calibration.html>
- NGBoost provides distributional-forecasting context for the score-distribution
  challenger; this implementation uses negative-binomial home and away score
  models rather than importing NGBoost itself:
  <https://proceedings.mlr.press/v119/duan20a.html>
- MLB's definitions of xERA and xwOBA document potentially useful Statcast inputs,
  but these features remain excluded until point-in-time backfills pass leakage and
  ablation checks:
  <https://www.mlb.com/glossary/statcast/expected-era> and
  <https://www.mlb.com/glossary/statcast/expected-woba>.

The recent run-line preprint at <https://arxiv.org/abs/2511.02815> is treated as
hypothesis evidence only. Its mined probability cutoffs are not recommendation
thresholds.

## Identity version 2 prerequisite

Historical odds are usable only after a source event maps one-to-one to a canonical
Retrosheet game key. The version-2 resolver builds events before market rows and
uses, in order, team/date candidates, a validated game number, a unique final-score
fingerprint, and a unique two-team starter fingerprint. Final scores are used only
inside this offline identity resolver and never enter model features.

Unmatched, ambiguous, invalid, and conflicting source events are quarantined. A
priced run-line backtest fails closed unless every input row explicitly declares
`historical_odds_identity_version=2` and `mapping_status=matched`. Version-1 raw and
staged artifacts remain available for audit, but their results are not compared to
version 2.

## Model and weighting

The ensemble contains:

1. regularized multinomial logistic regression;
2. multiclass histogram gradient boosting;
3. independent home/away negative-binomial score simulation.

Weights are nonnegative, sum to one, and are learned by minimizing multiclass log
loss on expanding-season out-of-fold predictions for 2019-2023. Component
hyperparameters are chosen inside chronological folds. No component or feature
percentage is hard-coded into production logic.

Calibration candidates are identity, scalar temperature scaling, regularized vector
scaling, and one-vs-rest isotonic with simplex renormalization when sample counts are
sufficient. Calibration is fit and selected on blocked portions of 2024. The chosen
calibrator is locked before the 2025 confirmation evaluation. Because 2025 informed
the design audit, 2026 shadow data is the untouched prospective promotion window.

The artifact stores component weights, fold boundaries and metrics, calibrator
details, raw and calibrated probabilities, feature schema, identity audit status,
and the historical-odds identity version.

## Odds and decision probabilities

The Odds API is the primary live pricing feed. A book contributes only when it offers
an exact complementary standard `-1.5/+1.5` pair for the same canonical event.
Alternate, stale, mismatched, or single-sided markets are rejected. The selected
book is left out of the median no-vig consensus benchmark.

Cards preserve these separate values:

- `base_model_probability`: ensemble probability before calibration;
- `calibrated_model_probability`: post-calibration model probability;
- `market_consensus_probability`: leave-one-selected-book-out no-vig consensus;
- `decision_probability`: probability actually used for the shadow decision;
- `model_probability`: backward-compatible alias for `decision_probability`.

No timestamp-specific model/market blend is active. Morning, T-60, T-30, and T-5
snapshots are accumulated so each blend can later be trained and assessed against
both model-only and market-only baselines without timestamp leakage.

## Latest reproducibility audit

The 2026-08-18 identity-v2 rebuild learned a 50% histogram-gradient-boosting,
42% multinomial-logistic, and 8% negative-binomial-score blend. Temperature
scaling won blocked 2024 calibration selection. These are artifact results, not
hard-coded production percentages; every retraining run must relearn and store its
own weights.

On the locked 2025 confirmation window, the calibrated ensemble log loss was
`1.085585`, compared with `1.087862` for the independently calibrated logistic
baseline and `1.095758` for the empirical prior. Brier score was `0.657862` and
ECE was `0.019918`.

The point-estimate predictive improvement did not translate into historical betting
profitability; no uncertainty test establishes that the small log-loss difference is
statistically meaningful.
The model-only, identity-v2 priced shadow evaluation found 5,756 priced OOF games
and selected 3,633 sides at the default 3% edge. It returned `-129.13` units
(`-3.55%` ROI), with a game-date block-bootstrap 95% interval from `-6.82%` to
`-0.38%`. This negative result is a promotion blocker, not a threshold-tuning
invitation. It reinforces the requirement for prospective CLV, calibration, and
timestamp-matched market-blend evidence.

## Evaluation and promotion

Predictive evaluation reports multiclass log loss, Brier score, ranked probability
score, classwise tail Brier, ECE, calibration slope/intercept, and subgroup
stability. The historical priced diagnostic reports yield/ROI, drawdown, and
game-date block-bootstrap intervals; it cannot report CLV because it has no
timestamp-aligned entry prices. Prospective shadow tracking separately reports CLV.
The priced diagnostic uses the model-only probability and archived closing prices,
which are an evaluation benchmark rather than a deployment-realistic entry backtest
or a training feature.

The current offline gate also requires at least 100 locked-holdout doubleheader games
and doubleheader ECE no more than 0.03 above overall ECE. The existing v0.1.0
artifact predates that gate and fails both checks (56 games; 0.092838 subgroup ECE
versus 0.019918 overall ECE), so it cannot be promoted without a new reviewed
training run and adequate subgroup evidence.

Promotion remains fail-closed and non-automatic. The dashboard requires at least:

- 30 completed 2026 shadow slates;
- 100 priced candidates;
- 90% exact closing-line coverage;
- zero doubleheader identity mismatches;
- 25 completed prospective doubleheader games;
- zero provider quota overruns;
- stable prospective calibration;
- positive mean selected-team no-vig CLV.

Passing these gates permits paper tracking only after an explicit policy change.
It never enables real-wager placement.
