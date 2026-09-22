from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import joblib
import pandas as pd

from mlb_betting_bot.artifact_security import read_verified_model_artifact
from nfl_betting_bot.calibration_challenger import (
    NFL_CALIBRATION_CHALLENGER_VERSION,
    apply_nfl_home_probability_shrinkage,
)
from nfl_betting_bot.features import NFL_FEATURE_VERSION, NFL_GAME_FEATURE_COLUMNS
from nfl_betting_bot.modeling import (
    NFL_MODEL_MODE,
    NFL_MODEL_NAME,
    NFL_MODEL_VERSION,
    NFLGameDistributionArtifact,
    predict_game_distributions,
)
from nfl_betting_bot.pregame_features import (
    NFL_PREGAME_FEATURE_VERSION,
    NFL_PREGAME_OPERATING_MODE,
    nfl_pregame_feature_sha256,
    nfl_pregame_source_manifest_sha256,
)
from nfl_betting_bot.prospective import (
    NFL_PROSPECTIVE_PROTOCOL_VERSION,
    validate_nfl_prospective_cohort_manifest,
)


NFL_PAPER_PROTOCOL_VERSION = "nfl-paper-v0.1.0"
NFL_PAPER_OPERATING_MODE = "zero_stake_paper"
NFL_PAPER_PREDICTION_POLICY_VERSION = "nfl-paper-moneyline-v0.1.0"
NFL_PAPER_MARKET_FAMILY = "moneyline"
NFL_PAPER_MARKET_KEY = "moneyline"
NFL_PAPER_PERIOD_KEY = "full_game"
NFL_PAPER_MODEL_DIGEST_ENV = "NFL_PAPER_MODEL_SHA256"
NFL_PAPER_BASE_ARTIFACT_SHA256 = "375373abaf1112272dd086f391857820a4c3dbe6be6993dfe8395b269f922d74"
NFL_PAPER_SIMULATION_SAMPLES = 3000
NFL_PAPER_RAW_PROBABILITY_WEIGHT = 0.90
NFL_PAPER_HOME_WIN_BASE_RATE = 0.5330882352941176
NFL_PAPER_EXECUTION_GRACE_SECONDS = 300
NFL_PAPER_DECISION_POLICY = {
    "venue_type": "prediction_market",
    "venue_key": "polymarket",
    "snapshot_role": "t90",
    "maximum_quote_age_seconds": 180,
    "maximum_market_spread": 0.08,
    "minimum_best_ask_quantity": 5.0,
    "slippage_buffer_per_contract": 0.01,
    "minimum_net_edge_per_contract": 0.025,
    "taker_fee_rate": 0.05,
    "fee_rounding_decimals": 5,
    "virtual_bankroll_units": 100.0,
    "flat_stake_units": 1.0,
    "fractional_kelly": 0.25,
    "maximum_policy_stake_units": 1.0,
    "rules": {
        "version": "polymarket-us-nfl-moneyline-2026-09-22",
        "provider_market_type": "football_team_full_game_winner",
        "overtime_included": True,
        "tie_payout_per_contract": 0.5,
        "required_phrases": [
            "settle to the winner",
            "overtime is included",
            "game ends in a tie",
            "settle to $0.50",
        ],
        "verification_source": "immutable_market_payload",
    },
}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_CUTOFF_OFFSETS = {
    "open": timedelta(days=7),
    "t72": timedelta(hours=72),
    "t24": timedelta(hours=24),
    "t90": timedelta(minutes=90),
    "t30": timedelta(minutes=30),
    "t5": timedelta(minutes=5),
    "close": timedelta(minutes=1),
}


class NFLPaperPredictionContractError(ValueError):
    """Raised when a shadow prediction would violate its frozen contract."""


@dataclass(frozen=True)
class NFLPaperPredictionPolicy:
    policy_version: str
    model_version: str
    base_model_name: str
    base_model_version: str
    model_artifact_sha256: str
    model_artifact_feature_version: str
    snapshot_feature_version: str
    feature_columns: tuple[str, ...]
    simulation_samples: int
    raw_probability_weight: float
    calibration_home_win_base_rate: float
    snapshot_roles: tuple[str, ...]
    execution_grace_seconds: int
    model_eligible: bool
    policy_sha256: str


@dataclass(frozen=True)
class NFLPaperArtifactLoad:
    artifact: NFLGameDistributionArtifact | None
    status: str
    missing_reason: str | None
    actual_sha256: str | None


@dataclass(frozen=True)
class NFLPaperPredictionBatch:
    run: dict[str, Any]
    predictions: tuple[dict[str, Any], ...]
    summary: dict[str, Any]


def load_nfl_paper_prediction_policy(path: Path) -> NFLPaperPredictionPolicy:
    """Load and validate the immutable research-only moneyline policy."""

    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise NFLPaperPredictionContractError(
            f"paper prediction policy could not be loaded: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise NFLPaperPredictionContractError("paper prediction policy must be an object")
    required = {
        "schema_version",
        "policy_version",
        "model_version",
        "base_model",
        "snapshot_feature_version",
        "simulation_samples",
        "calibration",
        "snapshot_roles",
        "execution_grace_seconds",
        "decision_policy",
        "market_scope",
        "model_eligible",
        "operating_mode",
        "cash_stakes_enabled",
        "order_submission_enabled",
        "provenance",
    }
    missing = sorted(required - payload.keys())
    if missing:
        raise NFLPaperPredictionContractError(
            "paper prediction policy missing fields: " + ", ".join(missing)
        )
    if set(payload) != required:
        raise NFLPaperPredictionContractError("paper prediction policy has unknown fields")
    base_model = payload["base_model"]
    calibration = payload["calibration"]
    market_scope = payload["market_scope"]
    if not isinstance(base_model, dict) or not isinstance(calibration, dict):
        raise NFLPaperPredictionContractError("paper model and calibration policies are invalid")
    if payload["schema_version"] != 1:
        raise NFLPaperPredictionContractError("paper prediction policy schema drifted")
    if payload["policy_version"] != NFL_PAPER_PREDICTION_POLICY_VERSION:
        raise NFLPaperPredictionContractError("paper prediction policy version drifted")
    if payload["model_version"] != NFL_CALIBRATION_CHALLENGER_VERSION:
        raise NFLPaperPredictionContractError("paper challenger version drifted")
    if (
        set(base_model)
        != {"name", "version", "artifact_sha256", "feature_version", "feature_columns"}
        or base_model.get("name") != NFL_MODEL_NAME
        or base_model.get("version") != NFL_MODEL_VERSION
        or base_model.get("feature_version") != NFL_FEATURE_VERSION
        or tuple(base_model.get("feature_columns") or ()) != NFL_GAME_FEATURE_COLUMNS
    ):
        raise NFLPaperPredictionContractError("paper base-model contract drifted")
    artifact_sha256 = str(base_model.get("artifact_sha256") or "")
    if not _SHA256.fullmatch(artifact_sha256):
        raise NFLPaperPredictionContractError("base model artifact hash is invalid")
    if artifact_sha256 != NFL_PAPER_BASE_ARTIFACT_SHA256:
        raise NFLPaperPredictionContractError("base model artifact hash drifted")
    if payload["snapshot_feature_version"] != NFL_PREGAME_FEATURE_VERSION:
        raise NFLPaperPredictionContractError("paper snapshot feature version drifted")
    try:
        simulation_samples = int(payload["simulation_samples"])
        raw_weight = float(calibration["raw_probability_weight"])
        home_base_rate = float(calibration["home_win_base_rate"])
        grace_seconds = int(payload["execution_grace_seconds"])
    except (KeyError, TypeError, ValueError) as exc:
        raise NFLPaperPredictionContractError("paper numeric policy is invalid") from exc
    if calibration != {
        "method": "calibration_season_home_base_rate_shrinkage",
        "raw_probability_weight": NFL_PAPER_RAW_PROBABILITY_WEIGHT,
        "home_win_base_rate": NFL_PAPER_HOME_WIN_BASE_RATE,
        "away_tie_ratio_policy": "preserve_raw_conditional_ratio",
    }:
        raise NFLPaperPredictionContractError("paper calibration method drifted")
    if simulation_samples != NFL_PAPER_SIMULATION_SAMPLES:
        raise NFLPaperPredictionContractError("paper simulation sample count drifted")
    if grace_seconds != NFL_PAPER_EXECUTION_GRACE_SECONDS:
        raise NFLPaperPredictionContractError("paper execution grace drifted")
    if payload["decision_policy"] != NFL_PAPER_DECISION_POLICY:
        raise NFLPaperPredictionContractError("paper decision policy drifted")
    roles = tuple(payload["snapshot_roles"])
    if roles != ("t90",):
        raise NFLPaperPredictionContractError("paper snapshot roles drifted")
    if market_scope != {
        "market_family": NFL_PAPER_MARKET_FAMILY,
        "market_key": NFL_PAPER_MARKET_KEY,
        "period_key": NFL_PAPER_PERIOD_KEY,
        "selections": ["home_team", "away_team"],
        "tie_treatment": "record_as_push_mass",
    }:
        raise NFLPaperPredictionContractError("paper moneyline market scope drifted")
    if (
        payload["model_eligible"] is not False
        or payload["operating_mode"] != NFL_PAPER_OPERATING_MODE
        or payload["cash_stakes_enabled"] is not False
        or payload["order_submission_enabled"] is not False
    ):
        raise NFLPaperPredictionContractError("paper policy must remain ineligible and zero cash")
    if payload["provenance"] != {
        "base_artifact_manifest": "docs/model-artifacts/nfl-game-distribution-v0.1.0.json",
        "base_artifact_manifest_sha256": (
            "225a32f94a2e35e163d169255faacd92d92de67f261d30456459433133543a96"
        ),
        "challenger_readiness_card": (
            "docs/model-cards/nfl-phase4-calibration-challenger-v0.1.0-readiness.json"
        ),
        "challenger_readiness_card_sha256": (
            "33b6ffccc0711bbc00eccf46ba779eec4b05160d3db50819e2e701b3d2e60fb2"
        ),
        "selection_disclosure": (
            "The 90/10 weight was selected after inspecting 2024-2025; those seasons "
            "are not untouched confirmation evidence."
        ),
        "snapshot_projection": (
            "The v0.1 base model consumes only its frozen baseline columns from the "
            "immutable v0.2 point-in-time feature snapshot."
        ),
    }:
        raise NFLPaperPredictionContractError("paper policy provenance drifted")
    return NFLPaperPredictionPolicy(
        policy_version=str(payload["policy_version"]),
        model_version=str(payload["model_version"]),
        base_model_name=str(base_model["name"]),
        base_model_version=str(base_model["version"]),
        model_artifact_sha256=artifact_sha256,
        model_artifact_feature_version=str(base_model["feature_version"]),
        snapshot_feature_version=str(payload["snapshot_feature_version"]),
        feature_columns=tuple(base_model["feature_columns"]),
        simulation_samples=simulation_samples,
        raw_probability_weight=raw_weight,
        calibration_home_win_base_rate=home_base_rate,
        snapshot_roles=roles,
        execution_grace_seconds=grace_seconds,
        model_eligible=False,
        policy_sha256=_sha256(payload),
    )


def load_trusted_nfl_paper_artifact(
    path: Path | None,
    *,
    policy: NFLPaperPredictionPolicy,
) -> NFLPaperArtifactLoad:
    """Verify exact artifact bytes before joblib deserialization and validate shape."""

    if path is None or not path.is_file():
        return NFLPaperArtifactLoad(None, "unavailable", "model_artifact_missing", None)
    try:
        verified, actual_sha256 = read_verified_model_artifact(
            path,
            digest_env=NFL_PAPER_MODEL_DIGEST_ENV,
            expected_sha256=policy.model_artifact_sha256,
        )
    except (OSError, ValueError):
        return NFLPaperArtifactLoad(None, "unavailable", "model_artifact_untrusted", None)
    try:
        artifact = joblib.load(BytesIO(verified))
    except Exception:  # noqa: BLE001 - a trusted but unreadable artifact is unavailable evidence
        return NFLPaperArtifactLoad(
            None,
            "unavailable",
            "model_artifact_unreadable",
            actual_sha256,
        )
    if not _artifact_matches_policy(artifact, policy=policy):
        return NFLPaperArtifactLoad(
            None,
            "unavailable",
            "model_artifact_contract_mismatch",
            actual_sha256,
        )
    return NFLPaperArtifactLoad(artifact, "available", None, actual_sha256)


def nfl_paper_prediction_cutoff(*, kickoff: datetime, snapshot_role: str) -> datetime:
    """Return the exact immutable ledger timestamp for one cutoff role."""

    if snapshot_role not in _CUTOFF_OFFSETS:
        raise NFLPaperPredictionContractError("unsupported paper prediction snapshot role")
    return _aware(kickoff, "kickoff") - _CUTOFF_OFFSETS[snapshot_role]


def build_nfl_paper_prediction_batch(
    *,
    cohort_manifest: dict[str, Any],
    policy: NFLPaperPredictionPolicy,
    event: dict[str, Any],
    snapshot_role: str,
    feature_snapshot: dict[str, Any] | None,
    artifact_load: NFLPaperArtifactLoad,
    observed_at: datetime,
) -> NFLPaperPredictionBatch:
    """Build one deterministic two-selection moneyline run without provider I/O."""

    validate_nfl_prospective_cohort_manifest(cohort_manifest)
    if cohort_manifest["protocol_version"] != NFL_PROSPECTIVE_PROTOCOL_VERSION:
        raise NFLPaperPredictionContractError("paper runs require an exact-game v0.2 cohort")
    if "h2h" not in cohort_manifest["featured_markets"]:
        raise NFLPaperPredictionContractError("paper moneyline is outside the frozen cohort")
    if snapshot_role not in policy.snapshot_roles:
        raise NFLPaperPredictionContractError("snapshot role is outside the paper policy")
    if snapshot_role not in cohort_manifest["snapshot_roles"]:
        raise NFLPaperPredictionContractError("snapshot role is outside the frozen cohort")
    if cohort_manifest["feature_version"] != policy.snapshot_feature_version:
        raise NFLPaperPredictionContractError("cohort and paper feature versions differ")
    source_commit = str(cohort_manifest["source_commit"])
    if not _COMMIT.fullmatch(source_commit):
        raise NFLPaperPredictionContractError("cohort source commit is invalid")
    event_id, nflverse_game_id, kickoff, home_key, away_key = _validate_event(
        event, cohort_manifest=cohort_manifest
    )
    scheduled_for = nfl_paper_prediction_cutoff(
        kickoff=kickoff,
        snapshot_role=snapshot_role,
    )
    observed = _aware(observed_at, "observed_at")
    if observed < scheduled_for:
        raise NFLPaperPredictionContractError("paper prediction runner cannot execute early")
    if observed >= kickoff:
        raise NFLPaperPredictionContractError("paper predictions cannot be created after kickoff")

    run_manifest = {
        "schema_version": 1,
        "protocol_version": NFL_PAPER_PROTOCOL_VERSION,
        "cohort_key": cohort_manifest["cohort_key"],
        "cohort_manifest_sha256": cohort_manifest["manifest_sha256"],
        "source_commit": source_commit,
        "canonical_event_id": event_id,
        "nflverse_game_id": nflverse_game_id,
        "snapshot_role": snapshot_role,
        "scheduled_for": scheduled_for,
        "policy_version": policy.policy_version,
        "policy_sha256": policy.policy_sha256,
        "model_version": policy.model_version,
        "model_artifact_sha256": policy.model_artifact_sha256,
        "model_artifact_feature_version": policy.model_artifact_feature_version,
        "snapshot_feature_version": policy.snapshot_feature_version,
        "feature_projection": list(policy.feature_columns),
        "market_scope": {
            "market_family": NFL_PAPER_MARKET_FAMILY,
            "market_key": NFL_PAPER_MARKET_KEY,
            "period_key": NFL_PAPER_PERIOD_KEY,
            "selection_keys": [home_key, away_key],
            "tie_treatment": "record_as_push_mass",
        },
        "simulation_samples": policy.simulation_samples,
        "calibration": {
            "method": "calibration_season_home_base_rate_shrinkage",
            "raw_probability_weight": policy.raw_probability_weight,
            "home_win_base_rate": policy.calibration_home_win_base_rate,
            "away_tie_ratio_policy": "preserve_raw_conditional_ratio",
        },
        "model_eligible": False,
        "cash_stakes_enabled": False,
        "order_submission_enabled": False,
        "operating_mode": NFL_PAPER_OPERATING_MODE,
    }
    run_manifest_sha256 = _sha256(run_manifest)
    run_key = _sha256(
        {
            "record_type": "nfl_paper_run",
            "run_manifest_sha256": run_manifest_sha256,
        }
    )
    run = {
        "run_key": run_key,
        "protocol_version": NFL_PAPER_PROTOCOL_VERSION,
        "cohort_key": cohort_manifest["cohort_key"],
        "cohort_manifest_sha256": cohort_manifest["manifest_sha256"],
        "source_commit": source_commit,
        "snapshot_role": snapshot_role,
        "scheduled_for": scheduled_for,
        "policy_version": policy.policy_version,
        "policy_sha256": policy.policy_sha256,
        "model_version": policy.model_version,
        "model_artifact_sha256": policy.model_artifact_sha256,
        "feature_version": policy.snapshot_feature_version,
        "run_manifest": run_manifest,
        "run_manifest_sha256": run_manifest_sha256,
        "operating_mode": NFL_PAPER_OPERATING_MODE,
        "cash_stakes_enabled": False,
        "order_submission_enabled": False,
    }

    reasons: list[str] = []
    if observed > scheduled_for + timedelta(seconds=policy.execution_grace_seconds):
        reasons.append("prediction_window_missed")
    feature_id, feature_reason = _validate_feature_snapshot(
        feature_snapshot,
        event_id=event_id,
        kickoff=kickoff,
        snapshot_role=snapshot_role,
        scheduled_for=scheduled_for,
        policy=policy,
    )
    if feature_reason is not None:
        reasons.append(feature_reason)
    if (
        artifact_load.status == "available"
        and artifact_load.artifact is not None
        and (
            artifact_load.actual_sha256 != policy.model_artifact_sha256
            or not _artifact_matches_policy(artifact_load.artifact, policy=policy)
        )
    ):
        reasons.append("model_artifact_contract_mismatch")
    elif artifact_load.status != "available" or artifact_load.artifact is None:
        reasons.append(artifact_load.missing_reason or "model_artifact_unavailable")

    raw_probabilities: dict[str, float] | None = None
    probabilities: dict[str, float] | None = None
    if not reasons:
        try:
            raw_probabilities, probabilities = _score_moneyline(
                nflverse_game_id=nflverse_game_id,
                feature_snapshot=feature_snapshot or {},
                artifact=artifact_load.artifact,
                policy=policy,
            )
        except Exception:  # noqa: BLE001 - a scoring failure becomes explicit unavailable evidence
            reasons.append("model_scoring_failed")

    available = not reasons and probabilities is not None
    primary_reason = reasons[0] if reasons else None
    prediction_rows = tuple(
        _prediction_record(
            run_key=run_key,
            event_id=event_id,
            feature_snapshot_id=feature_id,
            snapshot_role=snapshot_role,
            scheduled_for=scheduled_for,
            selection_key=selection_key,
            side=side,
            available=available,
            primary_reason=primary_reason,
            reasons=reasons,
            raw_probabilities=raw_probabilities,
            probabilities=probabilities,
            policy=policy,
            artifact_load=artifact_load,
            feature_snapshot=feature_snapshot,
        )
        for side, selection_key in (("home", home_key), ("away", away_key))
    )
    return NFLPaperPredictionBatch(
        run=run,
        predictions=prediction_rows,
        summary={
            "cohort_key": cohort_manifest["cohort_key"],
            "nflverse_game_id": nflverse_game_id,
            "snapshot_role": snapshot_role,
            "scheduled_for": scheduled_for,
            "observed_at": observed,
            "availability_status": "available" if available else "unavailable",
            "missing_reasons": reasons,
            "selection_count": len(prediction_rows),
            "model_eligible": False,
            "provider_requests_made": 0,
            "paid_credits_used": 0,
            "cash_stakes_enabled": False,
            "order_submission_enabled": False,
        },
    )


def _artifact_matches_policy(
    artifact: object,
    *,
    policy: NFLPaperPredictionPolicy,
) -> bool:
    if not isinstance(artifact, NFLGameDistributionArtifact):
        return False
    residual_pairs = getattr(artifact, "residual_pairs", None)
    try:
        residual_shape = residual_pairs.shape
        residual_finite = bool(pd.notna(residual_pairs).all())
    except (AttributeError, TypeError, ValueError):
        return False
    return bool(
        artifact.model_name == policy.base_model_name
        and artifact.model_version == policy.base_model_version
        and artifact.operating_mode == NFL_MODEL_MODE
        and artifact.feature_version == policy.model_artifact_feature_version
        and tuple(artifact.feature_columns) == policy.feature_columns
        and len(residual_shape) == 2
        and residual_shape[0] > 0
        and residual_shape[1] == 2
        and residual_finite
    )


def _validate_event(
    event: dict[str, Any],
    *,
    cohort_manifest: dict[str, Any],
) -> tuple[str, str, datetime, str, str]:
    required = {
        "id",
        "provider",
        "provider_event_id",
        "scheduled_start",
        "home_participant_key",
        "away_participant_key",
    }
    missing = sorted(required - event.keys())
    if missing:
        raise NFLPaperPredictionContractError(
            "canonical event missing fields: " + ", ".join(missing)
        )
    event_id = str(event["id"])
    game_id = str(event["provider_event_id"])
    home_key = str(event["home_participant_key"])
    away_key = str(event["away_participant_key"])
    if event["provider"] != "nflverse" or game_id not in cohort_manifest["nflverse_game_ids"]:
        raise NFLPaperPredictionContractError("canonical event is outside the exact NFL cohort")
    if not event_id or not home_key.startswith("nfl:team:") or not away_key.startswith("nfl:team:"):
        raise NFLPaperPredictionContractError("canonical event identity is invalid")
    if home_key == away_key:
        raise NFLPaperPredictionContractError("canonical event teams must be distinct")
    return (
        event_id,
        game_id,
        _aware(event["scheduled_start"], "scheduled_start"),
        home_key,
        away_key,
    )


def _validate_feature_snapshot(
    snapshot: dict[str, Any] | None,
    *,
    event_id: str,
    kickoff: datetime,
    snapshot_role: str,
    scheduled_for: datetime,
    policy: NFLPaperPredictionPolicy,
) -> tuple[int | None, str | None]:
    if snapshot is None:
        return None, "feature_snapshot_missing"
    if str(snapshot.get("canonical_event_id")) != event_id:
        return None, "feature_snapshot_event_mismatch"
    if snapshot.get("sport_key") != "nfl":
        return None, "feature_snapshot_sport_mismatch"
    if snapshot.get("feature_version") != policy.snapshot_feature_version:
        return None, "feature_snapshot_version_mismatch"
    if snapshot.get("cutoff_role") != snapshot_role:
        return None, "feature_snapshot_role_mismatch"
    try:
        as_of = _aware(snapshot.get("as_of"), "feature.as_of")
        event_start = _aware(snapshot.get("canonical_event_start"), "feature.event_start")
        source_cutoff = _aware(snapshot.get("source_cutoff"), "feature.source_cutoff")
    except NFLPaperPredictionContractError:
        return None, "feature_snapshot_timestamp_invalid"
    if as_of != scheduled_for or event_start != kickoff:
        return None, "feature_snapshot_timestamp_mismatch"
    if source_cutoff > as_of:
        return None, "feature_snapshot_future_source"
    for key in (
        "context_source_cutoff",
        "market_source_cutoff",
        "baseline_source_cutoff",
    ):
        value = snapshot.get(key)
        if value is not None:
            try:
                if _aware(value, f"feature.{key}") > as_of:
                    return None, "feature_snapshot_future_source"
            except NFLPaperPredictionContractError:
                return None, "feature_snapshot_timestamp_invalid"
    if snapshot.get("leakage_safe") is not True:
        return None, "feature_snapshot_not_leakage_safe"
    if snapshot.get("operating_mode") != NFL_PREGAME_OPERATING_MODE:
        return None, "feature_snapshot_operating_mode_mismatch"
    features = snapshot.get("features")
    missingness = snapshot.get("missingness")
    source_manifest = snapshot.get("source_manifest")
    if (
        not isinstance(features, dict)
        or not isinstance(missingness, dict)
        or not isinstance(source_manifest, dict)
    ):
        return None, "feature_snapshot_payload_invalid"
    try:
        manifest_event_start = _aware(
            source_manifest.get("canonical_event_start"),
            "feature.source_manifest.canonical_event_start",
        )
        manifest_as_of = _aware(
            source_manifest.get("as_of"),
            "feature.source_manifest.as_of",
        )
    except NFLPaperPredictionContractError:
        return None, "feature_snapshot_source_manifest_invalid"
    if (
        source_manifest.get("canonical_event_id") != event_id
        or manifest_event_start != kickoff
        or source_manifest.get("cutoff_role") != snapshot_role
        or manifest_as_of != as_of
        or source_manifest.get("operating_mode") != NFL_PREGAME_OPERATING_MODE
        or source_manifest.get("nflverse_schedule_lines_used_as_prices") is not False
    ):
        return None, "feature_snapshot_source_manifest_invalid"
    if missingness.get("baseline_features") is True:
        return None, "feature_snapshot_baseline_missing"
    for column in policy.feature_columns:
        value = features.get(column)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None, "feature_snapshot_model_input_invalid"
        if not math.isfinite(float(value)):
            return None, "feature_snapshot_model_input_invalid"
    source_manifest_sha256 = str(snapshot.get("source_manifest_sha256") or "")
    feature_sha256 = str(snapshot.get("feature_sha256") or "")
    if nfl_pregame_source_manifest_sha256(source_manifest) != source_manifest_sha256:
        return None, "feature_snapshot_source_hash_mismatch"
    if (
        nfl_pregame_feature_sha256(
            event_id=event_id,
            cutoff_role=snapshot_role,
            as_of=as_of,
            features=features,
            missingness=missingness,
            source_manifest_sha256=source_manifest_sha256,
        )
        != feature_sha256
    ):
        return None, "feature_snapshot_hash_mismatch"
    try:
        feature_id = int(snapshot["id"])
    except (KeyError, TypeError, ValueError):
        return None, "feature_snapshot_identity_missing"
    if feature_id <= 0:
        return None, "feature_snapshot_identity_missing"
    return feature_id, None


def _score_moneyline(
    *,
    nflverse_game_id: str,
    feature_snapshot: dict[str, Any],
    artifact: NFLGameDistributionArtifact,
    policy: NFLPaperPredictionPolicy,
) -> tuple[dict[str, float], dict[str, float]]:
    features = feature_snapshot["features"]
    frame = pd.DataFrame(
        [
            {
                "nflverse_game_id": nflverse_game_id,
                "closing_home_favorite_points": None,
                "closing_total_points": None,
                **{column: float(features[column]) for column in policy.feature_columns},
            }
        ]
    )
    raw_frame = predict_game_distributions(
        frame,
        artifact,
        simulation_samples=policy.simulation_samples,
    )
    calibrated = apply_nfl_home_probability_shrinkage(
        raw_frame,
        raw_probability_weight=policy.raw_probability_weight,
        calibration_home_win_base_rate=policy.calibration_home_win_base_rate,
    )
    raw = {
        "home_win": float(raw_frame.iloc[0]["p_home_win"]),
        "away_win": float(raw_frame.iloc[0]["p_away_win"]),
        "tie": float(raw_frame.iloc[0]["p_tie"]),
    }
    result = {
        "home_win": float(calibrated.iloc[0]["p_home_win"]),
        "away_win": float(calibrated.iloc[0]["p_away_win"]),
        "tie": float(calibrated.iloc[0]["p_tie"]),
    }
    if not all(math.isfinite(value) and 0 <= value <= 1 for value in result.values()):
        raise ValueError("calibrated moneyline probabilities are invalid")
    if not math.isclose(sum(result.values()), 1.0, abs_tol=1e-9):
        raise ValueError("calibrated moneyline probabilities do not form a simplex")
    return raw, result


def _prediction_record(
    *,
    run_key: str,
    event_id: str,
    feature_snapshot_id: int | None,
    snapshot_role: str,
    scheduled_for: datetime,
    selection_key: str,
    side: str,
    available: bool,
    primary_reason: str | None,
    reasons: list[str],
    raw_probabilities: dict[str, float] | None,
    probabilities: dict[str, float] | None,
    policy: NFLPaperPredictionPolicy,
    artifact_load: NFLPaperArtifactLoad,
    feature_snapshot: dict[str, Any] | None,
) -> dict[str, Any]:
    identity = {
        "run_key": run_key,
        "canonical_event_id": event_id,
        "snapshot_role": snapshot_role,
        "market_key": NFL_PAPER_MARKET_KEY,
        "period_key": NFL_PAPER_PERIOD_KEY,
        "participant_key": None,
        "selection_key": selection_key,
        "line": None,
    }
    prediction_key = _sha256({"record_type": "nfl_paper_prediction", **identity})
    selection_probability = probabilities[f"{side}_win"] if available and probabilities else None
    push_probability = probabilities["tie"] if available and probabilities else 0.0
    prediction = {
        "schema_version": 1,
        "prediction_key": prediction_key,
        "side": side,
        "selection_key": selection_key,
        "availability_status": "available" if available else "unavailable",
        "missing_reasons": list(reasons),
        "raw_probabilities": raw_probabilities,
        "calibrated_probabilities": probabilities,
        "model_probability": selection_probability,
        "push_probability": push_probability,
        "feature_sha256": (feature_snapshot or {}).get("feature_sha256"),
        "policy_sha256": policy.policy_sha256,
        "expected_model_artifact_sha256": policy.model_artifact_sha256,
        "actual_model_artifact_sha256": artifact_load.actual_sha256,
        "model_eligible": False,
        "cash_stakes_enabled": False,
        "order_submission_enabled": False,
        "operating_mode": NFL_PAPER_OPERATING_MODE,
    }
    record_without_sha = {
        "prediction_key": prediction_key,
        **identity,
        "source_prospective_prediction_id": None,
        "feature_snapshot_id": feature_snapshot_id,
        "market_family": NFL_PAPER_MARKET_FAMILY,
        "model_probability": selection_probability,
        "push_probability": push_probability,
        "as_of": scheduled_for,
        "availability_status": "available" if available else "unavailable",
        "missing_reason": primary_reason,
        "model_eligible": False,
        "prediction": prediction,
        "operating_mode": NFL_PAPER_OPERATING_MODE,
    }
    return {**record_without_sha, "prediction_sha256": _sha256(record_without_sha)}


def _aware(value: object, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise NFLPaperPredictionContractError(f"{label} must be an RFC 3339 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise NFLPaperPredictionContractError(f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=_json_default).encode()
    ).hexdigest()


def _json_default(value: object) -> str:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    raise TypeError(f"cannot serialize {type(value).__name__}")
