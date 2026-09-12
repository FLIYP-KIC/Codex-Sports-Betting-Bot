from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from nfl_betting_bot.coupled_simulation import coupled_frame_sha256, coupled_json_sha256
from nfl_betting_bot.defensive_coupling import (
    NFL_DEFENSIVE_COUPLING_OPERATING_MODE,
    NFL_DEFENSIVE_COUPLING_VERSION,
)
from nfl_betting_bot.defensive_labels import NFL_DEFENSIVE_MARKETS
from sports_betting_core.pricing import (
    ev_percent_with_push,
    fair_american_from_probability,
    no_vig_probabilities,
)


NFL_DEFENSIVE_PROP_VERSION = "nfl-defensive-props-v0.1.0"
NFL_DEFENSIVE_PROP_OPERATING_MODE = "zero_stake_shadow"
NFL_DEFENSIVE_PROP_EVIDENCE_KINDS = (
    "synthetic_fixture",
    "real_nflverse_unqualified",
    "real_timestamp_matched",
)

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
    "team_score",
    "opponent_score",
    "opponent_team_pass_attempts",
    "cutoff_role",
    "as_of",
    "environment_model_version",
    "environment_evidence_kind",
    "phase4_model_card_sha256",
    "defensive_plays",
    "position_group",
    "simulated_defensive_active",
    "defense_snaps",
    "operating_mode",
    "stake_units",
    *NFL_DEFENSIVE_MARKETS.values(),
}
_OUTCOME_COLUMNS = {
    "canonical_event_id",
    "canonical_player_id",
    "nflverse_player_id",
    "season",
    "week",
    "team",
    "canonical_event_start",
    *NFL_DEFENSIVE_MARKETS.values(),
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
    "player_defensive_interceptions": (0.5, 1.5),
    "player_sacks": (0.5, 1.5),
    "player_solo_tackles": (3.5, 7.5),
    "player_tackles_assists": (5.5, 10.5),
}


class NFLDefensivePropContractError(ValueError):
    """Raised when Phase 5.3 defensive-family evidence fails closed."""


@dataclass(frozen=True)
class NFLDefensivePropConfig:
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
class NFLDefensivePropResult:
    prices: pd.DataFrame
    metrics: dict[str, Any]
    input_manifest: dict[str, Any]
    source_commit: str
    evidence_kind: str


@dataclass(frozen=True)
class NFLDefensivePropArtifactFiles:
    output_dir: str
    files: dict[str, str]
    hashes: dict[str, str]


def run_nfl_defensive_prop_evaluation(
    defensive_player_draws: pd.DataFrame,
    market_quotes: pd.DataFrame,
    outcomes: pd.DataFrame | None,
    *,
    defensive_coupling_readiness_card: dict[str, Any],
    config: NFLDefensivePropConfig,
    evidence_kind: str,
    source_commit: str,
) -> NFLDefensivePropResult:
    """Price and score defensive props from local, immutable coupled draws."""

    if evidence_kind not in NFL_DEFENSIVE_PROP_EVIDENCE_KINDS:
        raise NFLDefensivePropContractError(
            "evidence_kind must be one of: "
            + ", ".join(NFL_DEFENSIVE_PROP_EVIDENCE_KINDS)
        )
    if not _is_commit(source_commit):
        raise NFLDefensivePropContractError("source_commit must be a 40-character commit")
    draws = _validate_draws(defensive_player_draws, evidence_kind=evidence_kind)
    dependency = _review_defensive_coupling_card(
        defensive_coupling_readiness_card,
        draws=draws,
    )
    if evidence_kind == "real_timestamp_matched" and not dependency["dependency_qualified"]:
        raise NFLDefensivePropContractError(
            "real_timestamp_matched defensive evaluation requires qualified defensive coupling"
        )
    quotes = _validate_quotes(market_quotes, evidence_kind=evidence_kind)
    draw_roles = set(draws["cutoff_role"].astype(str))
    quote_roles = set(quotes["snapshot_role"].astype(str))
    if draw_roles != quote_roles:
        raise NFLDefensivePropContractError(
            "defensive draws and quotes must use one matching cutoff role"
        )
    actuals = _validate_outcomes(outcomes)
    prices, quote_summary = _price_quotes(draws, quotes, actuals)
    market_metrics = {
        market: _market_metrics(
            market,
            draws=draws,
            prices=prices,
            outcomes=actuals,
            config=config,
        )
        for market in NFL_DEFENSIVE_MARKETS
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
        family_blockers.append("Defensive evidence is not real_timestamp_matched")
    if not dependency["dependency_qualified"]:
        family_blockers.append("Real defensive coupling dependency is unqualified")
    if not statistical_gates_pass:
        family_blockers.append(
            "At least one defensive market fails its independent statistical gates"
        )
    input_manifest = {
        "schema_version": 1,
        "defensive_prop_version": NFL_DEFENSIVE_PROP_VERSION,
        "defensive_coupling_version": NFL_DEFENSIVE_COUPLING_VERSION,
        "config": asdict(config),
        "evidence_kind": evidence_kind,
        "defensive_player_draws_projection_sha256": coupled_frame_sha256(draws),
        "market_quotes_sha256": coupled_frame_sha256(quotes),
        "outcomes_sha256": coupled_frame_sha256(actuals),
        "defensive_coupling_readiness_card_sha256": dependency[
            "readiness_card_sha256"
        ],
        "market_keys": list(NFL_DEFENSIVE_MARKETS),
        "sportsbook_prices_used": evidence_kind != "synthetic_fixture",
        "nflverse_schedule_lines_used_as_prices": False,
    }
    metrics: dict[str, Any] = {
        "schema_version": 1,
        "defensive_prop_version": NFL_DEFENSIVE_PROP_VERSION,
        "evidence_kind": evidence_kind,
        "operating_mode": NFL_DEFENSIVE_PROP_OPERATING_MODE,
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
        "defensive_coupling_dependency": dependency,
        "family_readiness": {
            "defensive": {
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
                    "status": "requires_separate_phase5_3_family_evidence",
                }
                for family in ("passing", "rushing", "receiving", "kicking", "touchdown")
            },
        },
        "promotion": {
            "eligible": False,
            "decision": "do_not_promote",
            "stake_units": 0,
            "blockers": [
                *family_blockers,
                "Prospective Phase 6 defensive-prop evidence is incomplete",
                "This artifact is zero-stake research and cannot authorize wagering",
            ],
        },
        "input_provenance": {
            **input_manifest,
            "input_manifest_sha256": coupled_json_sha256(input_manifest),
            "prices_sha256": coupled_frame_sha256(prices),
            "provider_requests_made": 0,
            "paid_credits_used": 0,
        },
    }
    return NFLDefensivePropResult(
        prices=prices,
        metrics=metrics,
        input_manifest=input_manifest,
        source_commit=source_commit,
        evidence_kind=evidence_kind,
    )


def save_nfl_defensive_prop_artifacts(
    result: NFLDefensivePropResult,
    output_dir: Path,
) -> NFLDefensivePropArtifactFiles:
    """Write a create-once, non-executable defensive pricing evidence directory."""

    try:
        output_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise NFLDefensivePropContractError(
            "defensive prop artifact directory already exists"
        ) from exc
    paths = {
        "defensive_prop_prices.csv": output_dir / "defensive_prop_prices.csv",
        "metrics.json": output_dir / "metrics.json",
        "input_manifest.json": output_dir / "input_manifest.json",
    }
    result.prices.to_csv(
        paths["defensive_prop_prices.csv"], index=False, lineterminator="\n"
    )
    _write_json(paths["metrics.json"], result.metrics)
    _write_json(paths["input_manifest.json"], result.input_manifest)
    hashes = {name: _file_sha256(path) for name, path in paths.items()}
    provenance = {
        "schema_version": 1,
        "defensive_prop_version": NFL_DEFENSIVE_PROP_VERSION,
        "evidence_kind": result.evidence_kind,
        "source_commit": result.source_commit,
        "operating_mode": NFL_DEFENSIVE_PROP_OPERATING_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "sportsbook_prices_used": result.input_manifest["sportsbook_prices_used"],
        "nflverse_schedule_lines_used_as_prices": False,
        "serialized_model_written": False,
        "wager_placement_enabled": False,
        "defensive_coupling_dependency_qualified": result.metrics[
            "defensive_coupling_dependency"
        ]["dependency_qualified"],
        "defensive_family_eligible": result.metrics["family_readiness"]["defensive"][
            "eligible"
        ],
        "files": {name: {"sha256": digest} for name, digest in sorted(hashes.items())},
    }
    provenance_path = output_dir / "provenance.json"
    _write_json(provenance_path, provenance)
    hashes["provenance.json"] = _file_sha256(provenance_path)
    return NFLDefensivePropArtifactFiles(
        output_dir=str(output_dir),
        files={
            **{name: str(path) for name, path in paths.items()},
            "provenance.json": str(provenance_path),
        },
        hashes=dict(sorted(hashes.items())),
    )


def defensive_prop_projection_sha256(frame: pd.DataFrame) -> str:
    """Hash the exact allowlisted defensive draw projection consumed by pricing."""

    evidence = (
        str(frame["environment_evidence_kind"].iloc[0])
        if "environment_evidence_kind" in frame and not frame.empty
        else "synthetic_fixture"
    )
    if evidence not in NFL_DEFENSIVE_PROP_EVIDENCE_KINDS:
        evidence = "real_nflverse_unqualified"
    return coupled_frame_sha256(_validate_draws(frame, evidence_kind=evidence))


def _review_defensive_coupling_card(
    card: dict[str, Any],
    *,
    draws: pd.DataFrame,
) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise NFLDefensivePropContractError(
            "defensive coupling readiness card must be a JSON object"
        )
    if card.get("coupling_version") != NFL_DEFENSIVE_COUPLING_VERSION:
        raise NFLDefensivePropContractError("defensive coupling version differs")
    if card.get("operating_mode") != NFL_DEFENSIVE_COUPLING_OPERATING_MODE:
        raise NFLDefensivePropContractError("defensive coupling operating mode differs")
    if card.get("stakes_enabled") is not False or float(card.get("stake_units", math.nan)) != 0:
        raise NFLDefensivePropContractError("defensive coupling card is not zero-stake")
    implementation = card.get("implementation_gate_decision")
    if not isinstance(implementation, dict) or implementation.get("passes_all") is not True:
        raise NFLDefensivePropContractError("defensive coupling gates are not accepted")
    phase5_3 = card.get("phase5_3_dependency")
    if (
        not isinstance(phase5_3, dict)
        or phase5_3.get("defensive_coupled_draw_input_accepted") is not True
    ):
        raise NFLDefensivePropContractError("defensive coupled draw input is not accepted")
    expected_hash = phase5_3.get("defensive_pricing_projection_sha256")
    actual_hash = coupled_frame_sha256(draws)
    if expected_hash != actual_hash:
        raise NFLDefensivePropContractError(
            "defensive draw projection differs from the readiness card"
        )
    provider = card.get("provider_usage")
    if not isinstance(provider, dict) or provider.get("paid_credits_used") != 0:
        raise NFLDefensivePropContractError("defensive coupling provider provenance is invalid")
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
        "draw_projection_sha256": actual_hash,
        "implementation_gates_pass": True,
        "dependency_qualified": dependency_qualified,
        "status": "qualified_real_defensive_coupling"
        if dependency_qualified
        else "implementation_only_real_dependency_blocked",
    }


def _validate_draws(frame: pd.DataFrame, *, evidence_kind: str) -> pd.DataFrame:
    _require_columns(frame, _DRAW_COLUMNS, "defensive player draws", require_rows=True)
    canonical = frame[list(sorted(_DRAW_COLUMNS))].copy()
    keys = ["canonical_event_id", "simulation_id", "canonical_player_id"]
    if canonical.duplicated(keys).any():
        raise NFLDefensivePropContractError(
            "defensive draws have duplicate event-simulation-player rows"
        )
    for column in (
        "season",
        "week",
        "simulation_id",
        "team_score",
        "opponent_score",
        "opponent_team_pass_attempts",
        "defensive_plays",
        "defense_snaps",
        "defensive_interceptions",
        "solo_tackles",
        "tackles_assists",
    ):
        canonical[column] = _nonnegative_integer_series(canonical[column], column)
    canonical["sacks"] = _half_increment_series(canonical["sacks"], "sacks")
    if (canonical["defense_snaps"] > canonical["defensive_plays"]).any():
        raise NFLDefensivePropContractError("defender snaps exceed defensive plays")
    if (canonical["solo_tackles"] > canonical["tackles_assists"]).any():
        raise NFLDefensivePropContractError("solo tackles exceed tackles plus assists")
    canonical["as_of"] = _utc_series(canonical["as_of"], "as_of")
    roles = set(canonical["cutoff_role"].astype(str))
    if len(roles) != 1 or not roles.issubset({"open", *_FIXED_ROLE_OFFSETS, "close"}):
        raise NFLDefensivePropContractError(
            "defensive draws must use one supported cutoff role"
        )
    if canonical["phase4_model_card_sha256"].isna().any() or not canonical[
        "phase4_model_card_sha256"
    ].astype(str).str.fullmatch(r"[0-9a-f]{64}").all():
        raise NFLDefensivePropContractError(
            "defensive draw Phase 4 model-card hashes are invalid"
        )
    if canonical["simulated_defensive_active"].isna().any() or not canonical[
        "simulated_defensive_active"
    ].map(lambda value: isinstance(value, (bool, np.bool_))).all():
        raise NFLDefensivePropContractError(
            "simulated_defensive_active must contain booleans"
        )
    inactive = ~canonical["simulated_defensive_active"]
    if (
        canonical.loc[
            inactive,
            [
                "defense_snaps",
                "defensive_interceptions",
                "sacks",
                "solo_tackles",
                "tackles_assists",
            ],
        ]
        .to_numpy(float)
        .any()
    ):
        raise NFLDefensivePropContractError("inactive defensive draws contain production")
    if set(canonical["position_group"].astype(str)) - {"DB", "DL", "LB", "OTHER"}:
        raise NFLDefensivePropContractError("defensive draws use an unsupported position group")
    if set(canonical["operating_mode"].astype(str)) != {
        NFL_DEFENSIVE_COUPLING_OPERATING_MODE
    }:
        raise NFLDefensivePropContractError("defensive draws are not zero_stake_shadow")
    stakes = pd.to_numeric(canonical["stake_units"], errors="coerce")
    if stakes.isna().any() or not (stakes == 0).all():
        raise NFLDefensivePropContractError("defensive draws contain nonzero stakes")
    expected_player = "nfl:player:" + canonical["nflverse_player_id"].astype(str)
    if not (canonical["canonical_player_id"].astype(str) == expected_player).all():
        raise NFLDefensivePropContractError("canonical defensive player identity is inconsistent")
    if evidence_kind == "real_timestamp_matched" and set(
        canonical["environment_evidence_kind"].astype(str)
    ) != {"real_timestamp_matched"}:
        raise NFLDefensivePropContractError(
            "real_timestamp_matched defensive evaluation requires real environment draws"
        )
    invariant_columns = [
        "nflverse_game_id",
        "nflverse_player_id",
        "season",
        "week",
        "team",
        "opponent",
        "position_group",
        "cutoff_role",
        "as_of",
        "environment_model_version",
        "environment_evidence_kind",
        "phase4_model_card_sha256",
    ]
    grouped = canonical.groupby(
        ["canonical_event_id", "canonical_player_id"], sort=False
    )
    if any(
        (group[invariant_columns].nunique(dropna=False) != 1).any()
        for _, group in grouped
    ):
        raise NFLDefensivePropContractError(
            "defensive player identity changes across simulations"
        )
    for event_id, event in canonical.groupby("canonical_event_id", sort=False):
        expected_ids = sorted(event["simulation_id"].unique())
        if expected_ids != list(range(len(expected_ids))):
            raise NFLDefensivePropContractError(
                f"defensive draws for event {event_id} have noncontiguous simulation IDs"
            )
        if any(
            sorted(group["simulation_id"].tolist()) != expected_ids
            for _, group in event.groupby("canonical_player_id", sort=False)
        ):
            raise NFLDefensivePropContractError(
                f"defensive draws for event {event_id} have incomplete player simulations"
            )
    return canonical.sort_values(keys).reset_index(drop=True)


def _validate_quotes(frame: pd.DataFrame, *, evidence_kind: str) -> pd.DataFrame:
    _require_columns(frame, _QUOTE_COLUMNS, "defensive market quotes", require_rows=True)
    canonical = frame[list(sorted(_QUOTE_COLUMNS))].copy()
    if set(canonical["sport_key"].astype(str)) != {"nfl"}:
        raise NFLDefensivePropContractError("defensive quotes must be NFL records")
    markets = set(canonical["market_key"].astype(str))
    if not markets.issubset(NFL_DEFENSIVE_MARKETS):
        raise NFLDefensivePropContractError("quotes include a non-defensive market")
    if not (
        canonical["provider_market_key"].astype(str)
        == canonical["market_key"].astype(str)
    ).all():
        raise NFLDefensivePropContractError(
            "provider and canonical defensive market keys differ"
        )
    if set(canonical["period_key"].astype(str)) != {"full_game"}:
        raise NFLDefensivePropContractError("only full-game defensive props are supported")
    if not set(canonical["selection_key"].astype(str)).issubset({"over", "under"}):
        raise NFLDefensivePropContractError(
            "defensive quotes must use over/under selections"
        )
    if canonical["participant_key"].isna().any() or (
        canonical["participant_key"].astype(str).str.strip() == ""
    ).any():
        raise NFLDefensivePropContractError(
            "defensive quotes require canonical player identities"
        )
    canonical["line"] = pd.to_numeric(canonical["line"], errors="coerce")
    if (
        canonical["line"].isna().any()
        or not np.isfinite(canonical["line"]).all()
        or (canonical["line"] < 0).any()
    ):
        raise NFLDefensivePropContractError(
            "defensive quote lines must be finite and nonnegative"
        )
    canonical["american_odds"] = _integer_series(
        canonical["american_odds"], "american_odds"
    )
    if (canonical["american_odds"] == 0).any():
        raise NFLDefensivePropContractError("American odds cannot be zero")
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
        raise NFLDefensivePropContractError(
            "defensive quotes violate pre-kickoff knowledge time"
        )
    for _, row in canonical.iterrows():
        role = str(row["snapshot_role"])
        if role in _FIXED_ROLE_OFFSETS:
            expected = row["provider_event_start"] - _FIXED_ROLE_OFFSETS[role]
            if row["requested_snapshot_at"] != expected:
                raise NFLDefensivePropContractError(
                    f"defensive quote violates {role} cutoff"
                )
        elif role not in {"open", "close"}:
            raise NFLDefensivePropContractError(
                "defensive quote has an unsupported snapshot role"
            )
    if canonical["snapshot_role"].astype(str).nunique() != 1:
        raise NFLDefensivePropContractError(
            "defensive quotes must use one cutoff role per evaluation"
        )
    if canonical["raw_outcome_sha256"].isna().any() or not canonical[
        "raw_outcome_sha256"
    ].astype(str).str.fullmatch(r"[0-9a-f]{64}").all():
        raise NFLDefensivePropContractError("defensive quote raw hashes are invalid")
    if canonical["raw_outcome_sha256"].duplicated().any():
        raise NFLDefensivePropContractError("defensive quote raw hashes are duplicated")
    providers = set(canonical["provider"].astype(str))
    if evidence_kind == "synthetic_fixture":
        if providers != {"synthetic_fixture"}:
            raise NFLDefensivePropContractError(
                "synthetic evidence requires synthetic quote provenance"
            )
    elif providers != {"the_odds_api"}:
        raise NFLDefensivePropContractError(
            "real defensive quotes must come from The Odds API records"
        )
    return canonical.sort_values(
        _QUOTE_GROUP_COLUMNS + ["selection_key"]
    ).reset_index(drop=True)


def _validate_outcomes(frame: pd.DataFrame | None) -> pd.DataFrame:
    if frame is None or (frame.empty and not len(frame.columns)):
        return pd.DataFrame(columns=sorted(_OUTCOME_COLUMNS))
    _require_columns(frame, _OUTCOME_COLUMNS, "defensive outcomes", require_rows=False)
    canonical = frame[list(sorted(_OUTCOME_COLUMNS))].copy()
    keys = ["canonical_event_id", "canonical_player_id"]
    if canonical.duplicated(keys).any():
        raise NFLDefensivePropContractError(
            "defensive outcomes have duplicate event-player rows"
        )
    for column in (
        "season",
        "week",
        "defensive_interceptions",
        "solo_tackles",
        "tackles_assists",
    ):
        canonical[column] = _nonnegative_integer_series(canonical[column], column)
    canonical["sacks"] = _half_increment_series(canonical["sacks"], "sacks")
    if (canonical["solo_tackles"] > canonical["tackles_assists"]).any():
        raise NFLDefensivePropContractError(
            "defensive outcome solo tackles exceed tackles plus assists"
        )
    canonical["canonical_event_start"] = _utc_series(
        canonical["canonical_event_start"], "canonical_event_start"
    )
    expected_player = "nfl:player:" + canonical["nflverse_player_id"].astype(str)
    if not (canonical["canonical_player_id"].astype(str) == expected_player).all():
        raise NFLDefensivePropContractError(
            "defensive outcome player identity is inconsistent"
        )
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
        selections = {str(row["selection_key"]): row for _, row in group.iterrows()}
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
            raise NFLDefensivePropContractError(
                "defensive draws contain post-kickoff knowledge"
            )
        market = str(identity["market_key"])
        statistic = NFL_DEFENSIVE_MARKETS[market]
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
                raise NFLDefensivePropContractError(
                    "defensive outcome identity is ambiguous"
                )
            if selected["canonical_event_start"] != identity["provider_event_start"]:
                raise NFLDefensivePropContractError(
                    "defensive outcome kickoff differs from the stored quote"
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
                "over_ev_percent": _ev(
                    over_probability, push_probability, over_quote
                ),
                "under_ev_percent": _ev(
                    under_probability, push_probability, under_quote
                ),
                "actual": actual,
                "result": result,
                "availability_status": "priced",
                "operating_mode": NFL_DEFENSIVE_PROP_OPERATING_MODE,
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
        "complete_quote_pairs": int(
            (output["availability_status"] != "incomplete_two_way_quote").sum()
        ),
        "incomplete_quote_groups": incomplete,
    }


def _market_metrics(
    market: str,
    *,
    draws: pd.DataFrame,
    prices: pd.DataFrame,
    outcomes: pd.DataFrame,
    config: NFLDefensivePropConfig,
) -> dict[str, Any]:
    statistic = NFL_DEFENSIVE_MARKETS[market]
    draw_groups = {
        key: group
        for key, group in draws.groupby(
            ["canonical_event_id", "canonical_player_id"], sort=True
        )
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
                raise NFLDefensivePropContractError(
                    f"defensive outcome {column} differs from player draws"
                )
        if not (group["as_of"] < outcome["canonical_event_start"]).all():
            raise NFLDefensivePropContractError(
                "defensive draws contain post-kickoff outcomes"
            )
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
        "minimum_priced_quotes": len(market_prices)
        >= config.minimum_priced_quotes_per_market,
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
            np.mean(
                (scored["actual"] >= scored["q10"])
                & (scored["actual"] <= scored["q90"])
            )
        ),
        "lower_tail_rate": lower_rate,
        "upper_tail_rate": upper_rate,
        "maximum_tail_calibration_error": max(
            abs(lower_rate - 0.10), abs(upper_rate - 0.10)
        ),
    }


def _line_calibration(
    market: str,
    prices: pd.DataFrame,
    *,
    config: NFLDefensivePropConfig,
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
        lambda value: "low"
        if value < low_cut
        else "standard"
        if value < high_cut
        else "high"
    )
    ranges = {
        name: {
            "rows": len(group),
            "predicted_over": float(
                group["model_over_probability_excluding_push"].mean()
            ),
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
        "statistic": NFL_DEFENSIVE_MARKETS[str(identity["market_key"])],
        "availability_status": reason,
        "operating_mode": NFL_DEFENSIVE_PROP_OPERATING_MODE,
        "stake_units": 0.0,
    }


def _ev(win_probability: float, push_probability: float, quote: pd.Series) -> float | None:
    loss_probability = 1.0 - win_probability - push_probability
    if win_probability <= 0 or loss_probability <= 0:
        return None
    return ev_percent_with_push(
        win_probability, push_probability, int(quote["american_odds"])
    )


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


def _require_columns(
    frame: pd.DataFrame,
    required: set[str],
    label: str,
    *,
    require_rows: bool,
) -> None:
    missing = sorted(required - set(frame.columns))
    if missing:
        raise NFLDefensivePropContractError(
            f"{label} missing columns: {', '.join(missing)}"
        )
    if require_rows and frame.empty:
        raise NFLDefensivePropContractError(f"{label} cannot be empty")


def _integer_series(series: pd.Series, label: str) -> pd.Series:
    numeric = pd.to_numeric(series, errors="coerce")
    if (
        numeric.isna().any()
        or not np.isfinite(numeric).all()
        or not (numeric % 1 == 0).all()
    ):
        raise NFLDefensivePropContractError(f"{label} must contain finite integers")
    return numeric.astype(int)


def _nonnegative_integer_series(series: pd.Series, label: str) -> pd.Series:
    numeric = _integer_series(series, label)
    if (numeric < 0).any():
        raise NFLDefensivePropContractError(f"{label} must be nonnegative")
    return numeric


def _half_increment_series(series: pd.Series, label: str) -> pd.Series:
    numeric = pd.to_numeric(series, errors="coerce")
    if (
        numeric.isna().any()
        or not np.isfinite(numeric).all()
        or (numeric < 0).any()
        or not np.isclose((numeric * 2) % 1, 0).all()
    ):
        raise NFLDefensivePropContractError(
            f"{label} must be finite, nonnegative, and use half-unit increments"
        )
    return numeric.astype(float)


def _utc_series(series: pd.Series, label: str) -> pd.Series:
    try:
        parsed = pd.to_datetime(series, utc=True, errors="raise")
    except (TypeError, ValueError) as exc:
        raise NFLDefensivePropContractError(
            f"{label} must contain UTC timestamps"
        ) from exc
    if parsed.isna().any():
        raise NFLDefensivePropContractError(f"{label} cannot contain missing timestamps")
    return parsed


def _is_commit(value: str) -> bool:
    return len(value) == 40 and all(character in "0123456789abcdef" for character in value)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
