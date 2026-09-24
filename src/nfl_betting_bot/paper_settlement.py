from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import pandas as pd


NFL_PAPER_SETTLEMENT_POLICY_VERSION = "nfl-paper-settlement-v0.1.0"
NFL_PAPER_SETTLEMENT_OPERATING_MODE = "zero_stake_paper"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SCORED_RESULTS = frozenset({"win", "loss", "tie"})
_TERMINAL_RESULTS = frozenset(
    {"win", "loss", "tie", "push", "void", "unavailable"}
)

NFL_PLAYER_PROP_STAT_COLUMNS = {
    "player_pass_attempts": "attempts",
    "player_pass_completions": "completions",
    "player_pass_yds": "passing_yards",
    "player_pass_tds": "passing_tds",
    "player_pass_interceptions": "passing_interceptions",
    "player_rush_attempts": "carries",
    "player_rush_yds": "rushing_yards",
    "player_receptions": "receptions",
    "player_reception_yds": "receiving_yards",
    "player_field_goals": "fg_made",
    "player_pats": "pat_made",
    "player_reception_tds": "receiving_tds",
    "player_rush_tds": "rushing_tds",
    "player_defensive_interceptions": "def_interceptions",
    "player_sacks": "def_sacks",
    "player_solo_tackles": "def_tackles_solo",
    "player_tackles_assists": "def_tackle_assists",
}
NFL_DERIVED_PLAYER_PROP_MARKETS = frozenset(
    {
        "player_kicking_points",
        "player_rush_reception_tds",
        "player_pass_rush_reception_tds",
        "player_tds_over",
        "player_anytime_td",
    }
)


class NFLPaperSettlementContractError(ValueError):
    """Raised when settlement or evaluation evidence violates the frozen contract."""


@dataclass(frozen=True)
class NFLPaperSettlementPolicy:
    policy_version: str
    decision_policy_version: str
    market_family: str
    market_key: str
    period_key: str
    venue_type: str
    venue_key: str
    refresh_version: str
    accepted_refresh_roles: tuple[str, ...]
    require_pbp_complete: bool
    close_snapshot_role: str
    close_offset_seconds: int
    close_selection: str
    rules_version: str
    win_payout: float
    loss_payout: float
    tie_payout: float
    calibration_bin_edges: tuple[float, ...]
    log_loss_epsilon: float
    policy_sha256: str


@dataclass(frozen=True)
class NFLPaperOfficialOutcome:
    nflverse_game_id: str
    season: int
    week: int
    kickoff: datetime
    home_team: str
    away_team: str
    home_score: int | None
    away_score: int | None
    status: str
    observed_at: datetime
    source: str
    observation_sha256: str
    report_path: str
    report_sha256: str
    refresh_role: str
    schedule_asset_sha256: str
    pbp_asset_sha256: str
    feed_complete: dict[str, bool]
    raw: dict[str, Any]


@dataclass(frozen=True)
class NFLPaperSettlementBatch:
    settlements: tuple[dict[str, Any], ...]
    unchanged_decision_keys: tuple[str, ...]
    summary: dict[str, Any]


def load_nfl_paper_settlement_policy(path: Path) -> NFLPaperSettlementPolicy:
    """Load the separately versioned settlement and evaluation policy."""

    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise NFLPaperSettlementContractError(
            "paper settlement policy could not be loaded"
        ) from exc
    if not isinstance(payload, dict):
        raise NFLPaperSettlementContractError("paper settlement policy must be an object")
    expected_keys = {
        "schema_version",
        "policy_version",
        "decision_policy_version",
        "market_scope",
        "outcome_source",
        "closing_quote_policy",
        "rules",
        "evaluation",
        "corrections",
        "operating_mode",
        "cash_stakes_enabled",
        "order_submission_enabled",
    }
    if set(payload) != expected_keys:
        raise NFLPaperSettlementContractError("paper settlement policy fields drifted")
    try:
        scope = payload["market_scope"]
        source = payload["outcome_source"]
        close = payload["closing_quote_policy"]
        rules = payload["rules"]
        evaluation = payload["evaluation"]
        corrections = payload["corrections"]
        edges = tuple(float(value) for value in evaluation["calibration_bin_edges"])
    except (KeyError, TypeError, ValueError) as exc:
        raise NFLPaperSettlementContractError(
            "paper settlement policy payload is invalid"
        ) from exc
    if (
        payload["schema_version"] != 1
        or payload["policy_version"] != NFL_PAPER_SETTLEMENT_POLICY_VERSION
        or payload["decision_policy_version"] != "nfl-paper-moneyline-v0.1.0"
        or scope
        != {
            "market_family": "moneyline",
            "market_key": "moneyline",
            "period_key": "full_game",
            "venue_type": "prediction_market",
            "venue_key": "polymarket",
        }
        or source
        != {
            "provider": "nflverse",
            "refresh_version": "nflverse-current-season-refresh-v0.1.0",
            "accepted_roles": ["postgame", "overnight", "thursday_correction"],
            "require_pbp_complete": True,
            "require_schedule_pbp_score_match": True,
            "require_final_clock": True,
        }
        or close
        != {
            "snapshot_role": "close",
            "requested_seconds_before_kickoff": 60,
            "selection": "earliest_structurally_valid_exact_close_quote",
            "probability_field": "best_ask",
            "require_same_market_and_side_as_entry": True,
        }
        or rules
        != {
            "version": "polymarket-us-nfl-moneyline-2026-09-22",
            "win_payout_per_contract": 1.0,
            "loss_payout_per_contract": 0.0,
            "tie_payout_per_contract": 0.5,
            "push_profit_units": 0.0,
            "void_profit_units": 0.0,
            "cash_profit_usd": 0.0,
        }
        or evaluation.get("roi_is_descriptive_only") is not True
        or evaluation.get("promotion_from_roi_alone") is not False
        or corrections
        != {
            "append_only": True,
            "thursday_role": "thursday_correction",
            "append_when_outcome_or_close_basis_changes": True,
        }
        or payload["operating_mode"] != NFL_PAPER_SETTLEMENT_OPERATING_MODE
        or payload["cash_stakes_enabled"] is not False
        or payload["order_submission_enabled"] is not False
    ):
        raise NFLPaperSettlementContractError("paper settlement policy drifted")
    epsilon = float(evaluation.get("log_loss_epsilon"))
    if edges != (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
        raise NFLPaperSettlementContractError("calibration bins drifted")
    if not 0 < epsilon < 1e-3:
        raise NFLPaperSettlementContractError("log-loss epsilon is invalid")
    return NFLPaperSettlementPolicy(
        policy_version=str(payload["policy_version"]),
        decision_policy_version=str(payload["decision_policy_version"]),
        market_family=str(scope["market_family"]),
        market_key=str(scope["market_key"]),
        period_key=str(scope["period_key"]),
        venue_type=str(scope["venue_type"]),
        venue_key=str(scope["venue_key"]),
        refresh_version=str(source["refresh_version"]),
        accepted_refresh_roles=tuple(source["accepted_roles"]),
        require_pbp_complete=bool(source["require_pbp_complete"]),
        close_snapshot_role=str(close["snapshot_role"]),
        close_offset_seconds=int(close["requested_seconds_before_kickoff"]),
        close_selection=str(close["selection"]),
        rules_version=str(rules["version"]),
        win_payout=float(rules["win_payout_per_contract"]),
        loss_payout=float(rules["loss_payout_per_contract"]),
        tie_payout=float(rules["tie_payout_per_contract"]),
        calibration_bin_edges=edges,
        log_loss_epsilon=epsilon,
        policy_sha256=_sha256(payload),
    )


def load_nflverse_moneyline_outcomes(
    report_paths: Iterable[Path],
    *,
    policy: NFLPaperSettlementPolicy,
) -> tuple[NFLPaperOfficialOutcome, ...]:
    """Read hash-bound final scores from immutable NFLVerse refresh reports."""

    outcomes: list[NFLPaperOfficialOutcome] = []
    seen_reports: set[str] = set()
    for path in sorted({Path(value).resolve() for value in report_paths}, key=str):
        report, report_sha256 = _load_refresh_report(path, policy=policy)
        if report_sha256 in seen_reports:
            continue
        seen_reports.add(report_sha256)
        job = report["job"]
        role = str(job["role"])
        schedule = _download_record(report, "schedules")
        pbp = _download_record(report, "pbp")
        schedule_sha256 = str(schedule.get("sha256") or "")
        pbp_sha256 = str(pbp.get("sha256") or "")
        if not _SHA256.fullmatch(schedule_sha256):
            raise NFLPaperSettlementContractError(
                "NFLVerse schedule download hash is invalid"
            )
        if not _SHA256.fullmatch(pbp_sha256):
            raise NFLPaperSettlementContractError("NFLVerse PBP download hash is invalid")
        observed_at = max(
            _aware(schedule.get("fetched_at"), "schedule fetched_at"),
            _aware(pbp.get("fetched_at"), "PBP fetched_at"),
        )
        source_url = str(schedule.get("source_url") or "")
        pbp_source_url = str(pbp.get("source_url") or "")
        if not source_url.startswith(
            "https://github.com/nflverse/nflverse-data/releases/download/schedules/"
        ):
            raise NFLPaperSettlementContractError("NFLVerse schedule source is not approved")
        if not pbp_source_url.startswith(
            "https://github.com/nflverse/nflverse-data/releases/download/pbp/"
        ):
            raise NFLPaperSettlementContractError("NFLVerse PBP source is not approved")
        games = report.get("games")
        if not isinstance(games, list):
            raise NFLPaperSettlementContractError("NFLVerse refresh games must be a list")
        for value in games:
            if not isinstance(value, dict):
                raise NFLPaperSettlementContractError("NFLVerse game evidence is invalid")
            outcome = _moneyline_outcome_from_game(
                value,
                report_path=path,
                report_sha256=report_sha256,
                refresh_role=role,
                schedule_asset_sha256=schedule_sha256,
                pbp_asset_sha256=pbp_sha256,
                observed_at=observed_at,
                source_url=source_url,
                policy=policy,
            )
            if outcome is not None:
                outcomes.append(outcome)
    return tuple(
        sorted(
            outcomes,
            key=lambda row: (
                row.nflverse_game_id,
                row.observed_at,
                row.report_sha256,
            ),
        )
    )


def latest_nflverse_moneyline_outcomes(
    outcomes: Iterable[NFLPaperOfficialOutcome],
) -> dict[str, NFLPaperOfficialOutcome]:
    """Select the newest independently observed result for each NFLVerse game."""

    latest: dict[str, NFLPaperOfficialOutcome] = {}
    for outcome in outcomes:
        previous = latest.get(outcome.nflverse_game_id)
        if previous is None or (outcome.observed_at, outcome.report_sha256) > (
            previous.observed_at,
            previous.report_sha256,
        ):
            latest[outcome.nflverse_game_id] = outcome
    return latest


def build_nfl_moneyline_paper_settlements(
    *,
    run: dict[str, Any],
    event: dict[str, Any],
    predictions: Iterable[dict[str, Any]],
    decisions: Iterable[dict[str, Any]],
    existing_settlements: Iterable[dict[str, Any]],
    closing_quote_candidates: Iterable[dict[str, Any]],
    outcome: NFLPaperOfficialOutcome,
    policy: NFLPaperSettlementPolicy,
    settled_at: datetime,
) -> NFLPaperSettlementBatch:
    """Build append-only moneyline settlements from official and closing evidence."""

    settled = _aware(settled_at, "settled_at")
    event_context = _validate_settlement_context(
        run=run,
        event=event,
        outcome=outcome,
        policy=policy,
        settled_at=settled,
    )
    prediction_rows = [dict(row) for row in predictions]
    decision_rows = [dict(row) for row in decisions]
    if len(prediction_rows) != 2 or len(decision_rows) != 2:
        raise NFLPaperSettlementContractError(
            "moneyline settlement requires both declared selections"
        )
    predictions_by_id = {str(row["id"]): row for row in prediction_rows}
    if len(predictions_by_id) != 2:
        raise NFLPaperSettlementContractError("paper prediction identities are not unique")
    decisions_by_key = {str(row["decision_key"]): row for row in decision_rows}
    if len(decisions_by_key) != 2:
        raise NFLPaperSettlementContractError("paper decision identities are not unique")
    prior_by_decision: dict[str, list[dict[str, Any]]] = {}
    for previous in existing_settlements:
        prior_by_decision.setdefault(str(previous["decision_key"]), []).append(
            dict(previous)
        )
    close_by_decision: dict[str, list[dict[str, Any]]] = {}
    for candidate in closing_quote_candidates:
        close_by_decision.setdefault(str(candidate.get("decision_key")), []).append(
            dict(candidate)
        )

    records: list[dict[str, Any]] = []
    unchanged: list[str] = []
    correction_count = 0
    close_count = 0
    result_counts = {name: 0 for name in sorted(_TERMINAL_RESULTS)}
    for decision_key in sorted(decisions_by_key):
        decision = decisions_by_key[decision_key]
        prediction = predictions_by_id.get(str(decision.get("paper_prediction_id")))
        if prediction is None:
            raise NFLPaperSettlementContractError(
                "paper decision does not resolve to its prediction"
            )
        side = _prediction_side(prediction)
        selection_key = str(decision.get("selection_key"))
        expected_selection = (
            event_context["home_participant_key"]
            if side == "home"
            else event_context["away_participant_key"]
        )
        if selection_key != expected_selection:
            raise NFLPaperSettlementContractError(
                "paper decision selection does not match the official event side"
            )
        _validate_settlement_decision(decision, run=run, event=event, policy=policy)
        close = None
        if decision["decision"] != "UNAVAILABLE":
            close = _select_closing_quote(
                decision=decision,
                candidates=close_by_decision.get(decision_key, []),
                kickoff=event_context["kickoff"],
                policy=policy,
            )
        basis_sha256 = _sha256(
            {
                "record_type": "nfl_paper_settlement_basis",
                "decision_sha256": decision["decision_sha256"],
                "outcome_observation_sha256": outcome.observation_sha256,
                "closing_snapshot_sha256": (
                    str(close["snapshot_sha256"]) if close is not None else None
                ),
                "settlement_policy_sha256": policy.policy_sha256,
            }
        )
        previous_rows = sorted(
            prior_by_decision.get(decision_key, []),
            key=lambda row: int(row["settlement_version"]),
        )
        latest = previous_rows[-1] if previous_rows else None
        if latest is not None and _settlement_basis(latest) == basis_sha256:
            unchanged.append(decision_key)
            continue
        version = int(latest["settlement_version"]) + 1 if latest else 1
        supersedes = str(latest["settlement_key"]) if latest else None
        if latest is not None:
            correction_count += 1
        result, outcome_value = _moneyline_result(
            decision=decision,
            side=side,
            outcome=outcome,
        )
        flat_profit, policy_profit = _paper_profits(
            decision=decision,
            result=result,
            outcome_value=outcome_value,
        )
        close_fields, close_raw = _closing_fields(decision=decision, close=close)
        if close is not None:
            close_count += 1
        raw = {
            "schema_version": 1,
            "settlement_policy_version": policy.policy_version,
            "settlement_policy_sha256": policy.policy_sha256,
            "settlement_basis_sha256": basis_sha256,
            "outcome_observation_sha256": outcome.observation_sha256,
            "nflverse_game_id": outcome.nflverse_game_id,
            "season": outcome.season,
            "week": outcome.week,
            "kickoff": event_context["kickoff"],
            "home_team": outcome.home_team,
            "away_team": outcome.away_team,
            "home_score": outcome.home_score,
            "away_score": outcome.away_score,
            "official_status": outcome.status,
            "selection_side": side,
            "selection_key": selection_key,
            "official_evidence": outcome.raw,
            "entry_economics": {
                "entry_probability": decision.get("entry_probability"),
                "effective_entry_probability": (decision.get("raw") or {}).get(
                    "effective_entry_probability"
                ),
                "fee_per_contract": (decision.get("raw") or {}).get(
                    "fee_per_contract"
                ),
                "tie_payout_per_contract": policy.tie_payout,
            },
            "closing_quote": close_raw,
            "cash_stakes_enabled": False,
            "order_submission_enabled": False,
        }
        record_without_hash = {
            "settlement_key": _sha256(
                {
                    "record_type": "nfl_paper_settlement",
                    "decision_key": decision_key,
                    "settlement_version": version,
                    "settlement_basis_sha256": basis_sha256,
                }
            ),
            "decision_key": decision_key,
            "settlement_version": version,
            "supersedes_settlement_key": supersedes,
            "result": result,
            "outcome_value": outcome_value,
            "official_result_source": outcome.source,
            "official_result_observed_at": outcome.observed_at,
            "rules_version": policy.rules_version,
            **close_fields,
            "flat_profit_units": flat_profit,
            "policy_profit_units": policy_profit,
            "cash_profit_usd": 0.0,
            "settled_at": settled,
            "settlement_policy_sha256": policy.policy_sha256,
            "outcome_observation_sha256": outcome.observation_sha256,
            "settlement_basis_sha256": basis_sha256,
            "raw": raw,
        }
        records.append(
            {
                **record_without_hash,
                "settlement_sha256": _sha256(record_without_hash),
            }
        )
        result_counts[result] += 1
    return NFLPaperSettlementBatch(
        settlements=tuple(records),
        unchanged_decision_keys=tuple(sorted(unchanged)),
        summary={
            "run_key": str(run["run_key"]),
            "nflverse_game_id": outcome.nflverse_game_id,
            "official_result_observed_at": outcome.observed_at,
            "refresh_role": outcome.refresh_role,
            "new_settlement_count": len(records),
            "correction_count": correction_count,
            "unchanged_count": len(unchanged),
            "closing_quote_count": close_count,
            "missing_closing_quote_count": sum(
                row["decision"] != "UNAVAILABLE" for row in decision_rows
            )
            - close_count,
            "result_counts": result_counts,
            "provider_requests_made": 0,
            "paid_credits_used": 0,
            "cash_stakes_enabled": False,
            "order_submission_enabled": False,
        },
    )


def evaluate_nfl_paper_settlements(
    *,
    decisions: Iterable[dict[str, Any]],
    settlements: Iterable[dict[str, Any]],
    policy: NFLPaperSettlementPolicy,
    evaluated_at: datetime,
    cohort_key: str | None = None,
) -> dict[str, Any]:
    """Evaluate the latest settlement version while retaining the full denominator."""

    evaluated = _aware(evaluated_at, "evaluated_at")
    decision_rows = sorted(
        (dict(row) for row in decisions),
        key=lambda row: (str(row.get("run_key")), str(row.get("decision_key"))),
    )
    if len({str(row.get("decision_key")) for row in decision_rows}) != len(
        decision_rows
    ):
        raise NFLPaperSettlementContractError("evaluation decision identities are not unique")
    all_settlements = [dict(row) for row in settlements]
    unknown_decisions = {
        str(row.get("decision_key")) for row in all_settlements
    } - {str(row.get("decision_key")) for row in decision_rows}
    if unknown_decisions:
        raise NFLPaperSettlementContractError(
            "evaluation settlements contain decisions outside the denominator"
        )
    latest: dict[str, dict[str, Any]] = {}
    version_counts: dict[str, int] = {}
    for settlement in all_settlements:
        decision_key = str(settlement["decision_key"])
        version = int(settlement["settlement_version"])
        if settlement.get("result") not in _TERMINAL_RESULTS:
            raise NFLPaperSettlementContractError("evaluation settlement result is invalid")
        if float(settlement.get("cash_profit_usd") or 0) != 0:
            raise NFLPaperSettlementContractError("paper evaluation cannot contain cash profit")
        if settlement.get("rules_version") != policy.rules_version:
            raise NFLPaperSettlementContractError("settlement rules version drifted")
        version_counts[decision_key] = max(version_counts.get(decision_key, 0), version)
        previous = latest.get(decision_key)
        if previous is None or version > int(previous["settlement_version"]):
            latest[decision_key] = settlement

    rows: list[dict[str, Any]] = []
    for decision in decision_rows:
        _validate_evaluation_decision(decision, policy=policy)
        decision_key = str(decision["decision_key"])
        settlement = latest.get(decision_key)
        raw = settlement.get("raw") if settlement else {}
        raw = raw if isinstance(raw, dict) else {}
        fair_probability = _fair_probability(decision)
        outcome_value = (
            _optional_finite(settlement.get("outcome_value")) if settlement else None
        )
        result = str(settlement["result"]) if settlement else None
        scored = result in _SCORED_RESULTS and outcome_value is not None
        close_probability = (
            _optional_finite(settlement.get("closing_probability"))
            if settlement
            else None
        )
        rows.append(
            {
                "decision_key": decision_key,
                "run_key": str(decision["run_key"]),
                "decision": str(decision["decision"]),
                "reasons": tuple(
                    str(value)
                    for value in (
                        decision.get("reasons")
                        if isinstance(decision.get("reasons"), list)
                        else []
                    )
                ),
                "selection_key": str(decision["selection_key"]),
                "side": raw.get("selection_side"),
                "season": raw.get("season"),
                "week": raw.get("week"),
                "kickoff": raw.get("kickoff"),
                "result": result,
                "settled": settlement is not None,
                "settlement_version": (
                    int(settlement["settlement_version"]) if settlement else None
                ),
                "fair_probability": fair_probability,
                "outcome_value": outcome_value,
                "scored": scored,
                "closing_probability": close_probability,
                "clv_probability": (
                    _optional_finite(settlement.get("clv_probability"))
                    if settlement
                    else None
                ),
                "flat_stake_units": float(decision["flat_stake_units"]),
                "policy_stake_units": float(decision["policy_stake_units"]),
                "flat_profit_units": (
                    float(settlement["flat_profit_units"]) if settlement else 0.0
                ),
                "policy_profit_units": (
                    float(settlement["policy_profit_units"]) if settlement else 0.0
                ),
            }
        )

    overall = _evaluation_slice(rows, policy=policy)
    subgroups: dict[str, list[dict[str, Any]]] = {}
    for field in ("decision", "side", "season", "week", "selection_key"):
        values = sorted(
            {row[field] for row in rows if row.get(field) is not None},
            key=str,
        )
        subgroups[field] = [
            {
                "value": value,
                **_evaluation_slice(
                    [row for row in rows if row.get(field) == value],
                    policy=policy,
                ),
            }
            for value in values
        ]
    report_without_hash = {
        "schema_version": 1,
        "evaluation_version": NFL_PAPER_SETTLEMENT_POLICY_VERSION,
        "settlement_policy_version": policy.policy_version,
        "settlement_policy_sha256": policy.policy_sha256,
        "cohort_key": cohort_key,
        "evaluated_at": evaluated,
        "overall": overall,
        "calibration": _calibration_bins(rows, policy=policy),
        "subgroups": subgroups,
        "corrections": {
            "settled_decisions_with_corrections": sum(
                version > 1 for version in version_counts.values()
            ),
            "appended_correction_versions": sum(
                max(0, version - 1) for version in version_counts.values()
            ),
        },
        "policy_notes": {
            "roi_is_descriptive_only": True,
            "promotion_from_roi_alone": False,
            "contract_score_target": "realized_payout_per_contract",
            "tie_target": policy.tie_payout,
        },
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "cash_stakes_enabled": False,
        "order_submission_enabled": False,
    }
    return {
        **report_without_hash,
        "report_sha256": _sha256(report_without_hash),
    }


def save_nfl_paper_evaluation_report(report: dict[str, Any], path: Path) -> str:
    """Create one immutable, hash-verified prospective evaluation report."""

    expected = str(report.get("report_sha256") or "")
    unhashed = {key: value for key, value in report.items() if key != "report_sha256"}
    if not _SHA256.fullmatch(expected) or _sha256(unhashed) != expected:
        raise NFLPaperSettlementContractError("paper evaluation report hash is invalid")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, sort_keys=True, default=_json_default)
            handle.write("\n")
    except FileExistsError as exc:
        raise NFLPaperSettlementContractError(
            f"paper evaluation report already exists: {path}"
        ) from exc
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_nflverse_player_stat_observations(
    report_path: Path,
    *,
    policy: NFLPaperSettlementPolicy,
) -> tuple[dict[str, Any], ...]:
    """Load hash-verified player outcome rows for future prop-family settlement."""

    report, report_sha256 = _load_refresh_report(report_path.resolve(), policy=policy)
    download = _download_record(report, "player_stats")
    asset_sha256 = str(download.get("sha256") or "")
    path = _resolve_download_path(report_path.resolve(), download)
    if not _SHA256.fullmatch(asset_sha256):
        raise NFLPaperSettlementContractError("NFLVerse player-stat hash is invalid")
    source_url = str(download.get("source_url") or "")
    if not source_url.startswith(
        "https://github.com/nflverse/nflverse-data/releases/download/stats_player/"
    ):
        raise NFLPaperSettlementContractError(
            "NFLVerse player-stat source is not approved"
        )
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != asset_sha256:
        raise NFLPaperSettlementContractError(
            "NFLVerse player-stat asset is absent or no longer matches its refresh report"
        )
    frame = pd.read_parquet(path)
    required = {"game_id", "player_id", "team", *NFL_PLAYER_PROP_STAT_COLUMNS.values()}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise NFLPaperSettlementContractError(
            "NFLVerse player-stat asset missing grading columns: " + ", ".join(missing)
        )
    complete_games = {
        str(game["game_id"]): game
        for game in report.get("games", [])
        if isinstance(game, dict)
        and bool((game.get("feed_complete") or {}).get("player_stats"))
    }
    observed_at = _aware(download.get("fetched_at"), "player stats fetched_at")
    rows: list[dict[str, Any]] = []
    identified = frame[
        frame["game_id"].astype(str).isin(complete_games) & frame["player_id"].notna()
    ].copy()
    if identified.duplicated(subset=["game_id", "player_id"]).any():
        raise NFLPaperSettlementContractError(
            "NFLVerse player-stat asset has duplicate game/player rows"
        )
    for _, source in identified.sort_values(["game_id", "player_id"]).iterrows():
        game = complete_games[str(source["game_id"])]
        statistics = {
            market_key: _player_stat_value(source[column], column)
            for market_key, column in NFL_PLAYER_PROP_STAT_COLUMNS.items()
        }
        statistics.update(
            {
                "player_kicking_points": 3 * statistics["player_field_goals"]
                + statistics["player_pats"],
                "player_rush_reception_tds": statistics["player_rush_tds"]
                + statistics["player_reception_tds"],
                "player_pass_rush_reception_tds": statistics["player_pass_tds"]
                + statistics["player_rush_tds"]
                + statistics["player_reception_tds"],
            }
        )
        statistics["player_tds_over"] = statistics["player_rush_reception_tds"]
        statistics["player_anytime_td"] = statistics["player_rush_reception_tds"]
        semantic = {
            "provider": "nflverse",
            "nflverse_game_id": str(source["game_id"]),
            "nflverse_player_id": str(source["player_id"]),
            "season": int(game["season"]),
            "week": int(game["week"]),
            "team": str(source["team"]),
            "statistics": statistics,
        }
        observation = {
            **semantic,
            "observed_at": observed_at,
            "refresh_role": str(report["job"]["role"]),
            "report_path": str(report_path.resolve()),
            "report_sha256": report_sha256,
            "player_stat_asset_sha256": asset_sha256,
            "source_url": source_url,
        }
        rows.append(
            {
                **observation,
                "observation_sha256": _sha256(semantic),
            }
        )
    return tuple(rows)


def grade_nfl_player_prop(
    *,
    market_key: str,
    selection_key: str,
    line: float,
    observation: dict[str, Any],
) -> tuple[str, float]:
    """Grade a supported over/under player prop from a verified outcome row."""

    supported = set(NFL_PLAYER_PROP_STAT_COLUMNS) | set(NFL_DERIVED_PLAYER_PROP_MARKETS)
    if market_key not in supported:
        raise NFLPaperSettlementContractError(
            f"unsupported NFL player-stat grading market: {market_key}"
        )
    if selection_key not in {"over", "under"}:
        raise NFLPaperSettlementContractError("player prop selection must be over or under")
    if isinstance(line, bool) or not isinstance(line, (int, float)) or not math.isfinite(line):
        raise NFLPaperSettlementContractError("player prop line must be finite")
    statistics = observation.get("statistics")
    if not isinstance(statistics, dict) or market_key not in statistics:
        raise NFLPaperSettlementContractError("player-stat observation is missing the market")
    actual = _required_stat(statistics[market_key], market_key)
    if math.isclose(actual, float(line), abs_tol=1e-12):
        return "push", actual
    over_won = actual > float(line)
    won = over_won if selection_key == "over" else not over_won
    return ("win" if won else "loss"), actual


def _load_refresh_report(
    path: Path,
    *,
    policy: NFLPaperSettlementPolicy,
) -> tuple[dict[str, Any], str]:
    try:
        raw = path.read_bytes()
        report = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        raise NFLPaperSettlementContractError(
            f"cannot read NFLVerse refresh report: {path}"
        ) from exc
    if not isinstance(report, dict):
        raise NFLPaperSettlementContractError("NFLVerse refresh report must be an object")
    job = report.get("job")
    if (
        report.get("schema_version") != 1
        or report.get("refresh_version") != policy.refresh_version
        or not isinstance(job, dict)
        or job.get("role") not in policy.accepted_refresh_roles
        or report.get("stakes_enabled") is not False
        or float(report.get("stake_units") or 0) != 0
        or int(report.get("sportsbook_provider_requests_made") or 0) != 0
        or int(report.get("paid_credits_used") or 0) != 0
    ):
        raise NFLPaperSettlementContractError("NFLVerse refresh report contract drifted")
    downloads = report.get("downloads")
    if not isinstance(downloads, list) or not downloads:
        raise NFLPaperSettlementContractError("NFLVerse refresh report lacks downloads")
    return report, hashlib.sha256(raw).hexdigest()


def _download_record(report: dict[str, Any], dataset: str) -> dict[str, Any]:
    matches = [
        value
        for value in report["downloads"]
        if isinstance(value, dict) and value.get("dataset") == dataset
    ]
    if len(matches) != 1:
        raise NFLPaperSettlementContractError(
            f"NFLVerse refresh report requires one {dataset} download"
        )
    return matches[0]


def _resolve_download_path(report_path: Path, download: dict[str, Any]) -> Path:
    output_root = next(
        (parent.parent for parent in report_path.parents if parent.name == "current_season"),
        None,
    )
    candidates: list[Path] = []
    if output_root is not None:
        for field in ("immutable_relative_path", "local_relative_path"):
            value = str(download.get(field) or "").strip()
            if value:
                relative = Path(value)
                if relative.is_absolute() or ".." in relative.parts:
                    raise NFLPaperSettlementContractError(
                        f"NFLVerse {field} is not a safe relative path"
                    )
                candidates.append(output_root / relative)
    for field in ("immutable_path", "local_path"):
        value = str(download.get(field) or "").strip()
        if value:
            candidates.append(Path(value))
    if output_root is not None:
        dataset = str(download.get("dataset") or "")
        local_name = Path(str(download.get("local_path") or "")).name
        season = download.get("season")
        if dataset and local_name:
            reconstructed = output_root / dataset
            if season is not None:
                reconstructed /= str(season)
            candidates.append(reconstructed / local_name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0] if candidates else Path("")


def _moneyline_outcome_from_game(
    game: dict[str, Any],
    *,
    report_path: Path,
    report_sha256: str,
    refresh_role: str,
    schedule_asset_sha256: str,
    pbp_asset_sha256: str,
    observed_at: datetime,
    source_url: str,
    policy: NFLPaperSettlementPolicy,
) -> NFLPaperOfficialOutcome | None:
    feed_complete = game.get("feed_complete")
    pbp = game.get("pbp")
    checks = pbp.get("checks") if isinstance(pbp, dict) else None
    if not isinstance(feed_complete, dict) or not isinstance(checks, dict):
        raise NFLPaperSettlementContractError("NFLVerse game completeness evidence is invalid")
    if policy.require_pbp_complete and not bool(feed_complete.get("pbp")):
        return None
    if not bool(checks.get("final_score_matches_schedule")) or not bool(
        checks.get("final_clock_present")
    ):
        return None
    try:
        game_id = str(game["game_id"])
        season = int(game["season"])
        week = int(game["week"])
        kickoff = _aware(game["kickoff"], "game kickoff")
        home_team = str(game["home_team"])
        away_team = str(game["away_team"])
        home_score = _score(game["home_score"], "home_score")
        away_score = _score(game["away_score"], "away_score")
    except (KeyError, TypeError, ValueError) as exc:
        raise NFLPaperSettlementContractError(
            "NFLVerse game outcome fields are invalid"
        ) from exc
    if observed_at < kickoff:
        raise NFLPaperSettlementContractError(
            "NFLVerse official result observation predates kickoff"
        )
    if not game_id or not home_team or not away_team or home_team == away_team:
        raise NFLPaperSettlementContractError("NFLVerse game identity is invalid")
    semantic = {
        "provider": "nflverse",
        "nflverse_game_id": game_id,
        "season": season,
        "week": week,
        "kickoff": kickoff,
        "status": "final",
        "home_team": home_team,
        "away_team": away_team,
        "home_score": home_score,
        "away_score": away_score,
    }
    observation_sha256 = _sha256(semantic)
    raw = {
        **semantic,
        "source_url": source_url,
        "schedule_asset_sha256": schedule_asset_sha256,
        "pbp_asset_sha256": pbp_asset_sha256,
        "report_path": str(report_path),
        "report_sha256": report_sha256,
        "refresh_role": refresh_role,
        "feed_complete": {
            str(key): bool(value) for key, value in sorted(feed_complete.items())
        },
        "pbp_checks": {str(key): bool(value) for key, value in sorted(checks.items())},
    }
    return NFLPaperOfficialOutcome(
        nflverse_game_id=game_id,
        season=season,
        week=week,
        kickoff=kickoff,
        home_team=home_team,
        away_team=away_team,
        home_score=home_score,
        away_score=away_score,
        status="final",
        observed_at=observed_at,
        source=f"nflverse:schedules:{schedule_asset_sha256}",
        observation_sha256=observation_sha256,
        report_path=str(report_path),
        report_sha256=report_sha256,
        refresh_role=refresh_role,
        schedule_asset_sha256=schedule_asset_sha256,
        pbp_asset_sha256=pbp_asset_sha256,
        feed_complete={str(key): bool(value) for key, value in feed_complete.items()},
        raw=raw,
    )


def _validate_settlement_context(
    *,
    run: dict[str, Any],
    event: dict[str, Any],
    outcome: NFLPaperOfficialOutcome,
    policy: NFLPaperSettlementPolicy,
    settled_at: datetime,
) -> dict[str, Any]:
    manifest = run.get("run_manifest")
    if not isinstance(manifest, dict):
        raise NFLPaperSettlementContractError("paper run manifest is invalid")
    required_event = {
        "id",
        "provider",
        "provider_event_id",
        "scheduled_start",
        "home_participant_key",
        "away_participant_key",
    }
    missing = sorted(required_event - event.keys())
    if missing:
        raise NFLPaperSettlementContractError(
            "canonical event missing settlement fields: " + ", ".join(missing)
        )
    kickoff = _aware(event["scheduled_start"], "event scheduled_start")
    expected_observation_sha256 = _sha256(
        {
            "provider": "nflverse",
            "nflverse_game_id": outcome.nflverse_game_id,
            "season": outcome.season,
            "week": outcome.week,
            "kickoff": outcome.kickoff,
            "status": outcome.status,
            "home_team": outcome.home_team,
            "away_team": outcome.away_team,
            "home_score": outcome.home_score,
            "away_score": outcome.away_score,
        }
    )
    if (
        run.get("policy_version") != policy.decision_policy_version
        or run.get("operating_mode") != NFL_PAPER_SETTLEMENT_OPERATING_MODE
        or run.get("cash_stakes_enabled") is not False
        or run.get("order_submission_enabled") is not False
        or event.get("provider") != "nflverse"
        or str(event.get("provider_event_id")) != outcome.nflverse_game_id
        or str(manifest.get("nflverse_game_id")) != outcome.nflverse_game_id
        or str(manifest.get("canonical_event_id")) != str(event.get("id"))
        or kickoff != outcome.kickoff
        or outcome.observation_sha256 != expected_observation_sha256
        or outcome.status not in {"final", "void"}
        or outcome.refresh_role not in policy.accepted_refresh_roles
        or outcome.source
        != f"nflverse:schedules:{outcome.schedule_asset_sha256}"
        or not _SHA256.fullmatch(outcome.schedule_asset_sha256)
        or not _SHA256.fullmatch(outcome.pbp_asset_sha256)
        or not _SHA256.fullmatch(outcome.report_sha256)
        or outcome.observed_at < kickoff
        or (outcome.status == "final" and not outcome.feed_complete.get("pbp"))
        or settled_at < kickoff
        or settled_at < outcome.observed_at
    ):
        raise NFLPaperSettlementContractError(
            "paper run, canonical event, and official outcome do not match"
        )
    home_key = str(event["home_participant_key"])
    away_key = str(event["away_participant_key"])
    if (
        home_key != f"nfl:team:{outcome.home_team}"
        or away_key != f"nfl:team:{outcome.away_team}"
    ):
        raise NFLPaperSettlementContractError(
            "official result teams do not match the canonical event"
        )
    return {
        "kickoff": kickoff,
        "home_participant_key": home_key,
        "away_participant_key": away_key,
    }


def _validate_settlement_decision(
    decision: dict[str, Any],
    *,
    run: dict[str, Any],
    event: dict[str, Any],
    policy: NFLPaperSettlementPolicy,
) -> None:
    if (
        decision.get("run_key") != run.get("run_key")
        or str(decision.get("canonical_event_id")) != str(event.get("id"))
        or decision.get("market_family") != policy.market_family
        or decision.get("market_key") != policy.market_key
        or decision.get("period_key") != policy.period_key
        or decision.get("participant_key") is not None
        or decision.get("line") is not None
        or decision.get("decision") not in {"PAPER_BET", "PASS", "UNAVAILABLE"}
        or decision.get("operating_mode") != NFL_PAPER_SETTLEMENT_OPERATING_MODE
        or decision.get("paper_only") is not True
        or decision.get("order_submission_enabled") is not False
        or float(decision.get("cash_stake_usd") or 0) != 0
        or not _SHA256.fullmatch(str(decision.get("decision_sha256") or ""))
    ):
        raise NFLPaperSettlementContractError(
            "paper decision is outside the frozen moneyline settlement policy"
        )


def _prediction_side(prediction: dict[str, Any]) -> str:
    payload = prediction.get("prediction")
    side = payload.get("side") if isinstance(payload, dict) else None
    if side not in {"home", "away"}:
        raise NFLPaperSettlementContractError("paper prediction side is invalid")
    return str(side)


def _select_closing_quote(
    *,
    decision: dict[str, Any],
    candidates: list[dict[str, Any]],
    kickoff: datetime,
    policy: NFLPaperSettlementPolicy,
) -> dict[str, Any] | None:
    valid: list[dict[str, Any]] = []
    expected_requested = kickoff - timedelta(seconds=policy.close_offset_seconds)
    for candidate in candidates:
        try:
            observed = _aware(candidate.get("observed_at"), "close observed_at")
            requested = _aware(
                candidate.get("requested_snapshot_at"), "close requested_snapshot_at"
            )
            fetched = _aware(candidate.get("fetched_at"), "close fetched_at")
            raw_payload_fetched = _aware(
                candidate.get("raw_payload_fetched_at"),
                "close raw_payload_fetched_at",
            )
            probability = _required_probability(candidate.get("best_ask"), "close best_ask")
        except NFLPaperSettlementContractError:
            continue
        if (
            str(candidate.get("decision_key")) != str(decision.get("decision_key"))
            or str(candidate.get("canonical_event_id"))
            != str(decision.get("canonical_event_id"))
            or candidate.get("sport_key") != "nfl"
            or candidate.get("snapshot_role") != policy.close_snapshot_role
            or requested != expected_requested
            or observed > fetched
            or observed >= kickoff
            or fetched >= kickoff
            or raw_payload_fetched >= kickoff
            or candidate.get("market_id") != candidate.get("entry_market_id")
            or candidate.get("side_id") != candidate.get("entry_side_id")
            or not _SHA256.fullmatch(str(candidate.get("snapshot_sha256") or ""))
            or not 0 < probability < 1
        ):
            continue
        valid.append(candidate)
    valid.sort(
        key=lambda row: (
            _aware(row["fetched_at"], "close fetched_at"),
            _aware(row["observed_at"], "close observed_at"),
            int(row["id"]),
        )
    )
    return valid[0] if valid else None


def _moneyline_result(
    *,
    decision: dict[str, Any],
    side: str,
    outcome: NFLPaperOfficialOutcome,
) -> tuple[str, float | None]:
    if decision["decision"] == "UNAVAILABLE":
        return "unavailable", None
    if outcome.status == "void":
        return "void", None
    if outcome.home_score is None or outcome.away_score is None:
        raise NFLPaperSettlementContractError("final NFL outcome has no score")
    if outcome.home_score == outcome.away_score:
        return "tie", 0.5
    home_won = outcome.home_score > outcome.away_score
    selected_won = home_won if side == "home" else not home_won
    return ("win", 1.0) if selected_won else ("loss", 0.0)


def _paper_profits(
    *,
    decision: dict[str, Any],
    result: str,
    outcome_value: float | None,
) -> tuple[float, float]:
    if decision["decision"] != "PAPER_BET" or result in {
        "push",
        "void",
        "unavailable",
    }:
        return 0.0, 0.0
    if outcome_value is None:
        raise NFLPaperSettlementContractError("scored settlement has no payout value")
    raw = decision.get("raw")
    if not isinstance(raw, dict):
        raise NFLPaperSettlementContractError("paper decision entry economics are missing")
    effective = _required_probability(
        raw.get("effective_entry_probability"), "effective entry probability"
    )
    fee = _required_nonnegative(raw.get("fee_per_contract"), "fee per contract")
    cost = effective + fee
    if not 0 < cost < 1:
        raise NFLPaperSettlementContractError("paper contract cost is invalid")

    def profit(stake: object, label: str) -> float:
        units = _required_nonnegative(stake, label)
        return round(units * ((float(outcome_value) / cost) - 1.0), 8)

    return (
        profit(decision.get("flat_stake_units"), "flat stake"),
        profit(decision.get("policy_stake_units"), "policy stake"),
    )


def _closing_fields(
    *,
    decision: dict[str, Any],
    close: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if close is None:
        return (
            {
                "closing_sports_market_quote_id": None,
                "closing_polymarket_price_snapshot_id": None,
                "closing_probability": None,
                "closing_american_odds": None,
                "clv_probability": None,
            },
            {
                "status": "unavailable",
                "selection": "earliest_structurally_valid_exact_close_quote",
            },
        )
    closing = _required_probability(close["best_ask"], "closing probability")
    entry = _required_probability(decision.get("entry_probability"), "entry probability")
    clv = round(closing - entry, 8)
    return (
        {
            "closing_sports_market_quote_id": None,
            "closing_polymarket_price_snapshot_id": int(close["id"]),
            "closing_probability": closing,
            "closing_american_odds": (
                int(close["american_odds"])
                if close.get("american_odds") is not None
                else None
            ),
            "clv_probability": clv,
        },
        {
            "status": "available",
            "selection": "earliest_structurally_valid_exact_close_quote",
            "snapshot_sha256": str(close["snapshot_sha256"]),
            "market_id": str(close["market_id"]),
            "side_id": str(close["side_id"]),
            "requested_snapshot_at": close["requested_snapshot_at"],
            "observed_at": close["observed_at"],
            "fetched_at": close["fetched_at"],
            "best_bid": close.get("best_bid"),
            "best_ask": closing,
        },
    )


def _settlement_basis(settlement: dict[str, Any]) -> str | None:
    value = settlement.get("settlement_basis_sha256")
    if value is None:
        raw = settlement.get("raw")
        value = raw.get("settlement_basis_sha256") if isinstance(raw, dict) else None
    return str(value) if value is not None else None


def _validate_evaluation_decision(
    decision: dict[str, Any], *, policy: NFLPaperSettlementPolicy
) -> None:
    if (
        decision.get("market_family") != policy.market_family
        or decision.get("market_key") != policy.market_key
        or decision.get("period_key") != policy.period_key
        or decision.get("decision") not in {"PAPER_BET", "PASS", "UNAVAILABLE"}
        or decision.get("operating_mode") != NFL_PAPER_SETTLEMENT_OPERATING_MODE
        or decision.get("paper_only") is not True
        or decision.get("order_submission_enabled") is not False
        or float(decision.get("cash_stake_usd") or 0) != 0
    ):
        raise NFLPaperSettlementContractError(
            "evaluation decision is outside the frozen paper policy"
        )


def _fair_probability(decision: dict[str, Any]) -> float | None:
    if decision.get("decision") == "UNAVAILABLE":
        return None
    raw = decision.get("raw")
    value = raw.get("venue_fair_probability") if isinstance(raw, dict) else None
    if value is None:
        model = _optional_finite(decision.get("model_probability"))
        return model
    return _required_probability(value, "venue fair probability", inclusive=True)


def _evaluation_slice(
    rows: list[dict[str, Any]], *, policy: NFLPaperSettlementPolicy
) -> dict[str, Any]:
    decision_counts = {name: 0 for name in ("PAPER_BET", "PASS", "UNAVAILABLE")}
    result_counts = {name: 0 for name in sorted(_TERMINAL_RESULTS)}
    for row in rows:
        decision_counts[row["decision"]] += 1
        if row["result"] is not None:
            result_counts[row["result"]] += 1
    reason_counts: dict[str, int] = {}
    for row in rows:
        for reason in row["reasons"]:
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
    scored = [
        row
        for row in rows
        if row["scored"]
        and row["fair_probability"] is not None
        and row["outcome_value"] is not None
    ]
    brier = None
    log_loss = None
    if scored:
        brier = sum(
            (float(row["fair_probability"]) - float(row["outcome_value"])) ** 2
            for row in scored
        ) / len(scored)
        epsilon = policy.log_loss_epsilon
        log_loss = -sum(
            float(row["outcome_value"])
            * math.log(min(1 - epsilon, max(epsilon, float(row["fair_probability"]))))
            + (1 - float(row["outcome_value"]))
            * math.log(
                min(1 - epsilon, max(epsilon, 1 - float(row["fair_probability"])))
            )
            for row in scored
        ) / len(scored)
    priced = [row for row in rows if row["decision"] in {"PAPER_BET", "PASS"}]
    clv = [float(row["clv_probability"]) for row in priced if row["clv_probability"] is not None]
    bets = [row for row in rows if row["decision"] == "PAPER_BET" and row["settled"]]
    flat_staked = sum(float(row["flat_stake_units"]) for row in bets)
    policy_staked = sum(float(row["policy_stake_units"]) for row in bets)
    flat_profit = sum(float(row["flat_profit_units"]) for row in bets)
    policy_profit = sum(float(row["policy_profit_units"]) for row in bets)
    ordered = sorted(
        bets,
        key=lambda row: (
            str(row.get("kickoff") or ""),
            str(row["decision_key"]),
        ),
    )
    return {
        "planned_observations": len(rows),
        "decision_counts": decision_counts,
        "reason_counts": dict(sorted(reason_counts.items())),
        "result_counts": result_counts,
        "settled_observations": sum(row["settled"] for row in rows),
        "settlement_coverage": (
            sum(row["settled"] for row in rows) / len(rows) if rows else 0.0
        ),
        "priced_observations": len(priced),
        "priced_availability": len(priced) / len(rows) if rows else 0.0,
        "explicit_unavailable": decision_counts["UNAVAILABLE"],
        "captured_or_explicitly_unavailable": (
            sum(decision_counts.values()) / len(rows) if rows else 0.0
        ),
        "scored_predictions": len(scored),
        "contract_brier": round(brier, 10) if brier is not None else None,
        "contract_log_loss": round(log_loss, 10) if log_loss is not None else None,
        "closing_line": {
            "eligible_observations": len(priced),
            "captured_observations": len(clv),
            "coverage": len(clv) / len(priced) if priced else 0.0,
            "mean_clv_probability": round(sum(clv) / len(clv), 10) if clv else None,
            "median_clv_probability": _median(clv),
            "positive_clv_rate": (
                sum(value > 0 for value in clv) / len(clv) if clv else None
            ),
        },
        "flat_returns": {
            "bets": len(bets),
            "staked_units": round(flat_staked, 8),
            "profit_units": round(flat_profit, 8),
            "roi": round(flat_profit / flat_staked, 10) if flat_staked else None,
            "maximum_drawdown_units": _maximum_drawdown(
                [float(row["flat_profit_units"]) for row in ordered]
            ),
        },
        "policy_returns": {
            "bets": len(bets),
            "staked_units": round(policy_staked, 8),
            "profit_units": round(policy_profit, 8),
            "roi": round(policy_profit / policy_staked, 10) if policy_staked else None,
            "maximum_drawdown_units": _maximum_drawdown(
                [float(row["policy_profit_units"]) for row in ordered]
            ),
        },
    }


def _calibration_bins(
    rows: list[dict[str, Any]], *, policy: NFLPaperSettlementPolicy
) -> list[dict[str, Any]]:
    scored = [
        row
        for row in rows
        if row["scored"]
        and row["fair_probability"] is not None
        and row["outcome_value"] is not None
    ]
    bins: list[dict[str, Any]] = []
    edges = policy.calibration_bin_edges
    for index, (lower, upper) in enumerate(zip(edges[:-1], edges[1:], strict=True)):
        selected = [
            row
            for row in scored
            if float(row["fair_probability"]) >= lower
            and (
                float(row["fair_probability"]) < upper
                or (index == len(edges) - 2 and float(row["fair_probability"]) <= upper)
            )
        ]
        mean_predicted = (
            sum(float(row["fair_probability"]) for row in selected) / len(selected)
            if selected
            else None
        )
        mean_actual = (
            sum(float(row["outcome_value"]) for row in selected) / len(selected)
            if selected
            else None
        )
        bins.append(
            {
                "lower": lower,
                "upper": upper,
                "upper_inclusive": index == len(edges) - 2,
                "count": len(selected),
                "mean_predicted": (
                    round(mean_predicted, 10) if mean_predicted is not None else None
                ),
                "mean_actual": round(mean_actual, 10) if mean_actual is not None else None,
                "calibration_gap": (
                    round(mean_actual - mean_predicted, 10)
                    if mean_actual is not None and mean_predicted is not None
                    else None
                ),
            }
        )
    return bins


def _maximum_drawdown(profits: list[float]) -> float:
    cumulative = 0.0
    peak = 0.0
    maximum = 0.0
    for profit in profits:
        cumulative += profit
        peak = max(peak, cumulative)
        maximum = max(maximum, peak - cumulative)
    return round(maximum, 8)


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    midpoint = len(ordered) // 2
    if len(ordered) % 2:
        return round(ordered[midpoint], 10)
    return round((ordered[midpoint - 1] + ordered[midpoint]) / 2, 10)


def _score(value: object, label: str) -> int:
    if isinstance(value, bool):
        raise NFLPaperSettlementContractError(f"{label} must be a nonnegative integer")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0 or not numeric.is_integer():
        raise NFLPaperSettlementContractError(f"{label} must be a nonnegative integer")
    return int(numeric)


def _required_stat(value: object, label: str) -> float:
    if isinstance(value, bool):
        raise NFLPaperSettlementContractError(f"{label} must be a finite statistic")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise NFLPaperSettlementContractError(
            f"{label} must be a finite statistic"
        ) from exc
    if not math.isfinite(result):
        raise NFLPaperSettlementContractError(f"{label} must be a finite statistic")
    return result


def _player_stat_value(value: object, label: str) -> float:
    if pd.isna(value):
        return 0.0
    return _required_stat(value, label)


def _required_probability(
    value: object, label: str, *, inclusive: bool = False
) -> float:
    result = _required_stat(value, label)
    valid = 0 <= result <= 1 if inclusive else 0 < result < 1
    if not valid:
        raise NFLPaperSettlementContractError(f"{label} must be a valid probability")
    return result


def _required_nonnegative(value: object, label: str) -> float:
    result = _required_stat(value, label)
    if result < 0:
        raise NFLPaperSettlementContractError(f"{label} must be nonnegative")
    return result


def _optional_finite(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _aware(value: object, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise NFLPaperSettlementContractError(
                f"{label} must be a timezone-aware timestamp"
            ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise NFLPaperSettlementContractError(
            f"{label} must be a timezone-aware timestamp"
        )
    return parsed.astimezone(timezone.utc)


def _sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            default=_json_default,
        ).encode()
    ).hexdigest()


def _json_default(value: object) -> str:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    raise TypeError(f"cannot serialize {type(value).__name__}")
