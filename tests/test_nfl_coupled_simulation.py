from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.coupled_simulation import (
    NFL_COUPLED_OPERATING_MODE,
    NFLCoupledSimulationConfig,
    NFLCoupledSimulationContractError,
    build_nfl_efficiency_history,
    coupled_frame_sha256,
    coupled_json_sha256,
    run_nfl_coupled_simulation,
    save_nfl_coupled_simulation_artifacts,
)
from nfl_betting_bot.opportunity import nfl_opportunity_frame_sha256


SOURCE_COMMIT = "c" * 40


def test_coupled_simulation_preserves_team_and_player_constraints() -> None:
    inputs = _inputs()
    result = _run(inputs)

    assert result.metrics["team_constraint_invariants"]["passes_all"] is True
    assert result.metrics["research_gate_results"]["passes_all"] is True
    assert result.metrics["phase4_dependency"]["dependency_qualified"] is False
    assert result.metrics["error_decomposition"]["game_environment"]["status"] == (
        "unqualified_phase4_dependency"
    )
    assert result.metrics["promotion"]["eligible"] is False
    assert result.metrics["promotion"]["stake_units"] == 0
    assert set(result.metrics["family_readiness"]) == {
        "passing",
        "rushing",
        "receiving",
        "kicking",
        "touchdown",
        "defensive",
    }
    assert not any(row["eligible"] for row in result.metrics["family_readiness"].values())
    assert (result.player_draws["receptions"] <= result.player_draws["targets"]).all()
    assert (result.player_draws["completions"] <= result.player_draws["pass_attempts"]).all()
    assert (
        result.team_draws["team_passing_yards"]
        == result.team_draws["team_receiving_yards"]
    ).all()
    assert (
        result.team_draws["team_passing_tds"]
        == result.team_draws["team_receiving_tds"]
    ).all()
    assert (result.team_draws["reconciled_score"] == result.team_draws["team_score"]).all()
    assert result.player_draws["stake_units"].sum() == 0
    assert result.team_draws["stake_units"].sum() == 0


def test_simulation_is_order_invariant_and_reproducible() -> None:
    inputs = _inputs()
    first = _run(inputs)
    shuffled = {
        name: value.sample(frac=1, random_state=index).reset_index(drop=True)
        if isinstance(value, pd.DataFrame)
        else value
        for index, (name, value) in enumerate(inputs.items())
    }
    second = _run(shuffled)

    assert coupled_frame_sha256(first.player_draws) == coupled_frame_sha256(
        second.player_draws
    )
    assert coupled_frame_sha256(first.team_draws) == coupled_frame_sha256(second.team_draws)
    assert first.input_manifest == second.input_manifest


def test_test_season_efficiency_outcomes_cannot_change_draws() -> None:
    inputs = _inputs()
    original = _run(inputs)
    changed = dict(inputs)
    changed["player_stats"] = inputs["player_stats"].copy()
    selected = changed["player_stats"]["season"] == 2024
    changed["player_stats"].loc[
        selected,
        [
            "completions",
            "passing_yards",
            "passing_tds",
            "interceptions",
            "rushing_yards",
            "rushing_tds",
            "receptions",
            "receiving_yards",
            "receiving_tds",
        ],
    ] = 0
    changed["kicking_stats"] = inputs["kicking_stats"].copy()
    selected_kickers = changed["kicking_stats"]["season"] == 2024
    changed["kicking_stats"].loc[selected_kickers, ["fg_made", "pat_made"]] = 0
    adversarial = _run(changed)

    pd.testing.assert_frame_equal(original.efficiency_predictions, adversarial.efficiency_predictions)
    pd.testing.assert_frame_equal(original.player_draws, adversarial.player_draws)
    pd.testing.assert_frame_equal(original.team_draws, adversarial.team_draws)
    assert (
        original.metrics["error_decomposition"]["conditional_efficiency"]
        != adversarial.metrics["error_decomposition"]["conditional_efficiency"]
    )


def test_blocked_phase4_card_cannot_be_called_real_timestamp_matched() -> None:
    inputs = _inputs()
    inputs["phase5_1_card"] = {**inputs["phase5_1_card"], "evidence_kind": "real_nflverse"}

    with pytest.raises(
        NFLCoupledSimulationContractError,
        match="requires an eligible Phase 4 dependency",
    ):
        _run(inputs, evidence_kind="real_timestamp_matched")


def test_eligible_phase4_card_requires_real_verified_passing_evidence() -> None:
    inputs = _inputs()
    spoofed = dict(inputs)
    spoofed["phase4_card"] = {
        **inputs["phase4_card"],
        "phase5_game_environment_dependency": {
            "eligible": True,
            "status": "reviewed",
            "blockers": [],
        },
    }
    spoofed["environment"] = inputs["environment"].copy()
    spoofed["environment"]["phase4_model_card_sha256"] = coupled_json_sha256(
        spoofed["phase4_card"]
    )
    spoofed["phase5_1_card"] = {
        **inputs["phase5_1_card"],
        "evidence_kind": "real_nflverse",
    }
    with pytest.raises(NFLCoupledSimulationContractError, match="real_timestamp_matched"):
        _run(spoofed, evidence_kind="real_timestamp_matched")

    qualified = dict(spoofed)
    qualified["phase4_card"] = {
        **spoofed["phase4_card"],
        "evidence_kind": "real_timestamp_matched",
        "artifact_integrity": {"verified": True},
        "statistical_gate_decision": {"passes_all": True},
    }
    qualified["environment"] = inputs["environment"].copy()
    qualified["environment"]["phase4_model_card_sha256"] = coupled_json_sha256(
        qualified["phase4_card"]
    )
    qualified["environment"]["environment_evidence_kind"] = "real_timestamp_matched"
    qualified["phase5_1_card"] = {
        **inputs["phase5_1_card"],
        "evidence_kind": "real_nflverse",
    }

    result = _run(qualified, evidence_kind="real_timestamp_matched")

    assert result.metrics["phase4_dependency"]["dependency_qualified"] is True
    assert result.metrics["promotion"]["eligible"] is False


def test_post_kickoff_or_realized_environment_data_fails_closed() -> None:
    inputs = _inputs()
    late = dict(inputs)
    late["environment"] = inputs["environment"].copy()
    late["environment"]["as_of"] = late["environment"]["canonical_event_start"]
    with pytest.raises(NFLCoupledSimulationContractError, match="post-kickoff"):
        _run(late)

    wrong_role = dict(inputs)
    wrong_role["environment"] = inputs["environment"].copy()
    wrong_role["environment"]["as_of"] = "2024-09-07T17:01:00Z"
    with pytest.raises(NFLCoupledSimulationContractError, match="t24 cutoff"):
        _run(wrong_role)

    leaked = dict(inputs)
    leaked["environment"] = inputs["environment"].copy()
    leaked["environment"]["home_score"] = 27
    with pytest.raises(NFLCoupledSimulationContractError, match="realized/market columns"):
        _run(leaked)


def test_extra_upstream_outcomes_are_excluded_from_simulation_contract() -> None:
    inputs = _inputs()
    inputs["player_predictions"]["label_active"] = 1.0
    inputs["player_predictions"]["passing_yards"] = 999.0
    inputs["team_predictions"]["team_pass_attempts"] = 999.0
    inputs["phase5_1_card"] = _phase5_1_card(
        inputs["player_predictions"], inputs["team_predictions"]
    )
    original = _run(inputs)
    inputs["player_predictions"]["label_active"] = 0.0
    inputs["player_predictions"]["passing_yards"] = 0.0
    inputs["team_predictions"]["team_pass_attempts"] = 0.0
    inputs["phase5_1_card"] = _phase5_1_card(
        inputs["player_predictions"], inputs["team_predictions"]
    )
    changed = _run(inputs)

    pd.testing.assert_frame_equal(original.player_draws, changed.player_draws)
    pd.testing.assert_frame_equal(original.team_draws, changed.team_draws)
    assert (
        original.input_manifest["player_opportunity_predictions_sha256"]
        == changed.input_manifest["player_opportunity_predictions_sha256"]
    )
    assert (
        original.input_manifest["team_volume_predictions_sha256"]
        == changed.input_manifest["team_volume_predictions_sha256"]
    )


def test_schema_identity_and_model_card_drift_fail_closed() -> None:
    inputs = _inputs()
    missing = dict(inputs)
    missing["player_predictions"] = inputs["player_predictions"].drop(
        columns="pred_targets_mean"
    )
    with pytest.raises(NFLCoupledSimulationContractError, match="missing columns"):
        _run(missing)

    wrong_hash = dict(inputs)
    wrong_hash["environment"] = inputs["environment"].copy()
    wrong_hash["environment"]["phase4_model_card_sha256"] = "0" * 64
    with pytest.raises(NFLCoupledSimulationContractError, match="model-card hash"):
        _run(wrong_hash)

    wrong_team = dict(inputs)
    wrong_team["player_predictions"] = inputs["player_predictions"].copy()
    wrong_team["player_predictions"].loc[0, "team"] = "NYJ"
    wrong_team["phase5_1_card"] = _phase5_1_card(
        wrong_team["player_predictions"], wrong_team["team_predictions"]
    )
    with pytest.raises(NFLCoupledSimulationContractError, match="player predictions"):
        _run(wrong_team)


def test_efficiency_source_schema_and_duplicate_drift_fail_closed() -> None:
    inputs = _inputs()
    with pytest.raises(NFLCoupledSimulationContractError, match="passing_yards"):
        build_nfl_efficiency_history(
            inputs["player_stats"].drop(columns="passing_yards"),
            inputs["kicking_stats"],
        )

    duplicate = pd.concat(
        [inputs["kicking_stats"], inputs["kicking_stats"].iloc[[0]]], ignore_index=True
    )
    with pytest.raises(NFLCoupledSimulationContractError, match="duplicate player-week"):
        build_nfl_efficiency_history(inputs["player_stats"], duplicate)


def test_artifacts_are_create_once_and_record_zero_provider_use(tmp_path: Path) -> None:
    result = _run(_inputs())
    output = tmp_path / "coupled"

    files = save_nfl_coupled_simulation_artifacts(result, output)
    provenance = json.loads((output / "provenance.json").read_text())

    assert set(files.hashes) == {
        "player_draws.csv",
        "team_draws.csv",
        "efficiency_predictions.csv",
        "metrics.json",
        "input_manifest.json",
        "provenance.json",
    }
    assert all(len(value) == 64 for value in files.hashes.values())
    assert provenance["provider_requests_made"] == 0
    assert provenance["paid_credits_used"] == 0
    assert provenance["stakes_enabled"] is False
    assert provenance["sportsbook_prices_used"] is False
    assert provenance["serialized_model_written"] is False
    assert provenance["phase4_dependency_qualified"] is False
    with pytest.raises(NFLCoupledSimulationContractError, match="already exists"):
        save_nfl_coupled_simulation_artifacts(result, output)


def test_coupled_simulation_cli_uses_injected_local_files_only(tmp_path: Path) -> None:
    inputs = _inputs(simulation_samples=12)
    paths: dict[str, Path] = {}
    for name in (
        "player_predictions",
        "team_predictions",
        "player_stats",
        "kicking_stats",
        "environment",
    ):
        path = tmp_path / f"{name}.parquet"
        inputs[name].to_parquet(path, index=False)
        paths[name] = path
    card_path = tmp_path / "phase4-card.json"
    card_path.write_text(json.dumps(inputs["phase4_card"]))
    phase5_card_path = tmp_path / "phase5-1-card.json"
    phase5_card_path.write_text(json.dumps(inputs["phase5_1_card"]))
    output = tmp_path / "artifacts"

    result = CliRunner().invoke(
        app,
        [
            "coupled-player-simulation",
            "--player-opportunity-predictions-file",
            str(paths["player_predictions"]),
            "--team-volume-predictions-file",
            str(paths["team_predictions"]),
            "--player-stats-file",
            str(paths["player_stats"]),
            "--kicking-stats-file",
            str(paths["kicking_stats"]),
            "--game-environment-draws-file",
            str(paths["environment"]),
            "--phase4-model-card-file",
            str(card_path),
            "--phase5-1-readiness-card-file",
            str(phase5_card_path),
            "--output-dir",
            str(output),
            "--evidence-kind",
            "synthetic_fixture",
            "--simulation-samples",
            "12",
            "--minimum-position-opportunities",
            "1",
            "--minimum-efficiency-availability",
            "0.5",
        ],
    )

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["operating_mode"] == NFL_COUPLED_OPERATING_MODE
    assert payload["stake_units"] == 0
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert payload["phase4_dependency"]["dependency_qualified"] is False
    assert payload["promotion"]["eligible"] is False
    assert (output / "provenance.json").exists()


def test_committed_readiness_record_accepts_only_the_implementation_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (
            root
            / "docs/model-cards/nfl-player-coupled-simulation-v0.1.0-readiness.json"
        ).read_text()
    )

    assert card["implementation_gate_decision"]["passes_all"] is True
    assert card["real_nflverse_schema_smoke"]["normalized_rows"] == 17640
    assert len(card["real_nflverse_schema_smoke"]["raw_asset_sha256"]) == 6
    assert card["phase4_game_environment_dependency"]["eligible"] is False
    assert not any(card["family_readiness"].values())
    assert card["provider_usage"]["the_odds_api_requests"] == 0
    assert card["provider_usage"]["paid_credits_used"] == 0
    assert card["promotion"]["eligible"] is False
    assert card["promotion"]["stake_units"] == 0


def _run(
    inputs: dict[str, object],
    *,
    evidence_kind: str = "synthetic_fixture",
):
    history = build_nfl_efficiency_history(
        inputs["player_stats"],
        inputs["kicking_stats"],
    )
    samples = int(inputs["environment"]["simulation_id"].nunique())
    return run_nfl_coupled_simulation(
        inputs["player_predictions"],
        inputs["team_predictions"],
        history,
        inputs["environment"],
        phase4_model_card=inputs["phase4_card"],
        phase5_1_readiness_card=inputs["phase5_1_card"],
        config=NFLCoupledSimulationConfig(
            simulation_samples=samples,
            minimum_position_opportunities=1,
            minimum_efficiency_availability=0.5,
            random_seed=17,
        ),
        evidence_kind=evidence_kind,
        source_commit=SOURCE_COMMIT,
    )


def _inputs(simulation_samples: int = 24) -> dict[str, object]:
    phase4_card = {
        "schema_version": 1,
        "model_card_version": "nfl-game-model-card-v0.1.0",
        "stakes_enabled": False,
        "stake_units": 0,
        "phase5_game_environment_dependency": {
            "eligible": False,
            "status": "blocked",
            "blockers": ["synthetic fixture only"],
        },
    }
    card_hash = coupled_json_sha256(phase4_card)
    event_id = "nfl:nflverse:2024_01_ARI_BUF"
    players = []
    positions = ("QB", "RB", "WR", "TE", "K")
    for team in ("ARI", "BUF"):
        for position in positions:
            player_id = f"00-{team.lower()}-{position.lower()}1"
            means = {
                "pass_attempts": 34.0 if position == "QB" else math.nan,
                "rush_attempts": 15.0 if position == "RB" else math.nan,
                "targets": 8.0 if position == "WR" else 5.0 if position == "TE" else 4.0 if position == "RB" else math.nan,
                "receptions": 5.0 if position == "WR" else 3.5 if position in {"TE", "RB"} else math.nan,
                "field_goal_attempts": 2.0 if position == "K" else math.nan,
                "extra_point_attempts": 3.0 if position == "K" else math.nan,
            }
            row = {
                "canonical_event_id": event_id,
                "nflverse_game_id": "2024_01_ARI_BUF",
                "canonical_player_id": f"nfl:player:{player_id}",
                "nflverse_player_id": player_id,
                "season": 2024,
                "week": 1,
                "team": team,
                "opponent": "BUF" if team == "ARI" else "ARI",
                "position": position,
                "training_season_max": 2023,
                "p_active": 0.98,
                "p_primary_role": 0.95,
                "operating_mode": NFL_COUPLED_OPERATING_MODE,
                "stake_units": 0.0,
            }
            for target, value in means.items():
                row[f"pred_{target}_mean"] = value
            players.append(row)
    team_predictions = []
    for team in ("ARI", "BUF"):
        team_predictions.append(
            {
                "canonical_event_id": event_id,
                "nflverse_game_id": "2024_01_ARI_BUF",
                "season": 2024,
                "week": 1,
                "team": team,
                "training_season_max": 2023,
                "pred_team_pass_attempts_mean": 34.0,
                "pred_team_rush_attempts_mean": 25.0,
                "pred_team_targets_mean": 31.0,
                "pred_team_field_goal_attempts_mean": 2.2,
                "pred_team_extra_point_attempts_mean": 2.8,
                "operating_mode": NFL_COUPLED_OPERATING_MODE,
                "stake_units": 0.0,
            }
        )
    player_stats = []
    kicking_stats = []
    for season in (2022, 2023, 2024):
        for team in ("ARI", "BUF"):
            for position in ("QB", "RB", "WR", "TE"):
                player_id = f"00-{team.lower()}-{position.lower()}1"
                player_stats.append(_player_stat(player_id, team, position, season))
            player_id = f"00-{team.lower()}-k1"
            kicking_stats.append(
                {
                    "season": season,
                    "week": 1,
                    "season_type": "REG",
                    "player_id": player_id,
                    "team": team,
                    "fg_made": 2,
                    "fg_att": 2,
                    "pat_made": 3,
                    "pat_att": 3,
                }
            )
    environment = pd.DataFrame(
        [
            {
                "canonical_event_id": event_id,
                "nflverse_game_id": "2024_01_ARI_BUF",
                "season": 2024,
                "week": 1,
                "simulation_id": simulation_id,
                "home_team": "BUF",
                "away_team": "ARI",
                "simulated_home_score": 20 + simulation_id % 9,
                "simulated_away_score": 17 + (simulation_id * 2) % 10,
                "canonical_event_start": "2024-09-08T17:00:00Z",
                "as_of": "2024-09-07T17:00:00Z",
                "cutoff_role": "t24",
                "environment_model_version": "nfl-game-distribution-v0.2.0",
                "environment_evidence_kind": "synthetic_fixture",
                "phase4_model_card_sha256": card_hash,
                "operating_mode": NFL_COUPLED_OPERATING_MODE,
                "stake_units": 0.0,
            }
            for simulation_id in range(simulation_samples)
        ]
    )
    player_prediction_frame = pd.DataFrame(players)
    team_prediction_frame = pd.DataFrame(team_predictions)
    return {
        "player_predictions": player_prediction_frame,
        "team_predictions": team_prediction_frame,
        "player_stats": pd.DataFrame(player_stats),
        "kicking_stats": pd.DataFrame(kicking_stats),
        "environment": environment,
        "phase4_card": phase4_card,
        "phase5_1_card": _phase5_1_card(player_prediction_frame, team_prediction_frame),
    }


def _phase5_1_card(
    player_predictions: pd.DataFrame,
    team_predictions: pd.DataFrame,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "evidence_kind": "synthetic_fixture",
        "operating_mode": NFL_COUPLED_OPERATING_MODE,
        "stakes_enabled": False,
        "stake_units": 0,
        "partition_manifest": {
            "player_predictions_sha256": nfl_opportunity_frame_sha256(player_predictions),
            "team_predictions_sha256": nfl_opportunity_frame_sha256(team_predictions),
        },
        "research_gate_decision": {"passes_all": True},
        "availability_boundaries": {"sportsbook_prices_used": False},
        "provider_usage": {"paid_credits_used": 0},
    }


def _player_stat(player_id: str, team: str, position: str, season: int) -> dict[str, object]:
    return {
        "player_id": player_id,
        "position": position,
        "recent_team": team,
        "opponent_team": "BUF" if team == "ARI" else "ARI",
        "season": season,
        "week": 1,
        "season_type": "REG",
        "completions": 22 if position == "QB" else 0,
        "attempts": 34 if position == "QB" else 0,
        "passing_yards": 255 if position == "QB" else 0,
        "passing_tds": 2 if position == "QB" else 0,
        "interceptions": 1 if position == "QB" else 0,
        "carries": 15 if position == "RB" else 1 if position == "WR" else 0,
        "rushing_yards": 63 if position == "RB" else 5 if position == "WR" else 0,
        "rushing_tds": 1 if position == "RB" else 0,
        "receptions": 5 if position == "WR" else 4 if position == "TE" else 3 if position == "RB" else 0,
        "targets": 8 if position == "WR" else 5 if position == "TE" else 4 if position == "RB" else 0,
        "receiving_yards": 72 if position == "WR" else 48 if position == "TE" else 26 if position == "RB" else 0,
        "receiving_tds": 1 if position in {"WR", "TE"} else 0,
    }
