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

from nfl_betting_bot.coupled_simulation import coupled_frame_sha256, coupled_json_sha256


NFL_DEFENSIVE_COUPLING_VERSION = "nfl-defensive-coupling-v0.1.0"
NFL_DEFENSIVE_COUPLING_OPERATING_MODE = "zero_stake_shadow"
NFL_DEFENSIVE_COUPLING_EVIDENCE_KINDS = (
    "synthetic_fixture",
    "real_nflverse_unqualified",
    "real_timestamp_matched",
)

_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
_DEFENSIVE_PREDICTION_COLUMNS = {
    "canonical_event_id",
    "nflverse_game_id",
    "canonical_player_id",
    "nflverse_player_id",
    "season",
    "week",
    "team",
    "opponent",
    "position_group",
    "training_season_max",
    "p_active",
    "p_primary_role",
    "pred_defense_snaps_mean",
    "pred_defense_snap_pct_mean",
    "pred_defensive_interceptions_per_defense_snap",
    "pred_sacks_per_defense_snap",
    "pred_solo_tackles_per_defense_snap",
    "pred_tackles_assists_per_defense_snap",
    "operating_mode",
    "stake_units",
}
_OFFENSIVE_PLAYER_DRAW_COLUMNS = {
    "canonical_event_id",
    "canonical_player_id",
    "nflverse_game_id",
    "season",
    "week",
    "simulation_id",
    "team",
    "opponent",
    "interceptions",
    "environment_evidence_kind",
    "operating_mode",
    "stake_units",
}
_OFFENSIVE_TEAM_DRAW_COLUMNS = {
    "canonical_event_id",
    "nflverse_game_id",
    "season",
    "week",
    "simulation_id",
    "team",
    "opponent",
    "team_pass_attempts",
    "team_rush_attempts",
    "team_receptions",
    "team_score",
    "opponent_score",
    "cutoff_role",
    "as_of",
    "environment_model_version",
    "environment_evidence_kind",
    "phase4_model_card_sha256",
    "operating_mode",
    "stake_units",
}
_DEFENSIVE_STATS = (
    "defensive_interceptions",
    "sacks",
    "solo_tackles",
    "tackles_assists",
)


class NFLDefensiveCouplingContractError(ValueError):
    """Raised when a defensive coupling input or invariant fails closed."""


@dataclass(frozen=True)
class NFLDefensiveCouplingConfig:
    random_seed: int = 53
    defenders_per_play: int = 11
    half_sack_event_probability: float = 0.12
    maximum_assist_credits_per_tackle_event: int = 2

    def __post_init__(self) -> None:
        if self.defenders_per_play < 1:
            raise ValueError("defenders_per_play must be positive")
        if not 0 <= self.half_sack_event_probability <= 1:
            raise ValueError("half_sack_event_probability must be between zero and one")
        if self.maximum_assist_credits_per_tackle_event < 0:
            raise ValueError("maximum assist credits must be nonnegative")


@dataclass(frozen=True)
class NFLDefensiveCouplingResult:
    defensive_player_draws: pd.DataFrame
    defensive_team_draws: pd.DataFrame
    metrics: dict[str, Any]
    input_manifest: dict[str, Any]
    source_commit: str
    evidence_kind: str


@dataclass(frozen=True)
class NFLDefensiveCouplingArtifactFiles:
    output_dir: str
    files: dict[str, str]
    hashes: dict[str, str]


def run_nfl_defensive_coupling(
    offensive_player_draws: pd.DataFrame,
    offensive_team_draws: pd.DataFrame,
    defensive_opportunity_predictions: pd.DataFrame,
    *,
    phase5_2_readiness_card: dict[str, Any],
    defensive_opportunity_readiness_card: dict[str, Any],
    config: NFLDefensiveCouplingConfig,
    evidence_kind: str,
    source_commit: str,
) -> NFLDefensiveCouplingResult:
    """Couple defender draws to the opponent's immutable offensive draws."""

    if evidence_kind not in NFL_DEFENSIVE_COUPLING_EVIDENCE_KINDS:
        raise NFLDefensiveCouplingContractError(
            "evidence_kind must be one of: "
            + ", ".join(NFL_DEFENSIVE_COUPLING_EVIDENCE_KINDS)
        )
    if not _COMMIT_PATTERN.fullmatch(source_commit):
        raise NFLDefensiveCouplingContractError("source_commit must be a 40-character commit")
    offensive_players = _validate_offensive_player_draws(offensive_player_draws)
    offensive_teams = _validate_offensive_team_draws(offensive_team_draws)
    defenders = _validate_defensive_predictions(defensive_opportunity_predictions)
    if evidence_kind == "real_timestamp_matched" and set(
        offensive_teams["environment_evidence_kind"].astype(str)
    ) != {"real_timestamp_matched"}:
        raise NFLDefensiveCouplingContractError(
            "real_timestamp_matched defensive coupling requires real offensive draws"
        )
    phase5_2_review = _review_phase5_2_card(
        phase5_2_readiness_card,
        offensive_player_draws=offensive_player_draws,
        offensive_team_draws=offensive_team_draws,
        evidence_kind=evidence_kind,
    )
    opportunity_review = _review_defensive_opportunity_card(
        defensive_opportunity_readiness_card,
        predictions=defenders,
        evidence_kind=evidence_kind,
    )
    _validate_cross_input_identities(offensive_players, offensive_teams, defenders)
    defensive_player_draws, defensive_team_draws = _simulate_defense(
        offensive_players,
        offensive_teams,
        defenders,
        config=config,
    )
    invariants = _invariant_metrics(
        defensive_player_draws,
        defensive_team_draws,
        config=config,
    )
    if not invariants["passes_all"]:
        raise NFLDefensiveCouplingContractError("defensive coupling violated an invariant")
    research_gates = {
        "upstream_hash_binding": True,
        "all_defensive_constraints": invariants["passes_all"],
        "deterministic_input_contract": True,
        "zero_stake": True,
    }
    phase4_qualified = phase5_2_review["phase4_dependency_qualified"]
    metrics = {
        "schema_version": 1,
        "coupling_version": NFL_DEFENSIVE_COUPLING_VERSION,
        "evidence_kind": evidence_kind,
        "operating_mode": NFL_DEFENSIVE_COUPLING_OPERATING_MODE,
        "stake_units": 0,
        "coverage": {
            "events": int(defensive_team_draws["canonical_event_id"].nunique()),
            "simulation_draws": int(
                defensive_team_draws[["canonical_event_id", "simulation_id"]]
                .drop_duplicates()
                .shape[0]
            ),
            "defensive_player_draws": len(defensive_player_draws),
            "defensive_team_draws": len(defensive_team_draws),
            "defenders": int(defensive_player_draws["canonical_player_id"].nunique()),
        },
        "draw_summaries": _draw_summaries(defensive_player_draws, defensive_team_draws),
        "defensive_constraint_invariants": invariants,
        "predeclared_contract": asdict(config),
        "research_gate_results": {
            **research_gates,
            "passes_all": all(research_gates.values()),
        },
        "phase4_dependency": {
            "eligible": phase4_qualified,
            "status": "qualified" if phase4_qualified else "blocked",
        },
        "phase5_3_dependency": {
            "defensive_coupled_draw_input_accepted": True,
            "eligible": False,
            "status": "blocked",
            "blockers": [
                *([] if phase4_qualified else ["Phase 4.2 game-environment readiness remains blocked"]),
                "a separate defensive pricing and calibration contract is required",
                "timestamp-matched prospective defensive quotes are unavailable",
            ],
        },
        "family_readiness": {"defensive": False},
        "promotion": {
            "eligible": False,
            "decision": "do_not_promote",
            "stake_units": 0,
            "blockers": [
                *([] if phase4_qualified else ["Phase 4.2 game-environment readiness remains blocked"]),
                "defensive pricing and calibration are not implemented",
                "prospective fixed-cutoff evidence is incomplete",
                "this zero-stake extension cannot authorize wagering",
            ],
        },
    }
    input_manifest = {
        "schema_version": 1,
        "coupling_version": NFL_DEFENSIVE_COUPLING_VERSION,
        "config": asdict(config),
        "offensive_player_draws_sha256": coupled_frame_sha256(offensive_players),
        "offensive_team_draws_sha256": coupled_frame_sha256(offensive_teams),
        "defensive_opportunity_projection_sha256": coupled_frame_sha256(defenders),
        "phase5_2_readiness_card_sha256": phase5_2_review["readiness_card_sha256"],
        "defensive_opportunity_readiness_card_sha256": opportunity_review[
            "readiness_card_sha256"
        ],
        "phase4_dependency_qualified": phase4_qualified,
        "sportsbook_prices_used": False,
    }
    metrics["input_provenance"] = {
        **input_manifest,
        "input_manifest_sha256": coupled_json_sha256(input_manifest),
        "defensive_player_draws_sha256": coupled_frame_sha256(defensive_player_draws),
        "defensive_team_draws_sha256": coupled_frame_sha256(defensive_team_draws),
    }
    return NFLDefensiveCouplingResult(
        defensive_player_draws=defensive_player_draws,
        defensive_team_draws=defensive_team_draws,
        metrics=metrics,
        input_manifest=input_manifest,
        source_commit=source_commit,
        evidence_kind=evidence_kind,
    )


def save_nfl_defensive_coupling_artifacts(
    result: NFLDefensiveCouplingResult,
    output_dir: Path,
) -> NFLDefensiveCouplingArtifactFiles:
    """Write create-once, non-executable defensive draw artifacts."""

    try:
        output_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise NFLDefensiveCouplingContractError(
            "defensive coupling artifact directory already exists"
        ) from exc
    paths = {
        "defensive_player_draws.csv": output_dir / "defensive_player_draws.csv",
        "defensive_team_draws.csv": output_dir / "defensive_team_draws.csv",
        "metrics.json": output_dir / "metrics.json",
        "input_manifest.json": output_dir / "input_manifest.json",
    }
    result.defensive_player_draws.to_csv(
        paths["defensive_player_draws.csv"], index=False, lineterminator="\n"
    )
    result.defensive_team_draws.to_csv(
        paths["defensive_team_draws.csv"], index=False, lineterminator="\n"
    )
    _write_json(paths["metrics.json"], result.metrics)
    _write_json(paths["input_manifest.json"], result.input_manifest)
    hashes = {name: _file_sha256(path) for name, path in paths.items()}
    provenance = {
        "schema_version": 1,
        "coupling_version": NFL_DEFENSIVE_COUPLING_VERSION,
        "evidence_kind": result.evidence_kind,
        "source_commit": result.source_commit,
        "operating_mode": NFL_DEFENSIVE_COUPLING_OPERATING_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "sportsbook_prices_used": False,
        "serialized_model_written": False,
        "phase4_dependency_qualified": result.input_manifest["phase4_dependency_qualified"],
        "files": {name: {"sha256": digest} for name, digest in sorted(hashes.items())},
    }
    provenance_path = output_dir / "provenance.json"
    _write_json(provenance_path, provenance)
    hashes["provenance.json"] = _file_sha256(provenance_path)
    return NFLDefensiveCouplingArtifactFiles(
        output_dir=str(output_dir),
        files={
            **{name: str(path) for name, path in paths.items()},
            "provenance.json": str(provenance_path),
        },
        hashes=dict(sorted(hashes.items())),
    )


def defensive_coupling_projection_sha256(frame: pd.DataFrame) -> str:
    """Hash only the allowlisted defensive prediction fields used by coupling."""

    return coupled_frame_sha256(_validate_defensive_predictions(frame))


def _validate_offensive_player_draws(frame: pd.DataFrame) -> pd.DataFrame:
    _require_columns(frame, _OFFENSIVE_PLAYER_DRAW_COLUMNS, "offensive player draws")
    canonical = frame[list(sorted(_OFFENSIVE_PLAYER_DRAW_COLUMNS))].copy()
    if canonical.duplicated(
        ["canonical_event_id", "simulation_id", "canonical_player_id"]
    ).any():
        raise NFLDefensiveCouplingContractError(
            "offensive player draws contain duplicate player keys"
        )
    for column in ("season", "week", "simulation_id"):
        canonical[column] = _integer_series(canonical[column], column)
    canonical["interceptions"] = _nonnegative_numeric(
        canonical["interceptions"], "offensive player interceptions"
    )
    if not np.equal(canonical["interceptions"], np.floor(canonical["interceptions"])).all():
        raise NFLDefensiveCouplingContractError("offensive interceptions must be integers")
    _require_zero_stake(canonical, "offensive player draws")
    return canonical.sort_values(
        ["canonical_event_id", "simulation_id", "team"]
    ).reset_index(drop=True)


def _validate_offensive_team_draws(frame: pd.DataFrame) -> pd.DataFrame:
    _require_columns(frame, _OFFENSIVE_TEAM_DRAW_COLUMNS, "offensive team draws")
    canonical = frame[list(sorted(_OFFENSIVE_TEAM_DRAW_COLUMNS))].copy()
    keys = ["canonical_event_id", "simulation_id", "team"]
    if canonical.duplicated(keys).any():
        raise NFLDefensiveCouplingContractError("offensive team draws contain duplicate keys")
    for column in ("season", "week", "simulation_id"):
        canonical[column] = _integer_series(canonical[column], column)
    for column in (
        "team_pass_attempts",
        "team_rush_attempts",
        "team_receptions",
        "team_score",
        "opponent_score",
    ):
        canonical[column] = _nonnegative_numeric(canonical[column], column)
        if not np.equal(canonical[column], np.floor(canonical[column])).all():
            raise NFLDefensiveCouplingContractError(f"{column} must contain integers")
    if (canonical["team_receptions"] > canonical["team_pass_attempts"]).any():
        raise NFLDefensiveCouplingContractError("team receptions exceed pass attempts")
    _require_zero_stake(canonical, "offensive team draws")
    return canonical.sort_values(keys).reset_index(drop=True)


def _validate_defensive_predictions(frame: pd.DataFrame) -> pd.DataFrame:
    _require_columns(frame, _DEFENSIVE_PREDICTION_COLUMNS, "defensive opportunity predictions")
    canonical = frame[list(sorted(_DEFENSIVE_PREDICTION_COLUMNS))].copy()
    keys = ["canonical_event_id", "canonical_player_id"]
    if canonical.duplicated(keys).any():
        raise NFLDefensiveCouplingContractError("defensive predictions contain duplicate players")
    for column in ("season", "week", "training_season_max"):
        canonical[column] = _integer_series(canonical[column], column)
    if (canonical["training_season_max"] >= canonical["season"]).any():
        raise NFLDefensiveCouplingContractError("defensive prediction training reaches test season")
    for column in ("p_active", "p_primary_role"):
        canonical[column] = pd.to_numeric(canonical[column], errors="raise")
        if not canonical[column].between(0, 1).all():
            raise NFLDefensiveCouplingContractError(f"{column} must be a probability")
    for column in (
        "pred_defense_snaps_mean",
        "pred_defense_snap_pct_mean",
        "pred_defensive_interceptions_per_defense_snap",
        "pred_sacks_per_defense_snap",
        "pred_solo_tackles_per_defense_snap",
        "pred_tackles_assists_per_defense_snap",
    ):
        canonical[column] = _nonnegative_numeric(canonical[column], column)
    if (canonical["pred_defense_snap_pct_mean"] > 1).any():
        raise NFLDefensiveCouplingContractError("predicted defensive snap share exceeds one")
    if not set(canonical["position_group"].astype(str)) <= {"DB", "DL", "LB"}:
        raise NFLDefensiveCouplingContractError("unsupported defensive position group")
    expected_players = "nfl:player:" + canonical["nflverse_player_id"].astype(str)
    if not (canonical["canonical_player_id"].astype(str) == expected_players).all():
        raise NFLDefensiveCouplingContractError("canonical player identity is inconsistent")
    _require_zero_stake(canonical, "defensive opportunity predictions")
    return canonical.sort_values(keys).reset_index(drop=True)


def _review_phase5_2_card(
    card: dict[str, Any],
    *,
    offensive_player_draws: pd.DataFrame,
    offensive_team_draws: pd.DataFrame,
    evidence_kind: str,
) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise NFLDefensiveCouplingContractError("Phase 5.2 readiness card must be a JSON object")
    if card.get("stakes_enabled") is not False or float(card.get("stake_units", math.nan)) != 0:
        raise NFLDefensiveCouplingContractError("Phase 5.2 readiness card is not zero-stake")
    decision = card.get("implementation_gate_decision")
    if not isinstance(decision, dict) or decision.get("passes_all") is not True:
        raise NFLDefensiveCouplingContractError("Phase 5.2 implementation gates are not accepted")
    evidence = card.get("synthetic_contract_evidence")
    hashes = evidence.get("canonical_output_sha256") if isinstance(evidence, dict) else None
    if not isinstance(hashes, dict):
        raise NFLDefensiveCouplingContractError("Phase 5.2 card lacks output hashes")
    if hashes.get("player_draws") != coupled_frame_sha256(offensive_player_draws):
        raise NFLDefensiveCouplingContractError("Phase 5.2 player draw hash differs")
    if hashes.get("team_draws") != coupled_frame_sha256(offensive_team_draws):
        raise NFLDefensiveCouplingContractError("Phase 5.2 team draw hash differs")
    dependency = card.get("phase4_game_environment_dependency")
    if not isinstance(dependency, dict) or not isinstance(dependency.get("eligible"), bool):
        raise NFLDefensiveCouplingContractError("Phase 5.2 card lacks Phase 4 dependency status")
    phase4_qualified = bool(dependency["eligible"])
    if evidence_kind == "real_timestamp_matched" and not phase4_qualified:
        raise NFLDefensiveCouplingContractError(
            "real_timestamp_matched defensive coupling requires qualified Phase 4 draws"
        )
    return {
        "readiness_card_sha256": coupled_json_sha256(card),
        "phase4_dependency_qualified": phase4_qualified,
    }


def _review_defensive_opportunity_card(
    card: dict[str, Any],
    *,
    predictions: pd.DataFrame,
    evidence_kind: str,
) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise NFLDefensiveCouplingContractError(
            "defensive opportunity readiness card must be a JSON object"
        )
    if card.get("stakes_enabled") is not False or float(card.get("stake_units", math.nan)) != 0:
        raise NFLDefensiveCouplingContractError("defensive opportunity card is not zero-stake")
    decision = card.get("readiness_decision")
    if not isinstance(decision, dict) or decision.get("defensive_opportunity_input_accepted") is not True:
        raise NFLDefensiveCouplingContractError("defensive opportunity input is not accepted")
    source = card.get("source_provenance")
    if not isinstance(source, dict) or source.get(
        "coupling_projection_sha256"
    ) != coupled_frame_sha256(predictions):
        raise NFLDefensiveCouplingContractError("defensive opportunity prediction hash differs")
    if evidence_kind != "synthetic_fixture" and card.get("readiness_decision", {}).get(
        "scope"
    ) != "offline_phase5_1_research_input_only":
        raise NFLDefensiveCouplingContractError(
            "non-synthetic coupling requires real defensive opportunity evidence"
        )
    return {"readiness_card_sha256": coupled_json_sha256(card)}


def _validate_cross_input_identities(
    offensive_players: pd.DataFrame,
    offensive_teams: pd.DataFrame,
    defenders: pd.DataFrame,
) -> None:
    team_keys = set(
        zip(
            offensive_teams["canonical_event_id"].astype(str),
            offensive_teams["team"].astype(str),
            strict=True,
        )
    )
    defender_keys = set(
        zip(
            defenders["canonical_event_id"].astype(str),
            defenders["team"].astype(str),
            strict=True,
        )
    )
    if defender_keys != team_keys:
        raise NFLDefensiveCouplingContractError(
            "defensive predictions do not cover every simulated event-team"
        )
    draw_keys = set(
        zip(
            offensive_teams["canonical_event_id"].astype(str),
            offensive_teams["simulation_id"],
            offensive_teams["team"].astype(str),
            strict=True,
        )
    )
    player_keys = set(
        zip(
            offensive_players["canonical_event_id"].astype(str),
            offensive_players["simulation_id"],
            offensive_players["team"].astype(str),
            strict=True,
        )
    )
    if not draw_keys <= player_keys:
        raise NFLDefensiveCouplingContractError(
            "offensive player draws do not cover every simulated team draw"
        )
    team_index = offensive_teams.set_index(["canonical_event_id", "simulation_id", "team"])
    for _, player in offensive_players.iterrows():
        key = (
            str(player["canonical_event_id"]),
            int(player["simulation_id"]),
            str(player["team"]),
        )
        expected = team_index.loc[key]
        for column in (
            "nflverse_game_id",
            "season",
            "week",
            "opponent",
            "environment_evidence_kind",
        ):
            if str(player[column]) != str(expected[column]):
                raise NFLDefensiveCouplingContractError(
                    f"offensive player and team {column} identities differ"
                )
    for _, group in offensive_teams.groupby(
        ["canonical_event_id", "simulation_id"], sort=True
    ):
        if len(group) != 2:
            raise NFLDefensiveCouplingContractError("each event draw must contain two teams")
        rows = list(group.to_dict("records"))
        if rows[0]["team"] != rows[1]["opponent"] or rows[1]["team"] != rows[0]["opponent"]:
            raise NFLDefensiveCouplingContractError("team draw opponents are not reciprocal")
        if (
            rows[0]["team_score"] != rows[1]["opponent_score"]
            or rows[1]["team_score"] != rows[0]["opponent_score"]
        ):
            raise NFLDefensiveCouplingContractError("team draw scores are not reciprocal")
        for column in (
            "nflverse_game_id",
            "season",
            "week",
            "cutoff_role",
            "as_of",
            "environment_model_version",
            "environment_evidence_kind",
            "phase4_model_card_sha256",
        ):
            if str(rows[0][column]) != str(rows[1][column]):
                raise NFLDefensiveCouplingContractError(
                    f"team draw changes {column} between opponents"
                )
    event_identity = offensive_teams.groupby("canonical_event_id")
    for event_id, group in event_identity:
        if group["team"].nunique() != 2:
            raise NFLDefensiveCouplingContractError("each simulated event must contain two teams")
        for column in ("nflverse_game_id", "season", "week"):
            if group[column].astype(str).nunique() != 1:
                raise NFLDefensiveCouplingContractError(f"team draws change {column} within event")
        expected_teams = set(group["team"].astype(str))
        selected = defenders[defenders["canonical_event_id"] == event_id]
        if set(selected["team"].astype(str)) != expected_teams:
            raise NFLDefensiveCouplingContractError("defender teams disagree with simulated event")
        for _, defender in selected.iterrows():
            if {str(defender["team"]), str(defender["opponent"])} != expected_teams:
                raise NFLDefensiveCouplingContractError("defender opponent identity is inconsistent")
            for column in ("nflverse_game_id", "season", "week"):
                if str(defender[column]) != str(group.iloc[0][column]):
                    raise NFLDefensiveCouplingContractError(
                        f"defender and offensive {column} identities differ"
                    )
    if (
        defenders.groupby(["canonical_event_id", "team"])["training_season_max"]
        .nunique()
        .gt(1)
        .any()
    ):
        raise NFLDefensiveCouplingContractError(
            "defensive training season changes within an event-team"
        )


def _simulate_defense(
    offensive_players: pd.DataFrame,
    offensive_teams: pd.DataFrame,
    defenders: pd.DataFrame,
    *,
    config: NFLDefensiveCouplingConfig,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    offensive_interceptions = (
        offensive_players.groupby(["canonical_event_id", "simulation_id", "team"])[
            "interceptions"
        ]
        .sum()
        .to_dict()
    )
    player_outputs: list[dict[str, Any]] = []
    team_outputs: list[dict[str, Any]] = []
    team_index = offensive_teams.set_index(["canonical_event_id", "simulation_id", "team"])
    for (event_id, simulation_id, defense_team), offense in team_index.iterrows():
        opponent = str(offense["opponent"])
        opponent_offense = team_index.loc[(event_id, simulation_id, opponent)]
        team_defenders = defenders[
            (defenders["canonical_event_id"] == event_id)
            & (defenders["team"] == defense_team)
        ].sort_values("canonical_player_id")
        rng = np.random.default_rng(
            _simulation_seed(config.random_seed, str(event_id), int(simulation_id), str(defense_team))
        )
        active = {
            str(row["canonical_player_id"]): bool(
                rng.random() < _probability(row["p_active"])
            )
            for _, row in team_defenders.iterrows()
        }
        defensive_plays = int(
            opponent_offense["team_pass_attempts"] + opponent_offense["team_rush_attempts"]
        )
        snap_slots = defensive_plays * config.defenders_per_play
        active_ids = [
            str(row["canonical_player_id"])
            for _, row in team_defenders.iterrows()
            if active[str(row["canonical_player_id"])]
        ]
        snap_weights = [
            _finite_or_zero(row["pred_defense_snaps_mean"])
            * (0.5 + 0.5 * _probability(row["p_primary_role"]))
            for _, row in team_defenders.iterrows()
            if active[str(row["canonical_player_id"])]
        ]
        defense_snaps = _allocate_count(
            snap_slots,
            active_ids,
            snap_weights,
            rng=rng,
            capacities={player_id: defensive_plays for player_id in active_ids},
        )
        lookup = {
            str(row["canonical_player_id"]): row for _, row in team_defenders.iterrows()
        }
        opponent_interceptions = int(
            offensive_interceptions.get((event_id, simulation_id, opponent), 0)
        )
        interception_weights = [
            defense_snaps[player_id]
            * _finite_or_zero(
                lookup[player_id]["pred_defensive_interceptions_per_defense_snap"]
            )
            for player_id in active_ids
        ]
        interceptions = _allocate_count(
            opponent_interceptions,
            active_ids,
            interception_weights,
            rng=rng,
        )
        expected_sacks = sum(
            defense_snaps[player_id]
            * _finite_or_zero(lookup[player_id]["pred_sacks_per_defense_snap"])
            for player_id in active_ids
        )
        sack_events = min(
            int(opponent_offense["team_pass_attempts"]),
            int(rng.poisson(max(0.0, expected_sacks))),
        )
        sacks = _allocate_sacks(
            sack_events,
            active_ids,
            [
                defense_snaps[player_id]
                * _finite_or_zero(lookup[player_id]["pred_sacks_per_defense_snap"])
                for player_id in active_ids
            ],
            half_sack_probability=config.half_sack_event_probability,
            rng=rng,
        )
        tackle_events = int(
            opponent_offense["team_rush_attempts"]
            + opponent_offense["team_receptions"]
            + sack_events
        )
        solo_weights = [
            defense_snaps[player_id]
            * _finite_or_zero(lookup[player_id]["pred_solo_tackles_per_defense_snap"])
            for player_id in active_ids
        ]
        expected_solo = sum(solo_weights)
        solo_total = min(tackle_events, int(rng.poisson(max(0.0, expected_solo))))
        solo = _allocate_count(solo_total, active_ids, solo_weights, rng=rng)
        combined_weights = [
            defense_snaps[player_id]
            * _finite_or_zero(lookup[player_id]["pred_tackles_assists_per_defense_snap"])
            for player_id in active_ids
        ]
        expected_combined = sum(combined_weights)
        max_combined = tackle_events * (1 + config.maximum_assist_credits_per_tackle_event)
        combined_total = min(
            max_combined,
            max(solo_total, int(rng.poisson(max(0.0, expected_combined)))),
        )
        additional = _allocate_count(
            combined_total - solo_total,
            active_ids,
            combined_weights,
            rng=rng,
        )
        combined = {
            player_id: solo.get(player_id, 0) + additional.get(player_id, 0)
            for player_id in active_ids
        }
        identity = _draw_identity(
            offense,
            opponent_offense=opponent_offense,
            event_id=str(event_id),
            simulation_id=int(simulation_id),
            team=str(defense_team),
        )
        identity["defensive_plays"] = defensive_plays
        for _, defender in team_defenders.iterrows():
            player_id = str(defender["canonical_player_id"])
            player_outputs.append(
                {
                    **identity,
                    "canonical_player_id": player_id,
                    "nflverse_player_id": str(defender["nflverse_player_id"]),
                    "position_group": str(defender["position_group"]),
                    "simulated_defensive_active": active[player_id],
                    "defense_snaps": defense_snaps.get(player_id, 0),
                    "defensive_interceptions": interceptions.get(player_id, 0),
                    "sacks": sacks.get(player_id, 0.0),
                    "solo_tackles": solo.get(player_id, 0),
                    "tackles_assists": combined.get(player_id, 0),
                    "operating_mode": NFL_DEFENSIVE_COUPLING_OPERATING_MODE,
                    "stake_units": 0.0,
                }
            )
        modeled_snaps = sum(defense_snaps.values())
        modeled_interceptions = sum(interceptions.values())
        team_outputs.append(
            {
                **identity,
                "defensive_plays": defensive_plays,
                "defensive_snap_slots": snap_slots,
                "modeled_player_defense_snaps": modeled_snaps,
                "other_defense_snaps": snap_slots - modeled_snaps,
                "opponent_offensive_interceptions": opponent_interceptions,
                "modeled_player_defensive_interceptions": modeled_interceptions,
                "other_defensive_interceptions": opponent_interceptions
                - modeled_interceptions,
                "team_sacks": float(sum(sacks.values())),
                "tackle_events": tackle_events,
                "team_solo_tackles": int(sum(solo.values())),
                "team_tackles_assists": int(sum(combined.values())),
                "operating_mode": NFL_DEFENSIVE_COUPLING_OPERATING_MODE,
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


def _allocate_sacks(
    sack_events: int,
    candidates: list[str],
    weights: list[float],
    *,
    half_sack_probability: float,
    rng: np.random.Generator,
) -> dict[str, float]:
    output = {candidate: 0.0 for candidate in candidates}
    if sack_events <= 0 or not candidates:
        return output
    probabilities = _probability_weights(weights)
    for _ in range(sack_events):
        if len(candidates) >= 2 and rng.random() < half_sack_probability:
            selected = rng.choice(len(candidates), size=2, replace=False, p=probabilities)
            for index in selected:
                output[candidates[int(index)]] += 0.5
        else:
            index = int(rng.choice(len(candidates), p=probabilities))
            output[candidates[index]] += 1.0
    return output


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
    safe_weights[~np.isfinite(safe_weights)] = 0
    safe_weights = np.maximum(safe_weights, 0)
    if not safe_weights.any():
        return output
    probabilities = safe_weights / safe_weights.sum()
    if capacities is None:
        values = rng.multinomial(total, probabilities)
        return {candidate: int(values[index]) for index, candidate in enumerate(candidates)}
    remaining = min(total, sum(max(0, int(capacities.get(value, 0))) for value in candidates))
    while remaining > 0:
        eligible = [
            index
            for index, candidate in enumerate(candidates)
            if output[candidate] < max(0, int(capacities.get(candidate, 0)))
        ]
        if not eligible:
            break
        selected_weights = safe_weights[eligible]
        if not selected_weights.any():
            break
        selected = eligible[
            int(rng.choice(len(eligible), p=selected_weights / selected_weights.sum()))
        ]
        output[candidates[selected]] += 1
        remaining -= 1
    return output


def _probability_weights(weights: list[float]) -> np.ndarray:
    values = np.asarray(weights, dtype=float)
    values[~np.isfinite(values)] = 0
    values = np.maximum(values, 0)
    if not values.any():
        values = np.ones(len(weights), dtype=float)
    return values / values.sum()


def _invariant_metrics(
    players: pd.DataFrame,
    teams: pd.DataFrame,
    *,
    config: NFLDefensiveCouplingConfig,
) -> dict[str, bool]:
    player_groups = players.groupby(["canonical_event_id", "simulation_id", "team"])
    modeled = player_groups[
        ["defense_snaps", "defensive_interceptions", "sacks", "solo_tackles", "tackles_assists"]
    ].sum()
    team_index = teams.set_index(["canonical_event_id", "simulation_id", "team"])
    checks = {
        "unique_defensive_player_draws": not players.duplicated(
            ["canonical_event_id", "simulation_id", "canonical_player_id"]
        ).any(),
        "unique_defensive_team_draws": not teams.duplicated(
            ["canonical_event_id", "simulation_id", "team"]
        ).any(),
        "two_teams_per_event_draw": bool(
            (teams.groupby(["canonical_event_id", "simulation_id"]).size() == 2).all()
        ),
        "individual_snaps_not_above_plays": bool(
            (players["defense_snaps"] <= players["defensive_plays"]).all()
        ),
        "defensive_snap_slots_conserved": bool(
            (
                teams["modeled_player_defense_snaps"] + teams["other_defense_snaps"]
                == teams["defensive_snap_slots"]
            ).all()
        ),
        "modeled_snap_sum_matches_players": bool(
            (modeled["defense_snaps"] == team_index["modeled_player_defense_snaps"]).all()
        ),
        "opponent_interceptions_conserved": bool(
            (
                teams["modeled_player_defensive_interceptions"]
                + teams["other_defensive_interceptions"]
                == teams["opponent_offensive_interceptions"]
            ).all()
        ),
        "modeled_interception_sum_matches_players": bool(
            (
                modeled["defensive_interceptions"]
                == team_index["modeled_player_defensive_interceptions"]
            ).all()
        ),
        "sacks_coupled_to_pass_volume": bool(
            (teams["team_sacks"] <= teams["opponent_team_pass_attempts"]).all()
        ),
        "sack_credits_match_players": bool((modeled["sacks"] == team_index["team_sacks"]).all()),
        "half_sacks_preserved": bool(np.isclose((players["sacks"] * 2) % 1, 0).all()),
        "solo_tackles_match_players": bool(
            (modeled["solo_tackles"] == team_index["team_solo_tackles"]).all()
        ),
        "combined_tackles_match_players": bool(
            (modeled["tackles_assists"] == team_index["team_tackles_assists"]).all()
        ),
        "solo_not_above_combined": bool(
            (players["solo_tackles"] <= players["tackles_assists"]).all()
        ),
        "combined_tackles_bounded_by_events": bool(
            (
                teams["team_tackles_assists"]
                <= teams["tackle_events"]
                * (1 + config.maximum_assist_credits_per_tackle_event)
            ).all()
        ),
        "zero_stake": float(players["stake_units"].sum()) == 0
        and float(teams["stake_units"].sum()) == 0,
    }
    return {**checks, "passes_all": all(checks.values())}


def _draw_summaries(players: pd.DataFrame, teams: pd.DataFrame) -> dict[str, Any]:
    return {
        "player_means": {
            target: float(players[target].mean())
            for target in ("defense_snaps", *_DEFENSIVE_STATS)
        },
        "team_means": {
            target: float(teams[target].mean())
            for target in (
                "defensive_plays",
                "team_sacks",
                "team_solo_tackles",
                "team_tackles_assists",
                "other_defense_snaps",
                "other_defensive_interceptions",
            )
        },
    }


def _draw_identity(
    offense: pd.Series,
    *,
    opponent_offense: pd.Series,
    event_id: str,
    simulation_id: int,
    team: str,
) -> dict[str, Any]:
    return {
        "canonical_event_id": event_id,
        "nflverse_game_id": str(offense["nflverse_game_id"]),
        "season": int(offense["season"]),
        "week": int(offense["week"]),
        "simulation_id": simulation_id,
        "team": team,
        "opponent": str(offense["opponent"]),
        "team_score": int(offense["team_score"]),
        "opponent_score": int(offense["opponent_score"]),
        "opponent_team_pass_attempts": int(opponent_offense["team_pass_attempts"]),
        "cutoff_role": str(offense["cutoff_role"]),
        "as_of": offense["as_of"],
        "environment_model_version": str(offense["environment_model_version"]),
        "environment_evidence_kind": str(offense["environment_evidence_kind"]),
        "phase4_model_card_sha256": str(offense["phase4_model_card_sha256"]),
    }


def _simulation_seed(base: int, event_id: str, simulation_id: int, team: str) -> int:
    payload = f"{NFL_DEFENSIVE_COUPLING_VERSION}:{base}:{event_id}:{simulation_id}:{team}"
    return int(hashlib.sha256(payload.encode()).hexdigest()[:16], 16)


def _probability(value: object) -> float:
    parsed = _finite_or_zero(value)
    return float(np.clip(parsed, 0, 1))


def _finite_or_zero(value: object) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0.0
    return parsed if math.isfinite(parsed) else 0.0


def _integer_series(values: pd.Series, label: str) -> pd.Series:
    parsed = pd.to_numeric(values, errors="raise")
    if parsed.isna().any() or not np.isfinite(parsed).all() or not np.equal(parsed, np.floor(parsed)).all():
        raise NFLDefensiveCouplingContractError(f"{label} must contain finite integers")
    if (parsed < 0).any():
        raise NFLDefensiveCouplingContractError(f"{label} must be nonnegative")
    return parsed.astype(int)


def _nonnegative_numeric(values: pd.Series, label: str) -> pd.Series:
    try:
        parsed = pd.to_numeric(values, errors="raise").astype(float)
    except (TypeError, ValueError) as exc:
        raise NFLDefensiveCouplingContractError(f"{label} must be numeric") from exc
    if parsed.isna().any() or not np.isfinite(parsed).all() or (parsed < 0).any():
        raise NFLDefensiveCouplingContractError(f"{label} must be finite and nonnegative")
    return parsed


def _require_zero_stake(frame: pd.DataFrame, label: str) -> None:
    if set(frame["operating_mode"].astype(str)) != {NFL_DEFENSIVE_COUPLING_OPERATING_MODE}:
        raise NFLDefensiveCouplingContractError(f"{label} escaped zero-stake mode")
    stake = pd.to_numeric(frame["stake_units"], errors="coerce").to_numpy(float)
    if not np.isfinite(stake).all() or not np.allclose(stake, 0):
        raise NFLDefensiveCouplingContractError(f"{label} contains a nonzero or invalid stake")


def _require_columns(frame: pd.DataFrame, required: Iterable[str], label: str) -> None:
    missing = sorted(set(required) - set(frame.columns))
    if missing:
        raise NFLDefensiveCouplingContractError(f"{label} missing columns: " + ", ".join(missing))
    if frame.empty:
        raise NFLDefensiveCouplingContractError(f"{label} cannot be empty")


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
