from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.features import NFL_GAME_FEATURE_COLUMNS
from nfl_betting_bot.pregame_features import NFL_PREGAME_FEATURE_VERSION
from nfl_betting_bot.walk_forward import (
    NFL_PHASE4_BENCHMARKS,
    NFL_PHASE4_CONTEXT_FEATURE_COLUMNS,
    NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS,
    NFL_PHASE4_MISSINGNESS_COLUMNS,
    NFLWalkForwardConfig,
    NFLWalkForwardContractError,
    run_nfl_walk_forward_benchmarks,
    save_nfl_walk_forward_artifacts,
    validate_nfl_walk_forward_frame,
)


def test_walk_forward_runs_expanding_folds_and_all_benchmarks(tmp_path: Path) -> None:
    frame = _walk_forward_frame()
    config = _config()

    result = run_nfl_walk_forward_benchmarks(frame, config=config)

    assert set(result.predictions["benchmark"]) == set(NFL_PHASE4_BENCHMARKS)
    assert len(result.predictions) == 2 * 32 * len(NFL_PHASE4_BENCHMARKS)
    assert set(result.predictions["operating_mode"]) == {"zero_stake_shadow"}
    assert result.predictions["stake_units"].sum() == 0
    assert len(result.input_sha256) == 64
    assert len(result.split_manifest_sha256) == 64
    assert len(result.predictions_sha256) == 64
    assert result.metrics["promotion"] == {
        "eligible": False,
        "status": "zero_stake_shadow",
        "stake_units": 0,
        "blockers": [
            "Phase 4.1 produces benchmark evidence but does not promote a model",
            "Phase 4.2 independent model-card review is incomplete",
            "prospective 2026 fixed-cutoff evidence is incomplete",
        ],
    }
    assert result.metrics["input_provenance"]["nflverse_schedule_lines_used_as_prices"] is False
    assert result.metrics["aggregate"]["phase3_context_blend"]["point_games"] == 64
    assert "margin_pinball_mean" in result.metrics["aggregate"]["phase3_context_blend"]
    assert "margin_interval_80_coverage" in result.metrics["aggregate"]["phase3_context_blend"]
    assert {row["dimension"] for row in result.metrics["subgroups"]} >= {
        "season",
        "week",
        "home_team",
        "away_team",
        "cutoff_role",
        "home_favorite_state",
        "spread_range",
        "total_range",
        "book_coverage",
        "qb_status_state",
        "weather_severity",
    }
    for probability_columns in (
        ["p_home_win", "p_away_win", "p_tie"],
        ["p_home_cover", "p_spread_push", "p_away_cover"],
        ["p_over", "p_total_push", "p_under"],
    ):
        available = result.predictions[probability_columns].notna().all(axis=1)
        np.testing.assert_allclose(
            result.predictions.loc[available, probability_columns].sum(axis=1),
            1.0,
        )
    assert [fold["test_season"] for fold in result.split_manifest["folds"]] == [2024, 2025]
    for fold in result.split_manifest["folds"]:
        assert fold["embargo_audit_passed"] is True
        assert set(fold["train_event_ids"]).isdisjoint(fold["calibration_event_ids"])
        assert set(fold["train_event_ids"]).isdisjoint(fold["test_event_ids"])
        assert set(fold["calibration_event_ids"]).isdisjoint(fold["test_event_ids"])
    for fold in result.metrics["model_details"]:
        for benchmark in fold["benchmarks"].values():
            assert not set(benchmark["feature_columns"]) & {
                "market_home_win_probability",
                "market_home_cover_probability",
                "market_over_probability",
                "market_home_spread",
                "market_total",
            }
            assert benchmark["probability_calibration"]["method"] == "isotonic"
            assert set(benchmark["probability_calibration"]["families"]) == {
                "moneyline",
                "spread",
                "total",
            }

    files = save_nfl_walk_forward_artifacts(
        result,
        tmp_path / "walk-forward",
        source_commit="a" * 40,
    )
    assert set(files.hashes) == {
        "canonical_features.csv",
        "predictions.csv",
        "metrics.json",
        "split_manifest.json",
        "provenance.json",
    }
    assert all(len(value) == 64 for value in files.hashes.values())
    provenance = json.loads(Path(files.provenance_path).read_text())
    assert provenance["provider_requests_made"] == 0
    assert provenance["paid_credits_used"] == 0
    assert provenance["stake_units"] == 0
    assert provenance["probability_calibration"].startswith("calibration-season isotonic")
    assert provenance["nflverse_schedule_lines_used_as_prices"] is False


def test_walk_forward_cli_is_offline_and_writes_hashed_evidence(tmp_path: Path) -> None:
    input_file = tmp_path / "phase4-input.csv"
    output_dir = tmp_path / "evidence"
    _walk_forward_frame().to_csv(input_file, index=False)

    result = CliRunner().invoke(
        app,
        [
            "walk-forward-benchmarks",
            "--input-file",
            str(input_file),
            "--output-dir",
            str(output_dir),
            "--test-season",
            "2025",
            "--simulation-samples",
            "250",
            "--tree-max-iter",
            "10",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["operating_mode"] == "zero_stake_shadow"
    assert payload["stake_units"] == 0
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert set(payload["artifacts"]["hashes"]) == {
        "canonical_features.csv",
        "predictions.csv",
        "metrics.json",
        "split_manifest.json",
        "provenance.json",
    }
    assert (output_dir / "metrics.json").exists()


def test_test_season_outcomes_cannot_change_predictions() -> None:
    frame = _walk_forward_frame()
    config = replace(_config(), test_seasons=(2025,))
    original = run_nfl_walk_forward_benchmarks(frame, config=config)
    mutated = frame.copy()
    selected = mutated["season"] == 2025
    mutated.loc[selected, "home_margin"] *= -1
    mutated.loc[selected, "label_home_win"] = (mutated.loc[selected, "home_margin"] > 0).astype(int)
    mutated.loc[selected, "label_away_win"] = (mutated.loc[selected, "home_margin"] < 0).astype(int)
    mutated.loc[selected, "label_tie"] = (mutated.loc[selected, "home_margin"] == 0).astype(int)
    adversarial = run_nfl_walk_forward_benchmarks(mutated, config=config)

    prediction_columns = [
        "nflverse_game_id",
        "benchmark",
        "predicted_home_margin",
        "predicted_total_points",
        "margin_q10",
        "margin_q50",
        "margin_q90",
        "total_q10",
        "total_q50",
        "total_q90",
        "p_home_win",
        "p_away_win",
        "p_tie",
        "p_home_cover",
        "p_spread_push",
        "p_away_cover",
        "p_over",
        "p_total_push",
        "p_under",
    ]
    pd.testing.assert_frame_equal(
        original.predictions[prediction_columns],
        adversarial.predictions[prediction_columns],
    )


def test_input_reordering_reproduces_splits_and_prediction_hashes() -> None:
    frame = _walk_forward_frame()
    config = replace(_config(), test_seasons=(2025,))

    first = run_nfl_walk_forward_benchmarks(frame, config=config)
    second = run_nfl_walk_forward_benchmarks(
        frame.sample(frac=1, random_state=11).reset_index(drop=True),
        config=config,
    )

    assert second.input_sha256 == first.input_sha256
    assert second.split_manifest_sha256 == first.split_manifest_sha256
    assert second.predictions_sha256 == first.predictions_sha256
    assert second.metrics["aggregate"] == first.metrics["aggregate"]


def test_cutoff_roles_use_separate_train_calibration_and_test_streams() -> None:
    t24 = _walk_forward_frame()
    t90 = t24.copy()
    t90["cutoff_role"] = "t90"
    t90["market_snapshot_role"] = "t90"
    t90["as_of"] = t90["canonical_event_start"] - pd.Timedelta(minutes=90)
    t90["source_cutoff"] = t90["as_of"]
    t90["market_source_cutoff"] = t90["as_of"]
    t90["context_source_cutoff"] = t90["as_of"] - pd.Timedelta(minutes=10)
    t90["baseline_source_cutoff"] = t90["as_of"] - pd.Timedelta(days=1)
    t90["feature_sha256"] = t90["nflverse_game_id"].map(
        lambda value: hashlib.sha256(f"t90:{value}".encode()).hexdigest()
    )

    result = run_nfl_walk_forward_benchmarks(
        pd.concat([t24, t90], ignore_index=True),
        config=replace(_config(), test_seasons=(2025,)),
    )

    assert len(result.split_manifest["folds"]) == 2
    assert [fold["cutoff_role"] for fold in result.split_manifest["folds"]] == [
        "t24",
        "t90",
    ]
    assert all(fold["train_games"] == 128 for fold in result.split_manifest["folds"])
    assert len(result.predictions) == 2 * 32 * len(NFL_PHASE4_BENCHMARKS)


def test_missing_markets_remain_unavailable_and_blend_falls_back_to_model() -> None:
    frame = _walk_forward_frame()
    selected = frame.index % 5 == 0
    frame.loc[selected, "missing_market_moneyline"] = True
    frame.loc[selected, "missing_market_spread"] = True
    frame.loc[selected, "missing_market_total"] = True
    frame.loc[selected, "market_source_cutoff"] = pd.NaT
    frame.loc[selected, "market_home_win_probability"] = 0.5
    frame.loc[selected, "market_home_cover_probability"] = 0.5
    frame.loc[selected, "market_over_probability"] = 0.5
    frame.loc[selected, "market_home_spread"] = 0.0
    frame.loc[selected, "market_total"] = 0.0
    frame.loc[selected, "market_moneyline_book_count"] = 0.0
    frame.loc[selected, "market_spread_book_count"] = 0.0
    frame.loc[selected, "market_total_book_count"] = 0.0

    result = run_nfl_walk_forward_benchmarks(
        frame,
        config=replace(_config(), test_seasons=(2025,)),
    )

    missing_ids = set(frame.loc[selected & (frame["season"] == 2025), "nflverse_game_id"])
    market = result.predictions[
        (result.predictions["benchmark"] == "market_no_vig")
        & result.predictions["nflverse_game_id"].isin(missing_ids)
    ]
    assert market[["p_home_win", "p_home_cover", "p_over"]].isna().all().all()
    model = result.predictions[
        (result.predictions["benchmark"] == "phase3_context_blend")
        & result.predictions["nflverse_game_id"].isin(missing_ids)
    ].sort_values("nflverse_game_id")
    blended = result.predictions[
        (result.predictions["benchmark"] == "model_market_blend")
        & result.predictions["nflverse_game_id"].isin(missing_ids)
    ].sort_values("nflverse_game_id")
    probability_columns = [
        "p_home_win",
        "p_away_win",
        "p_tie",
        "p_home_cover",
        "p_spread_push",
        "p_away_cover",
        "p_over",
        "p_total_push",
        "p_under",
    ]
    np.testing.assert_allclose(
        blended[probability_columns].to_numpy(dtype=float),
        model[probability_columns].to_numpy(dtype=float),
    )
    assert result.metrics["aggregate"]["market_no_vig"]["moneyline_availability"] < 1


@pytest.mark.parametrize(
    ("mutator", "message"),
    [
        (
            lambda frame: frame.assign(nflverse_schedule_lines_used_as_prices=True),
            "nflverse schedule lines",
        ),
        (
            lambda frame: frame.assign(source_cutoff=frame["as_of"] + pd.Timedelta(seconds=1)),
            "source_cutoff exceeds",
        ),
        (
            lambda frame: frame.assign(as_of=frame["as_of"] + pd.Timedelta(seconds=1)),
            "exact kickoff cutoff",
        ),
        (
            lambda frame: frame.assign(feature_version="nfl-game-pregame-v999.0.0"),
            "feature_version",
        ),
        (
            lambda frame: frame.assign(baseline_feature_version="nfl-game-pregame-v999.0.0"),
            "baseline_feature_version",
        ),
        (
            lambda frame: frame.assign(market_price_source="nflverse_schedule"),
            "sports_market_quotes",
        ),
        (
            lambda frame: frame.assign(market_snapshot_role="close"),
            "market snapshot role",
        ),
        (
            lambda frame: frame.assign(
                market_source_cutoff=frame["as_of"] + pd.Timedelta(seconds=1)
            ),
            "market_source_cutoff exceeds as_of",
        ),
        (
            lambda frame: frame.assign(
                source_cutoff=frame["as_of"] - pd.Timedelta(minutes=5),
                baseline_source_cutoff=frame["as_of"] - pd.Timedelta(minutes=1),
                market_source_cutoff=frame["as_of"] - pd.Timedelta(minutes=10),
            ),
            "baseline_source_cutoff exceeds source_cutoff",
        ),
        (
            lambda frame: frame.assign(baseline_source_cutoff=pd.NaT),
            "baseline_source_cutoff is required",
        ),
        (
            lambda frame: pd.concat([frame, frame.iloc[[0]]], ignore_index=True),
            "duplicate event/cutoff",
        ),
        (
            lambda frame: frame.assign(
                canonical_event_id=np.where(
                    frame.index == 0,
                    frame.loc[1, "canonical_event_id"],
                    frame["canonical_event_id"],
                )
            ),
            "duplicate canonical event/cutoff",
        ),
    ],
)
def test_walk_forward_contract_rejects_leakage_and_provenance_drift(mutator, message: str) -> None:
    with pytest.raises(NFLWalkForwardContractError, match=message):
        validate_nfl_walk_forward_frame(mutator(_walk_forward_frame()))


def test_walk_forward_contract_rejects_schema_drift() -> None:
    with pytest.raises(NFLWalkForwardContractError, match="missing columns: weather_wind_mph"):
        validate_nfl_walk_forward_frame(_walk_forward_frame().drop(columns="weather_wind_mph"))


def test_walk_forward_contract_rejects_cross_role_identity_drift() -> None:
    t24 = _walk_forward_frame()
    t90 = t24.copy()
    t90["cutoff_role"] = "t90"
    t90["market_snapshot_role"] = "t90"
    t90["as_of"] = t90["canonical_event_start"] - pd.Timedelta(minutes=90)
    t90["source_cutoff"] = t90["as_of"]
    t90["market_source_cutoff"] = t90["as_of"]
    t90["context_source_cutoff"] = t90["as_of"] - pd.Timedelta(minutes=10)
    t90["baseline_source_cutoff"] = t90["as_of"] - pd.Timedelta(days=1)
    t90.loc[t90.index[0], "canonical_event_id"] += "-drift"

    with pytest.raises(NFLWalkForwardContractError, match="must be one-to-one"):
        validate_nfl_walk_forward_frame(pd.concat([t24, t90], ignore_index=True))


def _config() -> NFLWalkForwardConfig:
    return NFLWalkForwardConfig(
        test_seasons=(2024, 2025),
        embargo_days=7,
        minimum_train_games=60,
        minimum_calibration_games=20,
        minimum_test_games=20,
        minimum_subgroup_games=5,
        simulation_samples=250,
        tree_max_iter=20,
    )


def _walk_forward_frame() -> pd.DataFrame:
    rng = np.random.default_rng(20260908)
    rows: list[dict[str, object]] = []
    teams = ("AAA", "BBB", "CCC", "DDD")
    for season in range(2020, 2026):
        for game_number in range(32):
            home_team = teams[game_number % len(teams)]
            away_team = teams[(game_number + 1) % len(teams)]
            game_id = f"{season}_{game_number:02d}_{away_team}_{home_team}"
            kickoff = pd.Timestamp(season, 9, 1, 20, tz="UTC") + pd.Timedelta(days=game_number)
            as_of = kickoff - pd.Timedelta(hours=24)
            features = {column: float(rng.normal()) for column in NFL_GAME_FEATURE_COLUMNS}
            features["neutral_site"] = float(game_number % 13 == 0)
            features["roof_outdoors"] = float(game_number % 3 != 0)
            features["surface_grass"] = float(game_number % 2 == 0)
            context = {column: float(rng.normal()) for column in NFL_PHASE4_CONTEXT_FEATURE_COLUMNS}
            for side in ("home", "away"):
                context[f"{side}_qb_starter_probability"] = float(
                    np.clip(0.9 + rng.normal(0, 0.08), 0, 1)
                )
                context[f"{side}_rest_days"] = float(4 + game_number % 5)
                context[f"{side}_travel_miles"] = float(100 + 75 * (game_number % 20))
                context[f"{side}_timezone_displacement_hours"] = float(game_number % 4)
                context[f"{side}_short_week"] = float(context[f"{side}_rest_days"] < 6)
            context["weather_temperature_f"] = float(45 + game_number)
            context["weather_wind_mph"] = float(game_number % 22)
            context["weather_precipitation_probability"] = float((game_number % 5) / 10)
            context["weather_high_wind"] = float(context["weather_wind_mph"] >= 15)
            missingness = {column: False for column in NFL_PHASE4_MISSINGNESS_COLUMNS}
            latent_margin = (
                2.0
                + 3.2 * features["elo_diff"]
                + 1.5
                * (context["home_qb_starter_probability"] - context["away_qb_starter_probability"])
            )
            margin = int(round(latent_margin + rng.normal(0, 8)))
            total = max(
                abs(margin), int(round(44 + 1.5 * features["home_plays_prior"] + rng.normal(0, 7)))
            )
            if (total - margin) % 2:
                total += 1
            home_market_probability = float(1 / (1 + np.exp(-latent_margin / 10)))
            market_spread = float(round(-latent_margin * 2) / 2)
            market_total = float(round((44 + features["home_plays_prior"]) * 2) / 2)
            digest = hashlib.sha256(game_id.encode()).hexdigest()
            rows.append(
                {
                    "canonical_event_id": f"canonical-nfl-{game_id}",
                    "nflverse_game_id": game_id,
                    "season": season,
                    "week": game_number // 2 + 1,
                    "game_date": kickoff.normalize(),
                    "home_team": home_team,
                    "away_team": away_team,
                    "canonical_event_start": kickoff,
                    "cutoff_role": "t24",
                    "as_of": as_of,
                    "source_cutoff": as_of,
                    "context_source_cutoff": as_of - pd.Timedelta(minutes=10),
                    "market_source_cutoff": as_of,
                    "baseline_source_cutoff": as_of - pd.Timedelta(days=1),
                    "feature_version": NFL_PREGAME_FEATURE_VERSION,
                    "baseline_feature_version": "nfl-game-pregame-v0.1.0",
                    "source_manifest_sha256": digest,
                    "feature_sha256": hashlib.sha256(f"feature:{game_id}".encode()).hexdigest(),
                    "operating_mode": "zero_stake_shadow",
                    "leakage_safe": True,
                    "nflverse_schedule_lines_used_as_prices": False,
                    "market_price_source": "sports_market_quotes",
                    "market_snapshot_role": "t24",
                    "home_margin": margin,
                    "total_points": total,
                    "label_home_win": int(margin > 0),
                    "label_away_win": int(margin < 0),
                    "label_tie": int(margin == 0),
                    "market_home_win_probability": home_market_probability,
                    "market_home_cover_probability": 0.5,
                    "market_over_probability": 0.5,
                    "market_home_spread": market_spread,
                    "market_total": market_total,
                    "market_moneyline_book_count": 3.0,
                    "market_spread_book_count": 3.0,
                    "market_total_book_count": 3.0,
                    **{column: False for column in NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS},
                    **features,
                    **context,
                    **missingness,
                }
            )
    return pd.DataFrame(rows)
