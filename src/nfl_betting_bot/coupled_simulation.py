from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

from nfl_betting_bot.identity import canonical_team_key
from nfl_betting_bot.opportunity import nfl_opportunity_frame_sha256


NFL_COUPLED_SIMULATION_VERSION = "nfl-player-coupled-simulation-v0.1.0"
NFL_EFFICIENCY_MODEL_VERSION = "nfl-player-efficiency-baseline-v0.1.0"
NFL_GAME_ENVIRONMENT_VERSION = "nfl-game-distribution-v0.2.0"
NFL_COUPLED_OPERATING_MODE = "zero_stake_shadow"
NFL_COUPLED_EVIDENCE_KINDS = (
    "synthetic_fixture",
    "real_nflverse_unqualified",
    "real_timestamp_matched",
)

_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
_FIXED_ROLE_OFFSETS = {
    "t72": pd.Timedelta(hours=72),
    "t24": pd.Timedelta(hours=24),
    "t90": pd.Timedelta(minutes=90),
    "t30": pd.Timedelta(minutes=30),
    "t5": pd.Timedelta(minutes=5),
}

_PLAYER_PREDICTION_COLUMNS = {
    "canonical_event_id",
    "nflverse_game_id",
    "canonical_player_id",
    "nflverse_player_id",
    "season",
    "week",
    "team",
    "opponent",
    "position",
    "training_season_max",
    "p_active",
    "p_primary_role",
    "pred_pass_attempts_mean",
    "pred_rush_attempts_mean",
    "pred_targets_mean",
    "pred_receptions_mean",
    "pred_field_goal_attempts_mean",
    "pred_extra_point_attempts_mean",
    "operating_mode",
    "stake_units",
}
_TEAM_PREDICTION_COLUMNS = {
    "canonical_event_id",
    "nflverse_game_id",
    "season",
    "week",
    "team",
    "training_season_max",
    "pred_team_pass_attempts_mean",
    "pred_team_rush_attempts_mean",
    "pred_team_targets_mean",
    "pred_team_field_goal_attempts_mean",
    "pred_team_extra_point_attempts_mean",
    "operating_mode",
    "stake_units",
}
_ENVIRONMENT_COLUMNS = {
    "canonical_event_id",
    "nflverse_game_id",
    "season",
    "week",
    "simulation_id",
    "home_team",
    "away_team",
    "simulated_home_score",
    "simulated_away_score",
    "canonical_event_start",
    "as_of",
    "cutoff_role",
    "environment_model_version",
    "environment_evidence_kind",
    "phase4_model_card_sha256",
    "operating_mode",
    "stake_units",
}
_PLAYER_STATS_COLUMNS = {
    "player_id",
    "position",
    "recent_team",
    "opponent_team",
    "season",
    "week",
    "season_type",
    "completions",
    "attempts",
    "passing_yards",
    "passing_tds",
    "interceptions",
    "carries",
    "rushing_yards",
    "rushing_tds",
    "receptions",
    "targets",
    "receiving_yards",
    "receiving_tds",
}
_KICKING_STATS_COLUMNS = {
    "season",
    "week",
    "season_type",
    "player_id",
    "team",
    "fg_made",
    "fg_att",
    "pat_made",
    "pat_att",
}
_EFFICIENCY_COLUMNS = (
    "completion_rate",
    "passing_yards_per_attempt",
    "passing_td_rate",
    "interception_rate",
    "rushing_yards_per_attempt",
    "rushing_td_rate",
    "catch_rate",
    "receiving_yards_per_reception",
    "receiving_td_rate",
    "field_goal_rate",
    "pat_rate",
)
_PLAYER_DRAW_STATS = (
    "pass_attempts",
    "completions",
    "passing_yards",
    "passing_tds",
    "interceptions",
    "rush_attempts",
    "rushing_yards",
    "rushing_tds",
    "targets",
    "receptions",
    "receiving_yards",
    "receiving_tds",
    "field_goal_attempts",
    "field_goals_made",
    "extra_point_attempts",
    "extra_points_made",
)
_PROHIBITED_ENVIRONMENT_COLUMNS = {
    "home_margin",
    "total_points",
    "home_score",
    "away_score",
    "market_home_spread",
    "market_total",
    "label_home_win",
    "label_away_win",
    "label_tie",
}


class NFLCoupledSimulationContractError(ValueError):
    """Raised when a Phase 5.2 input or artifact fails closed."""


@dataclass(frozen=True)
class NFLEfficiencyHistory:
    frame: pd.DataFrame
    input_hashes: dict[str, str]


@dataclass(frozen=True)
class NFLCoupledSimulationConfig:
    simulation_samples: int
    minimum_position_opportunities: int = 25
    prior_opportunities: float = 40.0
    minimum_efficiency_availability: float = 0.75
    random_seed: int = 52

    def __post_init__(self) -> None:
        if self.simulation_samples < 10:
            raise ValueError("simulation_samples must be at least 10")
        if self.minimum_position_opportunities < 1:
            raise ValueError("minimum_position_opportunities must be positive")
        if self.prior_opportunities <= 0:
            raise ValueError("prior_opportunities must be positive")
        if not 0 <= self.minimum_efficiency_availability <= 1:
            raise ValueError("minimum_efficiency_availability must be between zero and one")


@dataclass(frozen=True)
class NFLCoupledSimulationResult:
    player_draws: pd.DataFrame
    team_draws: pd.DataFrame
    efficiency_predictions: pd.DataFrame
    metrics: dict[str, Any]
    input_manifest: dict[str, Any]
    source_commit: str
    evidence_kind: str


@dataclass(frozen=True)
class NFLCoupledArtifactFiles:
    output_dir: str
    files: dict[str, str]
    hashes: dict[str, str]


def build_nfl_efficiency_history(
    player_stats: pd.DataFrame,
    kicking_stats: pd.DataFrame,
) -> NFLEfficiencyHistory:
    """Normalize nflverse outcome rows used by conditional-efficiency models."""

    _require_columns(player_stats, _PLAYER_STATS_COLUMNS, "player stats")
    _require_columns(kicking_stats, _KICKING_STATS_COLUMNS, "kicking stats")
    input_hashes = {
        "player_stats": coupled_frame_sha256(player_stats),
        "kicking_stats": coupled_frame_sha256(kicking_stats),
    }
    rows: list[dict[str, Any]] = []
    for _, raw in player_stats.iterrows():
        if str(raw["season_type"]).upper() != "REG":
            continue
        position = _position(raw["position"])
        if position not in {"QB", "RB", "FB", "WR", "TE"}:
            continue
        row = _efficiency_identity(
            raw,
            team_column="recent_team",
            position=position,
        )
        for column in (
            "completions",
            "attempts",
            "passing_tds",
            "interceptions",
            "carries",
            "rushing_tds",
            "receptions",
            "targets",
            "receiving_tds",
        ):
            row[column] = _finite_nonnegative(raw[column], f"player_stats.{column}")
        for column in ("passing_yards", "rushing_yards", "receiving_yards"):
            row[column] = _finite_numeric(raw[column], f"player_stats.{column}")
        row.update({"fg_made": math.nan, "fg_att": math.nan, "pat_made": math.nan, "pat_att": math.nan})
        rows.append(row)
    for _, raw in kicking_stats.iterrows():
        if str(raw["season_type"]).upper() != "REG":
            continue
        row = _efficiency_identity(raw, team_column="team", position="K")
        for column in (
            "completions",
            "attempts",
            "passing_yards",
            "passing_tds",
            "interceptions",
            "carries",
            "rushing_yards",
            "rushing_tds",
            "receptions",
            "targets",
            "receiving_yards",
            "receiving_tds",
        ):
            row[column] = math.nan
        row["fg_att"] = _finite_nonnegative(raw["fg_att"], "kicking_stats.fg_att")
        row["pat_att"] = _finite_nonnegative(raw["pat_att"], "kicking_stats.pat_att")
        row["fg_made"] = _made_count(
            raw["fg_made"],
            attempts=row["fg_att"],
            label="kicking_stats.fg_made",
        )
        row["pat_made"] = _made_count(
            raw["pat_made"],
            attempts=row["pat_att"],
            label="kicking_stats.pat_made",
        )
        rows.append(row)
    if not rows:
        raise NFLCoupledSimulationContractError("no regular-season efficiency rows were produced")
    frame = pd.DataFrame(rows)
    keys = ["season", "week", "nflverse_player_id"]
    if frame.duplicated(keys).any():
        raise NFLCoupledSimulationContractError("efficiency history has duplicate player-week rows")
    frame = frame.sort_values([*keys, "team"]).reset_index(drop=True)
    return NFLEfficiencyHistory(frame=frame, input_hashes=input_hashes)


def run_nfl_coupled_simulation(
    player_opportunity_predictions: pd.DataFrame,
    team_volume_predictions: pd.DataFrame,
    efficiency_history: NFLEfficiencyHistory,
    game_environment_draws: pd.DataFrame,
    *,
    phase4_model_card: dict[str, Any],
    phase5_1_readiness_card: dict[str, Any],
    config: NFLCoupledSimulationConfig,
    evidence_kind: str,
    source_commit: str,
) -> NFLCoupledSimulationResult:
    """Couple opportunity and efficiency draws to immutable Phase 4 score draws."""

    if evidence_kind not in NFL_COUPLED_EVIDENCE_KINDS:
        raise NFLCoupledSimulationContractError(
            "evidence_kind must be one of: " + ", ".join(NFL_COUPLED_EVIDENCE_KINDS)
        )
    if not _COMMIT_PATTERN.fullmatch(source_commit):
        raise NFLCoupledSimulationContractError("source_commit must be a 40-character commit")
    players = _validate_player_predictions(player_opportunity_predictions)
    teams = _validate_team_predictions(team_volume_predictions)
    opportunity_review = _review_phase5_1_card(
        phase5_1_readiness_card,
        player_predictions=player_opportunity_predictions,
        team_predictions=team_volume_predictions,
        evidence_kind=evidence_kind,
    )
    card_review = _review_phase4_card(phase4_model_card, evidence_kind=evidence_kind)
    environment = _validate_environment(
        game_environment_draws,
        config=config,
        model_card_sha256=card_review["model_card_sha256"],
    )
    environment_evidence = set(environment["environment_evidence_kind"].astype(str))
    if "real_timestamp_matched" in environment_evidence and not card_review[
        "dependency_qualified"
    ]:
        raise NFLCoupledSimulationContractError(
            "real game-environment draws require an eligible Phase 4 dependency"
        )
    if evidence_kind == "real_timestamp_matched" and environment_evidence != {
        "real_timestamp_matched"
    }:
        raise NFLCoupledSimulationContractError(
            "real_timestamp_matched coupling requires real game-environment draws"
        )
    _validate_cross_input_identities(players, teams, environment)
    efficiency_predictions = _predict_efficiency(players, efficiency_history.frame, config=config)
    player_draws, team_draws = _simulate(
        players,
        teams,
        efficiency_predictions,
        environment,
        config=config,
    )
    invariant_metrics = _invariant_metrics(player_draws, team_draws)
    if not invariant_metrics["passes_all"]:
        raise NFLCoupledSimulationContractError("coupled simulation violated a team constraint")
    efficiency_metrics = _efficiency_metrics(efficiency_predictions, efficiency_history.frame)
    end_to_end_metrics = _end_to_end_metrics(player_draws, efficiency_history.frame)
    available = [
        value["availability"]
        for value in efficiency_metrics.values()
        if value["eligible_rows"] > 0
    ]
    efficiency_availability = float(np.mean(available)) if available else 0.0
    research_gates = {
        "all_team_constraints": invariant_metrics["passes_all"],
        "minimum_efficiency_availability": (
            efficiency_availability >= config.minimum_efficiency_availability
        ),
        "deterministic_input_contract": True,
        "zero_stake": True,
    }
    metrics: dict[str, Any] = {
        "schema_version": 1,
        "simulation_version": NFL_COUPLED_SIMULATION_VERSION,
        "efficiency_model_version": NFL_EFFICIENCY_MODEL_VERSION,
        "evidence_kind": evidence_kind,
        "operating_mode": NFL_COUPLED_OPERATING_MODE,
        "stake_units": 0,
        "coverage": {
            "events": int(environment["canonical_event_id"].nunique()),
            "environment_draws": len(environment),
            "player_draws": len(player_draws),
            "team_draws": len(team_draws),
            "efficiency_availability": efficiency_availability,
        },
        "error_decomposition": {
            "opportunity": {
                "status": "upstream_phase5_1_predictions_consumed",
                "reestimated": False,
            },
            "conditional_efficiency": efficiency_metrics,
            "coupled_end_to_end": end_to_end_metrics,
            "game_environment": {
                "status": (
                    "qualified_phase4_draws"
                    if card_review["dependency_qualified"]
                    else "unqualified_phase4_dependency"
                ),
                "model_card_sha256": card_review["model_card_sha256"],
                "dependency_qualified": card_review["dependency_qualified"],
            },
        },
        "team_constraint_invariants": invariant_metrics,
        "predeclared_gates": {
            "minimum_efficiency_availability": config.minimum_efficiency_availability,
            "minimum_position_opportunities": config.minimum_position_opportunities,
        },
        "research_gate_results": {
            **research_gates,
            "passes_all": all(research_gates.values()),
        },
        "family_readiness": {
            family: {
                "eligible": False,
                "status": "requires_independent_phase5_3_validation",
            }
            for family in ("passing", "rushing", "receiving", "kicking", "touchdown", "defensive")
        },
        "phase4_dependency": card_review,
        "promotion": {
            "eligible": False,
            "decision": "do_not_promote",
            "stake_units": 0,
            "blockers": [
                *([] if card_review["dependency_qualified"] else [
                    "Phase 4.2 game-environment readiness remains unqualified"
                ]),
                "Each prop family requires independent Phase 5.3 calibration and tail review",
                "Prospective Phase 6 fixed-cutoff evidence is incomplete",
                "Phase 5.2 is a zero-stake research artifact and cannot authorize wagering",
            ],
        },
    }
    input_manifest = {
        "schema_version": 1,
        "simulation_version": NFL_COUPLED_SIMULATION_VERSION,
        "config": asdict(config),
        "player_opportunity_predictions_sha256": coupled_frame_sha256(players),
        "team_volume_predictions_sha256": coupled_frame_sha256(teams),
        "efficiency_history_sha256": coupled_frame_sha256(efficiency_history.frame),
        "efficiency_source_frame_hashes": dict(sorted(efficiency_history.input_hashes.items())),
        "game_environment_draws_sha256": coupled_frame_sha256(environment),
        "phase4_model_card_sha256": card_review["model_card_sha256"],
        "phase5_1_readiness_card_sha256": opportunity_review["readiness_card_sha256"],
        "phase5_1_evidence_kind": opportunity_review["evidence_kind"],
        "nflverse_schedule_lines_used_as_prices": False,
        "sportsbook_prices_used": False,
    }
    metrics["input_provenance"] = {
        **input_manifest,
        "input_manifest_sha256": coupled_json_sha256(input_manifest),
        "player_draws_sha256": coupled_frame_sha256(player_draws),
        "team_draws_sha256": coupled_frame_sha256(team_draws),
        "efficiency_predictions_sha256": coupled_frame_sha256(efficiency_predictions),
    }
    return NFLCoupledSimulationResult(
        player_draws=player_draws,
        team_draws=team_draws,
        efficiency_predictions=efficiency_predictions,
        metrics=metrics,
        input_manifest=input_manifest,
        source_commit=source_commit,
        evidence_kind=evidence_kind,
    )


def save_nfl_coupled_simulation_artifacts(
    result: NFLCoupledSimulationResult,
    output_dir: Path,
) -> NFLCoupledArtifactFiles:
    """Write a create-once, non-executable Phase 5.2 evidence directory."""

    try:
        output_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise NFLCoupledSimulationContractError(
            "coupled simulation artifact directory already exists"
        ) from exc
    paths = {
        "player_draws.csv": output_dir / "player_draws.csv",
        "team_draws.csv": output_dir / "team_draws.csv",
        "efficiency_predictions.csv": output_dir / "efficiency_predictions.csv",
        "metrics.json": output_dir / "metrics.json",
        "input_manifest.json": output_dir / "input_manifest.json",
    }
    result.player_draws.to_csv(paths["player_draws.csv"], index=False, lineterminator="\n")
    result.team_draws.to_csv(paths["team_draws.csv"], index=False, lineterminator="\n")
    result.efficiency_predictions.to_csv(
        paths["efficiency_predictions.csv"], index=False, lineterminator="\n"
    )
    _write_json(paths["metrics.json"], result.metrics)
    _write_json(paths["input_manifest.json"], result.input_manifest)
    hashes = {name: _file_sha256(path) for name, path in paths.items()}
    provenance = {
        "schema_version": 1,
        "simulation_version": NFL_COUPLED_SIMULATION_VERSION,
        "efficiency_model_version": NFL_EFFICIENCY_MODEL_VERSION,
        "evidence_kind": result.evidence_kind,
        "source_commit": result.source_commit,
        "operating_mode": NFL_COUPLED_OPERATING_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "sportsbook_prices_used": False,
        "nflverse_schedule_lines_used_as_prices": False,
        "serialized_model_written": False,
        "phase4_dependency_qualified": result.metrics["phase4_dependency"][
            "dependency_qualified"
        ],
        "phase5_1_readiness_card_sha256": result.input_manifest[
            "phase5_1_readiness_card_sha256"
        ],
        "files": {name: {"sha256": digest} for name, digest in sorted(hashes.items())},
    }
    provenance_path = output_dir / "provenance.json"
    _write_json(provenance_path, provenance)
    hashes["provenance.json"] = _file_sha256(provenance_path)
    return NFLCoupledArtifactFiles(
        output_dir=str(output_dir),
        files={
            **{name: str(path) for name, path in paths.items()},
            "provenance.json": str(provenance_path),
        },
        hashes=dict(sorted(hashes.items())),
    )


def coupled_frame_sha256(frame: pd.DataFrame) -> str:
    canonical = frame.copy()
    canonical.columns = canonical.columns.astype(str)
    canonical = canonical.reindex(sorted(canonical.columns), axis=1)
    for column in canonical.columns:
        if pd.api.types.is_datetime64_any_dtype(canonical[column]):
            canonical[column] = pd.to_datetime(canonical[column], utc=True).map(
                lambda value: value.isoformat() if not pd.isna(value) else None
            )
    if len(canonical.columns):
        canonical = canonical.sort_values(list(canonical.columns), na_position="first").reset_index(
            drop=True
        )
    payload = canonical.to_json(orient="records", date_format="iso", double_precision=12)
    return hashlib.sha256(payload.encode()).hexdigest()


def coupled_json_sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _validate_player_predictions(frame: pd.DataFrame) -> pd.DataFrame:
    _require_columns(frame, _PLAYER_PREDICTION_COLUMNS, "player opportunity predictions")
    canonical = frame[list(sorted(_PLAYER_PREDICTION_COLUMNS))].copy()
    keys = ["canonical_event_id", "canonical_player_id"]
    if canonical.duplicated(keys).any():
        raise NFLCoupledSimulationContractError("player predictions have duplicate event-player rows")
    for column in ("season", "week", "training_season_max"):
        canonical[column] = _integer_series(canonical[column], column)
    if (canonical["training_season_max"] >= canonical["season"]).any():
        raise NFLCoupledSimulationContractError("player prediction training reaches its test season")
    for column in ("p_active", "p_primary_role"):
        canonical[column] = pd.to_numeric(canonical[column], errors="coerce")
        values = canonical[column].dropna()
        if not values.between(0, 1).all():
            raise NFLCoupledSimulationContractError(f"{column} must be a probability")
    for column in canonical.columns:
        if column.startswith("pred_") and column.endswith("_mean"):
            canonical[column] = pd.to_numeric(canonical[column], errors="coerce")
            values = canonical[column].dropna()
            if not np.isfinite(values.to_numpy(float)).all() or (values < 0).any():
                raise NFLCoupledSimulationContractError(f"{column} must be finite and nonnegative")
    _require_zero_stake(canonical, "player opportunity predictions")
    expected_player = "nfl:player:" + canonical["nflverse_player_id"].astype(str)
    if not (canonical["canonical_player_id"].astype(str) == expected_player).all():
        raise NFLCoupledSimulationContractError("canonical player identity is inconsistent")
    return canonical.sort_values(keys).reset_index(drop=True)


def _review_phase5_1_card(
    card: dict[str, Any],
    *,
    player_predictions: pd.DataFrame,
    team_predictions: pd.DataFrame,
    evidence_kind: str,
) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise NFLCoupledSimulationContractError("Phase 5.1 readiness card must be a JSON object")
    if card.get("stakes_enabled") is not False or float(card.get("stake_units", math.nan)) != 0:
        raise NFLCoupledSimulationContractError("Phase 5.1 readiness card is not zero-stake")
    gate = card.get("research_gate_decision")
    if not isinstance(gate, dict) or gate.get("passes_all") is not True:
        raise NFLCoupledSimulationContractError("Phase 5.1 research gates are not accepted")
    card_evidence_kind = str(card.get("evidence_kind", ""))
    if evidence_kind != "synthetic_fixture" and card_evidence_kind != "real_nflverse":
        raise NFLCoupledSimulationContractError(
            "non-synthetic coupling requires real_nflverse Phase 5.1 evidence"
        )
    partition = card.get("partition_manifest")
    if not isinstance(partition, dict):
        raise NFLCoupledSimulationContractError("Phase 5.1 readiness card lacks partition hashes")
    expected_player_hash = nfl_opportunity_frame_sha256(player_predictions)
    expected_team_hash = nfl_opportunity_frame_sha256(team_predictions)
    if partition.get("player_predictions_sha256") != expected_player_hash:
        raise NFLCoupledSimulationContractError("Phase 5.1 player prediction hash differs")
    if partition.get("team_predictions_sha256") != expected_team_hash:
        raise NFLCoupledSimulationContractError("Phase 5.1 team prediction hash differs")
    provider_usage = card.get("provider_usage")
    if not isinstance(provider_usage, dict) or provider_usage.get("paid_credits_used") != 0:
        raise NFLCoupledSimulationContractError(
            "Phase 5.1 readiness card has invalid provider provenance"
        )
    boundaries = card.get("availability_boundaries")
    if not isinstance(boundaries, dict) or boundaries.get("sportsbook_prices_used") is not False:
        raise NFLCoupledSimulationContractError(
            "Phase 5.1 readiness card has invalid sportsbook-price provenance"
        )
    return {
        "readiness_card_sha256": coupled_json_sha256(card),
        "evidence_kind": card_evidence_kind,
        "research_gates_pass": True,
        "player_predictions_sha256": expected_player_hash,
        "team_predictions_sha256": expected_team_hash,
    }


def _validate_team_predictions(frame: pd.DataFrame) -> pd.DataFrame:
    _require_columns(frame, _TEAM_PREDICTION_COLUMNS, "team volume predictions")
    canonical = frame[list(sorted(_TEAM_PREDICTION_COLUMNS))].copy()
    keys = ["canonical_event_id", "team"]
    if canonical.duplicated(keys).any():
        raise NFLCoupledSimulationContractError("team predictions have duplicate event-team rows")
    for column in ("season", "week", "training_season_max"):
        canonical[column] = _integer_series(canonical[column], column)
    if (canonical["training_season_max"] >= canonical["season"]).any():
        raise NFLCoupledSimulationContractError("team prediction training reaches its test season")
    for column in canonical.columns:
        if column.startswith("pred_") and column.endswith("_mean"):
            canonical[column] = pd.to_numeric(canonical[column], errors="raise")
            if not np.isfinite(canonical[column].to_numpy(float)).all() or (
                canonical[column] < 0
            ).any():
                raise NFLCoupledSimulationContractError(f"{column} must be finite and nonnegative")
    _require_zero_stake(canonical, "team volume predictions")
    return canonical.sort_values(keys).reset_index(drop=True)


def _review_phase4_card(card: dict[str, Any], *, evidence_kind: str) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise NFLCoupledSimulationContractError("Phase 4 model card must be a JSON object")
    dependency = card.get("phase5_game_environment_dependency")
    if not isinstance(dependency, dict) or not isinstance(dependency.get("eligible"), bool):
        raise NFLCoupledSimulationContractError(
            "Phase 4 model card lacks a typed Phase 5 dependency decision"
        )
    if card.get("stakes_enabled") is not False or float(card.get("stake_units", math.nan)) != 0:
        raise NFLCoupledSimulationContractError("Phase 4 model card is not zero-stake")
    qualified = bool(dependency["eligible"])
    if qualified:
        artifact_integrity = card.get("artifact_integrity")
        gate_decision = card.get("statistical_gate_decision")
        if card.get("evidence_kind") != "real_timestamp_matched":
            raise NFLCoupledSimulationContractError(
                "eligible Phase 4 dependency must be real_timestamp_matched"
            )
        if not isinstance(artifact_integrity, dict) or artifact_integrity.get("verified") is not True:
            raise NFLCoupledSimulationContractError(
                "eligible Phase 4 dependency lacks verified artifact integrity"
            )
        if not isinstance(gate_decision, dict) or gate_decision.get("passes_all") is not True:
            raise NFLCoupledSimulationContractError(
                "eligible Phase 4 dependency lacks passing statistical gates"
            )
    if evidence_kind == "real_timestamp_matched" and not qualified:
        raise NFLCoupledSimulationContractError(
            "real_timestamp_matched coupling requires an eligible Phase 4 dependency"
        )
    return {
        "model_card_version": str(card.get("model_card_version", "unknown")),
        "model_card_sha256": coupled_json_sha256(card),
        "dependency_qualified": qualified,
        "status": str(dependency.get("status", "unknown")),
        "blockers": list(dependency.get("blockers") or []),
    }


def _validate_environment(
    frame: pd.DataFrame,
    *,
    config: NFLCoupledSimulationConfig,
    model_card_sha256: str,
) -> pd.DataFrame:
    _require_columns(frame, _ENVIRONMENT_COLUMNS, "game environment draws")
    prohibited = sorted(_PROHIBITED_ENVIRONMENT_COLUMNS & set(frame.columns))
    if prohibited:
        raise NFLCoupledSimulationContractError(
            "game environment contains realized/market columns: " + ", ".join(prohibited)
        )
    canonical = frame[list(sorted(_ENVIRONMENT_COLUMNS))].copy()
    keys = ["canonical_event_id", "simulation_id"]
    if canonical.duplicated(keys).any():
        raise NFLCoupledSimulationContractError("game environment has duplicate simulation draws")
    for column in ("season", "week", "simulation_id", "simulated_home_score", "simulated_away_score"):
        canonical[column] = _integer_series(canonical[column], column, nonnegative=True)
    for _, group in canonical.groupby("canonical_event_id", sort=True):
        if len(group) != config.simulation_samples:
            raise NFLCoupledSimulationContractError(
                "each event must contain exactly simulation_samples environment draws"
            )
        if set(group["simulation_id"]) != set(range(config.simulation_samples)):
            raise NFLCoupledSimulationContractError(
                "simulation_id must be contiguous from zero for every event"
            )
        for column in (
            "nflverse_game_id",
            "season",
            "week",
            "home_team",
            "away_team",
            "canonical_event_start",
            "as_of",
            "cutoff_role",
            "environment_model_version",
            "environment_evidence_kind",
            "phase4_model_card_sha256",
        ):
            if group[column].astype(str).nunique() != 1:
                raise NFLCoupledSimulationContractError(
                    f"game environment changes {column} within one event"
                )
    canonical["canonical_event_start"] = pd.to_datetime(
        canonical["canonical_event_start"], utc=True, errors="raise"
    )
    canonical["as_of"] = pd.to_datetime(canonical["as_of"], utc=True, errors="raise")
    if (canonical["as_of"] >= canonical["canonical_event_start"]).any():
        raise NFLCoupledSimulationContractError("game environment contains post-kickoff knowledge")
    for role, offset in _FIXED_ROLE_OFFSETS.items():
        selected = canonical["cutoff_role"].astype(str) == role
        if selected.any() and (
            canonical.loc[selected, "as_of"]
            > canonical.loc[selected, "canonical_event_start"] - offset
        ).any():
            raise NFLCoupledSimulationContractError(
                f"game environment was captured after its {role} cutoff"
            )
    if not canonical["cutoff_role"].astype(str).isin({"open", "close", *_FIXED_ROLE_OFFSETS}).all():
        raise NFLCoupledSimulationContractError("game environment cutoff role is unsupported")
    if not (canonical["phase4_model_card_sha256"].astype(str) == model_card_sha256).all():
        raise NFLCoupledSimulationContractError("game environment model-card hash differs")
    if not (
        canonical["environment_model_version"].astype(str) == NFL_GAME_ENVIRONMENT_VERSION
    ).all():
        raise NFLCoupledSimulationContractError("game environment model version is unsupported")
    environment_evidence = set(canonical["environment_evidence_kind"].astype(str))
    if not environment_evidence <= {"synthetic_fixture", "real_timestamp_matched"}:
        raise NFLCoupledSimulationContractError("game environment evidence kind is unsupported")
    if (canonical["home_team"].astype(str) == canonical["away_team"].astype(str)).any():
        raise NFLCoupledSimulationContractError("game environment has identical teams")
    _require_zero_stake(canonical, "game environment draws")
    return canonical.sort_values(keys).reset_index(drop=True)


def _validate_cross_input_identities(
    players: pd.DataFrame,
    teams: pd.DataFrame,
    environment: pd.DataFrame,
) -> None:
    environment_events = set(environment["canonical_event_id"].astype(str))
    if set(players["canonical_event_id"].astype(str)) != environment_events:
        raise NFLCoupledSimulationContractError("player and environment event identities differ")
    if set(teams["canonical_event_id"].astype(str)) != environment_events:
        raise NFLCoupledSimulationContractError("team and environment event identities differ")
    event_teams = {
        str(row["canonical_event_id"]): {str(row["home_team"]), str(row["away_team"])}
        for _, row in environment.drop_duplicates("canonical_event_id").iterrows()
    }
    for event_id, group in teams.groupby("canonical_event_id"):
        if set(group["team"].astype(str)) != event_teams[str(event_id)]:
            raise NFLCoupledSimulationContractError("team predictions do not cover both event teams")
    player_team_keys = set(
        zip(players["canonical_event_id"].astype(str), players["team"].astype(str), strict=True)
    )
    expected_team_keys = set(
        zip(teams["canonical_event_id"].astype(str), teams["team"].astype(str), strict=True)
    )
    if player_team_keys != expected_team_keys:
        raise NFLCoupledSimulationContractError(
            "player predictions do not cover every event-team"
        )
    for _, row in players.iterrows():
        if str(row["team"]) not in event_teams[str(row["canonical_event_id"])]:
            raise NFLCoupledSimulationContractError("player prediction has the wrong event team")
        expected_opponent = event_teams[str(row["canonical_event_id"])] - {str(row["team"])}
        if expected_opponent != {str(row["opponent"])}:
            raise NFLCoupledSimulationContractError("player prediction has the wrong opponent")
    environment_identity = environment.drop_duplicates("canonical_event_id").set_index(
        "canonical_event_id"
    )
    for label, frame in (("player", players), ("team", teams)):
        for event_id, group in frame.groupby("canonical_event_id"):
            expected = environment_identity.loc[event_id]
            for column in ("nflverse_game_id", "season", "week"):
                if group[column].astype(str).nunique() != 1 or str(group[column].iloc[0]) != str(
                    expected[column]
                ):
                    raise NFLCoupledSimulationContractError(
                        f"{label} and environment {column} identities differ"
                    )
            canonical_event_id = f"nfl:nflverse:{expected['nflverse_game_id']}"
            if str(event_id) != canonical_event_id:
                raise NFLCoupledSimulationContractError("canonical event identity is inconsistent")
    player_team_training = players.groupby(["canonical_event_id", "team"])[
        "training_season_max"
    ].nunique()
    if (player_team_training != 1).any():
        raise NFLCoupledSimulationContractError("player training season changes within a team-game")
    team_training = teams.set_index(["canonical_event_id", "team"])["training_season_max"]
    for key, count in player_team_training.items():
        del count
        value = players[
            (players["canonical_event_id"] == key[0]) & (players["team"] == key[1])
        ]["training_season_max"].iloc[0]
        if int(value) != int(team_training.loc[key]):
            raise NFLCoupledSimulationContractError("player and team training seasons differ")


def _predict_efficiency(
    players: pd.DataFrame,
    history: pd.DataFrame,
    *,
    config: NFLCoupledSimulationConfig,
) -> pd.DataFrame:
    outputs: list[dict[str, Any]] = []
    cache: dict[int, dict[str, Any]] = {}
    for _, player in players.iterrows():
        training_max = int(player["training_season_max"])
        if training_max not in cache:
            train = history[history["season"] <= training_max].copy()
            if train.empty or int(train["season"].max()) > training_max:
                raise NFLCoupledSimulationContractError("efficiency training partition is invalid")
            cache[training_max] = _fit_efficiency_parameters(train, config=config)
        params = cache[training_max]
        row = {
            "canonical_event_id": str(player["canonical_event_id"]),
            "nflverse_game_id": str(player["nflverse_game_id"]),
            "canonical_player_id": str(player["canonical_player_id"]),
            "nflverse_player_id": str(player["nflverse_player_id"]),
            "season": int(player["season"]),
            "week": int(player["week"]),
            "team": str(player["team"]),
            "opponent": str(player["opponent"]),
            "position": str(player["position"]),
            "training_season_max": training_max,
        }
        for target in _EFFICIENCY_COLUMNS:
            row[f"pred_{target}"] = _efficiency_parameter(
                params,
                player_id=str(player["nflverse_player_id"]),
                position=str(player["position"]),
                team=str(player["team"]),
                opponent=str(player["opponent"]),
                target=target,
            )
        row["operating_mode"] = NFL_COUPLED_OPERATING_MODE
        row["stake_units"] = 0.0
        outputs.append(row)
    return pd.DataFrame(outputs).sort_values(
        ["canonical_event_id", "canonical_player_id"]
    ).reset_index(drop=True)


def _fit_efficiency_parameters(
    history: pd.DataFrame,
    *,
    config: NFLCoupledSimulationConfig,
) -> dict[str, Any]:
    definitions = {
        "completion_rate": ("completions", "attempts", 0.0, 1.0),
        "passing_yards_per_attempt": ("passing_yards", "attempts", 0.0, 25.0),
        "passing_td_rate": ("passing_tds", "attempts", 0.0, 0.35),
        "interception_rate": ("interceptions", "attempts", 0.0, 0.35),
        "rushing_yards_per_attempt": ("rushing_yards", "carries", 0.0, 25.0),
        "rushing_td_rate": ("rushing_tds", "carries", 0.0, 0.35),
        "catch_rate": ("receptions", "targets", 0.0, 1.0),
        "receiving_yards_per_reception": ("receiving_yards", "receptions", 0.0, 40.0),
        "receiving_td_rate": ("receiving_tds", "receptions", 0.0, 0.5),
        "field_goal_rate": ("fg_made", "fg_att", 0.0, 1.0),
        "pat_rate": ("pat_made", "pat_att", 0.0, 1.0),
    }
    fitted: dict[str, Any] = {}
    for target, (numerator, denominator, lower, upper) in definitions.items():
        available = history[history[numerator].notna() & history[denominator].notna()].copy()
        available = available[available[denominator] > 0]
        groups: dict[str, tuple[float, float]] = {}
        entities: dict[str, tuple[float, float]] = {}
        teams: dict[tuple[str, str], tuple[float, float]] = {}
        opponents: dict[tuple[str, str], tuple[float, float]] = {}
        for position, group in available.groupby("position"):
            denom = float(group[denominator].sum())
            if denom >= config.minimum_position_opportunities:
                groups[str(position)] = (float(group[numerator].sum()), denom)
        for player_id, group in available.groupby("nflverse_player_id"):
            entities[str(player_id)] = (
                float(group[numerator].sum()),
                float(group[denominator].sum()),
            )
        for (position, team), group in available.groupby(["position", "team"]):
            teams[(str(position), str(team))] = (
                float(group[numerator].sum()),
                float(group[denominator].sum()),
            )
        contextual = available[available["opponent"].astype(str) != ""]
        for (position, opponent), group in contextual.groupby(["position", "opponent"]):
            opponents[(str(position), str(opponent))] = (
                float(group[numerator].sum()),
                float(group[denominator].sum()),
            )
        fitted[target] = {
            "groups": groups,
            "entities": entities,
            "teams": teams,
            "opponents": opponents,
            "lower": lower,
            "upper": upper,
        }
    fitted["prior_opportunities"] = config.prior_opportunities
    return fitted


def _efficiency_parameter(
    fitted: dict[str, Any],
    *,
    player_id: str,
    position: str,
    team: str,
    opponent: str,
    target: str,
) -> float:
    values = fitted[target]
    if position not in values["groups"]:
        return math.nan
    group_num, group_den = values["groups"][position]
    group_rate = group_num / group_den
    prior = float(fitted["prior_opportunities"])
    contextual_rates = [group_rate]
    for mapping, key in (
        (values["teams"], (position, team)),
        (values["opponents"], (position, opponent)),
    ):
        context_num, context_den = mapping.get(key, (0.0, 0.0))
        contextual_rates.append((context_num + prior * group_rate) / (context_den + prior))
    contextual_rate = float(np.mean(contextual_rates))
    entity_num, entity_den = values["entities"].get(player_id, (0.0, 0.0))
    estimate = (entity_num + prior * contextual_rate) / (entity_den + prior)
    return float(np.clip(estimate, values["lower"], values["upper"]))


def _simulate(
    players: pd.DataFrame,
    teams: pd.DataFrame,
    efficiency: pd.DataFrame,
    environment: pd.DataFrame,
    *,
    config: NFLCoupledSimulationConfig,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    merged_players = players.merge(
        efficiency.drop(columns=["nflverse_game_id", "season", "week", "team", "position", "training_season_max", "operating_mode", "stake_units"]),
        on=["canonical_event_id", "canonical_player_id", "nflverse_player_id"],
        how="left",
        validate="one_to_one",
    )
    player_outputs: list[dict[str, Any]] = []
    team_outputs: list[dict[str, Any]] = []
    team_index = teams.set_index(["canonical_event_id", "team"])
    for _, draw in environment.iterrows():
        event_id = str(draw["canonical_event_id"])
        game_players = merged_players[merged_players["canonical_event_id"] == event_id]
        total_score = int(draw["simulated_home_score"] + draw["simulated_away_score"])
        pace_factor = float(np.clip(total_score / 44.0, 0.70, 1.35))
        for team in (str(draw["away_team"]), str(draw["home_team"])):
            team_players = game_players[game_players["team"] == team].sort_values(
                "canonical_player_id"
            )
            team_prediction = team_index.loc[(event_id, team)]
            is_home = team == str(draw["home_team"])
            score = int(draw["simulated_home_score"] if is_home else draw["simulated_away_score"])
            opponent_score = int(
                draw["simulated_away_score"] if is_home else draw["simulated_home_score"]
            )
            margin = score - opponent_score
            pass_factor = float(np.clip(1.0 - margin / 70.0, 0.78, 1.22))
            rush_factor = float(np.clip(1.0 + margin / 90.0, 0.82, 1.18))
            rng = np.random.default_rng(
                _simulation_seed(
                    config.random_seed,
                    event_id,
                    int(draw["simulation_id"]),
                    team,
                )
            )
            active = {
                str(row["canonical_player_id"]): bool(
                    rng.random() < _probability(row["p_active"], default=0.0)
                )
                for _, row in team_players.iterrows()
            }
            pass_attempts = int(
                rng.poisson(
                    max(
                        0.0,
                        float(team_prediction["pred_team_pass_attempts_mean"])
                        * pace_factor
                        * pass_factor,
                    )
                )
            )
            rush_attempts = int(
                rng.poisson(
                    max(
                        0.0,
                        float(team_prediction["pred_team_rush_attempts_mean"])
                        * pace_factor
                        * rush_factor,
                    )
                )
            )
            targets = min(
                pass_attempts,
                int(
                    rng.poisson(
                        max(
                            0.0,
                            float(team_prediction["pred_team_targets_mean"]) * pace_factor,
                        )
                    )
                ),
            )
            fg_attempts = int(
                rng.poisson(float(team_prediction["pred_team_field_goal_attempts_mean"]))
            )
            pat_attempts = int(
                rng.poisson(float(team_prediction["pred_team_extra_point_attempts_mean"]))
            )
            allocations = _opportunity_allocations(
                team_players,
                active=active,
                totals={
                    "pass_attempts": pass_attempts,
                    "rush_attempts": rush_attempts,
                    "targets": targets,
                    "field_goal_attempts": fg_attempts,
                    "extra_point_attempts": pat_attempts,
                },
                rng=rng,
            )
            rows, summary = _simulate_team_efficiency(
                team_players,
                active=active,
                allocations=allocations,
                totals={
                    "pass_attempts": pass_attempts,
                    "rush_attempts": rush_attempts,
                    "targets": targets,
                },
                score=score,
                rng=rng,
            )
            for row in rows:
                row.update(_draw_identity(draw, team=team))
                player_outputs.append(row)
            team_outputs.append(
                {
                    **_draw_identity(draw, team=team),
                    "is_home": is_home,
                    "team_score": score,
                    "opponent_score": opponent_score,
                    "team_pass_attempts": pass_attempts,
                    "team_rush_attempts": rush_attempts,
                    "team_targets": targets,
                    "team_field_goal_attempts": fg_attempts,
                    "team_extra_point_attempts": pat_attempts,
                    **summary,
                    "operating_mode": NFL_COUPLED_OPERATING_MODE,
                    "stake_units": 0.0,
                }
            )
    player_frame = pd.DataFrame(player_outputs).sort_values(
        ["canonical_event_id", "simulation_id", "team", "canonical_player_id"]
    ).reset_index(drop=True)
    team_frame = pd.DataFrame(team_outputs).sort_values(
        ["canonical_event_id", "simulation_id", "team"]
    ).reset_index(drop=True)
    return player_frame, team_frame


def _opportunity_allocations(
    players: pd.DataFrame,
    *,
    active: dict[str, bool],
    totals: dict[str, int],
    rng: np.random.Generator,
) -> dict[str, dict[str, int]]:
    definitions = {
        "pass_attempts": ({"QB"}, "pred_pass_attempts_mean"),
        "rush_attempts": ({"QB", "RB", "FB", "WR", "TE"}, "pred_rush_attempts_mean"),
        "targets": ({"RB", "FB", "WR", "TE"}, "pred_targets_mean"),
        "field_goal_attempts": ({"K"}, "pred_field_goal_attempts_mean"),
        "extra_point_attempts": ({"K"}, "pred_extra_point_attempts_mean"),
    }
    output: dict[str, dict[str, int]] = {}
    for target, (positions, mean_column) in definitions.items():
        candidates: list[str] = []
        weights: list[float] = []
        for _, player in players.iterrows():
            player_id = str(player["canonical_player_id"])
            if str(player["position"]) not in positions or not active[player_id]:
                continue
            weight = _finite_or_zero(player[mean_column]) * (
                0.5 + 0.5 * _probability(player["p_primary_role"], default=0.0)
            )
            if weight > 0:
                candidates.append(player_id)
                weights.append(weight)
        output[target] = _allocate_count(totals[target], candidates, weights, rng=rng)
    return output


def _simulate_team_efficiency(
    players: pd.DataFrame,
    *,
    active: dict[str, bool],
    allocations: dict[str, dict[str, int]],
    totals: dict[str, int],
    score: int,
    rng: np.random.Generator,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    player_lookup = {str(row["canonical_player_id"]): row for _, row in players.iterrows()}
    for player_id, player in player_lookup.items():
        row: dict[str, Any] = {
            "canonical_player_id": player_id,
            "nflverse_player_id": str(player["nflverse_player_id"]),
            "position": str(player["position"]),
            "simulated_active": active[player_id],
            **{target: 0 for target in _PLAYER_DRAW_STATS},
            "efficiency_available": bool(
                any(math.isfinite(_finite_or_nan(player[f"pred_{name}"])) for name in _EFFICIENCY_COLUMNS)
            ),
            "operating_mode": NFL_COUPLED_OPERATING_MODE,
            "stake_units": 0.0,
        }
        for target in allocations:
            row[target] = allocations[target].get(player_id, 0)
        rows[player_id] = row

    for player_id, row in rows.items():
        player = player_lookup[player_id]
        row["receptions"] = int(
            rng.binomial(
                row["targets"],
                _probability(player["pred_catch_rate"], default=0.0),
            )
        )
        row["receiving_yards"] = _yardage_draw(
            row["receptions"],
            _finite_or_zero(player["pred_receiving_yards_per_reception"]),
            rng=rng,
        )
        row["rushing_yards"] = _yardage_draw(
            row["rush_attempts"],
            _finite_or_zero(player["pred_rushing_yards_per_attempt"]),
            rng=rng,
        )
        row["interceptions"] = int(
            rng.binomial(
                row["pass_attempts"],
                _probability(player["pred_interception_rate"], default=0.0),
            )
        )

    total_receptions = sum(row["receptions"] for row in rows.values())
    total_receiving_yards = sum(row["receiving_yards"] for row in rows.values())
    quarterback_ids = [
        player_id
        for player_id, row in rows.items()
        if row["position"] == "QB" and row["pass_attempts"] > 0
    ]
    qb_weights = [float(rows[player_id]["pass_attempts"]) for player_id in quarterback_ids]
    completion_alloc = _allocate_count(
        total_receptions,
        quarterback_ids,
        qb_weights,
        rng=rng,
        capacities={player_id: rows[player_id]["pass_attempts"] for player_id in quarterback_ids},
    )
    yard_alloc = _allocate_count(
        total_receiving_yards,
        quarterback_ids,
        qb_weights,
        rng=rng,
    )
    for player_id in quarterback_ids:
        rows[player_id]["completions"] = completion_alloc.get(player_id, 0)
        rows[player_id]["passing_yards"] = yard_alloc.get(player_id, 0)

    desired_fg = sum(
        rng.binomial(
            row["field_goal_attempts"],
            _probability(player_lookup[player_id]["pred_field_goal_rate"], default=0.0),
        )
        for player_id, row in rows.items()
    )
    desired_pat = sum(
        rng.binomial(
            row["extra_point_attempts"],
            _probability(player_lookup[player_id]["pred_pat_rate"], default=0.0),
        )
        for player_id, row in rows.items()
    )
    fg_made, touchdowns, pat_made, other_points = _score_components(
        score,
        fg_attempts=sum(row["field_goal_attempts"] for row in rows.values()),
        pat_attempts=sum(row["extra_point_attempts"] for row in rows.values()),
        desired_fg=desired_fg,
        desired_pat=desired_pat,
    )
    kicker_ids = [player_id for player_id, row in rows.items() if row["position"] == "K"]
    fg_alloc = _allocate_count(
        fg_made,
        kicker_ids,
        [rows[player_id]["field_goal_attempts"] for player_id in kicker_ids],
        rng=rng,
        capacities={player_id: rows[player_id]["field_goal_attempts"] for player_id in kicker_ids},
    )
    pat_alloc = _allocate_count(
        pat_made,
        kicker_ids,
        [rows[player_id]["extra_point_attempts"] for player_id in kicker_ids],
        rng=rng,
        capacities={player_id: rows[player_id]["extra_point_attempts"] for player_id in kicker_ids},
    )
    for player_id in kicker_ids:
        rows[player_id]["field_goals_made"] = fg_alloc.get(player_id, 0)
        rows[player_id]["extra_points_made"] = pat_alloc.get(player_id, 0)

    pass_candidates = [
        player_id for player_id, row in rows.items() if row["receptions"] > 0
    ]
    rush_candidates = [
        player_id for player_id, row in rows.items() if row["rush_attempts"] > 0
    ]
    pass_weight = sum(
        rows[player_id]["receptions"]
        * _probability(player_lookup[player_id]["pred_receiving_td_rate"], default=0.0)
        for player_id in pass_candidates
    )
    rush_weight = sum(
        rows[player_id]["rush_attempts"]
        * _probability(player_lookup[player_id]["pred_rushing_td_rate"], default=0.0)
        for player_id in rush_candidates
    )
    category = _allocate_count(
        touchdowns,
        ["pass", "rush", "other"],
        [pass_weight, rush_weight, max(0.25, touchdowns * 0.15)],
        rng=rng,
    )
    receiving_td_alloc = _allocate_count(
        category.get("pass", 0),
        pass_candidates,
        [
            rows[player_id]["receptions"]
            * max(
                0.001,
                _probability(player_lookup[player_id]["pred_receiving_td_rate"], default=0.0),
            )
            for player_id in pass_candidates
        ],
        rng=rng,
        capacities={player_id: rows[player_id]["receptions"] for player_id in pass_candidates},
    )
    realized_pass_tds = sum(receiving_td_alloc.values())
    passing_td_alloc = _allocate_count(
        realized_pass_tds,
        quarterback_ids,
        [
            rows[player_id]["pass_attempts"]
            * max(
                0.001,
                _probability(player_lookup[player_id]["pred_passing_td_rate"], default=0.0),
            )
            for player_id in quarterback_ids
        ],
        rng=rng,
        capacities={player_id: rows[player_id]["completions"] for player_id in quarterback_ids},
    )
    realized_pass_tds = sum(passing_td_alloc.values())
    if realized_pass_tds < sum(receiving_td_alloc.values()):
        receiving_td_alloc = _allocate_count(
            realized_pass_tds,
            pass_candidates,
            [max(1.0, rows[player_id]["receptions"]) for player_id in pass_candidates],
            rng=rng,
            capacities={player_id: rows[player_id]["receptions"] for player_id in pass_candidates},
        )
    rushing_td_alloc = _allocate_count(
        category.get("rush", 0),
        rush_candidates,
        [
            rows[player_id]["rush_attempts"]
            * max(
                0.001,
                _probability(player_lookup[player_id]["pred_rushing_td_rate"], default=0.0),
            )
            for player_id in rush_candidates
        ],
        rng=rng,
        capacities={player_id: rows[player_id]["rush_attempts"] for player_id in rush_candidates},
    )
    for player_id, value in receiving_td_alloc.items():
        rows[player_id]["receiving_tds"] = value
    for player_id, value in passing_td_alloc.items():
        rows[player_id]["passing_tds"] = value
    for player_id, value in rushing_td_alloc.items():
        rows[player_id]["rushing_tds"] = value
    player_touchdowns = sum(receiving_td_alloc.values()) + sum(rushing_td_alloc.values())
    modeled_passing_yards = sum(row["passing_yards"] for row in rows.values())
    summary = {
        "modeled_player_pass_attempts": sum(row["pass_attempts"] for row in rows.values()),
        "other_pass_attempts": max(
            0,
            totals["pass_attempts"]
            - sum(row["pass_attempts"] for row in rows.values()),
        ),
        "modeled_player_rush_attempts": sum(row["rush_attempts"] for row in rows.values()),
        "other_rush_attempts": max(
            0,
            totals["rush_attempts"]
            - sum(row["rush_attempts"] for row in rows.values()),
        ),
        "modeled_player_targets": sum(row["targets"] for row in rows.values()),
        "other_targets": max(
            0,
            totals["targets"] - sum(row["targets"] for row in rows.values()),
        ),
        "team_receptions": total_receptions,
        "team_completions": sum(row["completions"] for row in rows.values()),
        "team_receiving_yards": total_receiving_yards,
        "modeled_player_passing_yards": modeled_passing_yards,
        "other_passing_yards": max(0, total_receiving_yards - modeled_passing_yards),
        "team_passing_yards": total_receiving_yards,
        "team_field_goals_made": sum(row["field_goals_made"] for row in rows.values()),
        "team_extra_points_made": sum(row["extra_points_made"] for row in rows.values()),
        "team_passing_tds": sum(row["passing_tds"] for row in rows.values()),
        "team_receiving_tds": sum(row["receiving_tds"] for row in rows.values()),
        "team_rushing_tds": sum(row["rushing_tds"] for row in rows.values()),
        "other_touchdowns": touchdowns - player_touchdowns,
        "other_points": other_points,
        "reconciled_score": 3 * fg_made + 6 * touchdowns + pat_made + other_points,
    }
    return list(rows.values()), summary


def _score_components(
    score: int,
    *,
    fg_attempts: int,
    pat_attempts: int,
    desired_fg: int,
    desired_pat: int,
) -> tuple[int, int, int, int]:
    candidates: list[tuple[int, int, int, int, int]] = []
    for field_goals in range(min(fg_attempts, score // 3) + 1):
        for touchdowns in range(score // 6 + 1):
            for pats in range(min(pat_attempts, touchdowns, score) + 1):
                used = 3 * field_goals + 6 * touchdowns + pats
                if used <= score:
                    residual = score - used
                    penalty = residual * 100 + abs(field_goals - desired_fg) + abs(pats - desired_pat)
                    candidates.append((penalty, field_goals, touchdowns, pats, residual))
    _, field_goals, touchdowns, pats, residual = min(candidates)
    return field_goals, touchdowns, pats, residual


def _allocate_count(
    total: int,
    candidates: list[str],
    weights: list[float],
    *,
    rng: np.random.Generator,
    capacities: dict[str, int] | None = None,
) -> dict[str, int]:
    output = {candidate: 0 for candidate in candidates}
    if total <= 0 or not candidates:
        return output
    safe_weights = np.asarray(weights, dtype=float)
    safe_weights[~np.isfinite(safe_weights)] = 0.0
    safe_weights = np.maximum(0.0, safe_weights)
    if not safe_weights.any():
        safe_weights = np.ones(len(candidates), dtype=float)
    if capacities is None:
        values = rng.multinomial(total, safe_weights / safe_weights.sum())
        return {candidate: int(values[index]) for index, candidate in enumerate(candidates)}
    remaining = min(total, sum(max(0, int(capacities.get(candidate, 0))) for candidate in candidates))
    while remaining > 0:
        eligible = [
            index
            for index, candidate in enumerate(candidates)
            if output[candidate] < max(0, int(capacities.get(candidate, 0)))
        ]
        if not eligible:
            break
        probability = safe_weights[eligible]
        if not probability.any():
            probability = np.ones(len(eligible), dtype=float)
        selected = eligible[int(rng.choice(len(eligible), p=probability / probability.sum()))]
        output[candidates[selected]] += 1
        remaining -= 1
    return output


def _invariant_metrics(player_draws: pd.DataFrame, team_draws: pd.DataFrame) -> dict[str, Any]:
    checks = {
        "unique_player_draws": not player_draws.duplicated(
            ["canonical_event_id", "simulation_id", "canonical_player_id"]
        ).any(),
        "unique_team_draws": not team_draws.duplicated(
            ["canonical_event_id", "simulation_id", "team"]
        ).any(),
        "two_teams_per_event_draw": bool(
            (team_draws.groupby(["canonical_event_id", "simulation_id"]).size() == 2).all()
        ),
        "pass_attempts_conserved": bool(
            (
                team_draws["modeled_player_pass_attempts"] + team_draws["other_pass_attempts"]
                == team_draws["team_pass_attempts"]
            ).all()
        ),
        "rush_attempts_conserved": bool(
            (
                team_draws["modeled_player_rush_attempts"] + team_draws["other_rush_attempts"]
                == team_draws["team_rush_attempts"]
            ).all()
        ),
        "targets_conserved": bool(
            (
                team_draws["modeled_player_targets"] + team_draws["other_targets"]
                == team_draws["team_targets"]
            ).all()
        ),
        "targets_not_above_pass_attempts": bool(
            (team_draws["team_targets"] <= team_draws["team_pass_attempts"]).all()
        ),
        "receptions_not_above_targets": bool(
            (player_draws["receptions"] <= player_draws["targets"]).all()
        ),
        "completions_not_above_attempts": bool(
            (player_draws["completions"] <= player_draws["pass_attempts"]).all()
        ),
        "field_goals_not_above_attempts": bool(
            (player_draws["field_goals_made"] <= player_draws["field_goal_attempts"]).all()
        ),
        "extra_points_not_above_attempts": bool(
            (player_draws["extra_points_made"] <= player_draws["extra_point_attempts"]).all()
        ),
        "passing_receiving_yards_match": bool(
            (
                team_draws["modeled_player_passing_yards"]
                + team_draws["other_passing_yards"]
                == team_draws["team_receiving_yards"]
            ).all()
            and (team_draws["team_passing_yards"] == team_draws["team_receiving_yards"]).all()
        ),
        "passing_receiving_tds_match": bool(
            (team_draws["team_passing_tds"] == team_draws["team_receiving_tds"]).all()
        ),
        "team_score_reconciled": bool(
            (team_draws["reconciled_score"] == team_draws["team_score"]).all()
        ),
        "zero_stake": float(player_draws["stake_units"].sum()) == 0
        and float(team_draws["stake_units"].sum()) == 0,
    }
    return {**checks, "passes_all": all(checks.values())}


def _efficiency_metrics(
    predictions: pd.DataFrame,
    history: pd.DataFrame,
) -> dict[str, dict[str, Any]]:
    actual = history.rename(columns={"nflverse_player_id": "history_player_id"})
    joined = predictions.merge(
        actual,
        left_on=["season", "week", "team", "nflverse_player_id"],
        right_on=["season", "week", "team", "history_player_id"],
        how="left",
        suffixes=("", "_actual"),
    )
    definitions = {
        "completions": ("attempts", "pred_completion_rate"),
        "passing_yards": ("attempts", "pred_passing_yards_per_attempt"),
        "passing_tds": ("attempts", "pred_passing_td_rate"),
        "interceptions": ("attempts", "pred_interception_rate"),
        "rushing_yards": ("carries", "pred_rushing_yards_per_attempt"),
        "rushing_tds": ("carries", "pred_rushing_td_rate"),
        "receptions": ("targets", "pred_catch_rate"),
        "receiving_yards": ("receptions", "pred_receiving_yards_per_reception"),
        "receiving_tds": ("receptions", "pred_receiving_td_rate"),
        "fg_made": ("fg_att", "pred_field_goal_rate"),
        "pat_made": ("pat_att", "pred_pat_rate"),
    }
    output: dict[str, dict[str, Any]] = {}
    for target, (opportunity, prediction) in definitions.items():
        eligible = (
            joined[target].notna()
            & joined[opportunity].notna()
            & (joined[opportunity] > 0)
        )
        available = eligible & joined[prediction].notna()
        if not available.any():
            output[target] = {
                "eligible_rows": int(eligible.sum()),
                "predicted_rows": 0,
                "availability": 0.0,
                "mae": None,
                "rmse": None,
            }
            continue
        actual_values = joined.loc[available, target].to_numpy(float)
        predicted_values = (
            joined.loc[available, opportunity].to_numpy(float)
            * joined.loc[available, prediction].to_numpy(float)
        )
        output[target] = {
            "eligible_rows": int(eligible.sum()),
            "predicted_rows": int(available.sum()),
            "availability": float(available.sum() / eligible.sum()),
            "mae": float(np.mean(np.abs(actual_values - predicted_values))),
            "rmse": float(np.sqrt(np.mean(np.square(actual_values - predicted_values)))),
        }
    return output


def _end_to_end_metrics(
    player_draws: pd.DataFrame,
    history: pd.DataFrame,
) -> dict[str, dict[str, Any]]:
    identities = ["season", "week", "team", "nflverse_player_id"]
    actual = history.set_index(identities)
    target_map = {
        "pass_attempts": "attempts",
        "completions": "completions",
        "passing_yards": "passing_yards",
        "passing_tds": "passing_tds",
        "interceptions": "interceptions",
        "rush_attempts": "carries",
        "rushing_yards": "rushing_yards",
        "rushing_tds": "rushing_tds",
        "targets": "targets",
        "receptions": "receptions",
        "receiving_yards": "receiving_yards",
        "receiving_tds": "receiving_tds",
        "field_goal_attempts": "fg_att",
        "field_goals_made": "fg_made",
        "extra_point_attempts": "pat_att",
        "extra_points_made": "pat_made",
    }
    output: dict[str, dict[str, Any]] = {}
    grouped = {
        key: group
        for key, group in player_draws.groupby(identities, sort=True)
    }
    for draw_column, actual_column in target_map.items():
        records: list[dict[str, float]] = []
        for key, group in grouped.items():
            if key not in actual.index:
                continue
            actual_value = actual.loc[key, actual_column]
            if isinstance(actual_value, pd.Series) or pd.isna(actual_value):
                continue
            samples = group[draw_column].to_numpy(float)
            observed = float(actual_value)
            q10, q50, q90 = np.quantile(samples, (0.10, 0.50, 0.90))
            records.append(
                {
                    "actual": observed,
                    "predicted_mean": float(samples.mean()),
                    "q10": float(q10),
                    "q50": float(q50),
                    "q90": float(q90),
                    "crps": _empirical_crps(samples, observed),
                    "pinball": float(
                        np.mean(
                            [
                                _pinball(observed, float(predicted), quantile)
                                for predicted, quantile in zip(
                                    (q10, q50, q90),
                                    (0.10, 0.50, 0.90),
                                    strict=True,
                                )
                            ]
                        )
                    ),
                }
            )
        if not records:
            output[draw_column] = {
                "rows": 0,
                "mae": None,
                "rmse": None,
                "crps": None,
                "pinball_mean": None,
                "interval_80_coverage": None,
            }
            continue
        selected = pd.DataFrame(records)
        errors = selected["predicted_mean"].to_numpy(float) - selected["actual"].to_numpy(float)
        output[draw_column] = {
            "rows": len(selected),
            "mae": float(np.mean(np.abs(errors))),
            "rmse": float(np.sqrt(np.mean(np.square(errors)))),
            "crps": float(selected["crps"].mean()),
            "pinball_mean": float(selected["pinball"].mean()),
            "interval_80_coverage": float(
                np.mean(
                    (selected["actual"] >= selected["q10"])
                    & (selected["actual"] <= selected["q90"])
                )
            ),
        }
    return output


def _empirical_crps(samples: np.ndarray, actual: float) -> float:
    ordered = np.sort(np.asarray(samples, dtype=float))
    count = len(ordered)
    coefficients = 2 * np.arange(1, count + 1) - count - 1
    half_pairwise = float(np.sum(coefficients * ordered) / (count * count))
    return float(np.mean(np.abs(ordered - actual)) - half_pairwise)


def _pinball(actual: float, predicted: float, quantile: float) -> float:
    error = actual - predicted
    return max(quantile * error, (quantile - 1) * error)


def _draw_identity(draw: pd.Series, *, team: str) -> dict[str, Any]:
    return {
        "canonical_event_id": str(draw["canonical_event_id"]),
        "nflverse_game_id": str(draw["nflverse_game_id"]),
        "season": int(draw["season"]),
        "week": int(draw["week"]),
        "simulation_id": int(draw["simulation_id"]),
        "team": team,
        "opponent": (
            str(draw["away_team"])
            if team == str(draw["home_team"])
            else str(draw["home_team"])
        ),
        "cutoff_role": str(draw["cutoff_role"]),
        "as_of": draw["as_of"],
        "environment_model_version": str(draw["environment_model_version"]),
        "environment_evidence_kind": str(draw["environment_evidence_kind"]),
        "phase4_model_card_sha256": str(draw["phase4_model_card_sha256"]),
    }


def _yardage_draw(opportunities: int, mean_per_opportunity: float, *, rng: np.random.Generator) -> int:
    if opportunities <= 0 or mean_per_opportunity <= 0:
        return 0
    shape = max(0.5, opportunities * 2.0)
    scale = mean_per_opportunity * opportunities / shape
    return int(max(0, round(float(rng.gamma(shape, scale)))))


def _simulation_seed(base: int, event_id: str, simulation_id: int, team: str) -> int:
    payload = f"{NFL_COUPLED_SIMULATION_VERSION}:{base}:{event_id}:{simulation_id}:{team}"
    return int(hashlib.sha256(payload.encode()).hexdigest()[:16], 16)


def _efficiency_identity(
    row: pd.Series,
    *,
    team_column: str,
    position: str,
) -> dict[str, Any]:
    player_id = str(row["player_id"]).strip()
    team_key = canonical_team_key(str(row[team_column]))
    if team_key is None:
        raise NFLCoupledSimulationContractError("efficiency row has invalid team identity")
    team = team_key.rsplit(":", 1)[1]
    if not player_id or player_id.lower() in {"nan", "none"}:
        raise NFLCoupledSimulationContractError("efficiency row is missing player identity")
    if not team or team.lower() in {"nan", "none"}:
        raise NFLCoupledSimulationContractError("efficiency row is missing team identity")
    season = int(_finite_nonnegative(row["season"], "efficiency season"))
    week = int(_finite_nonnegative(row["week"], "efficiency week"))
    return {
        "season": season,
        "week": week,
        "team": team,
        "opponent": (
            ""
            if "opponent_team" not in row.index or pd.isna(row["opponent_team"])
            else _team_abbreviation(row["opponent_team"], "efficiency opponent identity")
        ),
        "position": position,
        "nflverse_player_id": player_id,
        "canonical_player_id": f"nfl:player:{player_id}",
    }


def _position(value: object) -> str:
    position = str(value).strip().upper()
    return {"HB": "RB", "PK": "K"}.get(position, position)


def _team_abbreviation(value: object, label: str) -> str:
    team_key = canonical_team_key(str(value))
    if team_key is None:
        raise NFLCoupledSimulationContractError(f"{label} is invalid")
    return team_key.rsplit(":", 1)[1]


def _finite_nonnegative(value: object, label: str) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise NFLCoupledSimulationContractError(f"{label} must be numeric") from exc
    if not math.isfinite(numeric) or numeric < 0:
        raise NFLCoupledSimulationContractError(f"{label} must be finite and nonnegative")
    return numeric


def _finite_numeric(value: object, label: str) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise NFLCoupledSimulationContractError(f"{label} must be numeric") from exc
    if not math.isfinite(numeric):
        raise NFLCoupledSimulationContractError(f"{label} must be finite")
    return numeric


def _made_count(value: object, *, attempts: float, label: str) -> float:
    if pd.isna(value) and attempts == 0:
        return 0.0
    made = _finite_nonnegative(value, label)
    if made > attempts:
        raise NFLCoupledSimulationContractError(f"{label} cannot exceed attempts")
    return made


def _finite_or_zero(value: object) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return 0.0
    return numeric if math.isfinite(numeric) and numeric > 0 else 0.0


def _integer_series(
    values: pd.Series,
    label: str,
    *,
    nonnegative: bool = False,
) -> pd.Series:
    try:
        numeric = pd.to_numeric(values, errors="raise").astype(float)
    except (TypeError, ValueError) as exc:
        raise NFLCoupledSimulationContractError(f"{label} must be numeric") from exc
    if not np.isfinite(numeric.to_numpy()).all() or not np.equal(numeric, np.floor(numeric)).all():
        raise NFLCoupledSimulationContractError(f"{label} must contain finite integers")
    if nonnegative and (numeric < 0).any():
        raise NFLCoupledSimulationContractError(f"{label} must be nonnegative")
    return numeric.astype(int)


def _finite_or_nan(value: object) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return math.nan
    return numeric if math.isfinite(numeric) else math.nan


def _probability(value: object, *, default: float) -> float:
    numeric = _finite_or_nan(value)
    return float(np.clip(numeric, 0.0, 1.0)) if math.isfinite(numeric) else default


def _require_zero_stake(frame: pd.DataFrame, label: str) -> None:
    if not (frame["operating_mode"].astype(str) == NFL_COUPLED_OPERATING_MODE).all():
        raise NFLCoupledSimulationContractError(f"{label} escaped zero-stake mode")
    stakes = pd.to_numeric(frame["stake_units"], errors="raise")
    if not np.isfinite(stakes.to_numpy(float)).all() or (stakes != 0).any():
        raise NFLCoupledSimulationContractError(f"{label} contains a nonzero stake")


def _require_columns(frame: pd.DataFrame, required: Iterable[str], label: str) -> None:
    missing = sorted(set(required) - set(frame.columns))
    if missing:
        raise NFLCoupledSimulationContractError(
            f"{label} missing columns: " + ", ".join(missing)
        )


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
