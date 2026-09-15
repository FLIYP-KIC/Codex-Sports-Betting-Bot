from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from mlb_betting_bot.polymarket import (
    POLYMARKET_PROVIDER,
    PolymarketUSClient,
    american_from_probability,
)
from nfl_betting_bot.identity import canonical_team_key, is_nflverse_game_id


NFL_POLYMARKET_MARKET_TYPES = {
    "football_team_full_game_winner": "moneyline",
    "football_team_full_game_spread": "spread",
    "football_team_full_game_total": "total",
}
NFL_POLYMARKET_SNAPSHOT_ROLES = frozenset(
    {"open", "t72", "t24", "t90", "t30", "t5", "close", "manual"}
)


class NFLPolymarketContractError(ValueError):
    """Raised when public Polymarket data cannot satisfy the NFL capture contract."""


def plan_nfl_polymarket_capture(
    canonical_events: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Return a provider-free ceiling for one efficient main-market capture."""

    events = [event for event in canonical_events if is_nflverse_game_id(event["provider_event_id"])]
    contracts = len(events) * len(set(NFL_POLYMARKET_MARKET_TYPES.values()))
    return {
        "canonical_events": len(events),
        "market_families": sorted(set(NFL_POLYMARKET_MARKET_TYPES.values())),
        "league_metadata_requests": 1 if events else 0,
        "planned_book_requests_ceiling": contracts,
        "fallback_bbo_requests_ceiling": contracts,
        "provider_requests_maximum": (1 + contracts * 2) if events else 0,
        "paid_credits_used": 0,
        "authenticated_api_used": False,
        "order_submission_enabled": False,
    }


def ingest_polymarket_nfl(
    *,
    settings: Any,
    store: Any,
    start_at: datetime,
    end_at: datetime,
    snapshot_role: str,
    requested_snapshot_at: datetime,
    write: bool,
    client: Any | None = None,
    canonical_events: list[dict[str, Any]] | None = None,
    reference_lines: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Read public NFL markets and optionally persist cutoff-safe main-market snapshots."""

    _validate_window(start_at, end_at, requested_snapshot_at, snapshot_role)
    events = canonical_events
    if events is None:
        events = store.fetch_canonical_sports_events(
            sport_key="nfl",
            start_at=start_at,
            end_at=end_at,
        )
    public_client = client or PolymarketUSClient(settings.polymarket_us_gateway_url)
    event_payload = public_client.fetch_league_events(
        league_slug="nfl",
        limit=1000,
        active="true",
        closed="false",
    )
    result = build_nfl_polymarket_snapshot(
        event_payload=event_payload,
        canonical_events=events,
        start_at=start_at,
        end_at=end_at,
        snapshot_role=snapshot_role,
        requested_snapshot_at=requested_snapshot_at,
        client=public_client,
        reference_lines=reference_lines,
    )
    if write:
        raw_payload_id = store.save_raw_payload(
            provider=POLYMARKET_PROVIDER,
            endpoint="/v2/leagues/nfl/events + /v1/markets/{slug}/book",
            params={
                "league_slug": "nfl",
                "start_at": start_at.isoformat(),
                "end_at": end_at.isoformat(),
                "snapshot_role": snapshot_role,
                "requested_snapshot_at": requested_snapshot_at.isoformat(),
                "selected_market_slugs": sorted(result["raw_market_data"]),
            },
            payload={
                "league_events": event_payload,
                "selected_market_data": result["raw_market_data"],
            },
        )
        for snapshot in result["snapshots"]:
            snapshot["raw_provider_payload_id"] = raw_payload_id
            snapshot["snapshot_sha256"] = _snapshot_sha256(snapshot)
        result["raw_payload_id"] = raw_payload_id
        result["writes"] = store.upsert_polymarket_data(result)
    else:
        result["writes"] = False
    return result


def build_nfl_polymarket_snapshot(
    *,
    event_payload: dict[str, Any],
    canonical_events: list[dict[str, Any]],
    start_at: datetime,
    end_at: datetime,
    snapshot_role: str,
    requested_snapshot_at: datetime,
    client: Any | None = None,
    reference_lines: dict[str, dict[str, float]] | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """Normalize one main moneyline, spread, and total contract per matched NFL game."""

    _validate_window(start_at, end_at, requested_snapshot_at, snapshot_role)
    fixed_as_of = _aware(as_of, "as_of") if as_of is not None else None
    completed_at = fixed_as_of or datetime.now(timezone.utc)
    raw_events = event_payload.get("events")
    if not isinstance(raw_events, list):
        raise NFLPolymarketContractError("Polymarket league response is missing events")

    markets: list[dict[str, Any]] = []
    sides: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    provider_errors: list[dict[str, str]] = []
    raw_market_data: dict[str, dict[str, Any]] = {}
    events_seen = 0
    matched_events: set[str] = set()

    for event in raw_events:
        event_start = _parse_datetime(event.get("startTime") or event.get("startDate"))
        if event_start is None or not (start_at <= event_start <= end_at):
            continue
        events_seen += 1
        match = match_polymarket_nfl_event(event, canonical_events)
        canonical_event_id = match.get("canonical_event_id")
        if match["status"] == "matched" and canonical_event_id:
            matched_events.add(str(canonical_event_id))
        event_markets = event.get("markets") if isinstance(event.get("markets"), list) else []
        eligible = [
            market
            for market in event_markets
            if str(market.get("sportsMarketType")) in NFL_POLYMARKET_MARKET_TYPES
        ]
        selected = _select_main_markets(
            eligible,
            canonical_event_id=str(canonical_event_id) if canonical_event_id else None,
            home_participant_key=match.get("home_participant_key"),
            reference_lines=reference_lines or {},
        )
        for market in selected:
            market_id = str(market.get("id") or market.get("slug") or "")
            slug = str(market.get("slug") or "")
            if not market_id or not slug:
                continue
            market_key = NFL_POLYMARKET_MARKET_TYPES[str(market["sportsMarketType"])]
            book: dict[str, Any] | None = None
            bbo: dict[str, Any] | None = None
            if client is not None:
                try:
                    book = client.fetch_market_book(slug)
                except Exception as exc:  # noqa: BLE001 - one contract must not kill a slate.
                    provider_errors.append(
                        {"slug": slug, "endpoint": "book", "error": type(exc).__name__}
                    )
                    try:
                        bbo = client.fetch_market_bbo(slug)
                    except Exception as fallback_exc:  # noqa: BLE001
                        provider_errors.append(
                            {
                                "slug": slug,
                                "endpoint": "bbo",
                                "error": type(fallback_exc).__name__,
                            }
                        )
            raw_market_data[slug] = {"book": book, "bbo": bbo}
            snapshot_fetched_at = fixed_as_of or datetime.now(timezone.utc)
            completed_at = max(completed_at, snapshot_fetched_at)
            market_record = _market_record(event, market, market_key)
            markets.append(market_record)
            for side in _extract_nfl_sides(market, market_key):
                side_record = _side_record(market_id, side)
                sides.append(side_record)
                link = _link_record(event, market, market_key, side, match)
                links.append(link)
                if match["status"] != "matched" or not canonical_event_id:
                    continue
                quote = _side_quote(side, market, book=book, bbo=bbo)
                observed_at = _provider_observed_at(book, bbo) or snapshot_fetched_at
                if observed_at > snapshot_fetched_at:
                    observed_at = snapshot_fetched_at
                snapshot = {
                    "sport_key": "nfl",
                    "canonical_event_id": str(canonical_event_id),
                    "market_id": market_id,
                    "side_id": side_record["side_id"],
                    "market_slug": slug,
                    "side_label": side_record["side_label"],
                    "price": quote["best_ask"],
                    "implied_probability": quote["best_ask"],
                    "american_odds": american_from_probability(quote["best_ask"]),
                    "best_bid": quote["best_bid"],
                    "best_ask": quote["best_ask"],
                    "current_price": quote["current_price"],
                    "last_trade_price": quote["last_trade_price"],
                    "bid_depth": quote["bid_depth"],
                    "ask_depth": quote["ask_depth"],
                    "best_bid_quantity": quote["best_bid_quantity"],
                    "best_ask_quantity": quote["best_ask_quantity"],
                    "book": quote["book"],
                    "raw": {"market_side": side["raw"], "book": book, "bbo": bbo},
                    "fetched_at": snapshot_fetched_at,
                    "observed_at": observed_at,
                    "requested_snapshot_at": requested_snapshot_at,
                    "canonical_event_start": match["scheduled_start"],
                    "snapshot_role": snapshot_role,
                    "raw_provider_payload_id": None,
                    "snapshot_sha256": None,
                }
                snapshots.append(snapshot)

    priced = sum(snapshot["best_ask"] is not None for snapshot in snapshots)
    coverage = {
        "events_seen": events_seen,
        "canonical_events": len(canonical_events),
        "matched_events": len(matched_events),
        "selected_markets": len(markets),
        "sides": len(links),
        "priced_sides": priced,
        "unmatched_sides": sum(link["match_status"] != "matched" for link in links),
    }
    return {
        "provider": POLYMARKET_PROVIDER,
        "sport_key": "nfl",
        "snapshot_role": snapshot_role,
        "requested_snapshot_at": requested_snapshot_at.isoformat(),
        "as_of": completed_at.isoformat(),
        "markets": markets,
        "sides": sides,
        "snapshots": snapshots,
        "links": links,
        "coverage": coverage,
        "provider_errors": provider_errors,
        "raw_market_data": raw_market_data,
        "provider_requests_made": 1 + (len(raw_market_data) if client is not None else 0) + sum(
            error["endpoint"] == "book" for error in provider_errors
        ),
        "paid_credits_used": 0,
        "authenticated_api_used": False,
        "order_submission_enabled": False,
    }


def match_polymarket_nfl_event(
    event: dict[str, Any], canonical_events: list[dict[str, Any]]
) -> dict[str, Any]:
    event_start = _parse_datetime(event.get("startTime") or event.get("startDate"))
    team_keys = {
        key
        for team in event.get("teams") or []
        if isinstance(team, dict)
        for key in [canonical_team_key(team.get("abbreviation") or team.get("name"))]
        if key
    }
    candidates = []
    for candidate in canonical_events:
        candidate_start = _parse_datetime(candidate.get("scheduled_start"))
        candidate_teams = {
            str(candidate.get("home_participant_key") or ""),
            str(candidate.get("away_participant_key") or ""),
        }
        if event_start is None or candidate_start is None:
            continue
        if team_keys != candidate_teams:
            continue
        if abs(event_start - candidate_start) > timedelta(minutes=15):
            continue
        candidates.append(candidate)
    if len(candidates) != 1:
        return {
            "status": "review" if candidates else "unmatched",
            "confidence": 0.0 if not candidates else 0.5,
            "reason": "no exact team/kickoff match" if not candidates else "ambiguous match",
            "canonical_event_id": None,
            "nflverse_game_id": None,
            "scheduled_start": event_start,
            "home_participant_key": None,
            "away_participant_key": None,
        }
    matched = candidates[0]
    return {
        "status": "matched",
        "confidence": 0.99,
        "reason": "exact canonical teams and kickoff within 15 minutes",
        "canonical_event_id": str(matched["id"]),
        "nflverse_game_id": str(matched["provider_event_id"]),
        "scheduled_start": _parse_datetime(matched["scheduled_start"]),
        "home_participant_key": matched["home_participant_key"],
        "away_participant_key": matched["away_participant_key"],
    }


def _select_main_markets(
    markets: list[dict[str, Any]],
    *,
    canonical_event_id: str | None,
    home_participant_key: str | None,
    reference_lines: dict[str, dict[str, float]],
) -> list[dict[str, Any]]:
    selected = []
    references = reference_lines.get(canonical_event_id or "", {})
    for market_key in ("moneyline", "spread", "total"):
        family = [
            market
            for market in markets
            if NFL_POLYMARKET_MARKET_TYPES.get(str(market.get("sportsMarketType")))
            == market_key
        ]
        if not family:
            continue
        target = references.get(market_key)
        if target is not None and market_key in {"spread", "total"}:
            chosen = min(
                family,
                key=lambda market: abs(
                    _market_reference_line(market, market_key, home_participant_key) - target
                ),
            )
        else:
            chosen = min(family, key=lambda market: abs(_market_long_midpoint(market) - 0.5))
        selected.append(chosen)
    return selected


def _market_reference_line(
    market: dict[str, Any], market_key: str, home_participant_key: str | None
) -> float:
    if market_key == "total":
        return _optional_float(market.get("line")) or 0.0
    for side in _extract_nfl_sides(market, market_key):
        if side.get("participant_key") == home_participant_key:
            return _optional_float(side.get("line")) or 0.0
    return _optional_float(market.get("line")) or 0.0


def _market_long_midpoint(market: dict[str, Any]) -> float:
    bid = _optional_price(market.get("bestBid"))
    ask = _optional_price(market.get("bestAsk"))
    if bid is not None and ask is not None:
        return (bid + ask) / 2
    sides = _extract_nfl_sides(market, "")
    long_ask = next((_side_ask(side) for side in sides if side["long"]), None)
    short_ask = next((_side_ask(side) for side in sides if not side["long"]), None)
    if long_ask is not None and short_ask is not None:
        return ((1 - short_ask) + long_ask) / 2
    return long_ask if long_ask is not None else 0.5


def _extract_nfl_sides(market: dict[str, Any], market_key: str) -> list[dict[str, Any]]:
    market_id = str(market.get("id") or market.get("slug") or "")
    rows = market.get("marketSides") if isinstance(market.get("marketSides"), list) else []
    sides = []
    for index, raw in enumerate(rows):
        if not isinstance(raw, dict):
            continue
        team = raw.get("team") if isinstance(raw.get("team"), dict) else {}
        description = str(raw.get("description") or team.get("name") or "")
        participant_key = canonical_team_key(team.get("abbreviation") or team.get("name"))
        if market_key == "total":
            side_label = "over" if description.lower().startswith("over") else "under"
            selection_key = side_label
            line = _optional_float(market.get("line"))
        else:
            side_label = participant_key or re.sub(r"[^a-z0-9]+", "", description.lower())
            selection_key = participant_key
            line = _signed_line(description) if market_key == "spread" else None
        sides.append(
            {
                "side_id": str(raw.get("id") or f"{market_id}:{index}"),
                "identifier": str(raw.get("identifier") or ""),
                "description": description,
                "side_label": side_label,
                "selection_key": selection_key,
                "line": line,
                "long": bool(raw.get("long")),
                "team_id": _optional_int(raw.get("teamId") or team.get("id")),
                "team_name": str(team.get("name") or "") or None,
                "participant_key": participant_key,
                "price": _side_ask({"raw": raw}),
                "raw": raw,
            }
        )
    return sides


def _side_quote(
    side: dict[str, Any],
    market: dict[str, Any],
    *,
    book: dict[str, Any] | None,
    bbo: dict[str, Any] | None,
) -> dict[str, Any]:
    data = _market_data(book) or _market_data(bbo)
    long_bid = _optional_price(_amount(data.get("bestBid")) or market.get("bestBid"))
    long_ask = _optional_price(_amount(data.get("bestAsk")) or market.get("bestAsk"))
    current = _optional_price(_amount(data.get("currentPx")))
    last = _optional_price(_amount(data.get("lastTradePx")))
    if side["long"]:
        best_bid, best_ask = long_bid, long_ask
        side_current, side_last = current, last
        bid_depth = _optional_float(data.get("bidDepth"))
        ask_depth = _optional_float(data.get("askDepth"))
        best_bid_quantity = _top_quantity(data.get("bids"), highest=True)
        best_ask_quantity = _top_quantity(data.get("offers"), highest=False)
    else:
        best_bid = round(1 - long_ask, 4) if long_ask is not None else None
        best_ask = round(1 - long_bid, 4) if long_bid is not None else None
        side_current = round(1 - current, 4) if current is not None else None
        side_last = round(1 - last, 4) if last is not None else None
        bid_depth = _optional_float(data.get("askDepth"))
        ask_depth = _optional_float(data.get("bidDepth"))
        best_bid_quantity = _top_quantity(data.get("offers"), highest=False)
        best_ask_quantity = _top_quantity(data.get("bids"), highest=True)
    if best_ask is None:
        best_ask = _optional_price(side.get("price"))
    return {
        "best_bid": best_bid,
        "best_ask": best_ask,
        "current_price": side_current,
        "last_trade_price": side_last,
        "bid_depth": bid_depth,
        "ask_depth": ask_depth,
        "best_bid_quantity": best_bid_quantity,
        "best_ask_quantity": best_ask_quantity,
        "book": data,
    }


def _market_record(event: dict[str, Any], market: dict[str, Any], market_key: str) -> dict[str, Any]:
    return {
        "sport_key": "nfl",
        "market_id": str(market.get("id") or market.get("slug") or ""),
        "slug": str(market.get("slug") or ""),
        "question": str(market.get("question") or market.get("title") or ""),
        "event_id": str(event.get("id") or ""),
        "event_slug": str(event.get("slug") or ""),
        "event_title": str(event.get("title") or ""),
        "category": str(market.get("category") or event.get("category") or ""),
        "sports_market_type": market_key,
        "line": _optional_float(market.get("line")),
        "game_start_time": _parse_datetime(market.get("gameStartTime") or event.get("startTime")),
        "start_date": _parse_datetime(market.get("startDate") or event.get("startDate")),
        "end_date": _parse_datetime(market.get("endDate") or event.get("endDate")),
        "active": bool(market.get("active", event.get("active"))),
        "closed": bool(market.get("closed", event.get("closed"))),
        "archived": bool(market.get("archived", event.get("archived"))),
        "raw": market,
    }


def _side_record(market_id: str, side: dict[str, Any]) -> dict[str, Any]:
    return {
        "side_id": side["side_id"],
        "market_id": market_id,
        "identifier": side["identifier"],
        "description": side["description"],
        "side_label": side["side_label"],
        "long_side": side["long"],
        "team_id": side["team_id"],
        "team_name": side["team_name"],
        "latest_price": side["price"],
        "raw": side["raw"],
    }


def _link_record(
    event: dict[str, Any],
    market: dict[str, Any],
    market_key: str,
    side: dict[str, Any],
    match: dict[str, Any],
) -> dict[str, Any]:
    event_start = _parse_datetime(event.get("startTime") or event.get("startDate"))
    return {
        "sport_key": "nfl",
        "canonical_event_id": match.get("canonical_event_id"),
        "market_id": str(market.get("id") or market.get("slug") or ""),
        "side_id": side["side_id"],
        "market_slug": str(market.get("slug") or ""),
        "game_date": event_start.date().isoformat() if event_start else None,
        "mlb_game_pk": None,
        "market_type": market_key,
        "selection": side.get("team_name") or side["description"],
        "side_label": side["side_label"],
        "line": side["line"],
        "match_status": match["status"],
        "confidence": match["confidence"],
        "match_reason": match["reason"],
        "raw": {
            "polymarket_game_id": event.get("gameId"),
            "nflverse_game_id": match.get("nflverse_game_id"),
            "selection_key": side.get("selection_key"),
        },
    }


def _provider_observed_at(
    book: dict[str, Any] | None, bbo: dict[str, Any] | None
) -> datetime | None:
    for payload in (book, bbo):
        data = _market_data(payload)
        for value in (
            payload.get("transactTime") if isinstance(payload, dict) else None,
            data.get("transactTime"),
            data.get("lastTradeSetTime"),
        ):
            parsed = _parse_datetime(value)
            if parsed:
                return parsed
    return None


def _market_data(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    data = payload.get("marketData")
    return data if isinstance(data, dict) else {}


def _amount(value: Any) -> Any:
    return value.get("value") if isinstance(value, dict) else value


def _top_quantity(levels: Any, *, highest: bool) -> float | None:
    if not isinstance(levels, list):
        return None
    normalized = []
    for level in levels:
        if not isinstance(level, dict):
            continue
        price = _optional_price(_amount(level.get("px")))
        quantity = _optional_float(level.get("qty"))
        if price is not None and quantity is not None and quantity >= 0:
            normalized.append((price, quantity))
    if not normalized:
        return None
    return (max(normalized) if highest else min(normalized))[1]


def _side_ask(side: dict[str, Any]) -> float | None:
    raw = side.get("raw") if isinstance(side.get("raw"), dict) else side
    quote = raw.get("quote") if isinstance(raw.get("quote"), dict) else {}
    return _optional_price(_amount(quote) or raw.get("price"))


def _signed_line(value: str) -> float | None:
    match = re.search(r"[+-]?\d+(?:\.\d+)?", value)
    return _optional_float(match.group(0)) if match else None


def _snapshot_sha256(snapshot: dict[str, Any]) -> str:
    payload = {
        key: value
        for key, value in snapshot.items()
        if key not in {"snapshot_sha256", "raw_provider_payload_id"}
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _validate_window(
    start_at: datetime,
    end_at: datetime,
    requested_snapshot_at: datetime,
    snapshot_role: str,
) -> None:
    start_at = _aware(start_at, "start_at")
    end_at = _aware(end_at, "end_at")
    _aware(requested_snapshot_at, "requested_snapshot_at")
    if end_at <= start_at:
        raise NFLPolymarketContractError("end_at must follow start_at")
    if snapshot_role not in NFL_POLYMARKET_SNAPSHOT_ROLES:
        raise NFLPolymarketContractError(f"unsupported snapshot role: {snapshot_role}")


def _parse_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return _aware(value, "timestamp")
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return _aware(parsed, "timestamp")


def _aware(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise NFLPolymarketContractError(f"{field} must include a timezone")
    return value.astimezone(timezone.utc)


def _optional_price(value: Any) -> float | None:
    parsed = _optional_float(value)
    if parsed is None:
        return None
    if parsed > 1:
        parsed /= 100
    if not 0 <= parsed <= 1:
        return None
    return round(parsed, 4)


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
