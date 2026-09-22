from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_EVEN
from pathlib import Path
from typing import Any, Iterable

from nfl_betting_bot.paper_predictions import (
    NFL_PAPER_DECISION_POLICY,
    NFL_PAPER_MARKET_FAMILY,
    NFL_PAPER_MARKET_KEY,
    NFL_PAPER_OPERATING_MODE,
    NFL_PAPER_PERIOD_KEY,
    NFLPaperPredictionPolicy,
    load_nfl_paper_prediction_policy,
)


class NFLPaperCardContractError(ValueError):
    """Raised when a paper card cannot satisfy its frozen evidence contract."""


@dataclass(frozen=True)
class NFLPaperCardPolicy:
    prediction_policy: NFLPaperPredictionPolicy
    venue_type: str
    venue_key: str
    snapshot_role: str
    maximum_quote_age_seconds: int
    maximum_market_spread: float
    minimum_best_ask_quantity: float
    slippage_buffer_per_contract: float
    minimum_net_edge_per_contract: float
    taker_fee_rate: float
    fee_rounding_decimals: int
    virtual_bankroll_units: float
    flat_stake_units: float
    fractional_kelly: float
    maximum_policy_stake_units: float
    rules_version: str
    provider_market_type: str
    tie_payout_per_contract: float
    required_rule_phrases: tuple[str, ...]


@dataclass(frozen=True)
class NFLPaperCardBatch:
    decisions: tuple[dict[str, Any], ...]
    pending_prediction_ids: tuple[str, ...]
    summary: dict[str, Any]


def load_nfl_paper_card_policy(path: Path) -> NFLPaperCardPolicy:
    """Load the decision gates from the same policy hash used by the model run."""

    prediction_policy = load_nfl_paper_prediction_policy(path)
    try:
        payload = json.loads(path.read_text())
        decision = payload["decision_policy"]
        rules = decision["rules"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise NFLPaperCardContractError("paper card policy could not be loaded") from exc
    if decision != NFL_PAPER_DECISION_POLICY:
        raise NFLPaperCardContractError("paper card policy drifted")
    return NFLPaperCardPolicy(
        prediction_policy=prediction_policy,
        venue_type=str(decision["venue_type"]),
        venue_key=str(decision["venue_key"]),
        snapshot_role=str(decision["snapshot_role"]),
        maximum_quote_age_seconds=int(decision["maximum_quote_age_seconds"]),
        maximum_market_spread=float(decision["maximum_market_spread"]),
        minimum_best_ask_quantity=float(decision["minimum_best_ask_quantity"]),
        slippage_buffer_per_contract=float(decision["slippage_buffer_per_contract"]),
        minimum_net_edge_per_contract=float(decision["minimum_net_edge_per_contract"]),
        taker_fee_rate=float(decision["taker_fee_rate"]),
        fee_rounding_decimals=int(decision["fee_rounding_decimals"]),
        virtual_bankroll_units=float(decision["virtual_bankroll_units"]),
        flat_stake_units=float(decision["flat_stake_units"]),
        fractional_kelly=float(decision["fractional_kelly"]),
        maximum_policy_stake_units=float(decision["maximum_policy_stake_units"]),
        rules_version=str(rules["version"]),
        provider_market_type=str(rules["provider_market_type"]),
        tie_payout_per_contract=float(rules["tie_payout_per_contract"]),
        required_rule_phrases=tuple(str(value) for value in rules["required_phrases"]),
    )


def build_nfl_paper_card(
    *,
    run: dict[str, Any],
    predictions: Iterable[dict[str, Any]],
    quote_candidates: Iterable[dict[str, Any]],
    policy: NFLPaperCardPolicy,
    evaluated_at: datetime,
    terminal_prediction_ids: Iterable[str] = (),
) -> NFLPaperCardBatch:
    """Create deterministic zero-dollar terminal decisions from immutable inputs."""

    now = _aware(evaluated_at, "evaluated_at")
    _validate_run(run, policy=policy)
    prediction_rows = sorted(
        (dict(row) for row in predictions),
        key=lambda row: (str(row.get("selection_key")), str(row.get("id"))),
    )
    if len(prediction_rows) != 2:
        raise NFLPaperCardContractError("moneyline paper run must contain two predictions")
    if len({str(row.get("id")) for row in prediction_rows}) != len(prediction_rows):
        raise NFLPaperCardContractError("paper prediction IDs must be unique")
    already_terminal = {str(value) for value in terminal_prediction_ids}
    prediction_ids = {str(row["id"]) for row in prediction_rows}
    if not already_terminal <= prediction_ids:
        raise NFLPaperCardContractError("terminal decisions are outside the paper run")
    for prediction in prediction_rows:
        _validate_prediction(prediction, run=run, policy=policy)
    _validate_prediction_set(prediction_rows, run=run)

    candidates_by_prediction: dict[str, list[dict[str, Any]]] = {}
    for candidate in quote_candidates:
        candidate_row = dict(candidate)
        candidates_by_prediction.setdefault(
            str(candidate_row.get("paper_prediction_id")), []
        ).append(candidate_row)

    decisions: list[dict[str, Any]] = []
    pending: list[str] = []
    for prediction in prediction_rows:
        prediction_id = str(prediction["id"])
        if prediction_id in already_terminal:
            continue
        if prediction["availability_status"] == "unavailable":
            decisions.append(
                _unavailable_decision(
                    run=run,
                    prediction=prediction,
                    reasons=_prediction_missing_reasons(prediction),
                )
            )
            continue

        kickoff = _kickoff(prediction)
        grace_ends = _aware(prediction["as_of"], "prediction.as_of") + timedelta(
            seconds=policy.prediction_policy.execution_grace_seconds
        )
        candidates = candidates_by_prediction.get(prediction_id, [])
        quote, rejection_reasons = _select_quote(
            prediction=prediction,
            candidates=candidates,
            policy=policy,
            evaluated_at=now,
        )
        if quote is None:
            if now <= grace_ends:
                pending.append(prediction_id)
                continue
            reason_codes = rejection_reasons or ["polymarket_t90_quote_missing"]
            if now >= kickoff:
                reason_codes.append("paper_decision_window_missed")
            decisions.append(
                _unavailable_decision(
                    run=run,
                    prediction=prediction,
                    reasons=reason_codes,
                )
            )
            continue
        decisions.append(
            _priced_decision(
                run=run,
                prediction=prediction,
                quote=quote,
                policy=policy,
            )
        )

    counts = {name: 0 for name in ("PAPER_BET", "PASS", "UNAVAILABLE")}
    for decision in decisions:
        counts[str(decision["decision"])] += 1
    return NFLPaperCardBatch(
        decisions=tuple(decisions),
        pending_prediction_ids=tuple(sorted(pending)),
        summary={
            "run_key": str(run["run_key"]),
            "evaluated_at": now,
            "selection_count": len(prediction_rows),
            "terminal_decision_count": len(decisions),
            "already_terminal_count": len(already_terminal),
            "pending_count": len(pending),
            "decision_counts": counts,
            "provider_requests_made": 0,
            "paid_credits_used": 0,
            "cash_stakes_enabled": False,
            "order_submission_enabled": False,
        },
    )


def _validate_run(run: dict[str, Any], *, policy: NFLPaperCardPolicy) -> None:
    expected = policy.prediction_policy
    if (
        run.get("policy_version") != expected.policy_version
        or run.get("policy_sha256") != expected.policy_sha256
        or run.get("snapshot_role") != policy.snapshot_role
        or run.get("operating_mode") != NFL_PAPER_OPERATING_MODE
        or run.get("cash_stakes_enabled") is not False
        or run.get("order_submission_enabled") is not False
    ):
        raise NFLPaperCardContractError("paper run does not match the frozen card policy")


def _validate_prediction(
    prediction: dict[str, Any],
    *,
    run: dict[str, Any],
    policy: NFLPaperCardPolicy,
) -> None:
    if (
        prediction.get("run_key") != run.get("run_key")
        or prediction.get("snapshot_role") != policy.snapshot_role
        or prediction.get("market_family") != NFL_PAPER_MARKET_FAMILY
        or prediction.get("market_key") != NFL_PAPER_MARKET_KEY
        or prediction.get("period_key") != NFL_PAPER_PERIOD_KEY
        or prediction.get("participant_key") is not None
        or prediction.get("line") is not None
        or prediction.get("operating_mode") != NFL_PAPER_OPERATING_MODE
    ):
        raise NFLPaperCardContractError("paper prediction is outside the moneyline run")
    if _aware(prediction["as_of"], "prediction.as_of") != _aware(
        run["scheduled_for"], "run.scheduled_for"
    ):
        raise NFLPaperCardContractError("paper prediction cutoff does not match its run")
    status = prediction.get("availability_status")
    probability = prediction.get("model_probability")
    push = _number(prediction.get("push_probability"), "push_probability")
    if status == "available":
        win = _number(probability, "model_probability")
        if not 0 <= win <= 1 or not 0 <= push <= 1 or win + push > 1 + 1e-9:
            raise NFLPaperCardContractError("paper outcome probabilities are invalid")
    elif status != "unavailable" or probability is not None or push != 0:
        raise NFLPaperCardContractError("paper prediction availability contract drifted")
    created_at = _aware(prediction["created_at"], "prediction.created_at")
    if created_at < _aware(prediction["as_of"], "prediction.as_of"):
        raise NFLPaperCardContractError("paper prediction was created before its cutoff")
    if created_at >= _kickoff(prediction):
        raise NFLPaperCardContractError("paper prediction was created after kickoff")


def _validate_prediction_set(
    predictions: list[dict[str, Any]], *, run: dict[str, Any]
) -> None:
    run_manifest = run.get("run_manifest")
    market_scope = run_manifest.get("market_scope") if isinstance(run_manifest, dict) else None
    expected_selections = (
        market_scope.get("selection_keys") if isinstance(market_scope, dict) else None
    )
    actual_selections = [str(row["selection_key"]) for row in predictions]
    if (
        not isinstance(expected_selections, list)
        or sorted(str(value) for value in expected_selections) != sorted(actual_selections)
        or len(set(actual_selections)) != 2
    ):
        raise NFLPaperCardContractError("paper selections do not match the run manifest")
    statuses = {str(row["availability_status"]) for row in predictions}
    if len(statuses) != 1:
        raise NFLPaperCardContractError("paper selection availability is inconsistent")
    if statuses == {"available"}:
        pushes = [float(row["push_probability"]) for row in predictions]
        wins = [float(row["model_probability"]) for row in predictions]
        if not math.isclose(pushes[0], pushes[1], abs_tol=1e-9) or not math.isclose(
            sum(wins) + pushes[0], 1.0, abs_tol=1e-8
        ):
            raise NFLPaperCardContractError("paper moneyline probabilities are not a simplex")


def _select_quote(
    *,
    prediction: dict[str, Any],
    candidates: list[dict[str, Any]],
    policy: NFLPaperCardPolicy,
    evaluated_at: datetime,
) -> tuple[dict[str, Any] | None, list[str]]:
    valid: list[dict[str, Any]] = []
    rejected: list[str] = []
    for candidate in candidates:
        reasons = _quote_contract_rejections(
            prediction=prediction,
            quote=candidate,
            policy=policy,
            evaluated_at=evaluated_at,
        )
        if reasons:
            rejected.extend(reasons)
        else:
            valid.append(candidate)
    valid.sort(
        key=lambda row: (
            _aware(row["fetched_at"], "quote.fetched_at"),
            _aware(row["observed_at"], "quote.observed_at"),
            int(row["id"]),
        )
    )
    return (valid[0] if valid else None), sorted(set(rejected))


def _quote_contract_rejections(
    *,
    prediction: dict[str, Any],
    quote: dict[str, Any],
    policy: NFLPaperCardPolicy,
    evaluated_at: datetime,
) -> list[str]:
    reasons: list[str] = []
    expected_line = prediction.get("line")
    if (
        str(quote.get("paper_prediction_id")) != str(prediction.get("id"))
        or quote.get("sport_key") != "nfl"
        or str(quote.get("canonical_event_id")) != str(prediction.get("canonical_event_id"))
        or quote.get("snapshot_role") != prediction.get("snapshot_role")
        or quote.get("market_type") != prediction.get("market_key")
        or quote.get("linked_selection_key") != prediction.get("selection_key")
        or quote.get("line") != expected_line
        or quote.get("match_status") != "matched"
    ):
        reasons.append("market_identity_not_matched")
    try:
        requested = _aware(quote["requested_snapshot_at"], "quote.requested_snapshot_at")
        observed = _aware(quote["observed_at"], "quote.observed_at")
        fetched = _aware(quote["fetched_at"], "quote.fetched_at")
    except (KeyError, NFLPaperCardContractError):
        return sorted(set([*reasons, "quote_timestamp_invalid"]))
    as_of = _aware(prediction["as_of"], "prediction.as_of")
    kickoff = _kickoff(prediction)
    if requested != as_of:
        reasons.append("quote_cutoff_not_matched")
    if observed > fetched or observed >= kickoff or fetched >= kickoff:
        reasons.append("quote_timestamp_invalid")
    if fetched > as_of + timedelta(seconds=policy.prediction_policy.execution_grace_seconds):
        reasons.append("quote_capture_window_missed")
    if fetched > evaluated_at:
        reasons.append("quote_after_evaluation")
    bid = _optional_number(quote.get("best_bid"))
    ask = _optional_number(quote.get("best_ask"))
    if (
        bid is None
        or ask is None
        or not 0 < bid < 1
        or not 0 < ask < 1
        or bid > ask
    ):
        reasons.append("executable_bbo_missing_or_invalid")
    return sorted(set(reasons))


def _priced_decision(
    *,
    run: dict[str, Any],
    prediction: dict[str, Any],
    quote: dict[str, Any],
    policy: NFLPaperCardPolicy,
) -> dict[str, Any]:
    win_probability = _number(prediction["model_probability"], "model_probability")
    tie_probability = _number(prediction["push_probability"], "push_probability")
    loss_probability = max(0.0, 1.0 - win_probability - tie_probability)
    best_bid = _number(quote["best_bid"], "best_bid")
    best_ask = _number(quote["best_ask"], "best_ask")
    fetched_at = _aware(quote["fetched_at"], "quote.fetched_at")
    observed_at = _aware(quote["observed_at"], "quote.observed_at")
    decided_at = max(
        _aware(prediction["as_of"], "prediction.as_of"),
        _aware(prediction["created_at"], "prediction.created_at"),
        fetched_at,
    )
    kickoff = _kickoff(prediction)
    if decided_at >= kickoff:
        raise NFLPaperCardContractError("priced paper decision cannot be created after kickoff")

    rules_verified, rules_sha256 = _verify_rules(quote, policy=policy)
    effective_entry = min(1.0, best_ask + policy.slippage_buffer_per_contract)
    fee_per_contract = _rounded_fee(effective_entry, policy=policy)
    fair_probability = win_probability + (
        tie_probability * policy.tie_payout_per_contract
    )
    net_edge = fair_probability - effective_entry - fee_per_contract
    quote_age_seconds = (decided_at - observed_at).total_seconds()
    quantity = _optional_number(quote.get("best_ask_quantity"))
    reasons: list[str] = []
    if quote_age_seconds > policy.maximum_quote_age_seconds:
        reasons.append("quote_stale")
    if best_ask - best_bid > policy.maximum_market_spread:
        reasons.append("market_spread_too_wide")
    if quantity is None:
        reasons.append("top_of_book_quantity_missing")
    elif quantity < policy.minimum_best_ask_quantity:
        reasons.append("top_of_book_quantity_too_small")
    if quote.get("market_active") is not True or quote.get("market_closed") is True:
        reasons.append("market_not_open")
    if quote.get("market_archived") is True:
        reasons.append("market_archived")
    if not rules_verified:
        reasons.append("market_rules_not_verified")
    if net_edge < policy.minimum_net_edge_per_contract:
        reasons.append("net_edge_below_policy_minimum")

    full_kelly = _ternary_kelly_fraction(
        win_probability=win_probability,
        tie_probability=tie_probability,
        loss_probability=loss_probability,
        contract_cost=effective_entry + fee_per_contract,
        tie_payout=policy.tie_payout_per_contract,
    )
    policy_stake = min(
        policy.maximum_policy_stake_units,
        policy.virtual_bankroll_units * policy.fractional_kelly * full_kelly,
    )
    if not reasons and policy_stake <= 0:
        reasons.append("kelly_stake_not_positive")
    decision = "PASS" if reasons else "PAPER_BET"
    if decision == "PASS":
        policy_stake = 0.0

    record = {
        **_decision_identity(run=run, prediction=prediction),
        "sports_market_quote_id": None,
        "polymarket_price_snapshot_id": int(quote["id"]),
        "venue_type": policy.venue_type,
        "venue_key": policy.venue_key,
        "model_probability": round(win_probability, 8),
        "entry_probability": round(best_ask, 8),
        "american_odds": int(quote["american_odds"])
        if quote.get("american_odds") is not None
        else None,
        "decimal_odds": round(1.0 / best_ask, 8),
        "edge_probability": round(net_edge, 8),
        "decision": decision,
        "reasons": sorted(set(reasons)),
        "model_eligible": prediction.get("model_eligible") is True,
        "prospective_evidence_eligible": False,
        "rules_verified": rules_verified,
        "live_action_eligible": False,
        "quote_observed_at": observed_at,
        "decided_at": decided_at,
        "expires_at": kickoff,
        "flat_stake_units": policy.flat_stake_units if decision == "PAPER_BET" else 0.0,
        "policy_stake_units": round(policy_stake, 8),
        "cash_stake_usd": 0.0,
        "policy_version": str(run["policy_version"]),
        "operating_mode": NFL_PAPER_OPERATING_MODE,
        "paper_only": True,
        "order_submission_enabled": False,
        "raw": {
            "schema_version": 1,
            "quote_selection": "earliest_structurally_valid_exact_cutoff_quote",
            "quote_fetched_at": fetched_at,
            "best_bid": best_bid,
            "best_ask": best_ask,
            "best_ask_quantity": quantity,
            "quote_age_seconds": quote_age_seconds,
            "market_spread": best_ask - best_bid,
            "slippage_buffer_per_contract": policy.slippage_buffer_per_contract,
            "effective_entry_probability": effective_entry,
            "fee_rate": policy.taker_fee_rate,
            "fee_per_contract": fee_per_contract,
            "win_probability": win_probability,
            "tie_probability": tie_probability,
            "loss_probability": loss_probability,
            "tie_payout_per_contract": policy.tie_payout_per_contract,
            "venue_fair_probability": fair_probability,
            "full_kelly_fraction": full_kelly,
            "fractional_kelly": policy.fractional_kelly,
            "rules_version": policy.rules_version,
            "rules_sha256": rules_sha256,
            "cash_stakes_enabled": False,
            "order_submission_enabled": False,
        },
    }
    return _hash_decision(record)


def _unavailable_decision(
    *,
    run: dict[str, Any],
    prediction: dict[str, Any],
    reasons: Iterable[str],
) -> dict[str, Any]:
    reason_codes = sorted({str(reason) for reason in reasons if str(reason).strip()})
    if not reason_codes:
        reason_codes = ["paper_input_unavailable"]
    decided_at = max(
        _aware(prediction["as_of"], "prediction.as_of"),
        _aware(prediction["created_at"], "prediction.created_at"),
    )
    record = {
        **_decision_identity(run=run, prediction=prediction),
        "sports_market_quote_id": None,
        "polymarket_price_snapshot_id": None,
        "venue_type": "none",
        "venue_key": None,
        "model_probability": None,
        "entry_probability": None,
        "american_odds": None,
        "decimal_odds": None,
        "edge_probability": None,
        "decision": "UNAVAILABLE",
        "reasons": reason_codes,
        "model_eligible": prediction.get("model_eligible") is True,
        "prospective_evidence_eligible": False,
        "rules_verified": False,
        "live_action_eligible": False,
        "quote_observed_at": None,
        "decided_at": decided_at,
        "expires_at": _kickoff(prediction),
        "flat_stake_units": 0.0,
        "policy_stake_units": 0.0,
        "cash_stake_usd": 0.0,
        "policy_version": str(run["policy_version"]),
        "operating_mode": NFL_PAPER_OPERATING_MODE,
        "paper_only": True,
        "order_submission_enabled": False,
        "raw": {
            "schema_version": 1,
            "source_prediction_availability": prediction["availability_status"],
            "cash_stakes_enabled": False,
            "order_submission_enabled": False,
        },
    }
    return _hash_decision(record)


def _decision_identity(
    *, run: dict[str, Any], prediction: dict[str, Any]
) -> dict[str, Any]:
    decision_key = _sha256(
        {
            "record_type": "nfl_paper_decision",
            "paper_prediction_id": str(prediction["id"]),
            "policy_version": str(run["policy_version"]),
        }
    )
    return {
        "decision_key": decision_key,
        "run_key": str(run["run_key"]),
        "paper_prediction_id": str(prediction["id"]),
        "canonical_event_id": str(prediction["canonical_event_id"]),
        "snapshot_role": str(prediction["snapshot_role"]),
        "market_family": str(prediction["market_family"]),
        "market_key": str(prediction["market_key"]),
        "period_key": str(prediction["period_key"]),
        "participant_key": prediction.get("participant_key"),
        "selection_key": str(prediction["selection_key"]),
        "line": prediction.get("line"),
    }


def _hash_decision(record: dict[str, Any]) -> dict[str, Any]:
    return {**record, "decision_sha256": _sha256(record)}


def _prediction_missing_reasons(prediction: dict[str, Any]) -> list[str]:
    payload = prediction.get("prediction")
    reasons = payload.get("missing_reasons") if isinstance(payload, dict) else None
    result = [str(value) for value in reasons] if isinstance(reasons, list) else []
    if prediction.get("missing_reason"):
        result.append(str(prediction["missing_reason"]))
    return sorted(set(result)) or ["model_prediction_unavailable"]


def _verify_rules(
    quote: dict[str, Any], *, policy: NFLPaperCardPolicy
) -> tuple[bool, str | None]:
    market_raw = quote.get("market_raw")
    if not isinstance(market_raw, dict):
        return False, None
    provider_type = str(market_raw.get("sportsMarketType") or "")
    texts = _rule_texts(market_raw)
    normalized = " ".join(sorted(set(texts))).lower()
    verified = provider_type == policy.provider_market_type and all(
        phrase.lower() in normalized for phrase in policy.required_rule_phrases
    )
    return verified, _sha256(normalized) if normalized else None


def _rule_texts(value: Any, *, parent_key: str = "") -> list[str]:
    accepted = {
        "rules",
        "marketrules",
        "description",
        "payoutcriterion",
        "payoutcriteria",
        "resolutionrules",
    }
    if isinstance(value, dict):
        result: list[str] = []
        for key, child in value.items():
            normalized_key = re.sub(r"[^a-z]", "", str(key).lower())
            result.extend(_rule_texts(child, parent_key=normalized_key))
        return result
    if isinstance(value, list):
        result = []
        for child in value:
            result.extend(_rule_texts(child, parent_key=parent_key))
        return result
    if parent_key in accepted and isinstance(value, str):
        return [" ".join(value.split())]
    return []


def _rounded_fee(price: float, *, policy: NFLPaperCardPolicy) -> float:
    quantum = Decimal(1).scaleb(-policy.fee_rounding_decimals)
    fee = (
        Decimal(str(policy.taker_fee_rate))
        * Decimal(str(price))
        * (Decimal("1") - Decimal(str(price)))
    )
    return float(fee.quantize(quantum, rounding=ROUND_HALF_EVEN))


def _ternary_kelly_fraction(
    *,
    win_probability: float,
    tie_probability: float,
    loss_probability: float,
    contract_cost: float,
    tie_payout: float,
) -> float:
    if not 0 < contract_cost < 1:
        return 0.0
    returns = (
        (win_probability, (1.0 / contract_cost) - 1.0),
        (tie_probability, (tie_payout / contract_cost) - 1.0),
        (loss_probability, -1.0),
    )

    def derivative(fraction: float) -> float:
        return sum(
            probability * outcome_return / (1.0 + fraction * outcome_return)
            for probability, outcome_return in returns
            if probability > 0
        )

    if derivative(0.0) <= 0:
        return 0.0
    low, high = 0.0, 1.0 - 1e-12
    if derivative(high) >= 0:
        return high
    for _ in range(80):
        middle = (low + high) / 2.0
        if derivative(middle) > 0:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0


def _kickoff(prediction: dict[str, Any]) -> datetime:
    return _aware(prediction["as_of"], "prediction.as_of") + timedelta(minutes=90)


def _number(value: Any, label: str) -> float:
    parsed = _optional_number(value)
    if parsed is None:
        raise NFLPaperCardContractError(f"{label} must be a finite number")
    return parsed


def _optional_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _aware(value: Any, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise NFLPaperCardContractError(f"{label} must be an ISO timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise NFLPaperCardContractError(f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=_json_default).encode()
    ).hexdigest()


def _json_default(value: object) -> str:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    raise TypeError(f"cannot serialize {type(value).__name__}")
