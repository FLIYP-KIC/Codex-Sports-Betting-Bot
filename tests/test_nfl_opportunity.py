from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.opportunity import (
    NFL_OPPORTUNITY_OPERATING_MODE,
    NFLOpportunityConfig,
    NFLOpportunityContractError,
    build_nfl_opportunity_labels,
    nfl_opportunity_frame_sha256,
    run_nfl_opportunity_evaluation,
    save_nfl_opportunity_artifacts,
)


SOURCE_COMMIT = "b" * 40


def test_opportunity_labels_preserve_identity_and_zero_stake() -> None:
    result = _build()

    assert len(result.player_labels) == 108
    assert len(result.team_labels) == 18
    assert result.quarantines.empty
    starter = result.player_labels[
        result.player_labels["canonical_player_id"] == "nfl:player:00-ari-qb1"
    ].iloc[0]
    assert starter["canonical_event_id"].startswith("nfl:nflverse:")
    assert starter["label_active"] == 1
    assert starter["label_primary_role"] == 1
    assert starter["pass_attempts"] == 30
    assert pd.isna(starter["targets"])
    backup = result.player_labels[
        result.player_labels["canonical_player_id"] == "nfl:player:00-ari-qb2"
    ].iloc[0]
    assert backup["label_active"] == 0
    assert backup["label_primary_role"] == 0
    assert backup["pass_attempts"] == 0
    assert set(result.player_labels["operating_mode"]) == {NFL_OPPORTUNITY_OPERATING_MODE}
    assert result.player_labels["stake_units"].sum() == 0
    assert not result.player_labels["routes_available"].any()
    team = result.team_labels[
        (result.team_labels["season"] == 2022)
        & (result.team_labels["week"] == 1)
        & (result.team_labels["team"] == "ARI")
    ].iloc[0]
    assert team["team_pass_attempts"] == 30
    assert team["team_rush_attempts"] == 20
    assert team["team_targets"] == 17


def test_opportunity_evaluation_is_chronological_and_distributional() -> None:
    evaluation = _evaluate(_build())

    assert set(evaluation.player_predictions["test_season"]) == {2024}
    assert set(evaluation.player_predictions["training_season_max"]) == {2023}
    assert evaluation.split_manifest["folds"][0]["test_outcomes_used_for_fit"] is False
    assert evaluation.player_predictions["p_active"].between(0, 1).all()
    assert (
        evaluation.player_predictions["pred_pass_attempts_q10"].dropna()
        <= evaluation.player_predictions["pred_pass_attempts_q50"].dropna()
    ).all()
    assert (
        evaluation.player_predictions["pred_pass_attempts_q50"].dropna()
        <= evaluation.player_predictions["pred_pass_attempts_q90"].dropna()
    ).all()
    decomposition = evaluation.metrics["error_decomposition"]
    assert decomposition["availability_or_participation"]["active"]["brier"] is not None
    assert decomposition["opportunity_counts"]["pass_attempts"]["mae"] is not None
    assert decomposition["team_play_volume"]["team_pass_attempts"]["mae"] is not None
    assert decomposition["efficiency"]["status"] == "not_modeled_in_phase5_1"
    assert evaluation.metrics["phase5_2_dependency"]["eligible"] is False
    assert evaluation.metrics["promotion"]["eligible"] is False
    assert evaluation.metrics["promotion"]["stake_units"] == 0
    assert "primary_role_brier" in evaluation.metrics["gate_results"]["overall"]
    assert "all_team_volume_checks" in evaluation.metrics["gate_results"]["overall"]


def test_test_season_outcomes_cannot_change_predictions() -> None:
    frames = _frames()
    original = _evaluate(_build(frames))
    changed_frames = {name: value.copy() for name, value in frames.items()}
    selected = changed_frames["player_stats"]["season"] == 2024
    changed_frames["player_stats"].loc[selected, ["attempts", "carries", "targets"]] += 100
    selected_kicks = changed_frames["kicking_stats"]["season"] == 2024
    changed_frames["kicking_stats"].loc[selected_kicks, ["fg_att", "pat_att"]] += 20
    selected_snaps = changed_frames["snap_counts"]["season"] == 2024
    changed_frames["snap_counts"].loc[selected_snaps, ["offense_pct", "st_pct"]] = 0
    changed = _evaluate(_build(changed_frames))

    player_columns = [
        column
        for column in original.player_predictions
        if column.startswith("pred_") or column.startswith("p_")
    ]
    pd.testing.assert_frame_equal(
        original.player_predictions[player_columns],
        changed.player_predictions[player_columns],
    )
    team_columns = [column for column in original.team_predictions if column.startswith("pred_")]
    pd.testing.assert_frame_equal(
        original.team_predictions[team_columns],
        changed.team_predictions[team_columns],
    )


def test_ambiguous_snap_identity_is_quarantined() -> None:
    frames = _frames()
    duplicate = frames["players"].iloc[0].copy()
    duplicate["gsis_id"] = "00-conflict"
    duplicate["display_name"] = "Conflict Player"
    frames["players"] = pd.concat([frames["players"], pd.DataFrame([duplicate])], ignore_index=True)

    result = _build(frames)

    assert "ambiguous_pfr_identity" in set(result.quarantines["reason"])
    affected = result.player_labels[
        result.player_labels["canonical_player_id"] == "nfl:player:00-ari-qb1"
    ]
    assert not affected["source_snap_counts_present"].any()
    assert affected["label_primary_role"].isna().all()


def test_conflicting_roster_rows_are_quarantined() -> None:
    frames = _frames()
    duplicate = frames["weekly_rosters"].iloc[0].copy()
    duplicate["position"] = "WR"
    frames["weekly_rosters"] = pd.concat(
        [frames["weekly_rosters"], pd.DataFrame([duplicate])], ignore_index=True
    )

    result = _build(frames)

    assert "conflicting_duplicate_player_week" in set(result.quarantines["reason"])
    assert len(result.player_labels) == 107


def test_player_mapped_to_both_teams_in_one_game_is_quarantined() -> None:
    frames = _frames()
    duplicate = frames["weekly_rosters"].iloc[0].copy()
    duplicate["team"] = "BUF"
    frames["weekly_rosters"] = pd.concat(
        [frames["weekly_rosters"], pd.DataFrame([duplicate])], ignore_index=True
    )

    result = _build(frames)

    assert "ambiguous_player_team_for_game" in set(result.quarantines["reason"])
    affected = result.player_labels[
        (result.player_labels["season"] == 2022)
        & (result.player_labels["week"] == 1)
        & (result.player_labels["canonical_player_id"] == "nfl:player:00-ari-qb1")
    ]
    assert affected.empty


def test_player_stats_schema_drift_fails_closed() -> None:
    frames = _frames()
    frames["player_stats"] = frames["player_stats"].drop(columns="targets")

    with pytest.raises(NFLOpportunityContractError, match="player stats missing columns: targets"):
        _build(frames)


def test_current_unified_player_stats_team_column_is_supported() -> None:
    frames = _frames()
    frames["player_stats"] = frames["player_stats"].rename(
        columns={"recent_team": "team"}
    )

    result = _build(frames)

    assert result.quarantines.empty
    assert result.player_labels["source_player_stats_present"].sum() == 72


def test_invalid_numeric_source_value_fails_closed() -> None:
    frames = _frames()
    frames["player_stats"]["targets"] = frames["player_stats"]["targets"].astype(object)
    frames["player_stats"].loc[0, "targets"] = "not-a-number"

    with pytest.raises(NFLOpportunityContractError, match="player_stats.targets must be numeric"):
        _build(frames)


def test_invalid_snap_percentage_fails_closed() -> None:
    frames = _frames()
    frames["snap_counts"].loc[0, "offense_pct"] = 1.1

    with pytest.raises(NFLOpportunityContractError, match="offense_pct must not exceed one"):
        _build(frames)


def test_season_partition_with_overlapping_dates_fails_closed() -> None:
    frames = _frames()
    frames["schedules"].loc[frames["schedules"]["season"] == 2023, "gameday"] = "2025-01-01"

    with pytest.raises(
        NFLOpportunityContractError, match="training dates reach or exceed the test partition"
    ):
        _evaluate(_build(frames))


def test_evaluator_rejects_tampered_identity_and_stake() -> None:
    labels = _build()
    tampered = labels.player_labels.copy()
    tampered.loc[0, "canonical_player_id"] = "nfl:player:wrong"
    with pytest.raises(NFLOpportunityContractError, match="canonical player identity"):
        _evaluate(replace(labels, player_labels=tampered))

    tampered = labels.player_labels.copy()
    tampered.loc[0, "stake_units"] = 1
    with pytest.raises(NFLOpportunityContractError, match="nonzero"):
        _evaluate(replace(labels, player_labels=tampered))


def test_hashes_are_order_invariant_and_artifacts_are_create_once(tmp_path: Path) -> None:
    frames = _frames()
    first = _build(frames)
    shuffled = {
        name: frame.sample(frac=1, random_state=index).reset_index(drop=True)
        for index, (name, frame) in enumerate(frames.items())
    }
    second = _build(shuffled)

    assert first.input_hashes == second.input_hashes
    assert nfl_opportunity_frame_sha256(first.player_labels) == nfl_opportunity_frame_sha256(
        second.player_labels
    )
    evaluation = _evaluate(first)
    output = tmp_path / "opportunity-artifacts"
    saved = save_nfl_opportunity_artifacts(evaluation, output)
    provenance = json.loads((output / "provenance.json").read_text())
    assert len(saved.hashes) == 8
    assert provenance["provider_requests_made"] == 0
    assert provenance["paid_credits_used"] == 0
    assert provenance["stakes_enabled"] is False
    assert provenance["sportsbook_prices_used"] is False
    assert provenance["serialized_model_written"] is False
    with pytest.raises(NFLOpportunityContractError, match="already exists"):
        save_nfl_opportunity_artifacts(evaluation, output)


def test_opportunity_cli_uses_only_injected_local_files(tmp_path: Path) -> None:
    frames = _frames()
    paths: dict[str, Path] = {}
    for name, frame in frames.items():
        path = tmp_path / f"{name}.parquet"
        frame.to_parquet(path, index=False)
        paths[name] = path
    output = tmp_path / "cli-artifacts"

    result = CliRunner().invoke(
        app,
        [
            "opportunity-benchmarks",
            "--schedules-file",
            str(paths["schedules"]),
            "--weekly-rosters-file",
            str(paths["weekly_rosters"]),
            "--players-file",
            str(paths["players"]),
            "--player-stats-file",
            str(paths["player_stats"]),
            "--snap-counts-file",
            str(paths["snap_counts"]),
            "--kicking-stats-file",
            str(paths["kicking_stats"]),
            "--output-dir",
            str(output),
            "--evidence-kind",
            "synthetic_fixture",
            "--test-season",
            "2024",
            "--minimum-train-player-rows",
            "20",
            "--minimum-train-position-rows",
            "5",
            "--minimum-train-team-rows",
            "4",
            "--minimum-test-target-rows",
            "4",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert payload["promotion"]["eligible"] is False
    assert (output / "provenance.json").exists()


def test_committed_readiness_record_remains_zero_stake_and_blocked() -> None:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (root / "docs/model-cards/nfl-player-opportunity-v0.1.0-readiness.json").read_text()
    )

    assert card["evidence_kind"] == "real_nflverse"
    assert len(card["source_provenance"]["raw_asset_sha256"]) == 14
    assert card["research_gate_decision"]["passes_all"] is True
    assert card["phase5_2_dependency"]["eligible"] is False
    assert card["promotion"]["eligible"] is False
    assert card["promotion"]["stake_units"] == 0
    assert card["provider_usage"]["the_odds_api_requests"] == 0
    assert card["provider_usage"]["paid_credits_used"] == 0


def _evaluate(labels):
    return run_nfl_opportunity_evaluation(
        labels,
        config=NFLOpportunityConfig(
            test_seasons=(2024,),
            minimum_train_player_rows=20,
            minimum_train_position_rows=5,
            minimum_train_team_rows=4,
            minimum_test_target_rows=4,
        ),
        evidence_kind="synthetic_fixture",
        source_commit=SOURCE_COMMIT,
    )


def _build(frames: dict[str, pd.DataFrame] | None = None):
    values = frames or _frames()
    return build_nfl_opportunity_labels(
        values["schedules"],
        values["weekly_rosters"],
        values["players"],
        values["player_stats"],
        values["snap_counts"],
        kicking_stats=values["kicking_stats"],
    )


def _frames() -> dict[str, pd.DataFrame]:
    schedules: list[dict] = []
    rosters: list[dict] = []
    stats: list[dict] = []
    snaps: list[dict] = []
    kicks: list[dict] = []
    players: list[dict] = []
    position_players = (
        ("qb1", "QB"),
        ("qb2", "QB"),
        ("rb1", "RB"),
        ("wr1", "WR"),
        ("te1", "TE"),
        ("k1", "K"),
    )
    for team in ("ARI", "BUF"):
        for suffix, position in position_players:
            players.append(
                {
                    "gsis_id": f"00-{team.lower()}-{suffix}",
                    "display_name": f"{team} {suffix}",
                    "pfr_id": f"{team}{suffix}",
                }
            )
    for season in (2022, 2023, 2024):
        for week in (1, 2, 3):
            game_id = f"{season}_{week:02d}_ARI_BUF"
            schedules.append(
                {
                    "game_id": game_id,
                    "season": season,
                    "game_type": "REG",
                    "week": week,
                    "gameday": f"{season}-09-{week + 1:02d}",
                    "away_team": "ARI",
                    "home_team": "BUF",
                }
            )
            for team, opponent in (("ARI", "BUF"), ("BUF", "ARI")):
                _append_team_week(
                    rosters,
                    stats,
                    snaps,
                    kicks,
                    team=team,
                    opponent=opponent,
                    season=season,
                    week=week,
                    game_id=game_id,
                    position_players=position_players,
                )
    return {
        "schedules": pd.DataFrame(schedules),
        "weekly_rosters": pd.DataFrame(rosters),
        "players": pd.DataFrame(players),
        "player_stats": pd.DataFrame(stats),
        "snap_counts": pd.DataFrame(snaps),
        "kicking_stats": pd.DataFrame(kicks),
    }


def _append_team_week(
    rosters: list[dict],
    stats: list[dict],
    snaps: list[dict],
    kicks: list[dict],
    *,
    team: str,
    opponent: str,
    season: int,
    week: int,
    game_id: str,
    position_players,
) -> None:
    for suffix, position in position_players:
        gsis_id = f"00-{team.lower()}-{suffix}"
        rosters.append(
            {
                "season": season,
                "team": team,
                "position": position,
                "status": "ACT",
                "full_name": f"{team} {suffix}",
                "gsis_id": gsis_id,
                "week": week,
                "game_type": "REG",
            }
        )
        if suffix != "qb2" and position != "K":
            stats.append(_stat_row(gsis_id, team, position, season, week))
        if suffix != "qb2":
            snaps.append(
                {
                    "game_id": game_id,
                    "season": season,
                    "game_type": "REG",
                    "week": week,
                    "player": f"{team} {suffix}",
                    "pfr_player_id": f"{team}{suffix}",
                    "position": position,
                    "team": team,
                    "opponent": opponent,
                    "offense_snaps": 60 if position != "K" else 0,
                    "offense_pct": 0.8 if position != "K" else 0,
                    "defense_snaps": 0,
                    "defense_pct": 0,
                    "st_snaps": 10 if position == "K" else 0,
                    "st_pct": 0.8 if position == "K" else 0,
                }
            )
        if position == "K":
            kicks.append(
                {
                    "season": season,
                    "week": week,
                    "season_type": "REG",
                    "player_id": gsis_id,
                    "team": team,
                    "player_display_name": f"{team} {suffix}",
                    "fg_att": 2,
                    "pat_att": 3,
                }
            )


def _stat_row(
    player_id: str,
    team: str,
    position: str,
    season: int,
    week: int,
) -> dict:
    return {
        "player_id": player_id,
        "player_display_name": f"{team} {position}",
        "position": position,
        "recent_team": team,
        "season": season,
        "week": week,
        "season_type": "REG",
        "attempts": 30 if position == "QB" else 0,
        "carries": 18 if position == "RB" else 2 if position == "QB" else 0,
        "targets": 8
        if position == "WR"
        else 5
        if position == "TE"
        else 4
        if position == "RB"
        else 0,
        "receptions": 5
        if position == "WR"
        else 4
        if position == "TE"
        else 3
        if position == "RB"
        else 0,
    }
