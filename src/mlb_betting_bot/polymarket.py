from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


POLYMARKET_PROVIDER = "polymarket_us"
POLYMARKET_BOOK = "Polymarket US"
DEFAULT_GATEWAY_URL = "https://gateway.polymarket.us"


@dataclass(frozen=True)
class PolymarketUSClient:
    base_url: str = DEFAULT_GATEWAY_URL
    user_agent: str = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Safari/537.36"
    )

    def fetch_league_events(self, *, league_slug: str, **params: Any) -> dict[str, Any]:
        """Read active sports event metadata from the public, unauthenticated gateway."""

        return self._get_json(f"/v2/leagues/{league_slug}/events", params=params or None)

    def fetch_mlb_events(self, *, league_slug: str = "mlb") -> dict[str, Any]:
        return self.fetch_league_events(league_slug=league_slug)

    def fetch_markets(self, **params: Any) -> dict[str, Any]:
        return self._get_json("/v1/markets", params=params)

    def fetch_market_bbo(self, slug: str) -> dict[str, Any]:
        return self._get_json(f"/v1/markets/{slug}/bbo")

    def fetch_market_book(self, slug: str) -> dict[str, Any]:
        return self._get_json(f"/v1/markets/{slug}/book")

    def fetch_market_settlement(self, slug: str) -> dict[str, Any]:
        return self._get_json(f"/v1/markets/{slug}/settlement")

    def _get_json(self, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        query = f"?{urlencode(params)}" if params else ""
        url = f"{self.base_url.rstrip('/')}{path}{query}"
        request = Request(
            url,
            headers={
                "Accept": "application/json,text/plain,*/*",
                "User-Agent": self.user_agent,
            },
        )
        with urlopen(request, timeout=30) as response:
            payload = response.read().decode("utf-8")
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError(f"Expected Polymarket response object for {path}")
        return data


def ingest_polymarket_mlb(
    *,
    settings,
    store,
    card_date: date,
    market_types: tuple[str, ...] = ("moneyline", "total"),
    write: bool,
    client: Any | None = None,
    games: list[dict[str, Any]] | None = None,
    fetch_bbo: bool = True,
) -> dict[str, Any]:
    """Fetch Polymarket MLB market data, optionally writing normalized snapshots."""
    polymarket_client = client or PolymarketUSClient(settings.polymarket_us_gateway_url)
    db_games = games if games is not None else store.fetch_games(card_date, card_date)
    if not db_games:
        db_games = _fetch_schedule_games_in_memory(card_date)
    event_payload = polymarket_client.fetch_mlb_events(league_slug="mlb")
    result = build_polymarket_mlb_snapshot(
        event_payload=event_payload,
        games=db_games,
        card_date=card_date,
        timezone_name=settings.timezone,
        market_types=market_types,
        client=polymarket_client if fetch_bbo else None,
    )
    if write:
        raw_payload_id = store.save_raw_payload(
            provider=POLYMARKET_PROVIDER,
            endpoint="/v2/leagues/mlb/events",
            params={"league_slug": "mlb", "card_date": card_date.isoformat()},
            payload=event_payload,
        )
        counts = store.upsert_polymarket_data(result)
        result["raw_payload_id"] = raw_payload_id
        result["writes"] = counts
    else:
        result["writes"] = False
    return result


def build_polymarket_mlb_snapshot(
    *,
    event_payload: dict[str, Any],
    games: list[dict[str, Any]],
    card_date: date,
    timezone_name: str,
    market_types: tuple[str, ...] = ("moneyline", "total"),
    client: Any | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    timestamp = as_of or datetime.now(timezone.utc)
    market_type_set = {market_type.lower() for market_type in market_types}
    events = event_payload.get("events") if isinstance(event_payload.get("events"), list) else []
    event_rows = [
        event for event in events if _event_local_date(event, timezone_name) == card_date
    ]

    markets: list[dict[str, Any]] = []
    sides: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    provider_errors: list[dict[str, str]] = []

    for event in event_rows:
        event_markets = event.get("markets") if isinstance(event.get("markets"), list) else []
        for market in event_markets:
            market_type = normalize_polymarket_market_type(market)
            if market_type not in market_type_set:
                continue
            market_id = str(market.get("id") or market.get("slug") or "")
            slug = str(market.get("slug") or "")
            if not market_id or not slug:
                continue

            bbo: dict[str, Any] | None = None
            book: dict[str, Any] | None = None
            if client:
                try:
                    bbo = client.fetch_market_bbo(slug)
                except Exception as exc:  # noqa: BLE001 - provider failures should not kill cards.
                    provider_errors.append({"slug": slug, "endpoint": "bbo", "error": str(exc)})
                try:
                    book = client.fetch_market_book(slug)
                except Exception as exc:  # noqa: BLE001 - provider failures should not kill cards.
                    provider_errors.append({"slug": slug, "endpoint": "book", "error": str(exc)})

            markets.append(_market_record(event, market, market_type))
            match = match_polymarket_market_to_game(event, market, games, timezone_name)
            market_sides = _extract_market_sides(market, market_type)
            for side in market_sides:
                side_record = _side_record(market_id, side)
                sides.append(side_record)
                price = side_record["latest_price"]
                bbo_data = _market_data(bbo)
                book_data = _market_data(book)
                effective_price = price or _optional_price(
                    _price_value(bbo_data.get("currentPx"))
                    or _price_value(book_data.get("currentPx"))
                    or _price_value(book_data.get("lastTradePx"))
                )
                snapshots.append(
                    {
                        "market_id": market_id,
                        "side_id": side_record["side_id"],
                        "market_slug": slug,
                        "side_label": side_record["side_label"],
                        "price": effective_price,
                        "implied_probability": effective_price,
                        "american_odds": american_from_probability(effective_price),
                        "best_bid": _optional_price(_price_value(bbo_data.get("bestBid"))),
                        "best_ask": _optional_price(_price_value(bbo_data.get("bestAsk"))),
                        "current_price": _optional_price(_price_value(bbo_data.get("currentPx"))),
                        "last_trade_price": _optional_price(
                            _price_value(bbo_data.get("lastTradePx"))
                        ),
                        "bid_depth": _optional_float(bbo_data.get("bidDepth")),
                        "ask_depth": _optional_float(bbo_data.get("askDepth")),
                        "book": book_data or {},
                        "raw": {"market_side": side.get("raw"), "bbo": bbo, "book": book},
                        "fetched_at": timestamp,
                    }
                )
                links.append(_link_record(card_date, market, market_type, side_record, match))

    coverage = summarize_polymarket_links(links, snapshots)
    return {
        "provider": POLYMARKET_PROVIDER,
        "card_date": card_date.isoformat(),
        "as_of": timestamp.isoformat(),
        "events_available": len(events),
        "events_for_date": len(event_rows),
        "markets": markets,
        "sides": sides,
        "snapshots": snapshots,
        "links": links,
        "coverage": coverage,
        "provider_errors": provider_errors,
        "raw_events": event_rows,
    }


def attach_polymarket_references_to_card(
    card: dict[str, Any],
    polymarket_result: dict[str, Any] | None,
) -> dict[str, Any]:
    if not polymarket_result:
        return card
    snapshots_by_side = {
        str(snapshot["side_id"]): snapshot
        for snapshot in polymarket_result.get("snapshots", [])
        if snapshot.get("side_id")
    }
    links = [
        link
        for link in polymarket_result.get("links", [])
        if link.get("match_status") == "matched"
    ]
    decorated_recommendations: list[dict[str, Any]] = []
    attached = 0
    for recommendation in card.get("recommendations", []) or []:
        item = dict(recommendation)
        reference = _reference_for_recommendation(item, links, snapshots_by_side)
        if reference:
            item["polymarket_reference"] = reference
            attached += 1
        decorated_recommendations.append(item)

    updated = dict(card)
    updated["recommendations"] = decorated_recommendations
    updated["polymarket"] = {
        "enabled": True,
        "provider": POLYMARKET_PROVIDER,
        "as_of": polymarket_result.get("as_of"),
        "events_for_date": polymarket_result.get("events_for_date", 0),
        "references_attached": attached,
        **(polymarket_result.get("coverage") or {}),
        "provider_errors": polymarket_result.get("provider_errors", []),
    }
    return updated


def summarize_polymarket_links(
    links: list[dict[str, Any]],
    snapshots: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    matched = sum(1 for link in links if link.get("match_status") == "matched")
    review = sum(1 for link in links if link.get("match_status") == "review")
    unmatched = sum(1 for link in links if link.get("match_status") == "unmatched")
    priced = sum(1 for snapshot in snapshots or [] if snapshot.get("price") is not None)
    return {
        "markets": len({link.get("market_id") for link in links if link.get("market_id")}),
        "sides": len(links),
        "matched": matched,
        "review": review,
        "unmatched": unmatched,
        "priced_sides": priced,
    }


def normalize_polymarket_market_type(market: dict[str, Any]) -> str | None:
    raw = str(
        market.get("sportsMarketType")
        or market.get("sportsMarketTypeV2")
        or market.get("marketType")
        or ""
    ).lower()
    if "moneyline" in raw:
        return "moneyline"
    if "total" in raw:
        return "total"
    return None


def american_from_probability(probability: float | None) -> int | None:
    if probability is None:
        return None
    probability = min(max(probability, 0.0001), 0.9999)
    if probability >= 0.5:
        return int(round(-100 * probability / (1 - probability)))
    return int(round(100 * (1 - probability) / probability))


def polymarket_edge_pct(model_probability: float | None, price: float | None) -> float | None:
    if model_probability is None or price is None:
        return None
    return round((model_probability - price) * 100, 2)


def polymarket_roi_on_cost_pct(model_probability: float | None, price: float | None) -> float | None:
    if model_probability is None or price in (None, 0):
        return None
    return round(((model_probability - price) / price) * 100, 2)


def polymarket_profit_amount(
    *,
    fill_price: float | None,
    contracts: float | None,
    fees: float | None,
    result: str,
) -> float | None:
    if fill_price is None or contracts is None:
        return None
    if result == "void":
        return 0.0
    settlement_price = {"win": 1.0, "loss": 0.0, "push": 0.5}.get(result)
    if settlement_price is None:
        return None
    return round((settlement_price - fill_price) * contracts - (fees or 0.0), 2)


def polymarket_profit_units(
    *,
    profit_amount: float | None,
    stake: float,
    stake_units: float,
) -> float | None:
    if profit_amount is None:
        return None
    if stake <= 0:
        return 0.0
    return round((profit_amount / stake) * stake_units, 4)


def match_polymarket_market_to_game(
    event: dict[str, Any],
    market: dict[str, Any],
    games: list[dict[str, Any]],
    timezone_name: str,
) -> dict[str, Any]:
    game_id = str(market.get("gameId") or event.get("gameId") or "")
    if game_id:
        for game in games:
            if str(game.get("mlb_game_pk")) == game_id:
                return {
                    "mlb_game_pk": int(game["mlb_game_pk"]),
                    "confidence": 0.99,
                    "status": "matched",
                    "reason": "provider gameId matched MLB gamePk",
                }

    event_date = _event_local_date(event, timezone_name)
    team_text = _market_team_text(event, market)
    candidates: list[tuple[float, dict[str, Any], str]] = []
    for game in games:
        if event_date and str(game.get("game_date"))[:10] != event_date.isoformat():
            continue
        home = str(game.get("home_team_name") or game.get("home_team") or "")
        away = str(game.get("away_team_name") or game.get("away_team") or "")
        home_match = _normalize_team_name(home) in team_text
        away_match = _normalize_team_name(away) in team_text
        if home_match and away_match:
            candidates.append((0.95, game, "both teams matched event/market text"))
        elif home_match or away_match:
            candidates.append((0.55, game, "one team matched event/market text"))

    if not candidates:
        return {"mlb_game_pk": None, "confidence": 0.0, "status": "unmatched", "reason": "no team/date match"}
    confidence, game, reason = sorted(candidates, key=lambda item: item[0], reverse=True)[0]
    status = "matched" if confidence >= 0.9 else "review"
    return {
        "mlb_game_pk": int(game["mlb_game_pk"]),
        "confidence": confidence,
        "status": status,
        "reason": reason,
    }


def _reference_for_recommendation(
    recommendation: dict[str, Any],
    links: list[dict[str, Any]],
    snapshots_by_side: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    market = str(recommendation.get("market") or "").lower()
    game_pk = int(recommendation.get("mlb_game_pk") or 0)
    selection = str(recommendation.get("selection") or recommendation.get("display_line") or "")
    entry_line = _optional_float(recommendation.get("line"))
    for link in links:
        if int(link.get("mlb_game_pk") or 0) != game_pk:
            continue
        if str(link.get("market_type") or "").lower() != market:
            continue
        if market == "moneyline":
            if _normalize_team_name(selection) != _normalize_team_name(str(link.get("selection") or "")):
                continue
        elif market == "total":
            if _total_side(selection) != str(link.get("side_label") or "").lower():
                continue
            link_line = _optional_float(link.get("line"))
            if entry_line is not None and link_line is not None and abs(entry_line - link_line) > 0.01:
                continue
        else:
            continue
        snapshot = snapshots_by_side.get(str(link.get("side_id") or ""))
        price = _optional_price(snapshot.get("price") if snapshot else None)
        model_probability = _optional_float(recommendation.get("model_probability"))
        return {
            "provider": POLYMARKET_PROVIDER,
            "book": POLYMARKET_BOOK,
            "market_id": link.get("market_id"),
            "market_slug": link.get("market_slug"),
            "side_id": link.get("side_id"),
            "side_label": link.get("side_label"),
            "selection": link.get("selection"),
            "line": link.get("line"),
            "price": price,
            "implied_probability": price,
            "american_odds": american_from_probability(price),
            "edge_pct": polymarket_edge_pct(model_probability, price),
            "roi_on_cost_pct": polymarket_roi_on_cost_pct(model_probability, price),
            "fetched_at": snapshot.get("fetched_at") if snapshot else None,
        }
    return None


def _market_record(event: dict[str, Any], market: dict[str, Any], market_type: str) -> dict[str, Any]:
    return {
        "market_id": str(market.get("id") or market.get("slug") or ""),
        "slug": str(market.get("slug") or ""),
        "question": str(market.get("question") or market.get("title") or ""),
        "event_id": str(event.get("id") or ""),
        "event_slug": str(event.get("slug") or ""),
        "event_title": str(event.get("title") or ""),
        "category": str(market.get("category") or event.get("category") or ""),
        "sports_market_type": market_type,
        "line": _optional_float(market.get("line")),
        "game_start_time": _parse_datetime(market.get("gameStartTime") or event.get("startTime")),
        "start_date": _parse_datetime(market.get("startDate") or event.get("startDate")),
        "end_date": _parse_datetime(market.get("endDate") or event.get("endDate")),
        "active": bool(market.get("active")),
        "closed": bool(market.get("closed")),
        "archived": bool(market.get("archived")),
        "raw": market,
    }


def _side_record(market_id: str, side: dict[str, Any]) -> dict[str, Any]:
    return {
        "side_id": side["side_id"],
        "market_id": market_id,
        "identifier": side.get("identifier"),
        "description": side.get("description"),
        "side_label": side.get("side_label"),
        "long_side": side.get("long_side"),
        "team_id": side.get("team_id"),
        "team_name": side.get("team_name"),
        "latest_price": side.get("price"),
        "raw": side.get("raw") or {},
    }


def _link_record(
    card_date: date,
    market: dict[str, Any],
    market_type: str,
    side: dict[str, Any],
    match: dict[str, Any],
) -> dict[str, Any]:
    selection = side["team_name"] or side["description"] or side["side_label"]
    line = _optional_float(market.get("line"))
    if market_type == "total" and side.get("side_label") in {"over", "under"} and line is not None:
        selection = f"{str(side['side_label']).title()} {line:g} runs"
    return {
        "market_id": str(market.get("id") or market.get("slug") or ""),
        "side_id": side["side_id"],
        "market_slug": str(market.get("slug") or ""),
        "game_date": card_date.isoformat(),
        "mlb_game_pk": match.get("mlb_game_pk"),
        "market_type": market_type,
        "selection": selection,
        "side_label": side.get("side_label"),
        "line": line,
        "match_status": match.get("status"),
        "confidence": match.get("confidence"),
        "match_reason": match.get("reason"),
        "raw": {"market": market, "side": side, "match": match},
    }


def _extract_market_sides(market: dict[str, Any], market_type: str) -> list[dict[str, Any]]:
    market_id = str(market.get("id") or market.get("slug") or "")
    raw_sides = market.get("marketSides") if isinstance(market.get("marketSides"), list) else []
    sides: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_sides):
        if not isinstance(raw, dict):
            continue
        team = raw.get("team") if isinstance(raw.get("team"), dict) else {}
        description = str(raw.get("description") or team.get("name") or raw.get("identifier") or "")
        side_label = _side_label(market_type, description, team)
        sides.append(
            {
                "side_id": str(raw.get("id") or f"{market_id}:{index}"),
                "identifier": str(raw.get("identifier") or ""),
                "description": description,
                "side_label": side_label,
                "long_side": bool(raw.get("long")) if raw.get("long") is not None else None,
                "team_id": _optional_int(raw.get("teamId") or team.get("id")),
                "team_name": str(team.get("name") or "") or None,
                "price": _optional_price(raw.get("price")),
                "raw": raw,
            }
        )
    if sides:
        return sides

    outcomes = _parse_jsonish_list(market.get("outcomes"))
    prices = _parse_jsonish_list(market.get("outcomePrices"))
    for index, outcome in enumerate(outcomes):
        description = str(outcome)
        price = prices[index] if index < len(prices) else None
        sides.append(
            {
                "side_id": f"{market_id}:{index}",
                "identifier": description,
                "description": description,
                "side_label": _side_label(market_type, description, {}),
                "long_side": True,
                "team_id": None,
                "team_name": description if market_type == "moneyline" else None,
                "price": _optional_price(price),
                "raw": {"outcome": outcome, "price": price},
            }
        )
    return sides


def _side_label(market_type: str, description: str, team: dict[str, Any]) -> str:
    lowered = description.lower()
    if market_type == "total":
        if lowered.startswith("over"):
            return "over"
        if lowered.startswith("under"):
            return "under"
    if team.get("name"):
        return _normalize_team_name(str(team["name"]))
    return _normalize_team_name(description)


def _event_local_date(event: dict[str, Any], timezone_name: str) -> date | None:
    timestamp = _parse_datetime(
        event.get("eventDate")
        or event.get("startTime")
        or event.get("startDate")
        or event.get("endDate")
    )
    if timestamp is None:
        return None
    return timestamp.astimezone(ZoneInfo(timezone_name)).date()


def _market_team_text(event: dict[str, Any], market: dict[str, Any]) -> str:
    parts = [
        str(event.get("title") or ""),
        str(event.get("description") or ""),
        str(market.get("question") or ""),
        str(market.get("description") or ""),
    ]
    for side in _extract_market_sides(market, normalize_polymarket_market_type(market) or ""):
        parts.extend([str(side.get("description") or ""), str(side.get("team_name") or "")])
    return _normalize_team_name(" ".join(parts))


def _total_side(selection: str) -> str | None:
    lowered = selection.lower()
    if lowered.startswith("over"):
        return "over"
    if lowered.startswith("under"):
        return "under"
    return None


def _fetch_schedule_games_in_memory(card_date: date) -> list[dict[str, Any]]:
    from mlb_betting_bot.clients.mlb_stats import MLBStatsClient, normalize_schedule_games

    return normalize_schedule_games(MLBStatsClient().fetch_schedule(card_date, card_date))


def _market_data(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not payload:
        return {}
    data = payload.get("marketData")
    return data if isinstance(data, dict) else {}


def _price_value(value: Any) -> Any:
    if isinstance(value, dict) and "value" in value:
        return value.get("value")
    return value


def _parse_jsonish_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if not isinstance(value, str) or not value:
        return []
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return []
    return parsed if isinstance(parsed, list) else []


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _optional_price(value: Any) -> float | None:
    parsed = _optional_float(value)
    if parsed is None:
        return None
    if parsed > 1:
        parsed = parsed / 100
    return round(min(max(parsed, 0.0), 1.0), 4)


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


def _normalize_team_name(name: str) -> str:
    normalized = re.sub(r"[^a-z0-9]", "", name.lower())
    aliases = {
        "athletics": "athletics",
        "oaklandathletics": "athletics",
        "sacramentoathletics": "athletics",
        "azdiamondbacks": "arizonadiamondbacks",
        "arizonadiamondbacks": "arizonadiamondbacks",
        "ladodgers": "losangelesdodgers",
        "losangelesdodgers": "losangelesdodgers",
        "laangels": "losangelesangels",
        "losangelesangels": "losangelesangels",
        "nymets": "newyorkmets",
        "newyorkmets": "newyorkmets",
        "nyyankees": "newyorkyankees",
        "newyorkyankees": "newyorkyankees",
        "sfgiants": "sanfranciscogiants",
        "sanfranciscogiants": "sanfranciscogiants",
        "chicagocubs": "chicagocubs",
        "chicagowhitesox": "chicagowhitesox",
    }
    return aliases.get(normalized, normalized)
