from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nfl_betting_bot.coupled_simulation import coupled_json_sha256
from nfl_betting_bot.defensive_labels import NFL_DEFENSIVE_MARKETS
from nfl_betting_bot.defensive_props import NFL_DEFENSIVE_PROP_VERSION
from nfl_betting_bot.kicking_props import (
    NFL_KICKING_PROP_MARKETS,
    NFL_KICKING_PROP_VERSION,
)
from nfl_betting_bot.passing_props import (
    NFL_PASSING_PROP_MARKETS,
    NFL_PASSING_PROP_VERSION,
)
from nfl_betting_bot.receiving_props import (
    NFL_RECEIVING_PROP_MARKETS,
    NFL_RECEIVING_PROP_VERSION,
)
from nfl_betting_bot.rushing_props import (
    NFL_RUSHING_PROP_MARKETS,
    NFL_RUSHING_PROP_VERSION,
)
from nfl_betting_bot.touchdown_props import (
    NFL_TOUCHDOWN_PROP_MARKETS,
    NFL_TOUCHDOWN_PROP_VERSION,
)
from sports_betting_core.domain import SnapshotRole


NFL_PROP_READINESS_VERSION = "nfl-prop-family-readiness-v0.1.0"
NFL_PROP_READINESS_OPERATING_MODE = "zero_stake_shadow"

_FAMILY_SPECS = {
    "passing": {
        "version_field": "passing_prop_version",
        "version": NFL_PASSING_PROP_VERSION,
        "markets_field": "passing_markets",
        "markets": tuple(NFL_PASSING_PROP_MARKETS),
        "dependency_field": "phase5_2_dependency",
        "real_evidence_field": "real_passing_evidence",
    },
    "rushing": {
        "version_field": "rushing_prop_version",
        "version": NFL_RUSHING_PROP_VERSION,
        "markets_field": "rushing_markets",
        "markets": tuple(NFL_RUSHING_PROP_MARKETS),
        "dependency_field": "phase5_2_dependency",
        "real_evidence_field": "real_rushing_evidence",
    },
    "receiving": {
        "version_field": "receiving_prop_version",
        "version": NFL_RECEIVING_PROP_VERSION,
        "markets_field": "receiving_markets",
        "markets": tuple(NFL_RECEIVING_PROP_MARKETS),
        "dependency_field": "phase5_2_dependency",
        "real_evidence_field": "real_receiving_evidence",
    },
    "kicking": {
        "version_field": "kicking_prop_version",
        "version": NFL_KICKING_PROP_VERSION,
        "markets_field": "kicking_markets",
        "markets": tuple(NFL_KICKING_PROP_MARKETS),
        "dependency_field": "phase5_2_dependency",
        "real_evidence_field": "real_kicking_evidence",
    },
    "touchdown": {
        "version_field": "touchdown_prop_version",
        "version": NFL_TOUCHDOWN_PROP_VERSION,
        "markets_field": "touchdown_markets",
        "markets": tuple(NFL_TOUCHDOWN_PROP_MARKETS),
        "dependency_field": "phase5_2_dependency",
        "real_evidence_field": "real_touchdown_evidence",
    },
    "defensive": {
        "version_field": "defensive_prop_version",
        "version": NFL_DEFENSIVE_PROP_VERSION,
        "markets_field": "defensive_markets",
        "markets": tuple(NFL_DEFENSIVE_MARKETS),
        "dependency_field": "defensive_coupling_dependency",
        "real_evidence_field": "real_defensive_evidence",
    },
}


class NFLPropReadinessContractError(ValueError):
    """Raised when the six-family readiness audit cannot be reproduced safely."""


def load_nfl_prop_family_cards(paths: dict[str, Path]) -> dict[str, dict[str, Any]]:
    """Load the exact six local JSON cards without provider or database I/O."""

    missing = sorted(set(_FAMILY_SPECS) - set(paths))
    extra = sorted(set(paths) - set(_FAMILY_SPECS))
    if missing or extra:
        raise NFLPropReadinessContractError(
            "family card paths must be exactly: " + ", ".join(_FAMILY_SPECS)
        )
    cards: dict[str, dict[str, Any]] = {}
    for family, path in paths.items():
        try:
            payload = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise NFLPropReadinessContractError(
                f"could not read {family} readiness card"
            ) from exc
        if not isinstance(payload, dict):
            raise NFLPropReadinessContractError(
                f"{family} readiness card must contain a JSON object"
            )
        cards[family] = payload
    return cards


def build_nfl_prop_readiness_ledger(
    cards: dict[str, dict[str, Any]],
    *,
    as_of: datetime,
    source_commit: str,
) -> dict[str, Any]:
    """Unify six family cards while keeping capture and promotion fail closed."""

    if set(cards) != set(_FAMILY_SPECS):
        raise NFLPropReadinessContractError(
            "family cards must be exactly: " + ", ".join(_FAMILY_SPECS)
        )
    observed_at = _aware(as_of)
    if not _is_commit(source_commit):
        raise NFLPropReadinessContractError("source_commit must be a 40-character commit")

    families = {
        family: _review_family_card(family, cards[family])
        for family in _FAMILY_SPECS
    }
    implementation_complete = all(
        record["implementation_ready_for_capture_planning"]
        for record in families.values()
    )
    real_ready_count = sum(
        bool(record["real_evidence_ready_for_zero_stake_review"])
        for record in families.values()
    )
    market_count = sum(len(record["market_keys"]) for record in families.values())
    source_paid_credits = sum(
        int(record["source_card_paid_credits_used"]) for record in families.values()
    )
    ledger = {
        "schema_version": 1,
        "readiness_version": NFL_PROP_READINESS_VERSION,
        "as_of": observed_at.isoformat(),
        "source_commit": source_commit,
        "operating_mode": NFL_PROP_READINESS_OPERATING_MODE,
        "snapshot_roles": [role.value for role in SnapshotRole],
        "families": families,
        "summary": {
            "family_count": len(families),
            "market_count": market_count,
            "family_implementations_complete": implementation_complete,
            "families_with_qualified_real_evidence": real_ready_count,
            "all_families_real_evidence_ready": real_ready_count == len(families),
            "phase6_2_family_input_ready": real_ready_count == len(families),
            "phase6_2_complete": False,
        },
        "capture_boundary": {
            "eligible_for_zero_io_cohort_planning": implementation_complete,
            "provider_activation_authorized": False,
            "authorization_required": True,
            "authorized_market_keys": [],
            "hard_credit_budget": 0,
            "provider_requests_made": 0,
            "paid_credits_used": 0,
            "source_cards_historical_paid_credits_used": source_paid_credits,
            "decision": "plan_only_new_exact_authorization_required",
        },
        "promotion": {
            "eligible": False,
            "decision": "do_not_promote",
            "stakes_enabled": False,
            "stake_units": 0,
            "automated_wager_placement": False,
            "blockers": [
                "No family has qualified real timestamp-matched evidence",
                "Phase 6.2 prospective calibration, CLV, availability, drawdown, and subgroup evidence is incomplete",
                "No new exact provider market/event/role cap is authorized by this ledger",
            ],
        },
        "audit_provenance": {
            "provider_requests_made": 0,
            "paid_credits_used": 0,
            "database_queries_made": 0,
            "network_requests_made": 0,
        },
    }
    return {**ledger, "ledger_sha256": coupled_json_sha256(ledger)}


def save_nfl_prop_readiness_ledger(ledger: dict[str, Any], output_file: Path) -> str:
    """Write a validated create-once readiness ledger."""

    validate_nfl_prop_readiness_ledger(ledger)
    try:
        with output_file.open("x") as handle:
            handle.write(json.dumps(ledger, indent=2, sort_keys=True) + "\n")
    except FileExistsError as exc:
        raise NFLPropReadinessContractError(
            "prop readiness ledger already exists"
        ) from exc
    return hashlib.sha256(output_file.read_bytes()).hexdigest()


def validate_nfl_prop_readiness_ledger(ledger: dict[str, Any]) -> None:
    """Reproduce the ledger hash and permanent zero-stake boundary."""

    if not isinstance(ledger, dict):
        raise NFLPropReadinessContractError("prop readiness ledger must be an object")
    supplied_hash = ledger.get("ledger_sha256")
    body = {key: value for key, value in ledger.items() if key != "ledger_sha256"}
    if supplied_hash != coupled_json_sha256(body):
        raise NFLPropReadinessContractError("prop readiness ledger hash mismatch")
    if ledger.get("readiness_version") != NFL_PROP_READINESS_VERSION:
        raise NFLPropReadinessContractError("prop readiness version differs")
    if set((ledger.get("families") or {})) != set(_FAMILY_SPECS):
        raise NFLPropReadinessContractError("prop readiness family set drifted")
    capture = ledger.get("capture_boundary") or {}
    if (
        capture.get("provider_activation_authorized") is not False
        or capture.get("authorized_market_keys") != []
        or int(capture.get("hard_credit_budget", -1)) != 0
        or int(capture.get("provider_requests_made", -1)) != 0
        or int(capture.get("paid_credits_used", -1)) != 0
    ):
        raise NFLPropReadinessContractError(
            "readiness ledger cannot authorize or execute provider capture"
        )
    promotion = ledger.get("promotion") or {}
    if (
        promotion.get("eligible") is not False
        or promotion.get("stakes_enabled") is not False
        or float(promotion.get("stake_units", math.nan)) != 0
        or promotion.get("automated_wager_placement") is not False
    ):
        raise NFLPropReadinessContractError(
            "readiness ledger cannot enable promotion or wagering"
        )


def _review_family_card(family: str, card: dict[str, Any]) -> dict[str, Any]:
    spec = _FAMILY_SPECS[family]
    if not isinstance(card, dict):
        raise NFLPropReadinessContractError(f"{family} readiness card must be an object")
    if card.get(spec["version_field"]) != spec["version"]:
        raise NFLPropReadinessContractError(f"{family} prop version differs")
    if card.get("operating_mode") != NFL_PROP_READINESS_OPERATING_MODE:
        raise NFLPropReadinessContractError(f"{family} operating mode differs")
    if card.get("stakes_enabled") is not False or float(card.get("stake_units", -1)) != 0:
        raise NFLPropReadinessContractError(f"{family} readiness card is not zero-stake")
    implementation = card.get("implementation_gate_decision")
    if not isinstance(implementation, dict) or implementation.get("passes_all") is not True:
        raise NFLPropReadinessContractError(f"{family} implementation is not accepted")
    markets = card.get(spec["markets_field"])
    if not isinstance(markets, list) or set(markets) != set(spec["markets"]):
        raise NFLPropReadinessContractError(f"{family} market set differs")
    dependency = card.get(spec["dependency_field"])
    if not isinstance(dependency, dict) or not isinstance(dependency.get("eligible"), bool):
        raise NFLPropReadinessContractError(f"{family} dependency decision is invalid")
    real_evidence = card.get(spec["real_evidence_field"])
    if not isinstance(real_evidence, dict) or not isinstance(
        real_evidence.get("statistical_gates_evaluated"), bool
    ):
        raise NFLPropReadinessContractError(f"{family} real evidence decision is invalid")
    readiness = card.get("family_readiness")
    if not isinstance(readiness, dict) or not isinstance(readiness.get(family), bool):
        raise NFLPropReadinessContractError(f"{family} readiness flag is invalid")
    promotion = card.get("promotion")
    if (
        not isinstance(promotion, dict)
        or promotion.get("eligible") is not False
        or float(promotion.get("stake_units", -1)) != 0
    ):
        raise NFLPropReadinessContractError(
            f"{family} card must retain the no-promotion boundary"
        )
    provider = card.get("provider_usage")
    paid_credits = (provider or {}).get("paid_credits_used")
    if not isinstance(paid_credits, int) or paid_credits < 0:
        raise NFLPropReadinessContractError(f"{family} provider usage is invalid")

    real_ready = bool(
        dependency["eligible"]
        and real_evidence.get("status") == "accepted"
        and real_evidence["statistical_gates_evaluated"]
        and readiness[family]
    )
    blockers = list(dependency.get("blockers") or [])
    if real_evidence.get("status") != "accepted":
        blockers.append(f"{family} real timestamp-matched evidence is not accepted")
    if not real_evidence["statistical_gates_evaluated"]:
        blockers.append(f"{family} real statistical gates have not been evaluated")
    if not readiness[family]:
        blockers.append(f"{family} family readiness is false")
    return {
        "prop_version": spec["version"],
        "readiness_card_sha256": coupled_json_sha256(card),
        "market_keys": list(spec["markets"]),
        "market_count": len(spec["markets"]),
        "implementation_ready_for_capture_planning": True,
        "dependency_eligible": dependency["eligible"],
        "real_evidence_status": str(real_evidence.get("status")),
        "statistical_gates_evaluated": real_evidence["statistical_gates_evaluated"],
        "real_evidence_ready_for_zero_stake_review": real_ready,
        "source_card_paid_credits_used": paid_credits,
        "blockers": blockers,
    }


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise NFLPropReadinessContractError("as_of must be timezone-aware")
    return value.astimezone(timezone.utc)


def _is_commit(value: str) -> bool:
    return len(value) == 40 and all(character in "0123456789abcdef" for character in value)
