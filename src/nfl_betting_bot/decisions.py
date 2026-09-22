from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_EVEN
from typing import Any


NFL_BET_PASS_POLICY_VERSION = "nfl-polymarket-bet-pass-v0.1.0"
POLYMARKET_TAKER_FEE_THETA = 0.05


class NFLBetPassContractError(ValueError):
    """Raised when a recommendation cannot satisfy the BET/PASS input contract."""


@dataclass(frozen=True)
class NFLBetPassPolicy:
    bankroll_usd: float
    maximum_risk_usd: float
    maximum_bankroll_fraction: float = 0.01
    fractional_kelly: float = 0.25
    minimum_net_edge_per_contract: float = 0.025
    slippage_buffer_per_contract: float = 0.01
    maximum_market_spread: float = 0.08
    maximum_quote_age_seconds: int = 180
    minimum_available_contracts: float = 5.0
    minimum_recommended_risk_usd: float = 1.0

    def validate(self) -> None:
        if self.bankroll_usd <= 0 or self.maximum_risk_usd <= 0:
            raise NFLBetPassContractError("bankroll and maximum risk must be positive")
        if not 0 < self.maximum_bankroll_fraction <= 1:
            raise NFLBetPassContractError("maximum bankroll fraction must be in (0, 1]")
        if not 0 < self.fractional_kelly <= 1:
            raise NFLBetPassContractError("fractional Kelly must be in (0, 1]")
        if not 0 <= self.minimum_net_edge_per_contract < 1:
            raise NFLBetPassContractError("minimum net edge must be in [0, 1)")
        if not 0 <= self.slippage_buffer_per_contract < 1:
            raise NFLBetPassContractError("slippage buffer must be in [0, 1)")
        if not 0 <= self.maximum_market_spread <= 1:
            raise NFLBetPassContractError("maximum market spread must be in [0, 1]")
        if self.maximum_quote_age_seconds <= 0 or self.minimum_available_contracts <= 0:
            raise NFLBetPassContractError("quote age and available-contract gates must be positive")


def polymarket_taker_fee(
    *, contracts: float, price: float, theta: float = POLYMARKET_TAKER_FEE_THETA
) -> float:
    """Return the official symmetric taker fee, rounded half-even to cents."""

    if contracts < 0 or not 0 <= price <= 1 or theta < 0:
        raise NFLBetPassContractError("invalid fee inputs")
    fee = Decimal(str(theta)) * Decimal(str(contracts)) * Decimal(str(price)) * (
        Decimal("1") - Decimal(str(price))
    )
    return float(fee.quantize(Decimal("0.00001"), rounding=ROUND_HALF_EVEN))


def build_nfl_bet_pass_decision(
    *,
    candidate: dict[str, Any],
    quote: dict[str, Any],
    policy: NFLBetPassPolicy,
    decided_at: datetime | None = None,
) -> dict[str, Any]:
    """Issue a fail-closed model decision; this function cannot submit an order."""

    policy.validate()
    now = _aware(decided_at or datetime.now(timezone.utc), "decided_at")
    kickoff = _aware(candidate["kickoff"], "candidate.kickoff")
    quote_observed_at = _aware(quote["observed_at"], "quote.observed_at")
    model_probability = float(candidate["model_probability"])
    if not 0 < model_probability < 1:
        raise NFLBetPassContractError("model probability must be strictly between zero and one")
    market_key = str(candidate["market_key"])
    if market_key not in {"moneyline", "spread", "total"}:
        raise NFLBetPassContractError(f"unsupported market: {market_key}")

    best_bid = _optional_price(quote.get("best_bid"))
    best_ask = _optional_price(quote.get("best_ask"))
    available_contracts = _optional_float(quote.get("best_ask_quantity"))
    reasons: list[str] = []
    if candidate.get("model_eligible") is not True:
        reasons.append("model_not_eligible")
    if candidate.get("prospective_evidence_eligible") is not True:
        reasons.append("prospective_evidence_not_eligible")
    if candidate.get("rules_verified") is not True:
        reasons.append("market_rules_not_verified")
    if quote.get("match_status") != "matched":
        reasons.append("market_identity_not_matched")
    if now >= kickoff:
        reasons.append("decision_at_or_after_kickoff")
    quote_age = (now - quote_observed_at).total_seconds()
    if quote_age < 0:
        reasons.append("quote_timestamp_after_decision")
    elif quote_age > policy.maximum_quote_age_seconds:
        reasons.append("quote_stale")
    if best_ask is None or best_bid is None:
        reasons.append("executable_bbo_missing")
    elif best_ask < best_bid:
        reasons.append("crossed_or_invalid_bbo")
    elif best_ask - best_bid > policy.maximum_market_spread:
        reasons.append("market_spread_too_wide")
    if available_contracts is None:
        reasons.append("top_of_book_quantity_missing")
    elif available_contracts < policy.minimum_available_contracts:
        reasons.append("top_of_book_quantity_too_small")

    executable_price = None
    fee_per_contract = None
    net_edge = None
    limit_price = _limit_price_ceiling(model_probability, policy)
    if best_ask is not None:
        executable_price = min(1.0, best_ask + policy.slippage_buffer_per_contract)
        fee_per_contract = (
            POLYMARKET_TAKER_FEE_THETA * executable_price * (1 - executable_price)
        )
        net_edge = model_probability - executable_price - fee_per_contract
        if executable_price > limit_price:
            reasons.append("price_exceeds_edge_ceiling")
        if net_edge < policy.minimum_net_edge_per_contract:
            reasons.append("net_edge_below_policy_minimum")

    recommended_contracts = 0.0
    recommended_risk = 0.0
    estimated_fee = 0.0
    if not reasons and executable_price is not None and available_contracts is not None:
        cost_per_contract = executable_price + float(fee_per_contract or 0)
        net_win_per_contract = 1 - executable_price - float(fee_per_contract or 0)
        odds = net_win_per_contract / cost_per_contract if cost_per_contract > 0 else 0
        full_kelly = (
            (odds * model_probability - (1 - model_probability)) / odds if odds > 0 else 0
        )
        risk_cap = min(
            policy.maximum_risk_usd,
            policy.bankroll_usd * policy.maximum_bankroll_fraction,
            policy.bankroll_usd * max(0.0, full_kelly) * policy.fractional_kelly,
            available_contracts * cost_per_contract,
        )
        recommended_contracts = min(available_contracts, risk_cap / cost_per_contract)
        estimated_fee = polymarket_taker_fee(
            contracts=recommended_contracts,
            price=executable_price,
        )
        recommended_risk = executable_price * recommended_contracts + estimated_fee
        if recommended_risk < policy.minimum_recommended_risk_usd:
            reasons.append("recommended_risk_below_policy_minimum")
            recommended_contracts = 0.0
            recommended_risk = 0.0
            estimated_fee = 0.0

    decision = "PASS" if reasons else "BET"
    expiry = min(
        kickoff,
        quote_observed_at + timedelta(seconds=policy.maximum_quote_age_seconds),
    )
    if expiry <= now:
        decision = "PASS"
        if "quote_stale" not in reasons:
            reasons.append("decision_expired")
        recommended_contracts = 0.0
        recommended_risk = 0.0
        estimated_fee = 0.0
        expiry = max(kickoff, now + timedelta(microseconds=1))

    record = {
        "canonical_event_id": str(candidate["canonical_event_id"]),
        "polymarket_market_id": str(quote["market_id"]),
        "polymarket_side_id": str(quote["side_id"]),
        "market_slug": str(quote["market_slug"]),
        "market_key": market_key,
        "selection_key": str(candidate["selection_key"]),
        "line": _optional_float(candidate.get("line")),
        "model_probability": round(model_probability, 8),
        "executable_price": executable_price,
        "limit_price_ceiling": limit_price,
        "fee_per_contract": round(fee_per_contract, 8) if fee_per_contract is not None else None,
        "slippage_buffer_per_contract": policy.slippage_buffer_per_contract,
        "net_edge_per_contract": round(net_edge, 8) if net_edge is not None else None,
        "decision": decision,
        "reasons": sorted(set(reasons)),
        "model_eligible": candidate.get("model_eligible") is True,
        "prospective_evidence_eligible": candidate.get("prospective_evidence_eligible") is True,
        "rules_verified": candidate.get("rules_verified") is True,
        "quote_observed_at": quote_observed_at,
        "decided_at": now,
        "expires_at": expiry,
        "recommended_risk_usd": round(recommended_risk, 2),
        "recommended_contracts": round(recommended_contracts, 4),
        "manual_execution_required": True,
        "order_submission_enabled": False,
        "policy_version": NFL_BET_PASS_POLICY_VERSION,
        "operating_mode": "decision_support" if decision == "BET" else "zero_stake_shadow",
        "raw": {
            "best_bid": best_bid,
            "best_ask": best_ask,
            "best_ask_quantity": available_contracts,
            "quote_age_seconds": quote_age,
            "estimated_taker_fee_usd": estimated_fee,
        },
    }
    record["decision_key"] = _sha256(record)
    return record


def _limit_price_ceiling(model_probability: float, policy: NFLBetPassPolicy) -> float:
    low, high = 0.0, model_probability
    for _ in range(64):
        price = (low + high) / 2
        fee = POLYMARKET_TAKER_FEE_THETA * price * (1 - price)
        net_edge = model_probability - price - fee
        if net_edge >= policy.minimum_net_edge_per_contract:
            low = price
        else:
            high = price
    return round(low, 4)


def _sha256(value: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _aware(value: Any, field: str) -> datetime:
    if not isinstance(value, datetime):
        try:
            value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise NFLBetPassContractError(f"{field} must be an ISO timestamp") from exc
    if value.tzinfo is None or value.utcoffset() is None:
        raise NFLBetPassContractError(f"{field} must include a timezone")
    return value.astimezone(timezone.utc)


def _optional_price(value: Any) -> float | None:
    parsed = _optional_float(value)
    return parsed if parsed is not None and 0 <= parsed <= 1 else None


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
