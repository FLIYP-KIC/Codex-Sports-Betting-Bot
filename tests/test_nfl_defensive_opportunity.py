from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.defensive_labels import _PBP_COLUMNS
from nfl_betting_bot.defensive_opportunity import (
    NFL_DEFENSIVE_OPPORTUNITY_OPERATING_MODE,
    NFLDefensiveOpportunityConfig,
    NFLDefensiveOpportunityContractError,
    build_nfl_defensive_opportunity_labels,
    defensive_opportunity_frame_sha256,
    run_nfl_defensive_opportunity_evaluation,
    save_nfl_defensive_opportunity_artifacts,
)


SOURCE_COMMIT = "c" * 40


def test_defensive_labels_include_zero_games_and_snap_opportunity() -> None:
    labels = _build()

    assert len(labels.player_labels) == 18
    assert labels.quarantines.empty
    starter = labels.player_labels[
        (labels.player_labels["season"] == 2022)
        & (labels.player_labels["nflverse_player_id"] == "00-ari-db")
    ].iloc[0]
    assert starter["canonical_event_id"] == "nfl:nflverse:2022_01_ARI_BUF"
    assert starter["canonical_player_id"] == "nfl:player:00-ari-db"
    assert starter["label_active"] == 1
    assert starter["label_primary_role"] == 1
    assert starter["defense_snaps"] == 60
    assert starter["solo_tackles"] == 1
    inactive = labels.player_labels[
        (labels.player_labels["season"] == 2022)
        & (labels.player_labels["nflverse_player_id"] == "00-ari-dl")
    ].iloc[0]
    assert inactive["label_active"] == 0
    assert inactive["defense_snaps"] == 0
    assert inactive["sacks"] == 0
    assert set(labels.player_labels["operating_mode"]) == {
        NFL_DEFENSIVE_OPPORTUNITY_OPERATING_MODE
    }
    assert labels.player_labels["stake_units"].sum() == 0


def test_defensive_evaluation_is_chronological_and_emits_coupling_rates() -> None:
    evaluation = _evaluate(_build())

    assert set(evaluation.player_predictions["test_season"]) == {2024}
    assert set(evaluation.player_predictions["training_season_max"]) == {2023}
    assert evaluation.split_manifest["folds"][0]["test_outcomes_used_for_fit"] is False
    assert evaluation.player_predictions["p_active"].between(0, 1).all()
    assert evaluation.player_predictions["pred_defense_snap_pct_mean"].between(0, 1).all()
    assert "pred_sacks_per_defense_snap" in evaluation.player_predictions
    assert (
        evaluation.player_predictions["pred_defense_snaps_q10"]
        <= evaluation.player_predictions["pred_defense_snaps_q50"]
    ).all()
    assert evaluation.metrics["phase5_2_dependency"]["eligible"] is False
    assert evaluation.metrics["family_readiness"]["defensive"] is False
    assert evaluation.metrics["promotion"]["eligible"] is False


def test_test_season_outcomes_cannot_change_predictions() -> None:
    frames = _frames()
    original = _evaluate(_build(frames))
    changed = {name: frame.copy() for name, frame in frames.items()}
    snap_rows = changed["snap_counts"]["season"] == 2024
    changed["snap_counts"].loc[snap_rows, ["defense_snaps", "defense_pct"]] = [30, 0.4]
    ari_pbp = (changed["pbp"]["season"] == 2024) & (changed["pbp"]["defteam"] == "ARI")
    buf_pbp = (changed["pbp"]["season"] == 2024) & (changed["pbp"]["defteam"] == "BUF")
    changed["pbp"].loc[ari_pbp, "interception_player_id"] = "00-ari-db"
    changed["pbp"].loc[buf_pbp, "interception_player_id"] = "00-buf-db"
    mutated = _evaluate(_build(changed))

    prediction_columns = [
        column
        for column in original.player_predictions
        if column.startswith("pred_") or column.startswith("p_")
    ]
    pd.testing.assert_frame_equal(
        original.player_predictions[prediction_columns],
        mutated.player_predictions[prediction_columns],
    )


def test_ambiguous_snap_identity_is_quarantined() -> None:
    frames = _frames()
    duplicate = frames["players"].iloc[0].copy()
    duplicate["gsis_id"] = "00-conflict"
    duplicate["display_name"] = "Conflict"
    frames["players"] = pd.concat([frames["players"], pd.DataFrame([duplicate])])

    labels = _build(frames)

    assert "ambiguous_pfr_identity" in set(labels.quarantines["reason"])
    affected = labels.player_labels[
        labels.player_labels["nflverse_player_id"] == "00-ari-db"
    ]
    assert not affected["source_snap_counts_present"].any()


def test_non_defender_tackle_is_out_of_scope_not_identity_quarantine() -> None:
    frames = _frames()
    mask = frames["pbp"]["season"] == 2022
    frames["pbp"].loc[mask, "solo_tackle_2_player_id"] = "00-ari-wr"
    frames["pbp"].loc[mask, "solo_tackle_2_team"] = "ARI"

    labels = _build(frames)

    assert labels.quarantines.empty
    assert "00-ari-wr" not in set(labels.player_labels["nflverse_player_id"])


def test_schema_drift_identity_tampering_and_stakes_fail_closed() -> None:
    frames = _frames()
    frames["snap_counts"] = frames["snap_counts"].drop(columns="defense_pct")
    with pytest.raises(
        NFLDefensiveOpportunityContractError,
        match="snap counts missing columns: defense_pct",
    ):
        _build(frames)

    labels = _build()
    tampered = labels.player_labels.copy()
    tampered.loc[0, "canonical_player_id"] = "nfl:player:wrong"
    with pytest.raises(NFLDefensiveOpportunityContractError, match="canonical player identity"):
        _evaluate(replace(labels, player_labels=tampered))
    tampered = labels.player_labels.copy()
    tampered.loc[0, "stake_units"] = 1
    with pytest.raises(NFLDefensiveOpportunityContractError, match="nonzero"):
        _evaluate(replace(labels, player_labels=tampered))


def test_artifacts_are_create_once_and_provenance_is_zero_stake(tmp_path: Path) -> None:
    frames = _frames()
    first = _build(frames)
    shuffled = {
        name: frame.sample(frac=1, random_state=index).reset_index(drop=True)
        for index, (name, frame) in enumerate(frames.items())
    }
    second = _build(shuffled)
    assert first.input_hashes == second.input_hashes
    assert defensive_opportunity_frame_sha256(
        first.player_labels
    ) == defensive_opportunity_frame_sha256(second.player_labels)

    output = tmp_path / "defensive-opportunity"
    saved = save_nfl_defensive_opportunity_artifacts(_evaluate(first), output)
    provenance = json.loads((output / "provenance.json").read_text())
    assert len(saved.hashes) == 6
    assert provenance["provider_requests_made"] == 0
    assert provenance["paid_credits_used"] == 0
    assert provenance["stakes_enabled"] is False
    assert provenance["serialized_model_written"] is False
    with pytest.raises(NFLDefensiveOpportunityContractError, match="already exists"):
        save_nfl_defensive_opportunity_artifacts(_evaluate(first), output)


def test_defensive_opportunity_cli_reads_local_files_only(tmp_path: Path) -> None:
    frames = _frames()
    paths: dict[str, Path] = {}
    for name, frame in frames.items():
        path = tmp_path / f"{name}.parquet"
        frame.to_parquet(path, index=False)
        paths[name] = path
    output = tmp_path / "output"

    result = CliRunner().invoke(
        app,
        [
            "defensive-opportunity-benchmarks",
            "--schedules-file",
            str(paths["schedules"]),
            "--weekly-rosters-file",
            str(paths["weekly_rosters"]),
            "--players-file",
            str(paths["players"]),
            "--snap-counts-file",
            str(paths["snap_counts"]),
            "--pbp-file",
            str(paths["pbp"]),
            "--output-dir",
            str(output),
            "--evidence-kind",
            "synthetic_fixture",
            "--test-season",
            "2024",
            "--minimum-train-rows",
            "1",
            "--minimum-train-position-rows",
            "1",
            "--minimum-test-rows",
            "1",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert (output / "player_predictions.csv").exists()


def test_committed_readiness_card_accepts_only_the_offline_dependency() -> None:
    card = json.loads(
        (
            Path(__file__).parents[1]
            / "docs/model-cards/nfl-defensive-opportunity-v0.1.0-readiness.json"
        ).read_text()
    )

    assert card["readiness_decision"]["defensive_opportunity_input_accepted"] is True
    assert card["readiness_decision"]["phase5_2_eligible"] is False
    assert card["gate_results"]["passes_all"] is True
    assert card["phase5_dependencies"]["coupled_defensive_player_draws_available"] is False
    assert card["phase5_dependencies"]["defensive_pricing_contract_available"] is False
    assert card["family_readiness"]["defensive"] is False
    assert card["promotion"]["eligible"] is False
    assert card["provider_usage"]["paid_credits_used"] == 0
    assert len(card["source_provenance"]["implementation_commit"]) == 40


def _build(frames: dict[str, pd.DataFrame] | None = None):
    values = frames or _frames()
    return build_nfl_defensive_opportunity_labels(
        values["schedules"],
        values["weekly_rosters"],
        values["players"],
        values["snap_counts"],
        values["pbp"],
    )


def _evaluate(labels):
    return run_nfl_defensive_opportunity_evaluation(
        labels,
        config=NFLDefensiveOpportunityConfig(
            test_seasons=(2024,),
            minimum_train_rows=1,
            minimum_train_position_rows=1,
            minimum_test_rows=1,
            minimum_interval_80_coverage=0,
            maximum_snap_interval_80_coverage=1,
            maximum_identity_quarantine_rate=1,
        ),
        evidence_kind="synthetic_fixture",
        source_commit=SOURCE_COMMIT,
    )


def _frames() -> dict[str, pd.DataFrame]:
    schedules = []
    rosters = []
    players = []
    snaps = []
    pbp = []
    identities = [
        ("ARI", "DB", "00-ari-db", "AriDb00"),
        ("ARI", "DL", "00-ari-dl", "AriDl00"),
        ("ARI", "LB", "00-ari-lb", "AriLb00"),
        ("BUF", "DB", "00-buf-db", "BufDb00"),
        ("BUF", "DL", "00-buf-dl", "BufDl00"),
        ("BUF", "LB", "00-buf-lb", "BufLb00"),
        ("ARI", "WR", "00-ari-wr", "AriWr00"),
    ]
    for team, position, gsis_id, pfr_id in identities:
        players.append(
            {
                "gsis_id": gsis_id,
                "display_name": gsis_id,
                "pfr_id": pfr_id,
                "position_group": position,
            }
        )
    for season in (2022, 2023, 2024):
        game_id = f"{season}_01_ARI_BUF"
        schedules.append(
            {
                "game_id": game_id,
                "season": season,
                "game_type": "REG",
                "week": 1,
                "gameday": f"{season}-09-10",
                "away_team": "ARI",
                "home_team": "BUF",
            }
        )
        for team, position, gsis_id, pfr_id in identities[:-1]:
            rosters.append(
                {
                    "season": season,
                    "team": team,
                    "position": position,
                    "status": "ACT",
                    "full_name": gsis_id,
                    "gsis_id": gsis_id,
                    "pfr_id": pfr_id,
                    "week": 1,
                    "game_type": "REG",
                }
            )
            active = not gsis_id.endswith("-dl")
            snaps.append(
                {
                    "game_id": game_id,
                    "season": season,
                    "game_type": "REG",
                    "week": 1,
                    "pfr_player_id": pfr_id,
                    "position": position,
                    "team": team,
                    "defense_snaps": 60 if active else 0,
                    "defense_pct": 0.9 if active else 0,
                }
            )
        for team, prefix in (("ARI", "ari"), ("BUF", "buf")):
            row = {column: None for column in _PBP_COLUMNS}
            row.update(
                {
                    "game_id": game_id,
                    "season": season,
                    "week": 1,
                    "season_type": "REG",
                    "defteam": team,
                    "special_teams_play": 0,
                    "sack_player_id": f"00-{prefix}-lb",
                    "solo_tackle_1_player_id": f"00-{prefix}-db",
                    "solo_tackle_1_team": team,
                    "assist_tackle_1_player_id": f"00-{prefix}-lb",
                    "assist_tackle_1_team": team,
                }
            )
            pbp.append(row)
    return {
        "schedules": pd.DataFrame(schedules),
        "weekly_rosters": pd.DataFrame(rosters),
        "players": pd.DataFrame(players),
        "snap_counts": pd.DataFrame(snaps),
        "pbp": pd.DataFrame(pbp),
    }
