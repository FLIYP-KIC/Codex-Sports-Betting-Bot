from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from nfl_betting_bot.prospective import (
    NFLProspectiveCapturePlan,
    NFLProspectiveCaptureRequest,
    NFLProspectiveContractError,
    validate_nfl_prospective_cohort_manifest,
)


NFL_PROSPECTIVE_PROP_AUDIT_VERSION = "nfl-prospective-prop-audit-v0.2.0"
_CANONICAL_PLAYER_PATTERN = re.compile(r"^nfl:player:00-\d{7}$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def audit_nfl_prospective_prop_collection(
    manifest: dict[str, Any],
    plan: NFLProspectiveCapturePlan,
    results: Iterable[dict[str, Any]],
    quotes: Iterable[dict[str, Any]],
    *,
    as_of: datetime,
    minimum_identified_players_per_market: int = 2,
) -> dict[str, Any]:
    """Audit exact-role prop availability without provider I/O or pricing claims."""

    validate_nfl_prospective_cohort_manifest(manifest)
    now = _aware(as_of, "as_of")
    if manifest["featured_markets"]:
        raise NFLProspectiveContractError(
            "prospective prop audit requires a prop-only cohort"
        )
    expected_markets = tuple(str(value) for value in manifest["player_prop_markets"])
    if not expected_markets:
        raise NFLProspectiveContractError("prospective prop audit requires prop markets")
    if plan.protocol_version != manifest["protocol_version"]:
        raise NFLProspectiveContractError("capture plan protocol version drifted")
    requests = tuple(plan.requests)
    if not requests or any(request.request_kind != "player_props" for request in requests):
        raise NFLProspectiveContractError(
            "prospective prop audit plan must contain only player-prop requests"
        )
    request_by_key = {request.request_key: request for request in requests}
    if len(request_by_key) != len(requests):
        raise NFLProspectiveContractError("capture plan contains duplicate request keys")

    result_by_key: dict[str, dict[str, Any]] = {}
    for result in results:
        request_key = str(result.get("request_key") or "")
        if request_key not in request_by_key:
            raise NFLProspectiveContractError("capture result is outside the audit plan")
        if request_key in result_by_key:
            raise NFLProspectiveContractError("duplicate capture result in prop audit")
        result_by_key[request_key] = result

    quotes_by_key: dict[str, list[dict[str, Any]]] = {
        request_key: [] for request_key in request_by_key
    }
    for quote in quotes:
        request_key = str(quote.get("request_key") or "")
        if request_key not in quotes_by_key:
            raise NFLProspectiveContractError("prop quote is outside the audit plan")
        quotes_by_key[request_key].append(quote)

    request_audits = [
        _audit_request(
            request,
            result=result_by_key.get(request.request_key),
            quotes=quotes_by_key[request.request_key],
            as_of=now,
            minimum_identified_players_per_market=(
                minimum_identified_players_per_market
            ),
        )
        for request in requests
    ]
    market_audits = {
        market: _audit_market(market, request_audits) for market in expected_markets
    }
    audited_terminal_requests = [
        row
        for row in request_audits
        if row["status"] in {"complete", "incomplete"}
    ]
    status_counts = {
        status: sum(row["status"] == status for row in request_audits)
        for status in ("pending", "due", "missed", "complete", "incomplete")
    }
    actual_credits = sum(
        int(result.get("actual_credits") or 0) for result in result_by_key.values()
    )
    complete = bool(request_audits) and status_counts["complete"] == len(request_audits)
    report = {
        "schema_version": 1,
        "audit_version": NFL_PROSPECTIVE_PROP_AUDIT_VERSION,
        "protocol_version": manifest["protocol_version"],
        "cohort_key": manifest["cohort_key"],
        "cohort_manifest_sha256": manifest["manifest_sha256"],
        "as_of": now.isoformat(),
        "nflverse_game_ids": list(manifest.get("nflverse_game_ids") or []),
        "snapshot_roles": list(manifest["snapshot_roles"]),
        "player_prop_markets": list(expected_markets),
        "summary": {
            "scheduled_requests": len(requests),
            **status_counts,
            "all_scheduled_requests_complete": complete,
            "planned_credit_ceiling": plan.credit_ceiling,
            "actual_credits": actual_credits,
            "provider_requests_made": sum(
                int(result.get("actual_credits") or 0) > 0
                for result in result_by_key.values()
            ),
            "quote_rows": sum(len(rows) for rows in quotes_by_key.values()),
            "minimum_identified_players_per_market": (
                minimum_identified_players_per_market
            ),
            "all_markets_observed": all(
                row["observed_in_every_completed_request"]
                for row in market_audits.values()
            ),
            "identity_complete": bool(audited_terminal_requests)
            and all(
                row["checks"]["canonical_player_identity"]
                for row in audited_terminal_requests
            ),
            "player_coverage_complete": bool(audited_terminal_requests)
            and all(
                row["checks"]["minimum_identified_players_per_market"]
                for row in audited_terminal_requests
            ),
            "pairing_complete": bool(audited_terminal_requests)
            and all(
                row["checks"]["paired_over_under"]
                for row in audited_terminal_requests
            ),
        },
        "requests": request_audits,
        "markets": market_audits,
        "phase6_2_evidence_ready": False,
        "operating_mode": "zero_stake_shadow",
        "stakes_enabled": False,
        "stake_units": 0,
        "automated_wager_placement": False,
    }
    return {**report, "audit_sha256": _sha256(report)}


def save_nfl_prospective_prop_audit(report: dict[str, Any], output_file: Path) -> str:
    """Persist an already-built audit once and return its file hash."""

    if report.get("audit_version") != NFL_PROSPECTIVE_PROP_AUDIT_VERSION:
        raise NFLProspectiveContractError("prospective prop audit version drifted")
    expected = str(report.get("audit_sha256") or "")
    unsigned = {key: value for key, value in report.items() if key != "audit_sha256"}
    if not _SHA256_PATTERN.fullmatch(expected) or _sha256(unsigned) != expected:
        raise NFLProspectiveContractError("prospective prop audit hash mismatch")
    output_file.parent.mkdir(parents=True, exist_ok=True)
    with output_file.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return hashlib.sha256(output_file.read_bytes()).hexdigest()


def _audit_request(
    request: NFLProspectiveCaptureRequest,
    *,
    result: dict[str, Any] | None,
    quotes: list[dict[str, Any]],
    as_of: datetime,
    minimum_identified_players_per_market: int,
) -> dict[str, Any]:
    if minimum_identified_players_per_market < 1:
        raise NFLProspectiveContractError(
            "minimum identified players per market must be positive"
        )
    expected_markets = set(request.markets)
    observed_markets = {str(quote.get("market_key") or "") for quote in quotes}
    if observed_markets - expected_markets:
        raise NFLProspectiveContractError("prop quote market is outside its request")
    identities = {
        str(quote.get("participant_key") or "")
        for quote in quotes
        if _canonical_player(quote)
    }
    identities_by_market = {
        market: {
            str(quote.get("participant_key") or "")
            for quote in quotes
            if str(quote.get("market_key") or "") == market
            and _canonical_player(quote)
        }
        for market in expected_markets
    }
    pair_groups: dict[tuple[str, str, str, float], set[str]] = {}
    cutoff_safe = True
    quote_contract = True
    for quote in quotes:
        if (
            str(quote.get("snapshot_role") or "") != request.snapshot_role
            or str(quote.get("provider_event_id") or "") != request.provider_event_id
            or str(quote.get("market_key") or "") not in expected_markets
            or quote.get("line") is None
            or quote.get("american_odds") in (None, 0)
            or not _SHA256_PATTERN.fullmatch(
                str(quote.get("raw_outcome_sha256") or "")
            )
        ):
            quote_contract = False
        try:
            provider_snapshot = _aware(
                quote.get("provider_snapshot_at"), "provider_snapshot_at"
            )
            requested_snapshot = _aware(
                quote.get("requested_snapshot_at"), "requested_snapshot_at"
            )
        except NFLProspectiveContractError:
            cutoff_safe = False
        else:
            cutoff_safe = cutoff_safe and (
                request.dispatch_at <= provider_snapshot <= request.expires_at
                and request.dispatch_at <= requested_snapshot <= request.expires_at
            )
        if _canonical_player(quote) and quote.get("line") is not None:
            key = (
                str(quote.get("bookmaker") or ""),
                str(quote.get("market_key") or ""),
                str(quote.get("participant_key") or ""),
                float(quote["line"]),
            )
            pair_groups.setdefault(key, set()).add(
                str(quote.get("selection_key") or "")
            )
    complete_pairs = sum(sides == {"over", "under"} for sides in pair_groups.values())
    market_players = {
        (market, player)
        for _, market, player, _ in pair_groups
    }
    paired_market_players = {
        (market, player)
        for (_, market, player, _), sides in pair_groups.items()
        if sides == {"over", "under"}
    }
    result_success = result is not None and result.get("status") == "success"
    checks = {
        "capture_succeeded": result_success,
        "quotes_persisted": bool(quotes),
        "all_markets_observed": observed_markets == expected_markets,
        "minimum_identified_players_per_market": all(
            len(players) >= minimum_identified_players_per_market
            for players in identities_by_market.values()
        ),
        "canonical_player_identity": bool(quotes)
        and all(_canonical_player(quote) for quote in quotes),
        "paired_over_under": bool(market_players)
        and market_players == paired_market_players,
        "cutoff_safe": bool(quotes) and cutoff_safe,
        "quote_contract_valid": bool(quotes) and quote_contract,
        "result_quote_count_matches": result is not None
        and int(result.get("quotes_inserted") or 0) == len(quotes),
    }
    if result is not None:
        status = "complete" if all(checks.values()) else "incomplete"
    elif as_of > request.expires_at:
        status = "missed"
    elif as_of >= request.dispatch_at:
        status = "due"
    else:
        status = "pending"
    return {
        "request_key": request.request_key,
        "nflverse_game_ids": list(request.nflverse_game_ids),
        "snapshot_role": request.snapshot_role,
        "target_at": request.target_at.isoformat(),
        "expires_at": request.expires_at.isoformat(),
        "status": status,
        "capture_status": result.get("status") if result else None,
        "expected_credits": request.expected_credits,
        "actual_credits": int(result.get("actual_credits") or 0) if result else 0,
        "quote_rows": len(quotes),
        "identified_players": sorted(identities),
        "identified_players_by_market": {
            market: sorted(identities_by_market[market])
            for market in sorted(identities_by_market)
        },
        "minimum_identified_players_per_market": (
            minimum_identified_players_per_market
        ),
        "bookmakers": sorted(
            {str(quote.get("bookmaker") or "") for quote in quotes}
        ),
        "observed_markets": sorted(observed_markets),
        "missing_markets": sorted(expected_markets - observed_markets),
        "paired_groups": complete_pairs,
        "unpaired_groups": len(pair_groups) - complete_pairs,
        "total_groups": len(pair_groups),
        "checks": checks,
    }


def _audit_market(market: str, requests: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [
        request for request in requests if request["status"] in {"complete", "incomplete"}
    ]
    observed = [request for request in completed if market in request["observed_markets"]]
    return {
        "scheduled_requests": len(requests),
        "completed_requests": len(completed),
        "requests_with_quotes": len(observed),
        "observed_in_every_completed_request": bool(completed)
        and len(observed) == len(completed),
        "roles_with_quotes": sorted(
            {request["snapshot_role"] for request in observed}
        ),
    }


def _canonical_player(quote: dict[str, Any]) -> bool:
    return bool(
        _CANONICAL_PLAYER_PATTERN.fullmatch(
            str(quote.get("participant_key") or "")
        )
        and str(quote.get("provider_participant_id") or "").strip()
        and str(quote.get("provider_participant_name") or "").strip()
    )


def _aware(value: object, label: str) -> datetime:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise NFLProspectiveContractError(f"{label} is not a timestamp") from exc
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise NFLProspectiveContractError(f"{label} is not a timestamp")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise NFLProspectiveContractError(f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
