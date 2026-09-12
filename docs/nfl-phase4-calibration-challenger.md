# NFL Phase 4 calibration challenger

## Decision

The 90/10 prior-season base-rate shrinkage rule is accepted as a locked challenger
for prospective evaluation. It is not a qualified Phase 4 model and cannot enable
stakes, prop pricing, or wager placement.

This distinction matters because the rule was selected during retrospective work
after the 2024 and 2025 results were visible. Those seasons can measure the
development behavior of the rule, but they cannot become untouched confirmation
evidence after selection.

## Frozen method

For holdout season `Y`, the command:

1. trains the existing `nfl-game-distribution-ensemble` v0.1 baseline through
   season `Y - 2`;
2. uses season `Y - 1` as the only calibration season;
3. obtains that calibration season's observed home-win rate;
4. sets challenger home-win probability to `0.90 * raw + 0.10 * base_rate`;
5. allocates the remaining mass between away win and tie while preserving their
   raw conditional ratio; and
6. scores the already-frozen holdout predictions without fitting to its outcomes.

The 0.90 raw-probability weight is fixed for the next prospective evaluation. A
change to that weight, target, feature set, or allocation rule creates a new
challenger version and a new prospective cohort; it cannot be spliced into the
current evidence.

## Retrospective development evidence

The local 2016–2025 feature mart was evaluated with 3,000 simulation samples per
game. Each fold contains 272 regular-season games.

| Holdout | Train through | Calibration | Raw ECE | Challenger ECE | Brier delta | Log-loss delta |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2024 | 2022 | 2023 | 0.070968 | 0.070791 | +0.002867 | +0.002869 |
| 2025 | 2023 | 2024 | 0.094162 | 0.074011 | +0.001135 | +0.002283 |

The predeclared development checks require at least 200 games per fold, home-win
ECE no greater than 0.08, Brier regression no greater than 0.01, log-loss
regression no greater than 0.02, valid probability simplexes, and zero stake. Both
folds pass all six checks.

The challenger only addresses three-way moneyline calibration. It does not change
the base margin/total model, establish subgroup stability, provide exact-price
economic evidence, or reconstruct point-in-time injury, depth, weather, or market
inputs.

## Provenance and reproduction

The evaluated implementation commit is
`154e455ed59ea629a9fd6a76ec3ef422c822e9c8`. The input training-frame SHA-256 is
`17efe126fb5d579abf4ae223108a08ad9876e6a09cd34633e400b09dd557b5f7`.
The ignored local output is create-once and contains no serialized model:

```bash
uv run nfl-bot calibration-challenger \
  --duckdb-path data/nfl/nfl_betting.duckdb \
  --output-dir data/artifacts/nfl-phase4-calibration-challenger-v0.1.0-154e455
```

The saved prediction-frame hash is
`c0b944857c45f658d072f24dfed7f5da99d1c34b0c26885e5382894fa08a2c98`.
The raw local artifact file hashes are pinned in the committed
[readiness record](model-cards/nfl-phase4-calibration-challenger-v0.1.0-readiness.json).
Reordering identical inputs reproduces the same predictions, while adversarial
tests prove that changing a fold's holdout outcomes cannot alter its probabilities.

The run made zero sportsbook-provider requests, used zero paid credits, and used
no schedule line as a price. The cumulative paid operational usage recorded by the
project remains separate from this offline evaluation.

## Remaining Phase 4 blockers

- No real historical `nfl-game-pregame-v0.2.0` point-in-time context and market
  frame exists for the required folds.
- The public v0.1 folds are retrospective development evidence and contain no
  timestamp-matched sportsbook prices.
- The locked rule has not completed prospective 2026 calibration, availability,
  subgroup, CLV, or drawdown review.
- Operational shadow integration must bind the exact challenger version and source
  commit to a new immutable prospective cohort before it can produce confirmation
  evidence.

Until those blockers are resolved, Phase 4 remains incomplete and the decision is
`do_not_promote` with `stake_units = 0`.
