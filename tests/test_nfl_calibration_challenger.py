from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.calibration_challenger import (
    NFLCalibrationChallengerConfig,
    NFLCalibrationChallengerContractError,
    run_nfl_calibration_challenger,
    save_nfl_calibration_challenger_artifacts,
)
from nfl_betting_bot.cli import app
from nfl_betting_bot.features import NFL_GAME_FEATURE_COLUMNS


SOURCE_COMMIT = "a" * 40


def test_challenger_uses_strict_prior_calibration_and_remains_unqualified() -> None:
    result = _run()

    assert len(result.metrics["folds"]) == 2
    assert [fold["holdout_season"] for fold in result.metrics["folds"]] == [
        2024,
        2025,
    ]
    for fold in result.metrics["folds"]:
        assert fold["train_end_season"] == fold["holdout_season"] - 2
        assert fold["calibration_season"] == fold["holdout_season"] - 1
        assert fold["holdout_games"] == 40
        assert 0 <= fold["calibration_home_win_base_rate"] <= 1
    assert result.metrics["evidence_kind"] == "retrospective_development_only"
    assert result.metrics["method"]["raw_probability_weight"] == 0.9
    assert result.metrics["method"]["locked_for_next_prospective_evaluation"] is True
    assert result.metrics["retrospective_development_gate"][
        "phase4_qualification_granted"
    ] is False
    assert result.metrics["phase4_readiness"]["eligible"] is False
    assert result.metrics["promotion"]["eligible"] is False
    assert result.metrics["promotion"]["stake_units"] == 0
    assert result.metrics["provider_usage"]["provider_requests_made"] == 0
    assert result.metrics["provider_usage"]["paid_credits_used"] == 0
    assert len(result.metrics["input_provenance"]["predictions_sha256"]) == 64

    probability = result.predictions[
        ["challenger_p_home_win", "challenger_p_away_win", "challenger_p_tie"]
    ].to_numpy(float)
    np.testing.assert_allclose(probability.sum(axis=1), 1.0)
    assert set(result.predictions["operating_mode"]) == {"zero_stake_shadow"}
    assert result.predictions["stake_units"].sum() == 0


@pytest.mark.parametrize("holdout_season", [2024, 2025])
def test_holdout_outcomes_cannot_change_challenger_probabilities(
    holdout_season: int,
) -> None:
    frame = _training_frame()
    config = replace(_config(), test_seasons=(holdout_season,))
    original = _run(frame=frame, config=config)
    mutated = frame.copy()
    selected = mutated["season"] == holdout_season
    mutated.loc[selected, "home_margin"] *= -1
    mutated.loc[selected, "label_home_win"] = (
        mutated.loc[selected, "home_margin"] > 0
    ).astype(int)
    mutated.loc[selected, "label_away_win"] = (
        mutated.loc[selected, "home_margin"] < 0
    ).astype(int)
    mutated.loc[selected, "label_tie"] = (
        mutated.loc[selected, "home_margin"] == 0
    ).astype(int)
    adversarial = _run(frame=mutated, config=config)

    columns = [
        "nflverse_game_id",
        "raw_p_home_win",
        "raw_p_away_win",
        "raw_p_tie",
        "challenger_p_home_win",
        "challenger_p_away_win",
        "challenger_p_tie",
    ]
    pd.testing.assert_frame_equal(
        original.predictions[columns],
        adversarial.predictions[columns],
    )


def test_input_reordering_reproduces_predictions() -> None:
    frame = _training_frame()
    original = _run(frame=frame)
    shuffled = _run(frame=frame.sample(frac=1, random_state=17).reset_index(drop=True))

    assert (
        shuffled.metrics["input_provenance"]["predictions_sha256"]
        == original.metrics["input_provenance"]["predictions_sha256"]
    )
    assert shuffled.metrics["folds"] == original.metrics["folds"]


def test_missing_season_and_bad_configuration_fail_closed() -> None:
    with pytest.raises(
        NFLCalibrationChallengerContractError,
        match="requires calibration season",
    ):
        _run(frame=_training_frame().query("season != 2023"))

    with pytest.raises(ValueError, match="sorted"):
        replace(_config(), test_seasons=(2025, 2024))


def test_artifacts_are_create_once_and_non_executable(tmp_path: Path) -> None:
    result = _run()
    output = tmp_path / "challenger"

    files = save_nfl_calibration_challenger_artifacts(result, output)
    provenance = json.loads((output / "provenance.json").read_text())

    assert set(files.hashes) == {
        "predictions.csv",
        "metrics.json",
        "input_manifest.json",
        "provenance.json",
    }
    assert all(len(value) == 64 for value in files.hashes.values())
    assert provenance["phase4_qualified"] is False
    assert provenance["serialized_model_written"] is False
    assert provenance["wager_placement_enabled"] is False
    assert provenance["provider_requests_made"] == 0
    assert provenance["paid_credits_used"] == 0
    with pytest.raises(NFLCalibrationChallengerContractError, match="already exists"):
        save_nfl_calibration_challenger_artifacts(result, output)


def test_cli_reads_local_duckdb_and_uses_no_provider(tmp_path: Path) -> None:
    database = tmp_path / "nfl.duckdb"
    output = tmp_path / "artifacts"
    with duckdb.connect(str(database)) as connection:
        connection.register("fixture", _training_frame())
        connection.execute("CREATE TABLE mart_nfl_game_backtest AS SELECT * FROM fixture")

    invocation = CliRunner().invoke(
        app,
        [
            "calibration-challenger",
            "--duckdb-path",
            str(database),
            "--output-dir",
            str(output),
            "--simulation-samples",
            "250",
            "--minimum-holdout-games",
            "25",
        ],
    )

    assert invocation.exit_code == 0, invocation.stdout
    payload = json.loads(invocation.stdout)
    assert payload["evidence_kind"] == "retrospective_development_only"
    assert payload["phase4_readiness"]["eligible"] is False
    assert payload["promotion"]["eligible"] is False
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert (output / "predictions.csv").exists()


def test_committed_readiness_card_records_development_evidence_only() -> None:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (
            root
            / "docs/model-cards/nfl-phase4-calibration-challenger-v0.1.0-readiness.json"
        ).read_text()
    )

    assert card["evidence_kind"] == "retrospective_development_only"
    assert card["source_provenance"]["implementation_commit"] == (
        "154e455ed59ea629a9fd6a76ec3ef422c822e9c8"
    )
    assert card["method"]["raw_probability_weight"] == 0.9
    assert card["method"]["locked_for_next_prospective_evaluation"] is True
    assert all(
        fold["passes_all_development_gates"]
        for fold in card["chronological_folds"]
    )
    assert card["retrospective_development_gate"]["passes_all"] is True
    assert (
        card["retrospective_development_gate"]["phase4_qualification_granted"]
        is False
    )
    assert card["phase4_readiness"]["eligible"] is False
    assert card["promotion"]["eligible"] is False
    assert card["promotion"]["stake_units"] == 0
    assert card["provider_usage"]["provider_requests_made"] == 0
    assert card["provider_usage"]["paid_credits_used"] == 0


def _run(
    *,
    frame: pd.DataFrame | None = None,
    config: NFLCalibrationChallengerConfig | None = None,
):
    return run_nfl_calibration_challenger(
        _training_frame() if frame is None else frame,
        config=_config() if config is None else config,
        source_commit=SOURCE_COMMIT,
    )


def _config() -> NFLCalibrationChallengerConfig:
    return NFLCalibrationChallengerConfig(
        test_seasons=(2024, 2025),
        simulation_samples=250,
        raw_probability_weight=0.9,
        maximum_moneyline_home_ece=0.2,
        maximum_multiclass_brier_regression=0.1,
        maximum_log_loss_regression=0.1,
        minimum_holdout_games=25,
    )


def _training_frame() -> pd.DataFrame:
    rng = np.random.default_rng(20260912)
    rows: list[dict[str, object]] = []
    for season in range(2020, 2026):
        for game_number in range(40):
            features = {
                column: float(rng.normal()) for column in NFL_GAME_FEATURE_COLUMNS
            }
            latent_margin = 2.0 + 3.0 * features["elo_diff"] + rng.normal(0, 9)
            latent_total = 44.0 + 2.0 * features["home_plays_prior"] + rng.normal(0, 8)
            margin = int(round(latent_margin))
            total = max(abs(margin), int(round(latent_total)))
            if (total - margin) % 2:
                total += 1
            rows.append(
                {
                    "nflverse_game_id": f"{season}_{game_number:02d}_AAA_BBB",
                    "season": season,
                    "game_date": pd.Timestamp(season, 9, 1)
                    + pd.Timedelta(days=game_number),
                    "home_team": "BBB",
                    "away_team": "AAA",
                    "home_score": (total + margin) // 2,
                    "away_score": (total - margin) // 2,
                    "home_margin": margin,
                    "total_points": total,
                    "closing_home_favorite_points": 3.0,
                    "closing_total_points": 44.5,
                    "label_home_win": int(margin > 0),
                    "label_away_win": int(margin < 0),
                    "label_tie": int(margin == 0),
                    **features,
                }
            )
    return pd.DataFrame(rows)
