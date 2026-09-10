from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Protocol

from mlb_betting_bot.odds import OddsAPIResponse, expected_usage_credits
from nfl_betting_bot.identity import (
    ODDS_PROVIDER,
    canonical_team_key,
    match_provider_event,
    normalize_identity,
)
from sports_betting_core.domain import SnapshotRole


NFL_ODDS_SPORT_KEY = "americanfootball_nfl"
NFL_FEATURED_MARKETS = ("h2h", "spreads", "totals")
NFL_SNAPSHOT_ROLES = tuple(role.value for role in SnapshotRole)
_FIXED_ROLE_OFFSETS = {
    SnapshotRole.T72: timedelta(hours=72),
    SnapshotRole.T24: timedelta(hours=24),
    SnapshotRole.T90: timedelta(minutes=90),
    SnapshotRole.T30: timedelta(minutes=30),
    SnapshotRole.T5: timedelta(minutes=5),
}
NFL_PLAYER_PROP_MARKETS = frozenset(
    {
        "player_assists",
        "player_defensive_interceptions",
        "player_field_goals",
        "player_kicking_points",
        "player_pass_attempts",
        "player_pass_completions",
        "player_pass_interceptions",
        "player_pass_longest_completion",
        "player_pass_rush_yds",
        "player_pass_rush_reception_tds",
        "player_pass_rush_reception_yds",
        "player_pass_tds",
        "player_pass_yds",
        "player_pass_yds_q1",
        "player_pats",
        "player_receptions",
        "player_reception_longest",
        "player_reception_tds",
        "player_reception_yds",
        "player_rush_attempts",
        "player_rush_longest",
        "player_rush_reception_tds",
        "player_rush_reception_yds",
        "player_rush_tds",
        "player_rush_yds",
        "player_sacks",
        "player_solo_tackles",
        "player_tackles_assists",
        "player_tds_over",
        "player_1st_td",
        "player_anytime_td",
        "player_last_td",
    }
)


class NFLProviderSchemaDriftError(ValueError):
    """Raised before persistence when an injected provider payload changes shape."""


class NFLMarketSnapshotStore(Protocol):
    def save_raw_payload(
        self,
        provider: str,
        endpoint: str,
        params: dict[str, Any],
        payload: dict[str, Any],
    ) -> int: ...

    def fetch_canonical_sports_events(
        self,
        *,
        sport_key: str,
        start_at: datetime,
        end_at: datetime,
    ) -> list[dict[str, Any]]: ...

    def fetch_sports_provider_identity_mappings(self, **kwargs: Any) -> list[dict[str, Any]]: ...

    def upsert_sports_provider_identity_mappings(
        self, records: Iterable[dict[str, Any]]
    ) -> int: ...

    def insert_sports_market_quotes(self, records: Iterable[dict[str, Any]]) -> int: ...

    def insert_sports_market_ingest_quarantine(self, records: Iterable[dict[str, Any]]) -> int: ...


@dataclass(frozen=True)
class NFLOddsCreditEstimate:
    event_count: int
    kickoff_clusters: int
    snapshot_roles: tuple[str, ...]
    featured_markets: tuple[str, ...]
    player_prop_markets: tuple[str, ...]
    region_equivalents: int
    featured_requests: int
    player_prop_requests: int
    featured_credits: int
    player_prop_credits: int
    total_credit_ceiling: int
    worst_case_featured_credits: int
    request_cost_multiplier: int = 1
    source_mode: str = "live"
    dry_run: bool = True

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NFLOddsIngestResult:
    raw_provider_payload_id: int
    events_seen: int
    quotes_seen: int
    quotes_inserted: int
    quarantined: int
    duplicate_quotes: int


def estimate_nfl_snapshot_credits(
    *,
    event_count: int,
    player_prop_markets: tuple[str, ...] = (),
    kickoff_clusters: int | None = None,
    snapshot_roles: tuple[str, ...] = NFL_SNAPSHOT_ROLES,
    regions: str = "us",
    bookmakers: tuple[str, ...] | None = None,
) -> NFLOddsCreditEstimate:
    """Return a no-I/O ceiling for all seven required NFL snapshot roles."""

    if event_count <= 0:
        raise ValueError("event_count must be positive")
    clusters = event_count if kickoff_clusters is None else kickoff_clusters
    if clusters <= 0 or clusters > event_count:
        raise ValueError("kickoff_clusters must be between one and event_count")
    roles = tuple(dict.fromkeys(snapshot_roles))
    unknown_roles = sorted(set(roles) - set(NFL_SNAPSHOT_ROLES))
    if unknown_roles:
        raise ValueError("unknown snapshot roles: " + ", ".join(unknown_roles))
    props = tuple(dict.fromkeys(player_prop_markets))
    invalid_props = sorted(market for market in props if not is_supported_nfl_player_prop(market))
    if invalid_props:
        raise ValueError("unsupported NFL player prop markets: " + ", ".join(invalid_props))

    main_cost = expected_usage_credits(
        markets=NFL_FEATURED_MARKETS,
        regions=regions,
        bookmakers=bookmakers,
    )
    prop_cost = (
        expected_usage_credits(markets=props, regions=regions, bookmakers=bookmakers)
        if props
        else 0
    )
    region_equivalents = main_cost // len(NFL_FEATURED_MARKETS)
    featured_requests = len(roles) * clusters
    prop_requests = len(roles) * event_count if props else 0
    featured_credits = featured_requests * main_cost
    prop_credits = prop_requests * prop_cost
    return NFLOddsCreditEstimate(
        event_count=event_count,
        kickoff_clusters=clusters,
        snapshot_roles=roles,
        featured_markets=NFL_FEATURED_MARKETS,
        player_prop_markets=props,
        region_equivalents=region_equivalents,
        featured_requests=featured_requests,
        player_prop_requests=prop_requests,
        featured_credits=featured_credits,
        player_prop_credits=prop_credits,
        total_credit_ceiling=featured_credits + prop_credits,
        worst_case_featured_credits=len(roles) * event_count * main_cost,
    )


def estimate_nfl_historical_snapshot_credits(
    *,
    event_count: int,
    kickoff_clusters: int,
    player_prop_markets: tuple[str, ...] = (),
    snapshot_roles: tuple[str, ...] = ("t24",),
    regions: str = "us",
    bookmakers: tuple[str, ...] | None = None,
) -> NFLOddsCreditEstimate:
    """Return the documented 10x historical-odds ceiling without provider I/O."""

    live_equivalent = estimate_nfl_snapshot_credits(
        event_count=event_count,
        kickoff_clusters=kickoff_clusters,
        player_prop_markets=player_prop_markets,
        snapshot_roles=snapshot_roles,
        regions=regions,
        bookmakers=bookmakers,
    )
    multiplier = 10
    return replace(
        live_equivalent,
        featured_credits=live_equivalent.featured_credits * multiplier,
        player_prop_credits=live_equivalent.player_prop_credits * multiplier,
        total_credit_ceiling=live_equivalent.total_credit_ceiling * multiplier,
        worst_case_featured_credits=(
            live_equivalent.worst_case_featured_credits * multiplier
        ),
        request_cost_multiplier=multiplier,
        source_mode="historical",
    )


def is_supported_nfl_player_prop(market_key: str) -> bool:
    """Accept the catalog plus provider-added/alternate NFL player keys."""

    normalized = market_key.strip().lower()
    return normalized in NFL_PLAYER_PROP_MARKETS or normalized.startswith("player_")


def requested_nfl_snapshot_at(
    snapshot_role: SnapshotRole,
    *,
    event_start: datetime,
    captured_at: datetime,
) -> datetime:
    """Return the leakage-safe decision cutoff represented by a snapshot role."""

    kickoff = _require_aware(event_start, "event_start")
    captured = _require_aware(captured_at, "captured_at")
    offset = _FIXED_ROLE_OFFSETS.get(snapshot_role)
    return kickoff - offset if offset is not None else captured


def ingest_nfl_odds_snapshot(
    response: OddsAPIResponse,
    *,
    store: NFLMarketSnapshotStore,
    snapshot_role: SnapshotRole,
    endpoint: str,
    request_params: dict[str, Any],
    credit_request_id: str,
    credit_cost: int,
    provider_snapshot_at: datetime | None = None,
    allowed_canonical_event_ids: tuple[str, ...] | None = None,
) -> NFLOddsIngestResult:
    """Validate, resolve, quarantine, and append one injected provider response."""

    event_specific = _validate_nfl_odds_endpoint(endpoint)
    if any(re.sub(r"[^a-z]", "", key.lower()) == "apikey" for key in request_params):
        raise ValueError("request_params must not contain credentials")
    if credit_cost <= 0:
        raise ValueError("credit_cost must be positive")
    captured_at = _require_aware(provider_snapshot_at or response.received_at, "received_at")
    allowed_events = set(allowed_canonical_event_ids or ())
    _validate_provider_events(response.events, event_specific=event_specific)
    raw_payload_id = store.save_raw_payload(
        provider=ODDS_PROVIDER,
        endpoint=endpoint,
        params=request_params,
        payload={
            "events": response.events,
            "usage": response.usage,
            "provider_snapshot_at": captured_at.isoformat(),
        },
    )

    quotes: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    quotes_seen = 0
    for event in response.events:
        provider_event_id = str(event["id"])
        event_start = _parse_provider_time(event["commence_time"], "event.commence_time")
        requested_snapshot_at = requested_nfl_snapshot_at(
            snapshot_role,
            event_start=event_start,
            captured_at=captured_at,
        )
        if captured_at >= event_start:
            quarantine.append(
                _quarantine_record(
                    provider_event_id=provider_event_id,
                    entity_type="event",
                    reason_code="post_kickoff",
                    snapshot_role=snapshot_role,
                    provider_snapshot_at=captured_at,
                    requested_snapshot_at=requested_snapshot_at,
                    provider_event_start=event_start,
                    raw_provider_payload_id=raw_payload_id,
                    details={"rejected_before_normalization": True},
                )
            )
            continue
        if captured_at > requested_snapshot_at:
            quarantine.append(
                _quarantine_record(
                    provider_event_id=provider_event_id,
                    entity_type="event",
                    reason_code="missed_snapshot_cutoff",
                    snapshot_role=snapshot_role,
                    provider_snapshot_at=captured_at,
                    requested_snapshot_at=requested_snapshot_at,
                    provider_event_start=event_start,
                    raw_provider_payload_id=raw_payload_id,
                    details={
                        "rejected_before_normalization": True,
                        "seconds_late": (captured_at - requested_snapshot_at).total_seconds(),
                    },
                )
            )
            continue

        candidate_events = store.fetch_canonical_sports_events(
            sport_key="nfl",
            start_at=event_start - timedelta(days=1),
            end_at=event_start + timedelta(days=1),
        )
        event_resolution = _resolve_event(
            event,
            candidates=candidate_events,
            store=store,
            observed_at=captured_at,
        )
        if event_resolution["status"] != "matched":
            quarantine.append(
                _quarantine_record(
                    provider_event_id=provider_event_id,
                    entity_type="event",
                    reason_code=f"{event_resolution['status']}_event",
                    snapshot_role=snapshot_role,
                    provider_snapshot_at=captured_at,
                    requested_snapshot_at=requested_snapshot_at,
                    provider_event_start=event_start,
                    raw_provider_payload_id=raw_payload_id,
                    details={
                        "reason": event_resolution.get("reason"),
                        "candidate_keys": event_resolution.get("candidate_keys", []),
                    },
                )
            )
            continue
        canonical_event = event_resolution["candidate"]
        if allowed_events and str(canonical_event["id"]) not in allowed_events:
            quarantine.append(
                _quarantine_record(
                    provider_event_id=provider_event_id,
                    entity_type="event",
                    reason_code="outside_capture_scope",
                    snapshot_role=snapshot_role,
                    provider_snapshot_at=captured_at,
                    requested_snapshot_at=requested_snapshot_at,
                    provider_event_start=event_start,
                    raw_provider_payload_id=raw_payload_id,
                    details={
                        "canonical_event_id": str(canonical_event["id"]),
                        "allowed_event_ids_sha256": _sha256(sorted(allowed_events)),
                    },
                )
            )
            continue

        for bookmaker in event["bookmakers"]:
            book_updated = (
                _parse_provider_time(bookmaker["last_update"], "bookmaker.last_update")
                if bookmaker.get("last_update") not in (None, "")
                else None
            )
            for market in bookmaker["markets"]:
                provider_market_key = str(market["key"]).strip().lower()
                market_updated = (
                    _parse_provider_time(market["last_update"], "market.last_update")
                    if market.get("last_update") not in (None, "")
                    else None
                )
                observed_at = market_updated or book_updated
                for outcome in market["outcomes"]:
                    quotes_seen += 1
                    base = {
                        "provider_event_id": provider_event_id,
                        "snapshot_role": snapshot_role,
                        "provider_snapshot_at": captured_at,
                        "requested_snapshot_at": requested_snapshot_at,
                        "provider_event_start": event_start,
                        "raw_provider_payload_id": raw_payload_id,
                    }
                    if observed_at >= event_start or (
                        book_updated is not None and book_updated >= event_start
                    ):
                        quarantine.append(
                            _quarantine_record(
                                **base,
                                entity_type="quote",
                                provider_entity_id=provider_market_key,
                                provider_entity_name=str(outcome["name"]),
                                reason_code="post_kickoff",
                                details={"bookmaker": bookmaker["key"]},
                            )
                        )
                        continue
                    if observed_at > captured_at or (
                        book_updated is not None and book_updated > captured_at
                    ):
                        quarantine.append(
                            _quarantine_record(
                                **base,
                                entity_type="quote",
                                provider_entity_id=provider_market_key,
                                provider_entity_name=str(outcome["name"]),
                                reason_code="future_provider_timestamp",
                                details={"bookmaker": bookmaker["key"]},
                            )
                        )
                        continue
                    normalized = _normalize_outcome(
                        event=event,
                        market_key=provider_market_key,
                        outcome=outcome,
                        store=store,
                        observed_at=captured_at,
                    )
                    if normalized["status"] != "matched":
                        quarantine.append(
                            _quarantine_record(
                                **base,
                                entity_type=normalized["entity_type"],
                                provider_entity_id=normalized.get("provider_entity_id"),
                                provider_entity_name=normalized.get("provider_entity_name"),
                                reason_code=normalized["reason_code"],
                                details=normalized.get("details", {}),
                            )
                        )
                        continue

                    raw = {
                        "event": {
                            "id": provider_event_id,
                            "sport_key": event["sport_key"],
                            "commence_time": event["commence_time"],
                            "home_team": event["home_team"],
                            "away_team": event["away_team"],
                        },
                        "bookmaker": {
                            "key": bookmaker["key"],
                            "title": bookmaker.get("title"),
                            "last_update": bookmaker.get("last_update"),
                        },
                        "market": {
                            "key": provider_market_key,
                            "last_update": market.get("last_update"),
                        },
                        "outcome": outcome,
                    }
                    quotes.append(
                        {
                            "sport_key": "nfl",
                            "canonical_event_id": canonical_event["id"],
                            "provider": ODDS_PROVIDER,
                            "provider_event_id": provider_event_id,
                            "provider_sport_key": str(event["sport_key"]),
                            "bookmaker": str(bookmaker["key"]),
                            "bookmaker_title": str(bookmaker.get("title") or bookmaker["key"]),
                            "market_key": normalized["market_key"],
                            "provider_market_key": provider_market_key,
                            "period_key": normalized["period_key"],
                            "participant_key": normalized.get("participant_key"),
                            "selection_key": normalized["selection_key"],
                            "provider_selection_name": str(outcome["name"]),
                            "provider_participant_id": normalized.get("provider_participant_id"),
                            "provider_participant_name": normalized.get(
                                "provider_participant_name"
                            ),
                            "line": _optional_float(outcome.get("point")),
                            "american_odds": int(outcome["price"]),
                            "snapshot_role": snapshot_role.value,
                            "observed_at": observed_at,
                            "provider_event_start": event_start,
                            "provider_snapshot_at": captured_at,
                            "requested_snapshot_at": requested_snapshot_at,
                            "provider_bookmaker_updated_at": book_updated,
                            "provider_market_updated_at": market_updated,
                            "provider_credit_event_id": credit_request_id,
                            "provider_credit_cost": credit_cost,
                            "raw_provider_payload_id": raw_payload_id,
                            "raw_outcome_sha256": _sha256(raw),
                            "raw": raw,
                        }
                    )

    inserted = store.insert_sports_market_quotes(quotes)
    quarantined = store.insert_sports_market_ingest_quarantine(quarantine)
    return NFLOddsIngestResult(
        raw_provider_payload_id=raw_payload_id,
        events_seen=len(response.events),
        quotes_seen=quotes_seen,
        quotes_inserted=inserted,
        quarantined=quarantined,
        duplicate_quotes=len(quotes) - inserted,
    )


def _resolve_event(
    event: dict[str, Any],
    *,
    candidates: list[dict[str, Any]],
    store: NFLMarketSnapshotStore,
    observed_at: datetime,
) -> dict[str, Any]:
    provider_event_id = str(event["id"])
    mappings = store.fetch_sports_provider_identity_mappings(
        sport_key="nfl",
        entity_type="event",
        provider=ODDS_PROVIDER,
        provider_id=provider_event_id,
        observed_at=observed_at,
    )
    candidate_by_key = {candidate["canonical_key"]: candidate for candidate in candidates}
    mapped_keys = {
        mapping["canonical_key"]
        for mapping in mappings
        if mapping.get("mapping_status") == "matched"
    }
    if len(mapped_keys) == 1:
        canonical_key = next(iter(mapped_keys))
        if canonical_key in candidate_by_key:
            return {"status": "matched", "candidate": candidate_by_key[canonical_key]}
    if len(mapped_keys) > 1 or any(
        mapping.get("mapping_status") == "ambiguous" for mapping in mappings
    ):
        return {
            "status": "ambiguous",
            "reason": "ambiguous_persisted_mapping",
            "candidate_keys": sorted(mapped_keys),
        }

    resolution = match_provider_event(event, candidates)
    if resolution["status"] != "matched":
        return {
            **resolution,
            "candidate_keys": [
                candidate["canonical_key"] for candidate in resolution.get("candidates", [])
            ],
        }
    candidate = resolution["candidate"]
    store.upsert_sports_provider_identity_mappings(
        [
            {
                "sport_key": "nfl",
                "entity_type": "event",
                "provider": ODDS_PROVIDER,
                "provider_id": provider_event_id,
                "canonical_key": candidate["canonical_key"],
                "mapping_status": "matched",
                "valid_from": None,
                "valid_to": None,
                "evidence": {
                    "method": "home_away_kickoff",
                    "provider_commence_time": event["commence_time"],
                },
            }
        ]
    )
    return {"status": "matched", "candidate": candidate}


def _normalize_outcome(
    *,
    event: dict[str, Any],
    market_key: str,
    outcome: dict[str, Any],
    store: NFLMarketSnapshotStore,
    observed_at: datetime,
) -> dict[str, Any]:
    selection_name = str(outcome["name"])
    selection = normalize_identity(selection_name)
    if market_key in {"h2h", "spreads"}:
        participant_key = canonical_team_key(selection_name)
        allowed = {
            canonical_team_key(event["home_team"]): "home",
            canonical_team_key(event["away_team"]): "away",
        }
        if participant_key not in allowed:
            return {
                "status": "unmatched",
                "entity_type": "quote",
                "reason_code": "unmatched_selection",
                "provider_entity_name": selection_name,
            }
        return {
            "status": "matched",
            "market_key": "moneyline" if market_key == "h2h" else "spread",
            "period_key": "full_game",
            "participant_key": participant_key,
            "selection_key": allowed[participant_key],
            "provider_participant_id": selection,
            "provider_participant_name": selection_name,
        }
    if market_key == "totals":
        if selection not in {"over", "under"}:
            return {
                "status": "unmatched",
                "entity_type": "quote",
                "reason_code": "unmatched_selection",
                "provider_entity_name": selection_name,
            }
        return {
            "status": "matched",
            "market_key": "total",
            "period_key": "full_game",
            "participant_key": None,
            "selection_key": selection,
            "provider_participant_id": None,
            "provider_participant_name": None,
        }
    if not is_supported_nfl_player_prop(market_key):
        return {
            "status": "unmatched",
            "entity_type": "quote",
            "reason_code": "unsupported_market",
            "provider_entity_id": market_key,
        }

    player_name = str(outcome.get("description") or "").strip()
    provider_player_id = normalize_identity(player_name)
    if not provider_player_id:
        return {
            "status": "unmatched",
            "entity_type": "player",
            "reason_code": "unmatched_player",
            "provider_entity_name": player_name,
        }
    mappings = store.fetch_sports_provider_identity_mappings(
        sport_key="nfl",
        entity_type="player",
        provider=ODDS_PROVIDER,
        provider_id=provider_player_id,
        observed_at=observed_at,
    )
    matched_keys = {
        mapping["canonical_key"]
        for mapping in mappings
        if mapping.get("mapping_status") == "matched"
    }
    ambiguous = len(matched_keys) > 1 or any(
        mapping.get("mapping_status") == "ambiguous" for mapping in mappings
    )
    if ambiguous:
        return {
            "status": "ambiguous",
            "entity_type": "player",
            "reason_code": "ambiguous_player",
            "provider_entity_id": provider_player_id,
            "provider_entity_name": player_name,
            "details": {"candidate_keys": sorted(matched_keys)},
        }
    if len(matched_keys) != 1:
        return {
            "status": "unmatched",
            "entity_type": "player",
            "reason_code": "unmatched_player",
            "provider_entity_id": provider_player_id,
            "provider_entity_name": player_name,
        }
    return {
        "status": "matched",
        "market_key": market_key,
        "period_key": "q1" if market_key.endswith("_q1") else "full_game",
        "participant_key": next(iter(matched_keys)),
        "selection_key": selection,
        "provider_participant_id": provider_player_id,
        "provider_participant_name": player_name,
    }


def _validate_provider_events(events: object, *, event_specific: bool) -> None:
    if not isinstance(events, list):
        raise NFLProviderSchemaDriftError("provider events must be a list")
    for event_index, event in enumerate(events):
        _require_dict(event, f"events[{event_index}]")
        _require_fields(
            event,
            (
                "id",
                "sport_key",
                "commence_time",
                "home_team",
                "away_team",
                "bookmakers",
            ),
            f"events[{event_index}]",
        )
        if event["sport_key"] != NFL_ODDS_SPORT_KEY:
            raise NFLProviderSchemaDriftError(
                f"events[{event_index}].sport_key must be {NFL_ODDS_SPORT_KEY!r}"
            )
        _parse_provider_time(event["commence_time"], f"events[{event_index}].commence_time")
        if not isinstance(event["bookmakers"], list):
            raise NFLProviderSchemaDriftError(f"events[{event_index}].bookmakers must be a list")
        for book_index, bookmaker in enumerate(event["bookmakers"]):
            path = f"events[{event_index}].bookmakers[{book_index}]"
            _require_dict(bookmaker, path)
            _require_fields(bookmaker, ("key", "markets"), path)
            book_updated = None
            if bookmaker.get("last_update") not in (None, ""):
                book_updated = _parse_provider_time(bookmaker["last_update"], f"{path}.last_update")
            if not event_specific and book_updated is None:
                raise NFLProviderSchemaDriftError(f"{path} missing required fields: last_update")
            if not isinstance(bookmaker["markets"], list):
                raise NFLProviderSchemaDriftError(f"{path}.markets must be a list")
            for market_index, market in enumerate(bookmaker["markets"]):
                market_path = f"{path}.markets[{market_index}]"
                _require_dict(market, market_path)
                _require_fields(market, ("key", "outcomes"), market_path)
                market_updated = None
                if market.get("last_update") not in (None, ""):
                    market_updated = _parse_provider_time(
                        market["last_update"], f"{market_path}.last_update"
                    )
                if event_specific and market_updated is None:
                    raise NFLProviderSchemaDriftError(
                        f"{market_path} missing required fields: last_update"
                    )
                if market_updated is None and book_updated is None:
                    raise NFLProviderSchemaDriftError(
                        f"{market_path} has no provider update timestamp"
                    )
                if not isinstance(market["outcomes"], list):
                    raise NFLProviderSchemaDriftError(f"{market_path}.outcomes must be a list")
                for outcome_index, outcome in enumerate(market["outcomes"]):
                    outcome_path = f"{market_path}.outcomes[{outcome_index}]"
                    _require_dict(outcome, outcome_path)
                    _require_fields(outcome, ("name", "price"), outcome_path)
                    if isinstance(outcome["price"], bool):
                        raise NFLProviderSchemaDriftError(
                            f"{outcome_path}.price must be an integer"
                        )
                    try:
                        price = int(outcome["price"])
                    except (TypeError, ValueError) as exc:
                        raise NFLProviderSchemaDriftError(
                            f"{outcome_path}.price must be an integer"
                        ) from exc
                    if price == 0:
                        raise NFLProviderSchemaDriftError(f"{outcome_path}.price cannot be zero")


def _quarantine_record(
    *,
    provider_event_id: str,
    entity_type: str,
    reason_code: str,
    snapshot_role: SnapshotRole,
    provider_snapshot_at: datetime,
    requested_snapshot_at: datetime,
    provider_event_start: datetime | None,
    raw_provider_payload_id: int,
    provider_entity_id: str | None = None,
    provider_entity_name: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "sport_key": "nfl",
        "provider": ODDS_PROVIDER,
        "provider_event_id": provider_event_id,
        "entity_type": entity_type,
        "provider_entity_id": provider_entity_id,
        "provider_entity_name": provider_entity_name,
        "reason_code": reason_code,
        "snapshot_role": snapshot_role.value,
        "provider_snapshot_at": provider_snapshot_at,
        "requested_snapshot_at": requested_snapshot_at,
        "provider_event_start": provider_event_start,
        "raw_provider_payload_id": raw_provider_payload_id,
        "details": details or {},
    }


def _parse_provider_time(value: object, path: str) -> datetime:
    if not isinstance(value, str):
        raise NFLProviderSchemaDriftError(f"{path} must be an ISO-8601 string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise NFLProviderSchemaDriftError(f"{path} must be an ISO-8601 timestamp") from exc
    try:
        return _require_aware(parsed, path)
    except ValueError as exc:
        raise NFLProviderSchemaDriftError(str(exc)) from exc


def _validate_nfl_odds_endpoint(endpoint: str) -> bool:
    featured = f"/v4/sports/{NFL_ODDS_SPORT_KEY}/odds"
    if endpoint == featured:
        return False
    event_pattern = rf"{re.escape(featured[:-4])}events/[A-Za-z0-9_-]+/odds"
    if re.fullmatch(event_pattern, endpoint):
        return True
    raise ValueError("endpoint must be a credential-free NFL odds path")


def _require_aware(value: datetime, path: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{path} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _require_dict(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise NFLProviderSchemaDriftError(f"{path} must be an object")
    return value


def _require_fields(value: dict[str, Any], fields: tuple[str, ...], path: str) -> None:
    missing = [field for field in fields if value.get(field) in (None, "")]
    if missing:
        raise NFLProviderSchemaDriftError(f"{path} missing required fields: {', '.join(missing)}")


def _optional_float(value: object) -> float | None:
    return None if value in (None, "") else float(value)


def _sha256(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
