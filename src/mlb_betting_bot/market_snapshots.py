from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def build_odds_snapshot_records(
    odds_events: list[dict[str, Any]],
    *,
    provider: str = "the_odds_api",
    fetched_at: datetime | None = None,
    raw_payload_id: int | None = None,
) -> list[dict[str, Any]]:
    timestamp = _ensure_aware(fetched_at or datetime.now(timezone.utc))
    rows: list[dict[str, Any]] = []
    for event in odds_events:
        commence_time = _parse_datetime(event.get("commence_time"))
        game_date = commence_time.date() if commence_time else None
        for bookmaker in event.get("bookmakers") or []:
            for market in bookmaker.get("markets") or []:
                last_update = _parse_datetime(
                    market.get("last_update") or bookmaker.get("last_update")
                )
                for outcome in market.get("outcomes") or []:
                    if outcome.get("price") is None:
                        continue
                    rows.append(
                        {
                            "provider": provider,
                            "provider_event_id": str(event.get("id") or ""),
                            "game_date": game_date,
                            "commence_time": commence_time,
                            "home_team": event.get("home_team"),
                            "away_team": event.get("away_team"),
                            "book": bookmaker.get("title") or bookmaker.get("key"),
                            "book_key": bookmaker.get("key"),
                            "market": market.get("key"),
                            "selection": outcome.get("name"),
                            "line": _optional_float(outcome.get("point")),
                            "odds": int(outcome["price"]),
                            "last_update": last_update,
                            "fetched_at": timestamp,
                            "raw_payload_id": raw_payload_id,
                            "raw": {
                                "event": {
                                    "id": event.get("id"),
                                    "commence_time": event.get("commence_time"),
                                    "home_team": event.get("home_team"),
                                    "away_team": event.get("away_team"),
                                },
                                "bookmaker": bookmaker,
                                "market": market.get("key"),
                                "outcome": outcome,
                            },
                        }
                    )
    return rows


def summarize_odds_snapshots(records: list[dict[str, Any]]) -> dict[str, Any]:
    events = {record["provider_event_id"] for record in records}
    books = {record["book_key"] for record in records if record.get("book_key")}
    markets = {}
    for record in records:
        market = str(record.get("market") or "unknown")
        markets[market] = markets.get(market, 0) + 1
    latest = max(
        (record.get("last_update") for record in records if record.get("last_update")),
        default=None,
    )
    return {
        "rows": len(records),
        "events": len(events),
        "books": len(books),
        "markets": markets,
        "latest_market_update": latest.isoformat() if hasattr(latest, "isoformat") else latest,
    }


def freshness_status(
    observed_at: datetime | None,
    *,
    as_of: datetime | None = None,
    max_age_minutes: int = 120,
) -> dict[str, Any]:
    if observed_at is None:
        return {"status": "unknown", "age_minutes": None, "max_age_minutes": max_age_minutes}
    timestamp = _ensure_aware(as_of or datetime.now(timezone.utc))
    age_minutes = max(0.0, (timestamp - _ensure_aware(observed_at)).total_seconds() / 60)
    return {
        "status": "fresh" if age_minutes <= max_age_minutes else "stale",
        "age_minutes": round(age_minutes, 2),
        "max_age_minutes": max_age_minutes,
    }


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return _ensure_aware(value)
    try:
        return _ensure_aware(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except ValueError:
        return None


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    return float(value)
