# NFL Phase 3 live context acquisition

This slice expands Phase 3 prospective context coverage without adding wager
placement or paid-provider use. It keeps every normalized fact append-only and
retains the time at which this system could first know it.

## Source decisions

| Input | Primary transport | Point-in-time rule | Remaining limitation |
| --- | --- | --- | --- |
| Venue | Version-controlled 2026 registry | Reviewed timestamp and explicit validity window | A stadium change requires an additive review |
| Weather | Open-Meteo public forecast API | Local capture is first-known time; forecast-valid hour is separate | Generic responses do not publish model-run issue time |
| Practice/injury | nflverse injuries release | Local asset fetch is first-known time because rows have no publication timestamp | Historical rows downloaded later cannot be backdated |
| Depth chart/QB1 | nflverse dated depth-chart release | Provider `dt`, local fetch, and validity window are all retained | From 2025 onward the upstream source/schema changed |
| Official inactives | Reviewed official or licensed publication | Publication and local fetch must both precede the feature cutoff | No dependable automated transport is approved yet |

nflverse is the efficient primary feed for practice/injury and depth-chart
collection because it is structured, GSIS-keyed, checksum-manifested, and free.
It does not solve official game-day inactives. Firecrawl is therefore not in the
primary acquisition path. It remains a possible fallback only after a specific
official publication URL, terms review, publication-time contract, schema-drift
fixture, and fail-closed parser are approved. Search/news text is never allowed to
silently override an official or structured record.

## Venue coverage

The registry covers all 38 unique stadium IDs in the 2026 nflverse regular-season
schedule, including the international venues in London, Madrid, Melbourne, Mexico
City, Munich, Paris, and Rio de Janeiro. Coordinates and timezones are pinned to a
reviewed open-registry commit and each row retains a stadium, team, league, or venue
source. The current nflverse schedule reuses `JAX00` for one Tottenham game; the
identity adapter resolves that known ID/name collision to `LON02` and does not guess
unknown collisions.

## Operational commands

Download and checksum the current public release assets:

```bash
uv run nfl-bot fetch-nflverse injuries --season 2026 --output-dir data/nflverse
uv run nfl-bot fetch-nflverse depth_charts --season 2026 --output-dir data/nflverse
```

Plan a bounded event window before persistence:

```bash
uv run nfl-bot collect-nflverse-context \
  --injuries-file data/nflverse/injuries/2026/injuries_2026.parquet \
  --depth-charts-file data/nflverse/depth_charts/2026/depth_charts_2026.parquet \
  --start-at 2026-09-11T00:00:00Z \
  --end-at 2026-09-16T01:00:00Z
```

Repeat with `--persist` only after inspecting the plan. This command reads local
release assets and makes zero provider requests. The two explicit `fetch-nflverse`
commands are the only GitHub contacts and use no paid credits.

Weather remains dry-run first:

```bash
uv run nfl-bot collect-open-meteo-weather \
  --start-at 2026-09-11T00:00:00Z \
  --end-at 2026-09-16T01:00:00Z
```

Repeat with `--execute` to contact the free Open-Meteo endpoint.

## Schedule

- Daily morning: refresh schedules/identities, download current injuries and depth
  charts, plan and persist the next eight days of context, and collect forecasts for
  games inside the next 48 hours.
- Game day: refresh injury/depth context before the 90-minute window.
- Final-inactive window: keep `inactive` explicitly missing until a reviewed
  official or licensed source publishes the list; never infer it from postgame
  participation.
- Wednesday and Friday: continue the broader nflverse roster, weekly-stat, snap,
  kicking, and identity refresh used by the player-opportunity models.

Tests and CI inject local Parquet/JSON fixtures and perform no external requests.
Raw provider releases, database contents, and downloaded artifacts remain ignored.
