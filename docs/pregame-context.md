# Pregame Context and Weather

The daily scoring path now refreshes MLB schedule, weather, official lineups,
transactions, and recent bullpen workload before it prices the slate. Missing
provider data does not stop the card from being generated; the existing context
guardrails keep affected recommendations on the watchlist.

## Refresh contract

The shared operation is:

```python
refresh_pregame_context(store, card_date).as_dict()
```

`score-daily`, `run-daily`, and the worker daily-score endpoint invoke it by
default. CLI callers can use `--no-refresh-context`, and worker callers can set
`refresh_context` to `false` for controlled replay or provider-outage testing.

The refresh writes immutable snapshots and source-health records. Weather is
written before game context so `weather_fresh` means a same-game forecast hour
was found within 90 minutes of scheduled first pitch. The scorer only consumes
weather snapshots fetched in the prior 120 minutes; older records remain useful
for audit but are treated as missing by the model.

## Context semantics

- `probable_pitchers_available` means MLB listed both probable pitchers.
- `pitcher_confirmed` additionally requires both official batting orders to be
  present. A probable pitcher ID alone is not called confirmed.
- `lineup_confirmed` requires at least nine ordered batters for both teams. The
  ordered player IDs, names, and batting sides are stored for future historical
  feature work.
- Bullpen availability is computed from reliever pitch counts in completed
  games over the prior three days. A reliever is `taxed` at 40 pitches in the
  previous day or 75 over two days, and `strained` at 25 or 55 respectively.
  This is a review signal, not a trained model input.
- Context confidence assigns 30% to probable pitchers, 30% to confirmed
  lineups, 10% to a fresh transaction fetch, 15% to known bullpen status, and
  15% to fresh weather.

The live mart now fills its existing weather columns from fresh Open-Meteo
snapshots. Domed parks receive neutral indoor weather with a non-missing flag;
outdoor and retractable-roof parks use forecast values. A retractable roof with
unknown open/closed state remains a review limitation.

## Data-source decision

Open-Meteo remains the primary source. It supplies the fields already used by
the mart without an API key, and its archived forecast-run products can support
point-in-time validation. Historical model work should prefer Previous Runs or
Single Runs forecasts over realized weather whenever the goal is to reproduce
what was knowable before first pitch.

Google Weather is a possible shadow challenger, not a required dependency. Its
frequent forecast updates and richer fields may be useful, but it requires a
Google Cloud key and billing and only exposes a short history through its normal
API. Adopt it only after a season-long error comparison against Open-Meteo at
ballpark coordinates shows a meaningful improvement.

MLB Stats remains sufficient for official lineups and probable pitchers. A paid
lineup provider becomes useful only if the model needs dependable projected
lineups or richer injury status before MLB publishes official orders. NOAA/NWS
is best used for U.S. severe-weather alerts and verification rather than as the
primary source because it does not cover Toronto uniformly.
