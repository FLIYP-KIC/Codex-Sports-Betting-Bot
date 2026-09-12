from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.coupled_simulation import coupled_frame_sha256
from nfl_betting_bot.defensive_coupling import (
    NFL_DEFENSIVE_COUPLING_OPERATING_MODE,
    NFLDefensiveCouplingConfig,
    NFLDefensiveCouplingContractError,
    defensive_coupling_projection_sha256,
    run_nfl_defensive_coupling,
    save_nfl_defensive_coupling_artifacts,
)


SOURCE_COMMIT = "d" * 40


def test_defensive_draws_preserve_cross_team_and_player_constraints() -> None:
    result = _run(_inputs())
    invariants = result.metrics["defensive_constraint_invariants"]

    assert invariants["passes_all"] is True
    assert result.metrics["phase5_3_dependency"]["defensive_coupled_draw_input_accepted"]
    assert result.metrics["phase5_3_dependency"]["eligible"] is False
    assert result.metrics["family_readiness"]["defensive"] is False
    assert (result.defensive_player_draws["defense_snaps"] <= 60).all()
    assert (
        result.defensive_player_draws["solo_tackles"]
        <= result.defensive_player_draws["tackles_assists"]
    ).all()
    assert ((result.defensive_player_draws["sacks"] * 2) % 1 == 0).all()
    assert (result.defensive_player_draws["sacks"] == 0.5).any()
    assert result.defensive_player_draws["stake_units"].sum() == 0
    assert result.defensive_team_draws["stake_units"].sum() == 0

    offense = _inputs()["offensive_players"]
    offense_interceptions = offense.groupby(
        ["canonical_event_id", "simulation_id", "team"]
    )["interceptions"].sum()
    defense = result.defensive_team_draws.set_index(
        ["canonical_event_id", "simulation_id", "team"]
    )
    for (event_id, simulation_id, team), row in defense.iterrows():
        assert row["opponent_offensive_interceptions"] == offense_interceptions.loc[
            (event_id, simulation_id, row["opponent"])
        ]


def test_no_active_defenders_are_retained_in_explicit_residuals() -> None:
    inputs = _inputs()
    inputs["defenders"]["p_active"] = 0.0
    inputs["defensive_card"] = _defensive_card(inputs["defenders"])

    result = _run(inputs)

    assert result.metrics["defensive_constraint_invariants"]["passes_all"] is True
    assert result.defensive_player_draws["defense_snaps"].sum() == 0
    assert (
        result.defensive_team_draws["other_defense_snaps"]
        == result.defensive_team_draws["defensive_snap_slots"]
    ).all()


def test_zero_interception_weights_do_not_fabricate_a_player_assignment() -> None:
    inputs = _inputs()
    inputs["defenders"]["pred_defensive_interceptions_per_defense_snap"] = 0.0
    inputs["defensive_card"] = _defensive_card(inputs["defenders"])

    result = _run(inputs)

    assert result.defensive_player_draws["defensive_interceptions"].sum() == 0
    assert (
        result.defensive_team_draws["other_defensive_interceptions"]
        == result.defensive_team_draws["opponent_offensive_interceptions"]
    ).all()
    assert (
        result.defensive_team_draws["other_defensive_interceptions"]
        == result.defensive_team_draws["opponent_offensive_interceptions"]
    ).all()


def test_defensive_coupling_is_order_invariant_and_reproducible() -> None:
    inputs = _inputs()
    first = _run(inputs)
    shuffled = dict(inputs)
    for key in ("offensive_players", "offensive_teams", "defenders"):
        shuffled[key] = inputs[key].sample(frac=1, random_state=12).reset_index(drop=True)
    shuffled["phase5_2_card"] = _phase5_2_card(
        shuffled["offensive_players"], shuffled["offensive_teams"]
    )
    shuffled["defensive_card"] = _defensive_card(shuffled["defenders"])
    second = _run(shuffled)

    pd.testing.assert_frame_equal(first.defensive_player_draws, second.defensive_player_draws)
    pd.testing.assert_frame_equal(first.defensive_team_draws, second.defensive_team_draws)


def test_extra_realized_defensive_columns_cannot_change_draws() -> None:
    inputs = _inputs()
    original = _run(inputs)
    changed = dict(inputs)
    changed["defenders"] = inputs["defenders"].assign(
        defense_snaps=999,
        sacks=99,
        solo_tackles=99,
    )
    changed["defensive_card"] = _defensive_card(changed["defenders"])
    adversarial = _run(changed)

    pd.testing.assert_frame_equal(
        original.defensive_player_draws,
        adversarial.defensive_player_draws,
    )
    pd.testing.assert_frame_equal(
        original.defensive_team_draws,
        adversarial.defensive_team_draws,
    )


def test_upstream_hash_mismatches_and_real_mode_fail_closed() -> None:
    inputs = _inputs()
    inputs["phase5_2_card"]["synthetic_contract_evidence"]["canonical_output_sha256"][
        "player_draws"
    ] = "0" * 64
    with pytest.raises(NFLDefensiveCouplingContractError, match="player draw hash differs"):
        _run(inputs)

    inputs = _inputs()
    inputs["defensive_card"]["source_provenance"]["coupling_projection_sha256"] = "0" * 64
    with pytest.raises(
        NFLDefensiveCouplingContractError,
        match="opportunity prediction hash differs",
    ):
        _run(inputs)

    inputs = _inputs()
    with pytest.raises(
        NFLDefensiveCouplingContractError,
        match="requires real offensive draws",
    ):
        _run(inputs, evidence_kind="real_timestamp_matched")


def test_nonzero_stake_and_post_training_predictions_fail_closed() -> None:
    inputs = _inputs()
    inputs["defenders"].loc[0, "stake_units"] = 1
    with pytest.raises(NFLDefensiveCouplingContractError, match="nonzero"):
        _run(inputs)

    inputs = _inputs()
    inputs["defenders"].loc[0, "training_season_max"] = 2024
    with pytest.raises(NFLDefensiveCouplingContractError, match="training reaches"):
        _run(inputs)


def test_artifacts_are_create_once_and_record_zero_provider_use(tmp_path: Path) -> None:
    result = _run(_inputs())
    output = tmp_path / "defensive-coupling"
    saved = save_nfl_defensive_coupling_artifacts(result, output)
    provenance = json.loads((output / "provenance.json").read_text())

    assert len(saved.hashes) == 5
    assert provenance["provider_requests_made"] == 0
    assert provenance["paid_credits_used"] == 0
    assert provenance["stakes_enabled"] is False
    assert provenance["serialized_model_written"] is False
    with pytest.raises(NFLDefensiveCouplingContractError, match="already exists"):
        save_nfl_defensive_coupling_artifacts(result, output)


def test_defensive_coupling_cli_reads_injected_local_files_only(tmp_path: Path) -> None:
    inputs = _inputs()
    file_keys = ("offensive_players", "offensive_teams", "defenders")
    paths: dict[str, Path] = {}
    for key in file_keys:
        path = tmp_path / f"{key}.parquet"
        inputs[key].to_parquet(path, index=False)
        paths[key] = path
    phase5_2_card = tmp_path / "phase5_2.json"
    defensive_card = tmp_path / "defensive.json"
    phase5_2_card.write_text(json.dumps(inputs["phase5_2_card"]))
    defensive_card.write_text(json.dumps(inputs["defensive_card"]))
    output = tmp_path / "output"

    result = CliRunner().invoke(
        app,
        [
            "defensive-coupled-simulation",
            "--player-draws-file",
            str(paths["offensive_players"]),
            "--team-draws-file",
            str(paths["offensive_teams"]),
            "--defensive-opportunity-predictions-file",
            str(paths["defenders"]),
            "--phase5-2-readiness-card-file",
            str(phase5_2_card),
            "--defensive-opportunity-readiness-card-file",
            str(defensive_card),
            "--output-dir",
            str(output),
            "--evidence-kind",
            "synthetic_fixture",
            "--half-sack-event-probability",
            "1",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["research_gate_results"]["passes_all"] is True
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert (output / "defensive_player_draws.csv").exists()


def test_committed_readiness_card_accepts_only_the_draw_contract() -> None:
    card = json.loads(
        (
            Path(__file__).parents[1]
            / "docs/model-cards/nfl-defensive-coupling-v0.1.0-readiness.json"
        ).read_text()
    )

    assert card["implementation_gate_decision"]["passes_all"] is True
    assert card["phase5_3_dependency"]["defensive_coupled_draw_input_accepted"] is True
    assert card["phase5_3_dependency"]["defensive_pricing_contract_available"] is True
    assert len(
        card["phase5_3_dependency"]["defensive_pricing_projection_sha256"]
    ) == 64
    assert card["phase4_game_environment_dependency"]["eligible"] is False
    assert card["family_readiness"]["defensive"] is False
    assert card["promotion"]["eligible"] is False
    assert card["provider_usage"]["paid_credits_used"] == 0
    assert len(card["source_provenance"]["implementation_commit"]) == 40


def _run(
    inputs: dict[str, object],
    *,
    evidence_kind: str = "synthetic_fixture",
):
    return run_nfl_defensive_coupling(
        inputs["offensive_players"],
        inputs["offensive_teams"],
        inputs["defenders"],
        phase5_2_readiness_card=inputs["phase5_2_card"],
        defensive_opportunity_readiness_card=inputs["defensive_card"],
        config=NFLDefensiveCouplingConfig(half_sack_event_probability=1),
        evidence_kind=evidence_kind,
        source_commit=SOURCE_COMMIT,
    )


def _inputs(samples: int = 20) -> dict[str, object]:
    event_id = "nfl:nflverse:2024_01_ARI_BUF"
    offensive_players = []
    offensive_teams = []
    for simulation_id in range(samples):
        for team, opponent in (("ARI", "BUF"), ("BUF", "ARI")):
            offensive_players.append(
                {
                    "canonical_event_id": event_id,
                    "canonical_player_id": f"nfl:player:00-{team.lower()}-qb",
                    "nflverse_game_id": "2024_01_ARI_BUF",
                    "season": 2024,
                    "week": 1,
                    "simulation_id": simulation_id,
                    "team": team,
                    "opponent": opponent,
                    "interceptions": int((simulation_id + (team == "BUF")) % 4 == 0),
                    "environment_evidence_kind": "synthetic_fixture",
                    "operating_mode": NFL_DEFENSIVE_COUPLING_OPERATING_MODE,
                    "stake_units": 0.0,
                }
            )
            offensive_teams.append(
                {
                    "canonical_event_id": event_id,
                    "nflverse_game_id": "2024_01_ARI_BUF",
                    "season": 2024,
                    "week": 1,
                    "simulation_id": simulation_id,
                    "team": team,
                    "opponent": opponent,
                    "team_pass_attempts": 35,
                    "team_rush_attempts": 25,
                    "team_receptions": 22,
                    "team_score": 24 if team == "BUF" else 20,
                    "opponent_score": 20 if team == "BUF" else 24,
                    "cutoff_role": "t24",
                    "as_of": "2024-09-07T17:00:00Z",
                    "environment_model_version": "nfl-game-distribution-v0.2.0",
                    "environment_evidence_kind": "synthetic_fixture",
                    "phase4_model_card_sha256": "a" * 64,
                    "operating_mode": NFL_DEFENSIVE_COUPLING_OPERATING_MODE,
                    "stake_units": 0.0,
                }
            )
    defenders = []
    for team, opponent in (("ARI", "BUF"), ("BUF", "ARI")):
        for index in range(12):
            position = ("DB", "DL", "LB")[index % 3]
            player_id = f"00-{team.lower()}-{position.lower()}{index}"
            defenders.append(
                {
                    "canonical_event_id": event_id,
                    "nflverse_game_id": "2024_01_ARI_BUF",
                    "canonical_player_id": f"nfl:player:{player_id}",
                    "nflverse_player_id": player_id,
                    "season": 2024,
                    "week": 1,
                    "team": team,
                    "opponent": opponent,
                    "position_group": position,
                    "training_season_max": 2023,
                    "p_active": 1.0,
                    "p_primary_role": 0.8,
                    "pred_defense_snaps_mean": 50.0,
                    "pred_defense_snap_pct_mean": 0.8,
                    "pred_defensive_interceptions_per_defense_snap": 0.001,
                    "pred_sacks_per_defense_snap": 0.01 if position in {"DL", "LB"} else 0.002,
                    "pred_solo_tackles_per_defense_snap": 0.015,
                    "pred_tackles_assists_per_defense_snap": 0.03,
                    "operating_mode": NFL_DEFENSIVE_COUPLING_OPERATING_MODE,
                    "stake_units": 0.0,
                }
            )
    player_frame = pd.DataFrame(offensive_players)
    team_frame = pd.DataFrame(offensive_teams)
    defender_frame = pd.DataFrame(defenders)
    return {
        "offensive_players": player_frame,
        "offensive_teams": team_frame,
        "defenders": defender_frame,
        "phase5_2_card": _phase5_2_card(player_frame, team_frame),
        "defensive_card": _defensive_card(defender_frame),
    }


def _phase5_2_card(players: pd.DataFrame, teams: pd.DataFrame) -> dict[str, object]:
    return {
        "schema_version": 1,
        "stakes_enabled": False,
        "stake_units": 0,
        "synthetic_contract_evidence": {
            "canonical_output_sha256": {
                "player_draws": coupled_frame_sha256(players),
                "team_draws": coupled_frame_sha256(teams),
            }
        },
        "implementation_gate_decision": {"passes_all": True},
        "phase4_game_environment_dependency": {"eligible": False, "status": "blocked"},
    }


def _defensive_card(defenders: pd.DataFrame) -> dict[str, object]:
    return {
        "schema_version": 1,
        "stakes_enabled": False,
        "stake_units": 0,
        "source_provenance": {
            "coupling_projection_sha256": defensive_coupling_projection_sha256(defenders)
        },
        "readiness_decision": {
            "defensive_opportunity_input_accepted": True,
            "scope": "offline_phase5_1_research_input_only",
        },
    }
