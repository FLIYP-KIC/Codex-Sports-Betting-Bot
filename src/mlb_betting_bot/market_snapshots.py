from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Iterable

from mlb_betting_bot.modern_odds import match_event_to_mlb_game


def build_odds_snapshot_records(
    odds_events: list[dict[str, Any]],
    *,
    provider: str = "the_odds_api",
    fetched_at: datetime | None = None,
    raw_payload_id: int | None = None,
    canonical_games: Iterable[dict[str, Any]] | None = None,
    snapshot_role: str | None = None,
) -> list[dict[str, Any]]:
    timestamp = _ensure_aware(fetched_at or datetime.now(timezone.utc))
    game_rows = list(canonical_games or [])
    rows: list[dict[str, Any]] = []
    for event in odds_events:
        commence_time = _parse_datetime(event.get("commence_time"))
        game_date = commence_time.date() if commence_time else None
        mapping = (
            match_event_to_mlb_game(event, game_rows)
            if game_rows
            else {
                "mlb_game_pk": None,
                "status": "unmapped",
                "reason": "canonical_games_not_supplied",
            }
        )
        for bookmaker in event.get("bookmakers") or []:
            for market in bookmaker.get("markets") or []:
                last_update = _parse_datetime(
                    market.get("last_update") or bookmaker.get("last_update")
                )
                for outcome in market.get("outcomes") or []:
                    if outcome.get("price") is None:
                        continue
                    observation_time = last_update or timestamp
                    fingerprint = _snapshot_fingerprint(
                        provider=provider,
                        provider_event_id=str(event.get("id") or ""),
                        book_key=str(bookmaker.get("key") or ""),
                        market=str(market.get("key") or ""),
                        selection=str(outcome.get("name") or ""),
                        line=_optional_float(outcome.get("point")),
                        odds=int(outcome["price"]),
                        observed_at=observation_time,
                        snapshot_role=snapshot_role,
                    )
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
                            "mlb_game_pk": mapping["mlb_game_pk"],
                            "mapping_status": mapping["status"],
                            "mapping_reason": mapping["reason"],
                            "requested_snapshot_at": timestamp,
                            "provider_snapshot_at": observation_time,
                            "snapshot_role": snapshot_role,
                            "record_fingerprint": fingerprint,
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


def _snapshot_fingerprint(
    *,
    provider: str,
    provider_event_id: str,
    book_key: str,
    market: str,
    selection: str,
    line: float | None,
    odds: int,
    observed_at: datetime,
    snapshot_role: str | None,
) -> str:
    identity = (
        provider,
        provider_event_id,
        book_key,
        market,
        selection,
        line,
        odds,
        _ensure_aware(observed_at).isoformat(),
        snapshot_role,
    )
    return hashlib.sha256(
        json.dumps(identity, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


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
