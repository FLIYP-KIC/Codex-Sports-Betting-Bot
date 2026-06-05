from __future__ import annotations

from datetime import date
from typing import Any

from mlb_betting_bot.clients.mlb_stats import MLBStatsClient, normalize_schedule_games
from mlb_betting_bot.storage import PostgresStore


def ingest_mlb_schedule(
    store: PostgresStore,
    start_date: date,
    end_date: date,
    client: MLBStatsClient | None = None,
) -> dict[str, Any]:
    stats_client = client or MLBStatsClient()
    payload = stats_client.fetch_schedule(start_date, end_date)
    store.save_raw_payload(
        provider="mlb_stats_api",
        endpoint="/api/v1/schedule",
        params={"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        payload=payload,
    )
    games = normalize_schedule_games(payload)
    upserted = store.upsert_games(games)
    return {"games_found": len(games), "games_upserted": upserted}

