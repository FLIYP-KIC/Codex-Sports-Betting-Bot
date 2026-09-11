from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from nfl_betting_bot.coupled_simulation import (
    NFL_COUPLED_OPERATING_MODE,
    NFL_COUPLED_SIMULATION_VERSION,
    coupled_frame_sha256,
    coupled_json_sha256,
)
from sports_betting_core.pricing import (
    ev_percent_with_push,
    fair_american_from_probability,
    no_vig_probabilities,
)


NFL_KICKING_PROP_VERSION = "nfl-kicking-props-v0.1.0"
NFL_KICKING_PROP_OPERATING_MODE = "zero_stake_shadow"
NFL_KICKING_PROP_EVIDENCE_KINDS = (
    "synthetic_fixture",
    "real_nflverse_unqualified",
    "real_timestamp_matched",
)
NFL_KICKING_PROP_MARKETS = {
    "player_field_goals": "field_goals_made",
    "player_kicking_points": "kicking_points",
    "player_pats": "extra_points_made",
}

_FIXED_ROLE_OFFSETS = {
    "t72": pd.Timedelta(hours=72),
    "t24": pd.Timedelta(hours=24),
    "t90": pd.Timedelta(minutes=90),
    "t30": pd.Timedelta(minutes=30),
    "t5": pd.Timedelta(minutes=5),
}
_DRAW_COLUMNS = {
    "canonical_event_id",
    "nflverse_game_id",
    "canonical_player_id",
    "nflverse_player_id",
    "season",
    "week",
    "simulation_id",
    "team",
    "opponent",
    "position",
    "simulated_active",
    "cutoff_role",
    "as_of",
    "environment_evidence_kind",
    "phase4_model_card_sha256",
    "operating_mode",
    "stake_units",
    *NFL_KICKING_PROP_MARKETS.values(),
}
_OUTCOME_COLUMNS = {
    "canonical_event_id",
    "canonical_player_id",
    "nflverse_player_id",
    "season",
    "week",
    "team",
    "canonical_event_start",
    *NFL_KICKING_PROP_MARKETS.values(),
}
_QUOTE_COLUMNS = {
    "sport_key",
    "canonical_event_id",
    "provider",
    "provider_event_id",
    "provider_market_key",
    "bookmaker",
    "market_key",
    "period_key",
    "participant_key",
    "selection_key",
    "line",
    "american_odds",
    "snapshot_role",
    "observed_at",
    "provider_event_start",
    "provider_snapshot_at",
    "requested_snapshot_at",
    "raw_outcome_sha256",
}
_QUOTE_GROUP_COLUMNS = [
    "canonical_event_id",
    "provider",
    "provider_event_id",
    "bookmaker",
    "market_key",
    "participant_key",
    "line",
    "snapshot_role",
    "observed_at",
    "provider_event_start",
    "provider_snapshot_at",
    "requested_snapshot_at",
]
_LINE_BUCKETS = {
    "player_field_goals": (1.0, 3.0),
    "player_kicking_points": (5.0, 10.0),
    "player_pats": (1.0, 3.0),
}


class NFLKickingPropContractError(ValueError):
    """Raised when Phase 5.3 kicking-family evidence fails closed."""


@dataclass(frozen=True)
class NFLKickingPropConfig:
    minimum_outcome_rows_per_market: int = 200
    minimum_players_per_market: int = 20
    minimum_priced_quotes_per_market: int = 200
    minimum_identity_coverage: float = 0.98
    maximum_calibration_error: float = 0.08
    minimum_interval_80_coverage: float = 0.72
    maximum_interval_80_coverage: float = 0.88
    maximum_tail_calibration_error: float = 0.08
    minimum_calibration_bin_rows: int = 20

    def __post_init__(self) -> None:
        for name in (
            "minimum_outcome_rows_per_market",
            "minimum_players_per_market",
            "minimum_priced_quotes_per_market",
            "minimum_calibration_bin_rows",
        ):
            if int(getattr(self, name)) < 1:
                raise ValueError(f"{name} must be positive")
        for name in (
            "minimum_identity_coverage",
            "maximum_calibration_error",
            "minimum_interval_80_coverage",
            "maximum_interval_80_coverage",
            "maximum_tail_calibration_error",
        ):
            value = float(getattr(self, name))
            if not 0 <= value <= 1:
                raise ValueError(f"{name} must be between zero and one")
        if self.minimum_interval_80_coverage > self.maximum_interval_80_coverage:
            raise ValueError("the interval coverage bounds are reversed")


@dataclass(frozen=True)
class NFLKickingPropResult:
    prices: pd.DataFrame
    metrics: dict[str, Any]
    input_manifest: dict[str, Any]
    source_commit: str
    evidence_kind: str


@dataclass(frozen=True)
class NFLKickingPropArtifactFiles:
    output_dir: str
    files: dict[str, str]
    hashes: dict[str, str]


def run_nfl_kicking_prop_evaluation(
    player_draws: pd.DataFrame,
    market_quotes: pd.DataFrame,
    outcomes: pd.DataFrame | None,
    *,
    phase5_2_readiness_card: dict[str, Any],
    config: NFLKickingPropConfig,
    evidence_kind: str,
    source_commit: str,
) -> NFLKickingPropResult:
    """Price and score kicking props from local, immutable Phase 5.2 draws."""

    if evidence_kind not in NFL_KICKING_PROP_EVIDENCE_KINDS:
        raise NFLKickingPropContractError(
            "evidence_kind must be one of: " + ", ".join(NFL_KICKING_PROP_EVIDENCE_KINDS)
        )
    if not _is_commit(source_commit):
        raise NFLKickingPropContractError("source_commit must be a 40-character commit")
    dependency = _review_phase5_2_card(phase5_2_readiness_card)
    if evidence_kind == "real_timestamp_matched" and not dependency["dependency_qualified"]:
        raise NFLKickingPropContractError(
            "real_timestamp_matched kicking evaluation requires qualified Phase 5.2 evidence"
        )
    draws = _validate_draws(
        _with_kicking_points(player_draws, label="player draws"),
        evidence_kind=evidence_kind,
    )
    quotes = _validate_quotes(market_quotes, evidence_kind=evidence_kind)
    draw_roles = set(draws["cutoff_role"].astype(str))
    quote_roles = set(quotes["snapshot_role"].astype(str))
    if draw_roles != quote_roles:
        raise NFLKickingPropContractError(
            "player draws and kicking quotes must use one matching cutoff role"
        )
    actuals = _validate_outcomes(
        None if outcomes is None else _with_kicking_points(outcomes, label="kicking outcomes")
    )
    prices, quote_summary = _price_quotes(draws, quotes, actuals)
    market_metrics = {
        market: _market_metrics(
            market,
            draws=draws,
            prices=prices,
            outcomes=actuals,
            config=config,
        )
        for market in NFL_KICKING_PROP_MARKETS
    }
    statistical_gates_pass = all(
        values["gate_results"]["passes_all"] for values in market_metrics.values()
    )
    family_eligible = bool(
        evidence_kind == "real_timestamp_matched"
        and dependency["dependency_qualified"]
        and statistical_gates_pass
    )
    family_blockers = []
    if evidence_kind != "real_timestamp_matched":
        family_blockers.append("Kicking evidence is not real_timestamp_matched")
    if not dependency["dependency_qualified"]:
        family_blockers.append("Phase 5.2 real coupled-simulation dependency is unqualified")
    if not statistical_gates_pass:
        family_blockers.append(
            "At least one kicking market fails its independent statistical gates"
        )
    promotion_blockers = [
        *family_blockers,
        "Prospective Phase 6 kicking-prop evidence is incomplete",
        "This artifact is zero-stake research and cannot authorize wagering",
    ]
    input_manifest = {
        "schema_version": 1,
        "kicking_prop_version": NFL_KICKING_PROP_VERSION,
        "coupled_simulation_version": NFL_COUPLED_SIMULATION_VERSION,
        "config": asdict(config),
        "evidence_kind": evidence_kind,
        "player_draws_sha256": coupled_frame_sha256(draws),
        "market_quotes_sha256": coupled_frame_sha256(quotes),
        "outcomes_sha256": coupled_frame_sha256(actuals),
        "phase5_2_readiness_card_sha256": dependency["readiness_card_sha256"],
        "market_keys": list(NFL_KICKING_PROP_MARKETS),
        "sportsbook_prices_used": evidence_kind != "synthetic_fixture",
        "nflverse_schedule_lines_used_as_prices": False,
    }
    metrics: dict[str, Any] = {
        "schema_version": 1,
        "kicking_prop_version": NFL_KICKING_PROP_VERSION,
        "evidence_kind": evidence_kind,
        "operating_mode": NFL_KICKING_PROP_OPERATING_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "coverage": {
            "events": int(draws["canonical_event_id"].nunique()),
            "players": int(draws["canonical_player_id"].nunique()),
            "simulation_draws": len(draws),
            "quote_rows": len(quotes),
            "complete_quote_pairs": quote_summary["complete_quote_pairs"],
            "incomplete_quote_groups": quote_summary["incomplete_quote_groups"],
            "outcome_rows": len(actuals),
        },
        "market_metrics": market_metrics,
        "phase5_2_dependency": dependency,
        "family_readiness": {
            "kicking": {
                "eligible": family_eligible,
                "status": "eligible_for_zero_stake_prospective_review"
                if family_eligible
                else "blocked",
                "statistical_gates_pass": statistical_gates_pass,
                "blockers": family_blockers,
            },
            **{
                family: {
                    "eligible": False,
                    "status": "requires_separate_phase5_3_family_implementation",
                }
                for family in ("passing", "rushing", "receiving", "touchdown", "defensive")
            },
        },
        "promotion": {
            "eligible": False,
            "decision": "do_not_promote",
            "stake_units": 0,
            "blockers": promotion_blockers,
        },
        "input_provenance": {
            **input_manifest,
            "input_manifest_sha256": coupled_json_sha256(input_manifest),
            "prices_sha256": coupled_frame_sha256(prices),
            "provider_requests_made": 0,
            "paid_credits_used": 0,
        },
    }
    return NFLKickingPropResult(
        prices=prices,
        metrics=metrics,
        input_manifest=input_manifest,
        source_commit=source_commit,
        evidence_kind=evidence_kind,
    )


def save_nfl_kicking_prop_artifacts(
    result: NFLKickingPropResult,
    output_dir: Path,
) -> NFLKickingPropArtifactFiles:
    """Write a create-once, non-executable Phase 5.3 kicking evidence directory."""

    try:
        output_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise NFLKickingPropContractError(
            "kicking prop artifact directory already exists"
        ) from exc
    paths = {
        "kicking_prop_prices.csv": output_dir / "kicking_prop_prices.csv",
        "metrics.json": output_dir / "metrics.json",
        "input_manifest.json": output_dir / "input_manifest.json",
    }
    result.prices.to_csv(paths["kicking_prop_prices.csv"], index=False, lineterminator="\n")
    _write_json(paths["metrics.json"], result.metrics)
    _write_json(paths["input_manifest.json"], result.input_manifest)
    hashes = {name: _file_sha256(path) for name, path in paths.items()}
    provenance = {
        "schema_version": 1,
        "kicking_prop_version": NFL_KICKING_PROP_VERSION,
        "evidence_kind": result.evidence_kind,
        "source_commit": result.source_commit,
        "operating_mode": NFL_KICKING_PROP_OPERATING_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "sportsbook_prices_used": result.input_manifest["sportsbook_prices_used"],
        "nflverse_schedule_lines_used_as_prices": False,
        "serialized_model_written": False,
        "wager_placement_enabled": False,
        "phase5_2_dependency_qualified": result.metrics["phase5_2_dependency"][
            "dependency_qualified"
        ],
        "kicking_family_eligible": result.metrics["family_readiness"]["kicking"][
            "eligible"
        ],
        "files": {name: {"sha256": digest} for name, digest in sorted(hashes.items())},
    }
    provenance_path = output_dir / "provenance.json"
    _write_json(provenance_path, provenance)
    hashes["provenance.json"] = _file_sha256(provenance_path)
    return NFLKickingPropArtifactFiles(
        output_dir=str(output_dir),
        files={
            **{name: str(path) for name, path in paths.items()},
            "provenance.json": str(provenance_path),
        },
        hashes=dict(sorted(hashes.items())),
    )


def _with_kicking_points(frame: pd.DataFrame, *, label: str) -> pd.DataFrame:
    required = {"field_goals_made", "extra_points_made"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise NFLKickingPropContractError(
            f"{label} missing kicking-point components: {', '.join(missing)}"
        )
    canonical = frame.copy()
    field_goals = pd.to_numeric(canonical["field_goals_made"], errors="coerce")
    extra_points = pd.to_numeric(canonical["extra_points_made"], errors="coerce")
    for values, name in (
        (field_goals, "field_goals_made"),
        (extra_points, "extra_points_made"),
    ):
        if (
            values.isna().any()
            or not np.isfinite(values).all()
            or not (values % 1 == 0).all()
            or (values < 0).any()
        ):
            raise NFLKickingPropContractError(
                f"{label} {name} must contain nonnegative finite integers"
            )
    derived = 3 * field_goals.astype(int) + extra_points.astype(int)
    if "kicking_points" in canonical.columns:
        supplied = pd.to_numeric(canonical["kicking_points"], errors="coerce")
        if supplied.isna().any() or not (supplied == derived).all():
            raise NFLKickingPropContractError(
                f"{label} kicking_points differs from 3 * field_goals_made + extra_points_made"
            )
    canonical["kicking_points"] = derived
    return canonical


def _review_phase5_2_card(card: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise NFLKickingPropContractError("Phase 5.2 readiness card must be a JSON object")
    if card.get("simulation_version") != NFL_COUPLED_SIMULATION_VERSION:
        raise NFLKickingPropContractError("Phase 5.2 simulation version differs")
    if card.get("operating_mode") != NFL_COUPLED_OPERATING_MODE:
        raise NFLKickingPropContractError("Phase 5.2 operating mode differs")
    if card.get("stakes_enabled") is not False or float(card.get("stake_units", math.nan)) != 0:
        raise NFLKickingPropContractError("Phase 5.2 readiness card is not zero-stake")
    implementation = card.get("implementation_gate_decision")
    if not isinstance(implementation, dict) or implementation.get("passes_all") is not True:
        raise NFLKickingPropContractError("Phase 5.2 implementation gates are not accepted")
    provider = card.get("provider_usage")
    if not isinstance(provider, dict) or provider.get("paid_credits_used") != 0:
        raise NFLKickingPropContractError("Phase 5.2 provider provenance is invalid")
    phase4 = card.get("phase4_game_environment_dependency")
    real_evidence = card.get("real_timestamp_matched_evidence")
    integrity = card.get("artifact_integrity")
    dependency_qualified = bool(
        isinstance(phase4, dict)
        and phase4.get("eligible") is True
        and isinstance(real_evidence, dict)
        and real_evidence.get("status") == "accepted"
        and isinstance(integrity, dict)
        and integrity.get("verified") is True
    )
    return {
        "readiness_card_sha256": coupled_json_sha256(card),
        "implementation_gates_pass": True,
        "dependency_qualified": dependency_qualified,
        "status": "qualified_real_coupled_evidence"
        if dependency_qualified
        else "implementation_only_real_dependency_blocked",
    }


def _validate_draws(frame: pd.DataFrame, *, evidence_kind: str) -> pd.DataFrame:
    _require_columns(frame, _DRAW_COLUMNS, "player draws")
    canonical = frame[list(sorted(_DRAW_COLUMNS))].copy()
    keys = ["canonical_event_id", "simulation_id", "canonical_player_id"]
    if canonical.duplicated(keys).any():
        raise NFLKickingPropContractError("player draws have duplicate event-simulation-player rows")
    for column in ("season", "week", "simulation_id"):
        canonical[column] = _integer_series(canonical[column], column)
    for column in NFL_KICKING_PROP_MARKETS.values():
        canonical[column] = _nonnegative_integer_series(canonical[column], column)
    canonical["as_of"] = _utc_series(canonical["as_of"], "as_of")
    roles = set(canonical["cutoff_role"].astype(str))
    if len(roles) != 1 or not roles.issubset({"open", *_FIXED_ROLE_OFFSETS, "close"}):
        raise NFLKickingPropContractError("player draws must use one supported cutoff role")
    if canonical["phase4_model_card_sha256"].isna().any() or not canonical[
        "phase4_model_card_sha256"
    ].astype(str).str.fullmatch(r"[0-9a-f]{64}").all():
        raise NFLKickingPropContractError("player draw Phase 4 model-card hashes are invalid")
    if canonical["simulated_active"].isna().any() or not canonical[
        "simulated_active"
    ].map(lambda value: isinstance(value, (bool, np.bool_))).all():
        raise NFLKickingPropContractError("simulated_active must contain booleans")
    if set(canonical["operating_mode"].astype(str)) != {NFL_COUPLED_OPERATING_MODE}:
        raise NFLKickingPropContractError("player draws are not zero_stake_shadow")
    stakes = pd.to_numeric(canonical["stake_units"], errors="coerce")
    if stakes.isna().any() or not (stakes == 0).all():
        raise NFLKickingPropContractError("player draws contain nonzero stakes")
    expected_player = "nfl:player:" + canonical["nflverse_player_id"].astype(str)
    if not (canonical["canonical_player_id"].astype(str) == expected_player).all():
        raise NFLKickingPropContractError("canonical player identity is inconsistent")
    if evidence_kind == "real_timestamp_matched" and set(
        canonical["environment_evidence_kind"].astype(str)
    ) != {"real_timestamp_matched"}:
        raise NFLKickingPropContractError(
            "real_timestamp_matched kicking evaluation requires real environment draws"
        )
    invariant_columns = [
        "nflverse_game_id",
        "nflverse_player_id",
        "season",
        "week",
        "team",
        "opponent",
        "position",
        "cutoff_role",
        "as_of",
        "environment_evidence_kind",
        "phase4_model_card_sha256",
    ]
    grouped = canonical.groupby(
        ["canonical_event_id", "canonical_player_id"], sort=False
    )
    if any((group[invariant_columns].nunique(dropna=False) != 1).any() for _, group in grouped):
        raise NFLKickingPropContractError("player draw identity changes across simulations")
    for event_id, event in canonical.groupby("canonical_event_id", sort=False):
        expected_ids = sorted(event["simulation_id"].unique())
        if expected_ids != list(range(len(expected_ids))):
            raise NFLKickingPropContractError(
                f"player draws for event {event_id} have noncontiguous simulation IDs"
            )
        if any(
            sorted(group["simulation_id"].tolist()) != expected_ids
            for _, group in event.groupby("canonical_player_id", sort=False)
        ):
            raise NFLKickingPropContractError(
                f"player draws for event {event_id} have incomplete player simulations"
            )
    return canonical.sort_values(keys).reset_index(drop=True)


def _validate_quotes(frame: pd.DataFrame, *, evidence_kind: str) -> pd.DataFrame:
    _require_columns(frame, _QUOTE_COLUMNS, "market quotes")
    canonical = frame[list(sorted(_QUOTE_COLUMNS))].copy()
    if canonical.empty:
        raise NFLKickingPropContractError("at least one kicking market quote is required")
    if set(canonical["sport_key"].astype(str)) != {"nfl"}:
        raise NFLKickingPropContractError("market quotes must be NFL records")
    markets = set(canonical["market_key"].astype(str))
    if not markets.issubset(NFL_KICKING_PROP_MARKETS):
        raise NFLKickingPropContractError("market quotes include a non-kicking market")
    if not (
        canonical["provider_market_key"].astype(str) == canonical["market_key"].astype(str)
    ).all():
        raise NFLKickingPropContractError("provider and canonical kicking market keys differ")
    if set(canonical["period_key"].astype(str)) != {"full_game"}:
        raise NFLKickingPropContractError("only full-game kicking props are supported")
    if not set(canonical["selection_key"].astype(str)).issubset({"over", "under"}):
        raise NFLKickingPropContractError("kicking quotes must use over/under selections")
    if canonical["participant_key"].isna().any() or (
        canonical["participant_key"].astype(str).str.strip() == ""
    ).any():
        raise NFLKickingPropContractError("kicking quotes require canonical player identities")
    canonical["line"] = pd.to_numeric(canonical["line"], errors="coerce")
    if canonical["line"].isna().any() or not np.isfinite(canonical["line"]).all():
        raise NFLKickingPropContractError("kicking quote lines must be finite")
    canonical["american_odds"] = _integer_series(canonical["american_odds"], "american_odds")
    if (canonical["american_odds"] == 0).any():
        raise NFLKickingPropContractError("American odds cannot be zero")
    for column in (
        "observed_at",
        "provider_event_start",
        "provider_snapshot_at",
        "requested_snapshot_at",
    ):
        canonical[column] = _utc_series(canonical[column], column)
    if not (
        (canonical["observed_at"] < canonical["provider_event_start"])
        & (canonical["provider_snapshot_at"] < canonical["provider_event_start"])
        & (canonical["requested_snapshot_at"] < canonical["provider_event_start"])
        & (canonical["observed_at"] <= canonical["provider_snapshot_at"])
        & (canonical["provider_snapshot_at"] <= canonical["requested_snapshot_at"])
    ).all():
        raise NFLKickingPropContractError("kicking quotes violate pre-kickoff knowledge time")
    for _, row in canonical.iterrows():
        role = str(row["snapshot_role"])
        if role in _FIXED_ROLE_OFFSETS:
            expected = row["provider_event_start"] - _FIXED_ROLE_OFFSETS[role]
            if row["requested_snapshot_at"] != expected:
                raise NFLKickingPropContractError(f"kicking quote violates {role} cutoff")
        elif role not in {"open", "close"}:
            raise NFLKickingPropContractError("kicking quote has an unsupported snapshot role")
    if canonical["snapshot_role"].astype(str).nunique() != 1:
        raise NFLKickingPropContractError("kicking quotes must use one cutoff role per evaluation")
    if canonical["raw_outcome_sha256"].isna().any() or not canonical[
        "raw_outcome_sha256"
    ].astype(str).str.fullmatch(r"[0-9a-f]{64}").all():
        raise NFLKickingPropContractError("kicking quote raw hashes are invalid")
    if canonical["raw_outcome_sha256"].duplicated().any():
        raise NFLKickingPropContractError("kicking quote raw hashes are duplicated")
    providers = set(canonical["provider"].astype(str))
    if evidence_kind == "synthetic_fixture":
        if providers != {"synthetic_fixture"}:
            raise NFLKickingPropContractError("synthetic evidence requires synthetic quote provenance")
    elif providers != {"the_odds_api"}:
        raise NFLKickingPropContractError("real kicking quotes must come from The Odds API records")
    return canonical.sort_values(_QUOTE_GROUP_COLUMNS + ["selection_key"]).reset_index(drop=True)


def _validate_outcomes(frame: pd.DataFrame | None) -> pd.DataFrame:
    if frame is None or (frame.empty and not len(frame.columns)):
        return pd.DataFrame(columns=sorted(_OUTCOME_COLUMNS))
    _require_columns(frame, _OUTCOME_COLUMNS, "kicking outcomes")
    canonical = frame[list(sorted(_OUTCOME_COLUMNS))].copy()
    keys = ["canonical_event_id", "canonical_player_id"]
    if canonical.duplicated(keys).any():
        raise NFLKickingPropContractError("kicking outcomes have duplicate event-player rows")
    for column in ("season", "week"):
        canonical[column] = _integer_series(canonical[column], column)
    for column in NFL_KICKING_PROP_MARKETS.values():
        canonical[column] = _nonnegative_integer_series(canonical[column], column)
    canonical["canonical_event_start"] = _utc_series(
        canonical["canonical_event_start"], "canonical_event_start"
    )
    expected_player = "nfl:player:" + canonical["nflverse_player_id"].astype(str)
    if not (canonical["canonical_player_id"].astype(str) == expected_player).all():
        raise NFLKickingPropContractError("kicking outcome player identity is inconsistent")
    return canonical.sort_values(keys).reset_index(drop=True)


def _price_quotes(
    draws: pd.DataFrame,
    quotes: pd.DataFrame,
    outcomes: pd.DataFrame,
) -> tuple[pd.DataFrame, dict[str, int]]:
    draw_groups = {
        key: group
        for key, group in draws.groupby(
            ["canonical_event_id", "canonical_player_id", "cutoff_role"], sort=True
        )
    }
    outcome_index = outcomes.set_index(["canonical_event_id", "canonical_player_id"])
    rows: list[dict[str, Any]] = []
    incomplete = 0
    for key, group in quotes.groupby(_QUOTE_GROUP_COLUMNS, sort=True, dropna=False):
        selections = {
            str(row["selection_key"]): row
            for _, row in group.iterrows()
        }
        identity = dict(zip(_QUOTE_GROUP_COLUMNS, key, strict=True))
        if len(group) != 2 or set(selections) != {"over", "under"}:
            incomplete += 1
            rows.append(_unavailable_price(identity, "incomplete_two_way_quote"))
            continue
        event_id = str(identity["canonical_event_id"])
        player_id = str(identity["participant_key"])
        role = str(identity["snapshot_role"])
        samples_group = draw_groups.get((event_id, player_id, role))
        if samples_group is None:
            rows.append(_unavailable_price(identity, "missing_player_draws"))
            continue
        if not (samples_group["as_of"] < identity["provider_event_start"]).all():
            raise NFLKickingPropContractError("player draws contain post-kickoff knowledge")
        market = str(identity["market_key"])
        statistic = NFL_KICKING_PROP_MARKETS[market]
        samples = samples_group[statistic].to_numpy(float)
        line = float(identity["line"])
        over_probability = float(np.mean(samples > line))
        under_probability = float(np.mean(samples < line))
        push_probability = float(np.mean(samples == line))
        action_probability = 1.0 - push_probability
        conditional_over = (
            over_probability / action_probability if action_probability > 0 else None
        )
        conditional_under = (
            under_probability / action_probability if action_probability > 0 else None
        )
        over_quote = selections["over"]
        under_quote = selections["under"]
        no_vig_over, no_vig_under = no_vig_probabilities(
            (int(over_quote["american_odds"]), int(under_quote["american_odds"]))
        )
        actual = None
        result = None
        outcome_key = (event_id, player_id)
        if outcome_key in outcome_index.index:
            selected = outcome_index.loc[outcome_key]
            if isinstance(selected, pd.DataFrame):
                raise NFLKickingPropContractError("kicking outcome identity is ambiguous")
            if selected["canonical_event_start"] != identity["provider_event_start"]:
                raise NFLKickingPropContractError(
                    "kicking outcome kickoff differs from the stored quote"
                )
            actual = float(selected[statistic])
            result = "over" if actual > line else "under" if actual < line else "push"
        rows.append(
            {
                **identity,
                "statistic": statistic,
                "model_over_probability": over_probability,
                "model_under_probability": under_probability,
                "model_push_probability": push_probability,
                "model_over_probability_excluding_push": conditional_over,
                "model_under_probability_excluding_push": conditional_under,
                "fair_over_american_odds": _fair_american(conditional_over),
                "fair_under_american_odds": _fair_american(conditional_under),
                "book_over_american_odds": int(over_quote["american_odds"]),
                "book_under_american_odds": int(under_quote["american_odds"]),
                "market_no_vig_over_probability": no_vig_over,
                "market_no_vig_under_probability": no_vig_under,
                "model_over_edge": None
                if conditional_over is None
                else conditional_over - no_vig_over,
                "model_under_edge": None
                if conditional_under is None
                else conditional_under - no_vig_under,
                "over_ev_percent": _ev(over_probability, push_probability, over_quote),
                "under_ev_percent": _ev(under_probability, push_probability, under_quote),
                "actual": actual,
                "result": result,
                "availability_status": "priced",
                "operating_mode": NFL_KICKING_PROP_OPERATING_MODE,
                "stake_units": 0.0,
            }
        )
    columns = [
        *_QUOTE_GROUP_COLUMNS,
        "statistic",
        "model_over_probability",
        "model_under_probability",
        "model_push_probability",
        "model_over_probability_excluding_push",
        "model_under_probability_excluding_push",
        "fair_over_american_odds",
        "fair_under_american_odds",
        "book_over_american_odds",
        "book_under_american_odds",
        "market_no_vig_over_probability",
        "market_no_vig_under_probability",
        "model_over_edge",
        "model_under_edge",
        "over_ev_percent",
        "under_ev_percent",
        "actual",
        "result",
        "availability_status",
        "operating_mode",
        "stake_units",
    ]
    output = pd.DataFrame(rows, columns=columns)
    if not output.empty:
        output = output.sort_values(
            ["canonical_event_id", "participant_key", "market_key", "bookmaker", "line"]
        ).reset_index(drop=True)
    return output, {
        "complete_quote_pairs": int((output["availability_status"] != "incomplete_two_way_quote").sum()),
        "incomplete_quote_groups": incomplete,
    }


def _market_metrics(
    market: str,
    *,
    draws: pd.DataFrame,
    prices: pd.DataFrame,
    outcomes: pd.DataFrame,
    config: NFLKickingPropConfig,
) -> dict[str, Any]:
    statistic = NFL_KICKING_PROP_MARKETS[market]
    draw_groups = {
        key: group
        for key, group in draws.groupby(["canonical_event_id", "canonical_player_id"], sort=True)
    }
    records: list[dict[str, float | str]] = []
    for _, outcome in outcomes.iterrows():
        key = (str(outcome["canonical_event_id"]), str(outcome["canonical_player_id"]))
        group = draw_groups.get(key)
        if group is None:
            continue
        expected_identity = {
            "nflverse_player_id": str(outcome["nflverse_player_id"]),
            "season": int(outcome["season"]),
            "week": int(outcome["week"]),
            "team": str(outcome["team"]),
        }
        for column, expected in expected_identity.items():
            values = set(group[column].map(str if isinstance(expected, str) else int))
            if values != {expected}:
                raise NFLKickingPropContractError(
                    f"kicking outcome {column} differs from player draws"
                )
        if not (group["as_of"] < outcome["canonical_event_start"]).all():
            raise NFLKickingPropContractError("player draws contain post-kickoff outcomes")
        samples = group[statistic].to_numpy(float)
        actual = float(outcome[statistic])
        q10, q50, q90 = np.quantile(samples, (0.10, 0.50, 0.90))
        records.append(
            {
                "player": str(outcome["canonical_player_id"]),
                "actual": actual,
                "mean": float(samples.mean()),
                "q10": float(q10),
                "q50": float(q50),
                "q90": float(q90),
                "crps": _empirical_crps(samples, actual),
                "pinball": float(
                    np.mean(
                        [
                            _pinball(actual, prediction, quantile)
                            for prediction, quantile in zip(
                                (q10, q50, q90), (0.10, 0.50, 0.90), strict=True
                            )
                        ]
                    )
                ),
            }
        )
    scored = pd.DataFrame(records)
    total_outcomes = len(outcomes)
    matched = len(scored)
    identity_coverage = matched / total_outcomes if total_outcomes else 0.0
    distribution = _distribution_metrics(scored)
    market_prices = prices[
        (prices["market_key"] == market)
        & (prices["availability_status"] == "priced")
    ].copy()
    calibration = _line_calibration(market, market_prices, config=config)
    gate_results = {
        "minimum_outcome_rows": matched >= config.minimum_outcome_rows_per_market,
        "minimum_players": (
            int(scored["player"].nunique()) if not scored.empty else 0
        )
        >= config.minimum_players_per_market,
        "minimum_priced_quotes": len(market_prices) >= config.minimum_priced_quotes_per_market,
        "minimum_identity_coverage": identity_coverage >= config.minimum_identity_coverage,
        "interval_80_coverage": (
            distribution["interval_80_coverage"] is not None
            and config.minimum_interval_80_coverage
            <= distribution["interval_80_coverage"]
            <= config.maximum_interval_80_coverage
        ),
        "tail_calibration": (
            distribution["maximum_tail_calibration_error"] is not None
            and distribution["maximum_tail_calibration_error"]
            <= config.maximum_tail_calibration_error
        ),
        "line_calibration": (
            calibration["ece"] is not None
            and calibration["ece"] <= config.maximum_calibration_error
        ),
        "all_line_ranges_present": calibration["all_line_ranges_present"],
    }
    gate_results["passes_all"] = all(gate_results.values())
    return {
        "statistic": statistic,
        "outcome_rows": total_outcomes,
        "matched_outcome_rows": matched,
        "players": int(scored["player"].nunique()) if not scored.empty else 0,
        "identity_coverage": identity_coverage,
        "priced_quotes": len(market_prices),
        "distribution": distribution,
        "line_calibration": calibration,
        "gate_results": gate_results,
    }


def _distribution_metrics(scored: pd.DataFrame) -> dict[str, float | None]:
    if scored.empty:
        return {
            "mae": None,
            "rmse": None,
            "crps": None,
            "pinball_mean": None,
            "interval_80_coverage": None,
            "lower_tail_rate": None,
            "upper_tail_rate": None,
            "maximum_tail_calibration_error": None,
        }
    errors = scored["mean"].to_numpy(float) - scored["actual"].to_numpy(float)
    lower_rate = float(np.mean(scored["actual"] < scored["q10"]))
    upper_rate = float(np.mean(scored["actual"] > scored["q90"]))
    return {
        "mae": float(np.mean(np.abs(errors))),
        "rmse": float(np.sqrt(np.mean(np.square(errors)))),
        "crps": float(scored["crps"].mean()),
        "pinball_mean": float(scored["pinball"].mean()),
        "interval_80_coverage": float(
            np.mean((scored["actual"] >= scored["q10"]) & (scored["actual"] <= scored["q90"]))
        ),
        "lower_tail_rate": lower_rate,
        "upper_tail_rate": upper_rate,
        "maximum_tail_calibration_error": max(abs(lower_rate - 0.10), abs(upper_rate - 0.10)),
    }


def _line_calibration(
    market: str,
    prices: pd.DataFrame,
    *,
    config: NFLKickingPropConfig,
) -> dict[str, Any]:
    scored = prices[
        prices["actual"].notna()
        & (prices["result"] != "push")
        & prices["model_over_probability_excluding_push"].notna()
    ].copy()
    if scored.empty:
        return {
            "rows": 0,
            "brier": None,
            "ece": None,
            "bins": [],
            "line_ranges": {},
            "all_line_ranges_present": False,
        }
    scored["over_result"] = (scored["result"] == "over").astype(float)
    probabilities = scored["model_over_probability_excluding_push"].to_numpy(float)
    actuals = scored["over_result"].to_numpy(float)
    bins: list[dict[str, Any]] = []
    weighted_error = 0.0
    eligible_count = 0
    for low in np.arange(0.0, 1.0, 0.1):
        high = min(1.0, low + 0.1)
        selected = (probabilities >= low) & (
            probabilities <= high if math.isclose(high, 1.0) else probabilities < high
        )
        count = int(selected.sum())
        if count == 0:
            continue
        predicted = float(probabilities[selected].mean())
        observed = float(actuals[selected].mean())
        eligible = count >= config.minimum_calibration_bin_rows
        bins.append(
            {
                "lower": float(low),
                "upper": float(high),
                "rows": count,
                "predicted": predicted,
                "observed": observed,
                "absolute_error": abs(predicted - observed),
                "eligible": eligible,
            }
        )
        if eligible:
            weighted_error += count * abs(predicted - observed)
            eligible_count += count
    low_cut, high_cut = _LINE_BUCKETS[market]
    scored["line_range"] = scored["line"].map(
        lambda value: "low" if value < low_cut else "standard" if value < high_cut else "high"
    )
    ranges = {
        name: {
            "rows": len(group),
            "predicted_over": float(group["model_over_probability_excluding_push"].mean()),
            "observed_over": float(group["over_result"].mean()),
            "absolute_error": abs(
                float(group["model_over_probability_excluding_push"].mean())
                - float(group["over_result"].mean())
            ),
        }
        for name, group in scored.groupby("line_range", sort=True)
    }
    return {
        "rows": len(scored),
        "brier": float(np.mean(np.square(probabilities - actuals))),
        "ece": weighted_error / eligible_count if eligible_count else None,
        "bins": bins,
        "line_ranges": ranges,
        "all_line_ranges_present": set(ranges) == {"low", "standard", "high"},
    }


def _unavailable_price(identity: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        **identity,
        "statistic": NFL_KICKING_PROP_MARKETS[str(identity["market_key"])],
        "availability_status": reason,
        "operating_mode": NFL_KICKING_PROP_OPERATING_MODE,
        "stake_units": 0.0,
    }


def _ev(win_probability: float, push_probability: float, quote: pd.Series) -> float | None:
    loss_probability = 1.0 - win_probability - push_probability
    if win_probability <= 0 or loss_probability <= 0:
        return None
    return ev_percent_with_push(win_probability, push_probability, int(quote["american_odds"]))


def _fair_american(probability: float | None) -> int | None:
    if probability is None or not 0 < probability < 1:
        return None
    return fair_american_from_probability(probability)


def _empirical_crps(samples: np.ndarray, actual: float) -> float:
    ordered = np.sort(np.asarray(samples, dtype=float))
    count = len(ordered)
    coefficients = 2 * np.arange(1, count + 1) - count - 1
    half_pairwise = float(np.sum(coefficients * ordered) / (count * count))
    return float(np.mean(np.abs(ordered - actual)) - half_pairwise)


def _pinball(actual: float, predicted: float, quantile: float) -> float:
    error = actual - predicted
    return max(quantile * error, (quantile - 1) * error)


def _require_columns(frame: pd.DataFrame, required: set[str], label: str) -> None:
    missing = sorted(required - set(frame.columns))
    if missing:
        raise NFLKickingPropContractError(f"{label} missing columns: {', '.join(missing)}")


def _integer_series(series: pd.Series, label: str) -> pd.Series:
    numeric = pd.to_numeric(series, errors="coerce")
    if numeric.isna().any() or not np.isfinite(numeric).all() or not (numeric % 1 == 0).all():
        raise NFLKickingPropContractError(f"{label} must contain finite integers")
    return numeric.astype(int)


def _nonnegative_integer_series(series: pd.Series, label: str) -> pd.Series:
    numeric = _integer_series(series, label)
    if (numeric < 0).any():
        raise NFLKickingPropContractError(f"{label} must be nonnegative")
    return numeric


def _utc_series(series: pd.Series, label: str) -> pd.Series:
    try:
        parsed = pd.to_datetime(series, utc=True, errors="raise")
    except (TypeError, ValueError) as exc:
        raise NFLKickingPropContractError(f"{label} must contain UTC timestamps") from exc
    if parsed.isna().any():
        raise NFLKickingPropContractError(f"{label} cannot contain missing timestamps")
    return parsed


def _is_commit(value: str) -> bool:
    return len(value) == 40 and all(character in "0123456789abcdef" for character in value)


def _write_json(path: Path, value: Any) -> None:
    import json

    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def _file_sha256(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()
