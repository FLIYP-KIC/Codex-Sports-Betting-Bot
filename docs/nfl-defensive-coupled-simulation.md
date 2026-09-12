# NFL coupled defensive player simulation

The defensive Phase 5.2 extension turns accepted defensive opportunity predictions
and existing offensive/game-environment draws into coherent defender outcomes. It
is an offline, zero-stake simulation contract. It does not price a market or make a
betting family eligible.

## Inputs and hash boundary

The extension consumes only allowlisted fields from:

- Phase 5.2 offensive player and team draws;
- Phase 5.1 defensive opportunity predictions;
- the reviewed Phase 5.2 implementation card; and
- the reviewed defensive opportunity card.

Both upstream draw frames and the defensive prediction projection are hash-bound.
The coupling projection excludes realized defensive labels and remains stable when
the saved opportunity CSV is reloaded. Training must end before the target season,
and real timestamp-matched mode also requires qualified real Phase 4 draws.

## Coupling rules

For every event, simulation ID, and defensive team:

- defensive snap exposure equals the opponent's simulated pass attempts plus rush
  attempts;
- eleven snap slots per exposure are allocated to sampled active defenders, capped
  at one snap per player per exposure, with unmatched slots retained as residuals;
- defensive interceptions exactly conserve the opponent's simulated offensive
  interceptions, with an identity residual if no positively weighted defender is
  available;
- sack events are bounded by opponent pass attempts and allocated from predicted
  per-snap sack rates, preserving full and paired half-sack credits; and
- solo and combined tackle credits respond to opponent rushes, receptions, and
  sack events, with combined tackles bounded at the primary credit plus two assists
  per tackle exposure.

Zero model weight never triggers a uniform player assignment. The outcome remains
in an explicit residual bucket instead.

## Accepted implementation evidence

The fixed synthetic fixture uses 500 game draws, 24 defenders, 12,000 defender
draws, and 1,000 team-defense draws. Every conservation, identity, half-sack,
tackle-bound, determinism, and zero-stake invariant passes. Tests also prove that
extra realized defensive columns cannot change draws and that shuffled input order
does not change output hashes.

This accepts the implementation contract only. The evidence is not a real
calibration result. The fixed 12% half-sack prior and the play/tackle exposure
approximations must be replaced or validated with qualifying historical and
prospective evidence before promotion.

Exact evidence is recorded in
[the defensive coupling readiness card](model-cards/nfl-defensive-coupling-v0.1.0-readiness.json).

## Local command

```bash
uv run nfl-bot defensive-coupled-simulation \
  --player-draws-file data/artifacts/nfl-player-coupled-simulation-v0.1.0/player_draws.csv \
  --team-draws-file data/artifacts/nfl-player-coupled-simulation-v0.1.0/team_draws.csv \
  --defensive-opportunity-predictions-file data/artifacts/nfl-defensive-opportunity-v0.1.0/player_predictions.csv \
  --phase5-2-readiness-card-file docs/model-cards/nfl-player-coupled-simulation-v0.1.0-readiness.json \
  --defensive-opportunity-readiness-card-file docs/model-cards/nfl-defensive-opportunity-v0.1.0-readiness.json \
  --output-dir data/artifacts/nfl-defensive-coupling-v0.1.0 \
  --evidence-kind real_nflverse_unqualified
```

The current committed Phase 5.2 synthetic artifact is not stored in the repository,
so this example requires a locally reproduced, hash-matched upstream draw artifact
and readiness record. It makes no network request and spends no provider credits.

The four-market defensive pricing contract now consumes the hash-bound player
draws. It remains unqualified until Phase 4 real score draws, defensive outcome
calibration, and timestamp-matched provider quotes all pass their own gates. See
[the defensive pricing contract](nfl-defensive-props.md).
