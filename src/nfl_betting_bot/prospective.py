from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Protocol

from mlb_betting_bot.odds import TheOddsAPIClient, TheOddsAPIRequestError, expected_usage_credits
from mlb_betting_bot.odds_quota import (
    OddsQuotaBlocked,
    OddsQuotaPolicy,
    fetch_odds_with_quota,
)
from nfl_betting_bot.odds_snapshots import (
    NFL_FEATURED_MARKETS,
    NFL_ODDS_SPORT_KEY,
    ingest_nfl_odds_snapshot,
    is_supported_nfl_player_prop,
)
from nfl_betting_bot.identity import is_nflverse_game_id
from nfl_betting_bot.pregame_features import NFL_PREGAME_FEATURE_VERSION
from sports_betting_core.domain import SnapshotRole


NFL_PROSPECTIVE_PROTOCOL_VERSION = "nfl-prospective-v0.2.0"
NFL_PROSPECTIVE_LEGACY_PROTOCOL_VERSION = "nfl-prospective-v0.1.0"
NFL_PROSPECTIVE_PROTOCOL_VERSIONS = {
    NFL_PROSPECTIVE_LEGACY_PROTOCOL_VERSION,
    NFL_PROSPECTIVE_PROTOCOL_VERSION,
}
NFL_PROSPECTIVE_OPERATING_MODE = "zero_stake_shadow"
NFL_PROSPECTIVE_DEPENDENCIES = (
    "phase4_model_card",
    "phase5_opportunity_card",
    "phase5_coupled_card",
)
_FIXED_ROLE_OFFSETS = {
    SnapshotRole.T72: timedelta(hours=72),
    SnapshotRole.T24: timedelta(hours=24),
    SnapshotRole.T90: timedelta(minutes=90),
    SnapshotRole.T30: timedelta(minutes=30),
    SnapshotRole.T5: timedelta(minutes=5),
}
_DEFAULT_DISPATCH_LEAD = timedelta(minutes=2)
_DEFAULT_OPEN_TARGET_BEFORE_KICKOFF = timedelta(days=7)
_OPEN_EXPIRES_BEFORE_KICKOFF = timedelta(hours=72)
_DEFAULT_CLOSE_TARGET_BEFORE_KICKOFF = timedelta(minutes=1)
_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_COHORT_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")


class NFLProspectiveContractError(ValueError):
    """Raised before persistence or provider I/O when the cohort contract is invalid."""


class NFLProspectiveCaptureBlocked(RuntimeError):
    """Raised before provider I/O when a prospective request is not authorized."""


class NFLProspectiveStore(Protocol):
    def claim_nfl_prospective_credit_reservation(self, **kwargs: Any) -> dict[str, Any]: ...

    def insert_nfl_prospective_capture_result(self, record: dict[str, Any]) -> int: ...

    def claim_provider_credit_request(self, **kwargs: Any) -> dict[str, Any]: ...

    def finish_provider_credit_request(self, request_id: str, **kwargs: Any) -> None: ...

    def save_raw_payload(
        self,
        provider: str,
        endpoint: str,
        params: dict[str, Any],
        payload: dict[str, Any],
    ) -> int: ...

    def fetch_canonical_sports_events(self, **kwargs: Any) -> list[dict[str, Any]]: ...

    def fetch_sports_provider_identity_mappings(self, **kwargs: Any) -> list[dict[str, Any]]: ...

    def upsert_sports_provider_identity_mappings(
        self, records: Iterable[dict[str, Any]]
    ) -> int: ...

    def insert_sports_market_quotes(self, records: Iterable[dict[str, Any]]) -> int: ...

    def insert_sports_market_ingest_quarantine(
        self, records: Iterable[dict[str, Any]]
    ) -> int: ...


@dataclass(frozen=True)
class NFLProspectiveCreditAuthorization:
    cohort_key: str
    cohort_manifest_sha256: str
    authorization_sha256: str
    hard_credit_budget: int
    approved_at: datetime
    approved_by: str
    approval_reference: str
    valid_until: datetime

    def __post_init__(self) -> None:
        _cohort_key(self.cohort_key)
        _sha256_value(self.cohort_manifest_sha256, "cohort_manifest_sha256")
        _sha256_value(self.authorization_sha256, "authorization_sha256")
        if self.hard_credit_budget <= 0:
            raise NFLProspectiveContractError("hard credit budget must be positive")
        approved = _aware(self.approved_at, "approved_at")
        valid_until = _aware(self.valid_until, "valid_until")
        if valid_until <= approved:
            raise NFLProspectiveContractError("credit authorization must expire after approval")
        if not self.approved_by.strip():
            raise NFLProspectiveContractError("credit authorization approver is required")
        if not self.approval_reference.strip():
            raise NFLProspectiveContractError("credit authorization reference is required")

    def as_record(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NFLProspectiveCaptureRequest:
    protocol_version: str
    cohort_key: str
    cohort_manifest_sha256: str
    request_key: str
    request_kind: str
    snapshot_role: str
    canonical_event_ids: tuple[str, ...]
    nflverse_game_ids: tuple[str, ...]
    provider_event_id: str | None
    endpoint: str
    markets: tuple[str, ...]
    regions: str
    bookmakers: tuple[str, ...]
    dispatch_at: datetime
    target_at: datetime
    expires_at: datetime
    expected_credits: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NFLProspectiveCapturePlan:
    requests: tuple[NFLProspectiveCaptureRequest, ...]
    blockers: tuple[dict[str, Any], ...]
    credit_ceiling: int
    provider_requests_made: int = 0
    paid_credits_used: int = 0
    dry_run: bool = True
    protocol_version: str = NFL_PROSPECTIVE_PROTOCOL_VERSION

    def as_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": self.protocol_version,
            "requests": [request.as_dict() for request in self.requests],
            "blockers": list(self.blockers),
            "credit_ceiling": self.credit_ceiling,
            "provider_requests_made": self.provider_requests_made,
            "paid_credits_used": self.paid_credits_used,
            "dry_run": self.dry_run,
        }


@dataclass(frozen=True)
class NFLProspectiveCaptureResult:
    protocol_version: str
    cohort_key: str
    request_key: str
    status: str
    observed_at: datetime
    expected_credits: int
    actual_credits: int
    provider_credit_event_id: str | None
    raw_provider_payload_id: int | None
    events_seen: int
    quotes_seen: int
    quotes_inserted: int
    quarantined: int
    duplicate_quotes: int
    reason_code: str | None
    result_sha256: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def dependency_file_record(path: Path) -> dict[str, Any]:
    """Return a sanitized hash and decision summary for one frozen dependency file."""

    payload = json.loads(path.read_text())
    if not isinstance(payload, dict):
        raise NFLProspectiveContractError(f"dependency file {path.name} must contain an object")
    if "phase5_game_environment_dependency" in payload:
        eligible = bool(payload["phase5_game_environment_dependency"].get("eligible"))
    elif "research_gate_decision" in payload:
        eligible = bool(payload["research_gate_decision"].get("passes_all"))
    elif "implementation_gate_decision" in payload:
        eligible = bool(payload["implementation_gate_decision"].get("passes_all")) and bool(
            (payload.get("phase4_game_environment_dependency") or {}).get("eligible")
        )
    else:
        eligible = bool(
            payload.get("eligible")
            or (payload.get("phase4_decision") or {}).get("eligible")
            or (payload.get("readiness_decision") or {}).get("eligible")
        )
    return {
        "filename": path.name,
        "sha256": _file_sha256(path),
        "eligible": eligible,
        "operating_mode": str(
            payload.get("operating_mode") or payload.get("recommendation_mode") or "unknown"
        ),
    }


def build_nfl_prospective_credit_authorization(
    manifest: dict[str, Any],
    *,
    hard_credit_budget: int,
    approved_at: datetime,
    approved_by: str,
    approval_reference: str,
    valid_until: datetime,
) -> NFLProspectiveCreditAuthorization:
    """Hash a human approval separately from the immutable cohort definition."""

    validate_nfl_prospective_cohort_manifest(manifest)
    payload = {
        "schema_version": 1,
        "protocol_version": manifest["protocol_version"],
        "cohort_key": manifest["cohort_key"],
        "cohort_manifest_sha256": manifest["manifest_sha256"],
        "hard_credit_budget": hard_credit_budget,
        "approved_at": _aware(approved_at, "approved_at"),
        "approved_by": approved_by.strip(),
        "approval_reference": approval_reference.strip(),
        "valid_until": _aware(valid_until, "valid_until"),
        "operating_mode": NFL_PROSPECTIVE_OPERATING_MODE,
    }
    return NFLProspectiveCreditAuthorization(
        cohort_key=str(manifest["cohort_key"]),
        cohort_manifest_sha256=str(manifest["manifest_sha256"]),
        authorization_sha256=_sha256(payload),
        hard_credit_budget=hard_credit_budget,
        approved_at=payload["approved_at"],
        approved_by=payload["approved_by"],
        approval_reference=payload["approval_reference"],
        valid_until=payload["valid_until"],
    )


def nfl_prospective_credit_authorization_from_record(
    record: dict[str, Any],
) -> NFLProspectiveCreditAuthorization:
    """Rehydrate and revalidate an authorization read from durable storage."""

    required = {
        "cohort_key",
        "cohort_manifest_sha256",
        "authorization_sha256",
        "hard_credit_budget",
        "approved_at",
        "approved_by",
        "approval_reference",
        "valid_until",
    }
    missing = sorted(required.difference(record))
    if missing:
        raise NFLProspectiveContractError(
            "credit authorization missing fields: " + ", ".join(missing)
        )
    return NFLProspectiveCreditAuthorization(
        cohort_key=str(record["cohort_key"]),
        cohort_manifest_sha256=str(record["cohort_manifest_sha256"]),
        authorization_sha256=str(record["authorization_sha256"]),
        hard_credit_budget=int(record["hard_credit_budget"]),
        approved_at=_aware(record["approved_at"], "approved_at"),
        approved_by=str(record["approved_by"]),
        approval_reference=str(record["approval_reference"]),
        valid_until=_aware(record["valid_until"], "valid_until"),
    )


def build_nfl_prospective_prediction_record(
    manifest: dict[str, Any],
    *,
    canonical_event_id: str,
    snapshot_role: str,
    market_key: str,
    selection_key: str,
    as_of: datetime,
    availability_status: str,
    missing_reason: str | None = None,
    participant_key: str | None = None,
    bookmaker: str | None = None,
    line: float | None = None,
    american_odds: int | None = None,
    model_probability: float | None = None,
    market_no_vig_probability: float | None = None,
    push_probability: float = 0,
    feature_snapshot_id: int | None = None,
    market_quote_id: int | None = None,
    feature_as_of: datetime | None = None,
    quote_observed_at: datetime | None = None,
    prediction: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one immutable zero-stake prediction or explicit unavailable outcome."""

    validate_nfl_prospective_cohort_manifest(manifest)
    if snapshot_role not in manifest["snapshot_roles"]:
        raise NFLProspectiveContractError("prediction snapshot role is outside the cohort")
    if market_key not in {"moneyline", "spread", "total", "player_prop"}:
        raise NFLProspectiveContractError("prediction market is unsupported")
    if not canonical_event_id or not selection_key.strip():
        raise NFLProspectiveContractError("prediction event and selection identities are required")
    timestamp = _aware(as_of, "as_of")
    feature_time = _aware(feature_as_of, "feature_as_of") if feature_as_of else None
    quote_time = _aware(quote_observed_at, "quote_observed_at") if quote_observed_at else None
    if feature_time and feature_time > timestamp:
        raise NFLProspectiveContractError("feature snapshot is later than prediction cutoff")
    if quote_time and quote_time > timestamp:
        raise NFLProspectiveContractError("market quote is later than prediction cutoff")
    if not 0 <= push_probability <= 1:
        raise NFLProspectiveContractError("push probability must be between zero and one")
    for label, value in (
        ("model_probability", model_probability),
        ("market_no_vig_probability", market_no_vig_probability),
    ):
        if value is not None and not 0 <= value <= 1:
            raise NFLProspectiveContractError(f"{label} must be between zero and one")

    available = availability_status == "available"
    unavailable = availability_status == "unavailable"
    if not available and not unavailable:
        raise NFLProspectiveContractError("availability status must be available or unavailable")
    if available:
        if manifest["prediction_policy"] != "zero_stake_shadow":
            raise NFLProspectiveContractError(
                "available predictions require all frozen dependencies to be eligible"
            )
        if missing_reason is not None:
            raise NFLProspectiveContractError("available prediction cannot have a missing reason")
        required_values = {
            "bookmaker": bookmaker,
            "american_odds": american_odds,
            "model_probability": model_probability,
            "market_no_vig_probability": market_no_vig_probability,
            "feature_snapshot_id": feature_snapshot_id,
            "market_quote_id": market_quote_id,
            "feature_as_of": feature_time,
            "quote_observed_at": quote_time,
        }
        missing = sorted(key for key, value in required_values.items() if value is None)
        if missing:
            raise NFLProspectiveContractError(
                "available prediction missing fields: " + ", ".join(missing)
            )
        if american_odds == 0:
            raise NFLProspectiveContractError("American odds cannot be zero")
        if market_key != "moneyline" and line is None:
            raise NFLProspectiveContractError("available non-moneyline prediction requires a line")
    else:
        if not missing_reason or not missing_reason.strip():
            raise NFLProspectiveContractError("unavailable prediction requires a missing reason")
        if bookmaker is not None or american_odds is not None or market_quote_id is not None:
            raise NFLProspectiveContractError(
                "unavailable prediction cannot manufacture a book, price, or quote"
            )
    if market_key == "player_prop" and not str(participant_key or "").strip():
        raise NFLProspectiveContractError("player-prop prediction requires player identity")

    record = {
        "cohort_key": manifest["cohort_key"],
        "canonical_event_id": canonical_event_id,
        "snapshot_role": snapshot_role,
        "market_key": market_key,
        "participant_key": participant_key,
        "selection_key": selection_key.strip(),
        "bookmaker": bookmaker,
        "line": line,
        "american_odds": american_odds,
        "model_probability": model_probability,
        "market_no_vig_probability": market_no_vig_probability,
        "push_probability": push_probability,
        "feature_snapshot_id": feature_snapshot_id,
        "market_quote_id": market_quote_id,
        "as_of": timestamp,
        "feature_as_of": feature_time,
        "quote_observed_at": quote_time,
        "availability_status": availability_status,
        "missing_reason": missing_reason,
        "prediction": {
            **(prediction or {}),
            "cohort_manifest_sha256": manifest["manifest_sha256"],
            "operating_mode": NFL_PROSPECTIVE_OPERATING_MODE,
            "stakes_enabled": False,
            "stake_units": 0,
            "wager_placement_enabled": False,
        },
    }
    return {**record, "prediction_sha256": _sha256(record)}


def build_nfl_prospective_cohort_manifest(
    *,
    cohort_key: str,
    season: int,
    starts_at: datetime,
    ends_at: datetime,
    dependencies: dict[str, dict[str, Any]],
    source_commit: str,
    nflverse_game_ids: tuple[str, ...],
    snapshot_roles: tuple[str, ...] = tuple(role.value for role in SnapshotRole),
    featured_markets: tuple[str, ...] = NFL_FEATURED_MARKETS,
    player_prop_markets: tuple[str, ...] = (),
    regions: str = "us",
    bookmakers: tuple[str, ...] = (),
    dispatch_lead: timedelta = _DEFAULT_DISPATCH_LEAD,
    open_target_before_kickoff: timedelta = _DEFAULT_OPEN_TARGET_BEFORE_KICKOFF,
    close_target_before_kickoff: timedelta = _DEFAULT_CLOSE_TARGET_BEFORE_KICKOFF,
) -> dict[str, Any]:
    """Freeze a deterministic zero-stake cohort without activating provider usage."""

    key = _cohort_key(cohort_key)
    start = _aware(starts_at, "starts_at")
    end = _aware(ends_at, "ends_at")
    if end <= start:
        raise NFLProspectiveContractError("cohort end must follow cohort start")
    if season < 1999:
        raise NFLProspectiveContractError("season must be at least 1999")
    _commit(source_commit)
    game_ids = tuple(dict.fromkeys(value.strip() for value in nflverse_game_ids))
    if not game_ids:
        raise NFLProspectiveContractError(
            "at least one exact nflverse game ID is required"
        )
    invalid_game_ids = sorted(
        game_id for game_id in game_ids if not is_nflverse_game_id(game_id)
    )
    if invalid_game_ids:
        raise NFLProspectiveContractError(
            "invalid nflverse game IDs: " + ", ".join(invalid_game_ids)
        )
    roles = tuple(dict.fromkeys(snapshot_roles))
    unknown_roles = sorted(set(roles) - {role.value for role in SnapshotRole})
    if not roles or unknown_roles:
        raise NFLProspectiveContractError(
            "snapshot roles are invalid" + (": " + ", ".join(unknown_roles) if unknown_roles else "")
        )
    featured = tuple(dict.fromkeys(market.strip().lower() for market in featured_markets))
    if featured not in ((), NFL_FEATURED_MARKETS):
        raise NFLProspectiveContractError(
            "featured markets must be the complete h2h/spreads/totals bundle or empty"
        )
    props = tuple(dict.fromkeys(market.strip().lower() for market in player_prop_markets))
    invalid_props = sorted(market for market in props if not is_supported_nfl_player_prop(market))
    if invalid_props:
        raise NFLProspectiveContractError(
            "unsupported NFL player prop markets: " + ", ".join(invalid_props)
        )
    if not featured and not props:
        raise NFLProspectiveContractError(
            "a cohort must include featured markets, player props, or both"
        )
    missing_dependencies = sorted(set(NFL_PROSPECTIVE_DEPENDENCIES) - dependencies.keys())
    extra_dependencies = sorted(dependencies.keys() - set(NFL_PROSPECTIVE_DEPENDENCIES))
    if missing_dependencies or extra_dependencies:
        raise NFLProspectiveContractError(
            "dependency keys must be exactly: " + ", ".join(NFL_PROSPECTIVE_DEPENDENCIES)
        )
    normalized_dependencies: dict[str, dict[str, Any]] = {}
    for name in NFL_PROSPECTIVE_DEPENDENCIES:
        record = dependencies[name]
        if not isinstance(record, dict):
            raise NFLProspectiveContractError(f"dependency {name} must be an object")
        digest = _sha256_value(str(record.get("sha256") or ""), f"{name}.sha256")
        normalized_dependencies[name] = {
            "filename": str(record.get("filename") or name),
            "sha256": digest,
            "eligible": bool(record.get("eligible")),
            "operating_mode": str(record.get("operating_mode") or "unknown"),
        }
    region_values = tuple(dict.fromkeys(value.strip() for value in regions.split(",") if value.strip()))
    if not region_values:
        raise NFLProspectiveContractError("at least one region is required")
    book_values = tuple(dict.fromkeys(value.strip() for value in bookmakers if value.strip()))
    _validate_capture_policy_values(
        dispatch_lead=dispatch_lead,
        open_target_before_kickoff=open_target_before_kickoff,
        close_target_before_kickoff=close_target_before_kickoff,
    )
    dependency_ready = all(
        normalized_dependencies[name]["eligible"] for name in NFL_PROSPECTIVE_DEPENDENCIES
    )
    manifest = {
        "schema_version": 1,
        "protocol_version": NFL_PROSPECTIVE_PROTOCOL_VERSION,
        "cohort_key": key,
        "season": season,
        "nflverse_game_ids": list(game_ids),
        "starts_at": start.isoformat(),
        "ends_at": end.isoformat(),
        "source_commit": source_commit,
        "feature_version": NFL_PREGAME_FEATURE_VERSION,
        "snapshot_roles": list(roles),
        "featured_markets": list(featured),
        "player_prop_markets": list(props),
        "regions": ",".join(region_values),
        "bookmakers": list(book_values),
        "capture_policy": {
            "dispatch_lead_seconds": int(dispatch_lead.total_seconds()),
            "open_target_before_kickoff_seconds": int(
                open_target_before_kickoff.total_seconds()
            ),
            "open_expires_before_kickoff_seconds": int(
                _OPEN_EXPIRES_BEFORE_KICKOFF.total_seconds()
            ),
            "close_target_before_kickoff_seconds": int(
                close_target_before_kickoff.total_seconds()
            ),
            "late_request_policy": "missed_no_relabel_no_backfill",
        },
        "dependencies": normalized_dependencies,
        "dependency_ready": dependency_ready,
        "prediction_policy": (
            "zero_stake_shadow" if dependency_ready else "observation_only_unqualified"
        ),
        "provider_activation": "requires_separate_hard_credit_authorization",
        "hard_credit_budget": None,
        "automated_wager_placement": False,
        "stakes_enabled": False,
        "stake_units": 0,
        "nflverse_schedule_lines_used_as_prices": False,
        "operating_mode": NFL_PROSPECTIVE_OPERATING_MODE,
    }
    return {**manifest, "manifest_sha256": _sha256(manifest)}


def save_nfl_prospective_cohort_manifest(manifest: dict[str, Any], output_file: Path) -> str:
    """Write a create-once cohort manifest after reproducing its canonical hash."""

    validate_nfl_prospective_cohort_manifest(manifest)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    with output_file.open("x") as handle:
        handle.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return _file_sha256(output_file)


def load_nfl_prospective_cohort_manifest(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text())
    if not isinstance(payload, dict):
        raise NFLProspectiveContractError("cohort manifest must contain an object")
    validate_nfl_prospective_cohort_manifest(payload)
    return payload


def validate_nfl_prospective_cohort_manifest(manifest: dict[str, Any]) -> None:
    required = {
        "schema_version",
        "protocol_version",
        "cohort_key",
        "season",
        "starts_at",
        "ends_at",
        "source_commit",
        "feature_version",
        "snapshot_roles",
        "featured_markets",
        "player_prop_markets",
        "regions",
        "bookmakers",
        "capture_policy",
        "dependencies",
        "dependency_ready",
        "prediction_policy",
        "provider_activation",
        "hard_credit_budget",
        "automated_wager_placement",
        "stakes_enabled",
        "stake_units",
        "nflverse_schedule_lines_used_as_prices",
        "operating_mode",
        "manifest_sha256",
    }
    protocol_version = str(manifest.get("protocol_version") or "")
    if protocol_version == NFL_PROSPECTIVE_PROTOCOL_VERSION:
        required.add("nflverse_game_ids")
    missing = sorted(required - manifest.keys())
    if missing:
        raise NFLProspectiveContractError("cohort manifest missing fields: " + ", ".join(missing))
    digest = _sha256_value(str(manifest["manifest_sha256"]), "manifest_sha256")
    unsigned = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    if _sha256(unsigned) != digest:
        raise NFLProspectiveContractError("cohort manifest hash mismatch")
    _cohort_key(str(manifest["cohort_key"]))
    _commit(str(manifest["source_commit"]))
    if not isinstance(manifest["season"], int) or manifest["season"] < 1999:
        raise NFLProspectiveContractError("cohort season is invalid")
    if protocol_version not in NFL_PROSPECTIVE_PROTOCOL_VERSIONS:
        raise NFLProspectiveContractError("prospective protocol version drifted")
    if protocol_version == NFL_PROSPECTIVE_PROTOCOL_VERSION:
        game_ids = manifest["nflverse_game_ids"]
        if (
            not isinstance(game_ids, list)
            or not game_ids
            or len(game_ids) != len(set(game_ids))
            or any(
                not isinstance(value, str) or not is_nflverse_game_id(value)
                for value in game_ids
            )
        ):
            raise NFLProspectiveContractError(
                "cohort nflverse game IDs must be a unique nonempty exact allowlist"
            )
    elif "nflverse_game_ids" in manifest:
        raise NFLProspectiveContractError(
            "legacy prospective manifests cannot add an unversioned game allowlist"
        )
    if manifest["feature_version"] != NFL_PREGAME_FEATURE_VERSION:
        raise NFLProspectiveContractError("pregame feature version drifted")
    if manifest["operating_mode"] != NFL_PROSPECTIVE_OPERATING_MODE:
        raise NFLProspectiveContractError("prospective operating mode must remain zero stake")
    if (
        manifest["stakes_enabled"] is not False
        or manifest["stake_units"] != 0
        or manifest["automated_wager_placement"] is not False
    ):
        raise NFLProspectiveContractError("prospective cohorts cannot enable wagering")
    if manifest["hard_credit_budget"] is not None:
        raise NFLProspectiveContractError("cohort manifest cannot self-authorize provider credits")
    if manifest["provider_activation"] != "requires_separate_hard_credit_authorization":
        raise NFLProspectiveContractError("provider activation must remain separately authorized")
    if manifest["nflverse_schedule_lines_used_as_prices"] is not False:
        raise NFLProspectiveContractError("nflverse schedule lines cannot be prices")
    roles = manifest["snapshot_roles"]
    if (
        not isinstance(roles, list)
        or not roles
        or len(roles) != len(set(roles))
        or set(roles) - {role.value for role in SnapshotRole}
    ):
        raise NFLProspectiveContractError("cohort snapshot roles are invalid")
    featured = manifest["featured_markets"]
    if featured not in ([], list(NFL_FEATURED_MARKETS)):
        raise NFLProspectiveContractError("cohort featured markets drifted")
    props = manifest["player_prop_markets"]
    if (
        not isinstance(props, list)
        or len(props) != len(set(props))
        or any(
            not isinstance(value, str) or not is_supported_nfl_player_prop(value)
            for value in props
        )
    ):
        raise NFLProspectiveContractError("cohort player prop markets are invalid")
    if not featured and not props:
        raise NFLProspectiveContractError("cohort market scope is empty")
    if not isinstance(manifest["regions"], str) or not manifest["regions"].strip():
        raise NFLProspectiveContractError("cohort regions are invalid")
    bookmakers = manifest["bookmakers"]
    if not isinstance(bookmakers, list) or any(
        not isinstance(value, str) or not value.strip() for value in bookmakers
    ):
        raise NFLProspectiveContractError("cohort bookmakers are invalid")
    _capture_policy(manifest)
    start = _aware(manifest["starts_at"], "starts_at")
    end = _aware(manifest["ends_at"], "ends_at")
    if end <= start:
        raise NFLProspectiveContractError("cohort end must follow cohort start")
    dependencies = manifest["dependencies"]
    if not isinstance(dependencies, dict):
        raise NFLProspectiveContractError("cohort dependencies must be an object")
    if set(dependencies) != set(NFL_PROSPECTIVE_DEPENDENCIES):
        raise NFLProspectiveContractError("cohort dependency set drifted")
    for name, record in dependencies.items():
        if not isinstance(record, dict):
            raise NFLProspectiveContractError(f"dependency {name} must be an object")
        _sha256_value(str(record.get("sha256") or ""), f"{name}.sha256")
        if not isinstance(record.get("eligible"), bool):
            raise NFLProspectiveContractError(f"dependency {name}.eligible must be boolean")
    dependency_ready = all(bool(dependencies[name].get("eligible")) for name in dependencies)
    if dependency_ready != bool(manifest["dependency_ready"]):
        raise NFLProspectiveContractError("dependency readiness is inconsistent")
    expected_policy = "zero_stake_shadow" if dependency_ready else "observation_only_unqualified"
    if manifest["prediction_policy"] != expected_policy:
        raise NFLProspectiveContractError("prediction policy is inconsistent with dependencies")


def build_nfl_prospective_capture_plan(
    events: Iterable[dict[str, Any]],
    *,
    manifest: dict[str, Any],
) -> NFLProspectiveCapturePlan:
    """Create the full deterministic request schedule without provider I/O."""

    validate_nfl_prospective_cohort_manifest(manifest)
    dispatch_lead, open_target_before_kickoff, close_target_before_kickoff = (
        _capture_policy(manifest)
    )
    cohort_key = str(manifest["cohort_key"])
    cohort_start = _aware(manifest["starts_at"], "starts_at")
    cohort_end = _aware(manifest["ends_at"], "ends_at")
    roles = tuple(SnapshotRole(value) for value in manifest["snapshot_roles"])
    props = tuple(str(value) for value in manifest["player_prop_markets"])
    scoped_game_ids = (
        tuple(str(value) for value in manifest["nflverse_game_ids"])
        if manifest["protocol_version"] == NFL_PROSPECTIVE_PROTOCOL_VERSION
        else None
    )
    normalized_events = _normalize_events(
        events,
        cohort_start=cohort_start,
        cohort_end=cohort_end,
        nflverse_game_ids=scoped_game_ids,
    )
    requests: list[NFLProspectiveCaptureRequest] = []
    blockers: list[dict[str, Any]] = []

    featured_groups: dict[tuple[SnapshotRole, datetime, datetime, datetime], list[dict[str, Any]]] = {}
    if manifest["featured_markets"]:
        for event in normalized_events:
            kickoff = event["scheduled_start"]
            for role in roles:
                dispatch, target, expires = _capture_window(
                    role,
                    kickoff=kickoff,
                    cohort_start=cohort_start,
                    dispatch_lead=dispatch_lead,
                    open_target_before_kickoff=open_target_before_kickoff,
                    close_target_before_kickoff=close_target_before_kickoff,
                )
                if target > expires:
                    blockers.append(
                        {
                            "canonical_event_id": event["id"],
                            "nflverse_game_id": event["provider_event_id"],
                            "snapshot_role": role.value,
                            "reason_code": "cohort_started_after_capture_window",
                        }
                    )
                    continue
                if dispatch >= kickoff:
                    blockers.append(
                        {
                            "canonical_event_id": event["id"],
                            "nflverse_game_id": event["provider_event_id"],
                            "snapshot_role": role.value,
                            "reason_code": "cohort_started_after_capture_window",
                        }
                    )
                    continue
                featured_groups.setdefault((role, dispatch, target, expires), []).append(event)

    for (role, dispatch, target, expires), group in sorted(
        featured_groups.items(), key=lambda item: (item[0][1], item[0][0].value)
    ):
        requests.append(
            _request(
                protocol_version=str(manifest["protocol_version"]),
                cohort_key=cohort_key,
                cohort_manifest_sha256=str(manifest["manifest_sha256"]),
                request_kind="featured",
                snapshot_role=role,
                events=group,
                provider_event_id=None,
                markets=tuple(manifest["featured_markets"]),
                regions=str(manifest["regions"]),
                bookmakers=tuple(manifest["bookmakers"]),
                dispatch_at=dispatch,
                target_at=target,
                expires_at=expires,
            )
        )

    if props:
        for event in normalized_events:
            odds_event_id = str(event.get("odds_provider_event_id") or "").strip()
            if not odds_event_id:
                blockers.append(
                    {
                        "canonical_event_id": event["id"],
                        "nflverse_game_id": event["provider_event_id"],
                        "snapshot_role": None,
                        "reason_code": "missing_odds_provider_event_id_for_props",
                    }
                )
                continue
            for role in roles:
                dispatch, target, expires = _capture_window(
                    role,
                    kickoff=event["scheduled_start"],
                    cohort_start=cohort_start,
                    dispatch_lead=dispatch_lead,
                    open_target_before_kickoff=open_target_before_kickoff,
                    close_target_before_kickoff=close_target_before_kickoff,
                )
                if target > expires or dispatch >= event["scheduled_start"]:
                    continue
                requests.append(
                    _request(
                        protocol_version=str(manifest["protocol_version"]),
                        cohort_key=cohort_key,
                        cohort_manifest_sha256=str(manifest["manifest_sha256"]),
                        request_kind="player_props",
                        snapshot_role=role,
                        events=[event],
                        provider_event_id=odds_event_id,
                        markets=props,
                        regions=str(manifest["regions"]),
                        bookmakers=tuple(manifest["bookmakers"]),
                        dispatch_at=dispatch,
                        target_at=target,
                        expires_at=expires,
                    )
                )

    requests.sort(key=lambda request: (request.dispatch_at, request.request_key))
    return NFLProspectiveCapturePlan(
        requests=tuple(requests),
        blockers=tuple(
            sorted(
                blockers,
                key=lambda item: (
                    str(item.get("nflverse_game_id")),
                    str(item.get("snapshot_role")),
                    str(item.get("reason_code")),
                ),
            )
        ),
        credit_ceiling=sum(request.expected_credits for request in requests),
        protocol_version=str(manifest["protocol_version"]),
    )


def due_nfl_prospective_requests(
    plan: NFLProspectiveCapturePlan,
    *,
    as_of: datetime,
    completed_request_keys: Iterable[str] = (),
) -> tuple[NFLProspectiveCaptureRequest, ...]:
    """Return uncompleted requests whose safe dispatch windows are open."""

    now = _aware(as_of, "as_of")
    completed = set(completed_request_keys)
    return tuple(
        request
        for request in plan.requests
        if request.request_key not in completed
        and request.dispatch_at <= now
        and (
            now <= request.expires_at
            if request.snapshot_role in {role.value for role in _FIXED_ROLE_OFFSETS}
            else now < request.expires_at
        )
    )


def execute_nfl_prospective_capture(
    request: NFLProspectiveCaptureRequest,
    *,
    store: NFLProspectiveStore,
    client: TheOddsAPIClient,
    quota_policy: OddsQuotaPolicy,
    authorization: NFLProspectiveCreditAuthorization,
    as_of: datetime,
) -> NFLProspectiveCaptureResult:
    """Execute one at-most-once capture through both hard-cap and shared quota gates."""

    now = _aware(as_of, "as_of")
    _validate_authorization(request, authorization, now=now)
    if request not in due_nfl_prospective_requests(
        NFLProspectiveCapturePlan(
            (request,),
            (),
            request.expected_credits,
            protocol_version=request.protocol_version,
        ),
        as_of=now,
    ):
        raise NFLProspectiveCaptureBlocked("prospective request is outside its safe window")
    reservation = store.claim_nfl_prospective_credit_reservation(
        cohort_key=request.cohort_key,
        cohort_manifest_sha256=request.cohort_manifest_sha256,
        request_key=request.request_key,
        request_kind=request.request_kind,
        snapshot_role=request.snapshot_role,
        endpoint=request.endpoint,
        provider_event_id=request.provider_event_id,
        markets=request.markets,
        regions=request.regions,
        bookmakers=request.bookmakers,
        canonical_event_ids=request.canonical_event_ids,
        dispatch_at=request.dispatch_at,
        target_at=request.target_at,
        expires_at=request.expires_at,
        expected_credits=request.expected_credits,
        authorization_sha256=authorization.authorization_sha256,
        reserved_at=now,
    )
    if not reservation.get("allowed"):
        reason = str(reservation.get("reason") or "prospective_credit_unavailable")
        raise NFLProspectiveCaptureBlocked(f"prospective capture blocked before I/O: {reason}")

    try:
        metered = fetch_odds_with_quota(
            client=client,
            store=store,
            policy=quota_policy,
            category=f"nfl_prospective:{request.cohort_key}:{request.snapshot_role}",
            sport_key=NFL_ODDS_SPORT_KEY,
            markets=request.markets,
            regions=request.regions,
            bookmakers=request.bookmakers or None,
            provider_event_id=request.provider_event_id,
            requested_at=now,
        )
    except OddsQuotaBlocked:
        result = _capture_result(
            request,
            status="blocked_shared_quota",
            observed_at=now,
            reason_code="shared_quota_blocked",
        )
        store.insert_nfl_prospective_capture_result(result.as_dict())
        raise NFLProspectiveCaptureBlocked(
            "prospective capture blocked by shared provider quota before I/O"
        ) from None
    except TheOddsAPIRequestError as exc:
        actual = exc.usage.get("requests_last")
        result = _capture_result(
            request,
            status="provider_error",
            observed_at=now,
            actual_credits=int(actual) if actual is not None else request.expected_credits,
            reason_code=exc.code or "provider_request_error",
        )
        store.insert_nfl_prospective_capture_result(result.as_dict())
        raise
    except Exception as exc:
        result = _capture_result(
            request,
            status="client_response_error",
            observed_at=now,
            actual_credits=request.expected_credits,
            reason_code=type(exc).__name__,
        )
        store.insert_nfl_prospective_capture_result(result.as_dict())
        raise

    try:
        ingest = ingest_nfl_odds_snapshot(
            metered.response,
            store=store,
            snapshot_role=SnapshotRole(request.snapshot_role),
            endpoint=request.endpoint,
            request_params={
                "regions": request.regions,
                "markets": ",".join(request.markets),
                "bookmakers": ",".join(request.bookmakers),
                "cohort_key": request.cohort_key,
                "request_key": request.request_key,
            },
            credit_request_id=metered.credit_request_id,
            credit_cost=metered.credit_cost,
            allowed_canonical_event_ids=request.canonical_event_ids,
        )
    except Exception as exc:
        result = _capture_result(
            request,
            status="ingest_error",
            observed_at=metered.response.received_at,
            actual_credits=metered.credit_cost,
            provider_credit_event_id=metered.credit_request_id,
            reason_code=type(exc).__name__,
        )
        store.insert_nfl_prospective_capture_result(result.as_dict())
        raise
    status = "success" if ingest.quotes_inserted > 0 else "quarantined"
    result = _capture_result(
        request,
        status=status,
        observed_at=metered.response.received_at,
        actual_credits=metered.credit_cost,
        provider_credit_event_id=metered.credit_request_id,
        raw_provider_payload_id=ingest.raw_provider_payload_id,
        events_seen=ingest.events_seen,
        quotes_seen=ingest.quotes_seen,
        quotes_inserted=ingest.quotes_inserted,
        quarantined=ingest.quarantined,
        duplicate_quotes=ingest.duplicate_quotes,
        reason_code=None if status == "success" else "no_quotes_persisted",
    )
    if store.insert_nfl_prospective_capture_result(result.as_dict()) != 1:
        raise NFLProspectiveContractError("prospective terminal result was not inserted")
    return result


def summarize_nfl_prospective_operations(
    plan: NFLProspectiveCapturePlan,
    results: Iterable[dict[str, Any]],
    *,
    as_of: datetime,
) -> dict[str, Any]:
    """Report operational coverage without treating incomplete outcomes as model evidence."""

    now = _aware(as_of, "as_of")
    terminal = list(results)
    result_by_key: dict[str, dict[str, Any]] = {}
    for result in terminal:
        request_key = str(result.get("request_key") or "")
        if request_key in result_by_key:
            raise NFLProspectiveContractError("duplicate prospective terminal result")
        result_by_key[request_key] = result
    counts = {"pending": 0, "due": 0, "missed": 0, "completed": 0}
    for request in plan.requests:
        if request.request_key in result_by_key:
            counts["completed"] += 1
        elif now < request.dispatch_at:
            counts["pending"] += 1
        elif now > request.expires_at or (
            now == request.expires_at
            and request.snapshot_role not in {role.value for role in _FIXED_ROLE_OFFSETS}
        ):
            counts["missed"] += 1
        else:
            counts["due"] += 1
    status_counts: dict[str, int] = {}
    for result in terminal:
        status = str(result.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
    actual_credits = sum(int(result.get("actual_credits") or 0) for result in terminal)
    quote_rows = sum(int(result.get("quotes_inserted") or 0) for result in terminal)
    quarantine_rows = sum(int(result.get("quarantined") or 0) for result in terminal)
    return {
        "protocol_version": plan.protocol_version,
        "as_of": now.isoformat(),
        "scheduled_requests": len(plan.requests),
        "schedule_status": counts,
        "terminal_status": dict(sorted(status_counts.items())),
        "planning_blockers": len(plan.blockers),
        "planned_credit_ceiling": plan.credit_ceiling,
        "actual_credits": actual_credits,
        "quote_rows_inserted": quote_rows,
        "quarantine_rows": quarantine_rows,
        "quota_overrun": actual_credits > plan.credit_ceiling,
        "calibration_evaluated": False,
        "clv_evaluated": False,
        "roi_evaluated": False,
        "drawdown_evaluated": False,
        "ready_for_phase6_evidence": False,
        "operating_mode": NFL_PROSPECTIVE_OPERATING_MODE,
        "stakes_enabled": False,
        "stake_units": 0,
    }


def _normalize_events(
    events: Iterable[dict[str, Any]],
    *,
    cohort_start: datetime,
    cohort_end: datetime,
    nflverse_game_ids: tuple[str, ...] | None,
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen_canonical_ids: set[str] = set()
    seen_provider_ids: set[str] = set()
    exact_scope = set(nflverse_game_ids or ())
    for event in events:
        missing = sorted(
            {"id", "provider", "provider_event_id", "scheduled_start"} - event.keys()
        )
        if missing:
            raise NFLProspectiveContractError("canonical event missing fields: " + ", ".join(missing))
        if event["provider"] != "nflverse":
            raise NFLProspectiveContractError("prospective NFL events must use nflverse identity")
        event_id = str(event["id"])
        if event_id in seen_canonical_ids:
            raise NFLProspectiveContractError("duplicate canonical event in prospective plan")
        seen_canonical_ids.add(event_id)
        provider_event_id = str(event["provider_event_id"])
        if exact_scope and provider_event_id not in exact_scope:
            continue
        if provider_event_id in seen_provider_ids:
            raise NFLProspectiveContractError(
                "duplicate nflverse game ID in prospective plan"
            )
        seen_provider_ids.add(provider_event_id)
        kickoff = _aware(event["scheduled_start"], "event.scheduled_start")
        if not cohort_start <= kickoff <= cohort_end:
            continue
        normalized.append({**event, "id": event_id, "scheduled_start": kickoff})
    missing_game_ids = sorted(exact_scope - seen_provider_ids)
    if missing_game_ids:
        raise NFLProspectiveContractError(
            "cohort nflverse game IDs did not resolve uniquely inside its window: "
            + ", ".join(missing_game_ids)
        )
    return sorted(
        normalized,
        key=lambda event: (event["scheduled_start"], event["provider_event_id"]),
    )


def _capture_window(
    role: SnapshotRole,
    *,
    kickoff: datetime,
    cohort_start: datetime,
    dispatch_lead: timedelta,
    open_target_before_kickoff: timedelta,
    close_target_before_kickoff: timedelta,
) -> tuple[datetime, datetime, datetime]:
    if role in _FIXED_ROLE_OFFSETS:
        target = kickoff - _FIXED_ROLE_OFFSETS[role]
        return target - dispatch_lead, target, target
    if role is SnapshotRole.OPEN:
        target = max(cohort_start, kickoff - open_target_before_kickoff)
        return target, target, kickoff - _OPEN_EXPIRES_BEFORE_KICKOFF
    target = kickoff - close_target_before_kickoff
    return target - dispatch_lead, target, kickoff


def _request(
    *,
    cohort_key: str,
    cohort_manifest_sha256: str,
    request_kind: str,
    snapshot_role: SnapshotRole,
    events: list[dict[str, Any]],
    provider_event_id: str | None,
    markets: tuple[str, ...],
    regions: str,
    bookmakers: tuple[str, ...],
    dispatch_at: datetime,
    target_at: datetime,
    expires_at: datetime,
    protocol_version: str = NFL_PROSPECTIVE_PROTOCOL_VERSION,
) -> NFLProspectiveCaptureRequest:
    event_ids = tuple(sorted(str(event["id"]) for event in events))
    game_ids = tuple(sorted(str(event["provider_event_id"]) for event in events))
    endpoint = (
        f"/v4/sports/{NFL_ODDS_SPORT_KEY}/events/{provider_event_id}/odds"
        if provider_event_id
        else f"/v4/sports/{NFL_ODDS_SPORT_KEY}/odds"
    )
    identity = {
        "protocol_version": protocol_version,
        "cohort_key": cohort_key,
        "cohort_manifest_sha256": cohort_manifest_sha256,
        "request_kind": request_kind,
        "snapshot_role": snapshot_role.value,
        "canonical_event_ids": event_ids,
        "provider_event_id": provider_event_id,
        "markets": markets,
        "regions": regions,
        "bookmakers": bookmakers,
        "dispatch_at": dispatch_at,
        "target_at": target_at,
        "expires_at": expires_at,
    }
    return NFLProspectiveCaptureRequest(
        protocol_version=protocol_version,
        cohort_key=cohort_key,
        cohort_manifest_sha256=cohort_manifest_sha256,
        request_key=_sha256(identity),
        request_kind=request_kind,
        snapshot_role=snapshot_role.value,
        canonical_event_ids=event_ids,
        nflverse_game_ids=game_ids,
        provider_event_id=provider_event_id,
        endpoint=endpoint,
        markets=markets,
        regions=regions,
        bookmakers=bookmakers,
        dispatch_at=dispatch_at,
        target_at=target_at,
        expires_at=expires_at,
        expected_credits=expected_usage_credits(
            markets=markets,
            regions=regions,
            bookmakers=bookmakers or None,
        ),
    )


def _validate_authorization(
    request: NFLProspectiveCaptureRequest,
    authorization: NFLProspectiveCreditAuthorization,
    *,
    now: datetime,
) -> None:
    if authorization.cohort_key != request.cohort_key:
        raise NFLProspectiveCaptureBlocked("credit authorization belongs to another cohort")
    if authorization.cohort_manifest_sha256 != request.cohort_manifest_sha256:
        raise NFLProspectiveCaptureBlocked("credit authorization belongs to another manifest")
    if not authorization.approved_at <= now <= authorization.valid_until:
        raise NFLProspectiveCaptureBlocked("credit authorization is not currently valid")
    if request.expected_credits > authorization.hard_credit_budget:
        raise NFLProspectiveCaptureBlocked("request exceeds the authorized hard credit budget")


def _capture_policy(manifest: dict[str, Any]) -> tuple[timedelta, timedelta, timedelta]:
    policy = manifest.get("capture_policy")
    required = {
        "dispatch_lead_seconds",
        "open_target_before_kickoff_seconds",
        "open_expires_before_kickoff_seconds",
        "close_target_before_kickoff_seconds",
        "late_request_policy",
    }
    if not isinstance(policy, dict) or set(policy) != required:
        raise NFLProspectiveContractError("cohort capture policy is invalid")
    if policy["open_expires_before_kickoff_seconds"] != int(
        _OPEN_EXPIRES_BEFORE_KICKOFF.total_seconds()
    ):
        raise NFLProspectiveContractError("open expiration policy drifted")
    if policy["late_request_policy"] != "missed_no_relabel_no_backfill":
        raise NFLProspectiveContractError("late request policy drifted")
    try:
        dispatch_lead = timedelta(seconds=int(policy["dispatch_lead_seconds"]))
        open_target = timedelta(seconds=int(policy["open_target_before_kickoff_seconds"]))
        close_target = timedelta(seconds=int(policy["close_target_before_kickoff_seconds"]))
    except (TypeError, ValueError) as exc:
        raise NFLProspectiveContractError("cohort capture policy intervals are invalid") from exc
    _validate_capture_policy_values(
        dispatch_lead=dispatch_lead,
        open_target_before_kickoff=open_target,
        close_target_before_kickoff=close_target,
    )
    return dispatch_lead, open_target, close_target


def _validate_capture_policy_values(
    *,
    dispatch_lead: timedelta,
    open_target_before_kickoff: timedelta,
    close_target_before_kickoff: timedelta,
) -> None:
    if dispatch_lead <= timedelta(0):
        raise NFLProspectiveContractError("dispatch lead must be positive")
    if open_target_before_kickoff <= _OPEN_EXPIRES_BEFORE_KICKOFF:
        raise NFLProspectiveContractError("open target must precede t72")
    if not timedelta(0) < close_target_before_kickoff < timedelta(minutes=5):
        raise NFLProspectiveContractError("close target must be between kickoff and t5")


def _capture_result(
    request: NFLProspectiveCaptureRequest,
    *,
    status: str,
    observed_at: datetime,
    actual_credits: int = 0,
    provider_credit_event_id: str | None = None,
    raw_provider_payload_id: int | None = None,
    events_seen: int = 0,
    quotes_seen: int = 0,
    quotes_inserted: int = 0,
    quarantined: int = 0,
    duplicate_quotes: int = 0,
    reason_code: str | None,
) -> NFLProspectiveCaptureResult:
    payload = {
        "protocol_version": request.protocol_version,
        "cohort_key": request.cohort_key,
        "request_key": request.request_key,
        "status": status,
        "observed_at": _aware(observed_at, "observed_at"),
        "expected_credits": request.expected_credits,
        "actual_credits": actual_credits,
        "provider_credit_event_id": provider_credit_event_id,
        "raw_provider_payload_id": raw_provider_payload_id,
        "events_seen": events_seen,
        "quotes_seen": quotes_seen,
        "quotes_inserted": quotes_inserted,
        "quarantined": quarantined,
        "duplicate_quotes": duplicate_quotes,
        "reason_code": reason_code,
    }
    return NFLProspectiveCaptureResult(**payload, result_sha256=_sha256(payload))


def _cohort_key(value: str) -> str:
    if not _COHORT_KEY_PATTERN.fullmatch(value):
        raise NFLProspectiveContractError("cohort key contains unsupported characters")
    return value


def _sha256_value(value: str, label: str) -> str:
    if not _HASH_PATTERN.fullmatch(value):
        raise NFLProspectiveContractError(f"{label} must be a lowercase SHA-256 value")
    return value


def _commit(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise NFLProspectiveContractError("source commit must be an exact lowercase Git hash")
    return value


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


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
