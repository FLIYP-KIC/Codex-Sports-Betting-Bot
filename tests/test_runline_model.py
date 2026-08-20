from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import duckdb
import numpy as np
import pandas as pd
import pytest

from mlb_betting_bot.artifact_security import artifact_sha256
from mlb_betting_bot.mart_model import MART_FEATURE_COLUMNS
from mlb_betting_bot.modeling import GamePrediction
from mlb_betting_bot.runline_backtest import (
    evaluate_priced_runline_shadow,
    game_date_block_bootstrap_interval,
)
from mlb_betting_bot.runline_model import (
    RUNLINE_CLASS_ORDER,
    RUNLINE_COMPONENT_ORDER,
    RUNLINE_FEATURE_COLUMNS,
    attach_runline_projections,
    load_runline_model_artifact,
    optimize_component_weights,
    prepare_runline_training_frame,
    runline_target_from_scores,
    select_calibrator,
    train_runline_model,
)


def test_runline_target_has_three_mutually_exclusive_margin_classes() -> None:
    assert runline_target_from_scores(2, 5) == "AWAY_2_PLUS"
    assert runline_target_from_scores(4, 3) == "ONE_RUN_GAME"
    assert runline_target_from_scores(7, 2) == "HOME_2_PLUS"
    with pytest.raises(ValueError, match="tied"):
        runline_target_from_scores(1, 1)


def test_prepare_training_frame_excludes_ties_and_derives_pregame_context() -> None:
    frame = _training_frame()
    prepared, exclusions = prepare_runline_training_frame(frame)

    assert exclusions["tied_final_score"] == 1
    assert not (prepared["home_score"] == prepared["away_score"]).any()
    seven_inning = prepared[
        (prepared["season"] == 2021) & prepared["is_doubleheader_game"].astype(bool)
    ]
    assert set(seven_inning["scheduled_innings"]) == {7}
    assert set(
        prepared.loc[~prepared["is_doubleheader_game"].astype(bool), "doubleheader_ordinal"]
    ) == {0}
    assert not ({"home_score", "away_score", "label_runline_class"} & set(RUNLINE_FEATURE_COLUMNS))


def test_optimizer_learns_simplex_weights_from_probabilities() -> None:
    labels = np.asarray([0, 1, 2, 0, 1, 2])
    strong = np.eye(3)[labels] * 0.88 + 0.04
    weak = np.full((len(labels), 3), 1 / 3)
    wrong = np.roll(strong, 1, axis=1)
    weights = optimize_component_weights(
        {
            RUNLINE_COMPONENT_ORDER[0]: strong,
            RUNLINE_COMPONENT_ORDER[1]: weak,
            RUNLINE_COMPONENT_ORDER[2]: wrong,
        },
        labels,
    )

    assert sum(weights.values()) == pytest.approx(1.0)
    assert weights[RUNLINE_COMPONENT_ORDER[0]] == pytest.approx(1.0)


def test_calibration_candidates_preserve_probability_simplex() -> None:
    labels = np.tile(np.arange(3), 12)
    probabilities = np.tile(np.asarray([[0.55, 0.25, 0.20]]), (len(labels), 1))
    calibrator, metadata = select_calibrator(
        probabilities[:18],
        labels[:18],
        probabilities[18:],
        labels[18:],
    )
    calibrated = calibrator.transform(probabilities)

    assert metadata["simplex_preserving"] is True
    assert np.isfinite(calibrated).all()
    assert np.all(calibrated >= 0)
    assert np.allclose(calibrated.sum(axis=1), 1.0)


def test_train_runline_model_writes_locked_shadow_artifact(tmp_path) -> None:
    duckdb_path = tmp_path / "runline.duckdb"
    frame = _training_frame()
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.register("training_frame", frame)
        conn.execute("CREATE TABLE mart_mlb_game_backtest AS SELECT * FROM training_frame")
        _install_identity_v2_odds(conn, frame)

    result = train_runline_model(duckdb_path, artifact_root=tmp_path / "artifacts")
    trusted_digest = artifact_sha256(result.model_artifact)
    payload = load_runline_model_artifact(
        result.model_artifact,
        expected_sha256=trusted_digest,
    )
    metrics = json.loads(result.metrics_artifact.read_text())
    predictions = pd.read_csv(result.predictions_artifact)
    priced = pd.read_csv(result.priced_backtest_artifact)

    assert result.model_card_artifact.exists()
    assert result.priced_backtest_artifact.exists()
    assert payload["recommendation_mode"] == "shadow_watchlist"
    assert payload["stakes_enabled"] is False
    assert payload["class_order"] == list(RUNLINE_CLASS_ORDER)
    assert sum(payload["component_weights"].values()) == pytest.approx(1.0)
    assert all(weight >= 0 for weight in payload["component_weights"].values())
    assert metrics["dataset"]["excluded"]["tied_final_score"] == 1
    assert metrics["windows"]["validation_2024"]["games"] == 9
    assert metrics["windows"]["holdout_2025"]["games"] == 9
    assert metrics["historical_odds_identity"]["verified"] is True
    assert metrics["historical_odds_identity"]["identity_version"] == 2
    assert metrics["artifact_security"]["model_sha256"] == trusted_digest
    assert metrics["artifact_security"]["verified_before_deserialization"] is True
    assert metrics["promotion_gate"]["comparison_baseline"] == ("calibrated_multinomial_logistic")
    assert metrics["promotion_gate"]["offline_checks"]["doubleheader_sample_minimum"] is False
    assert metrics["promotion_gate"]["offline_passed"] is False
    assert (
        metrics["promotion_gate"]["prospective_requirements"][
            "completed_doubleheader_games_min"
        ]
        == 25
    )
    assert (
        metrics["component_windows"]["holdout_2025"]["calibrated_multinomial_logistic"]["games"]
        == 9
    )
    assert [fold["target_season"] for fold in metrics["ensemble"]["oof_folds"]] == [
        2019,
        2020,
        2021,
        2022,
        2023,
    ]
    for fold in metrics["ensemble"]["oof_folds"]:
        assert max(fold["train_seasons"]) < fold["target_season"]
    priced_weight_folds = metrics["ensemble"]["priced_oof_weights_by_target_season"]
    assert priced_weight_folds[0]["target_season"] == 2019
    assert priced_weight_folds[0]["weight_fit_seasons"] == []
    assert priced_weight_folds[0]["weights"]["multinomial_logistic"] == 1.0
    for fold in priced_weight_folds[1:]:
        assert max(fold["weight_fit_seasons"]) < fold["target_season"]
    probability_columns = [f"probability_{name.lower()}" for name in RUNLINE_CLASS_ORDER]
    assert np.allclose(predictions[probability_columns].sum(axis=1), 1.0)
    priced_metrics = metrics["priced_runline_backtest"]
    assert priced_metrics["market_blend"]["enabled"] is False
    assert priced_metrics["pair_audit"]["exact_complementary_pairs"] == 27
    assert priced_metrics["windows"]["oof_development_2019_2023"]["priced_games"] == 27
    assert priced_metrics["windows"]["validation_2024"]["priced_games"] == 0
    assert priced_metrics["windows"]["holdout_2025"]["priced_games"] == 0
    assert len(priced) == 27
    assert priced["retrosheet_game_key"].is_unique

    base_prediction = GamePrediction(
        mlb_game_pk=123,
        home_team="Home Club",
        away_team="Away Club",
        home_win_probability=0.52,
        expected_total_runs=8.5,
        moneyline_lean="PASS",
        total_lean="PASS",
        as_of="2026-08-18T12:00:00+00:00",
    )
    attached = attach_runline_projections(
        [base_prediction],
        [_live_game()],
        date(2026, 8, 18),
        result.model_artifact,
        as_of=datetime(2026, 8, 18, 12, tzinfo=timezone.utc),
        expected_sha256=trusted_digest,
    )

    projection = attached[0].runline_projection
    assert projection is not None
    assert sum(projection.probabilities) == pytest.approx(1.0)
    assert projection.cover_probability(side="home", line=-1.5) == pytest.approx(
        projection.home_2_plus_probability
    )


def test_runline_training_fails_closed_without_verified_identity_v2(tmp_path) -> None:
    duckdb_path = tmp_path / "missing-identity.duckdb"
    frame = _training_frame()
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.register("training_frame", frame)
        conn.execute("CREATE TABLE mart_mlb_game_backtest AS SELECT * FROM training_frame")

    with pytest.raises(ValueError, match="identity-v2 tables"):
        train_runline_model(duckdb_path, artifact_root=tmp_path / "artifacts")


def test_runline_training_rejects_stale_identity_audit(tmp_path) -> None:
    duckdb_path = tmp_path / "stale-identity.duckdb"
    frame = _training_frame()
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.register("training_frame", frame)
        conn.execute("CREATE TABLE mart_mlb_game_backtest AS SELECT * FROM training_frame")
        _install_identity_v2_odds(conn, frame)
        conn.execute(
            """
            UPDATE audit_mlb_historical_odds_identity
            SET historical_odds_identity_version = 1, identity_version = 1
            """
        )

    with pytest.raises(ValueError, match="audit is not identity version 2"):
        train_runline_model(duckdb_path, artifact_root=tmp_path / "artifacts")


def test_priced_runline_shadow_uses_exact_pairs_and_one_side_per_game() -> None:
    predictions = pd.DataFrame(
        [
            {
                "retrosheet_game_key": "2021-A",
                "game_date": date(2021, 6, 1),
                "season": 2021,
                "split": "oof_development_2019_2023",
                "home_team_id": "HOM",
                "away_team_id": "AWY",
                "home_score": 5,
                "away_score": 2,
                "probability_away_2_plus": 0.20,
                "probability_one_run_game": 0.20,
                "probability_home_2_plus": 0.60,
            },
            {
                "retrosheet_game_key": "2021-B",
                "game_date": date(2021, 6, 2),
                "season": 2021,
                "split": "oof_development_2019_2023",
                "home_team_id": "HOM",
                "away_team_id": "AWY",
                "home_score": 2,
                "away_score": 5,
                "probability_away_2_plus": 0.55,
                "probability_one_run_game": 0.25,
                "probability_home_2_plus": 0.20,
            },
        ]
    )
    odds = pd.DataFrame(
        [
            *_runline_pair("book-a", "event-a", "2021-A", date(2021, 6, 1), "HOM", 110),
            *_runline_pair("book-b", "event-a2", "2021-A", date(2021, 6, 1), "HOM", 100),
            *_runline_pair("book-a", "event-b", "2021-B", date(2021, 6, 2), "AWY", 120),
            _odds_row("book-a", "single", "2021-B", date(2021, 6, 2), "AWY", -1.5, 115),
            _odds_row("book-a", "bad-lines", "2021-B", date(2021, 6, 2), "AWY", 1.5, -110),
            _odds_row("book-a", "bad-lines", "2021-B", date(2021, 6, 2), "HOM", 1.5, -110),
        ]
    )

    first = evaluate_priced_runline_shadow(
        predictions,
        odds,
        threshold_pct=0.0,
        bootstrap_samples=500,
        bootstrap_seed=17,
    )
    second_interval = game_date_block_bootstrap_interval(
        first.evaluated[first.evaluated["simulated"]],
        samples=500,
        seed=17,
    )

    assert len(first.evaluated) == 2
    assert first.evaluated["retrosheet_game_key"].is_unique
    assert set(first.evaluated["selection_team_id"]) == {"HOM", "AWY"}
    assert first.metrics["pair_audit"]["exact_complementary_pairs"] == 3
    assert first.metrics["pair_audit"]["rejected_not_two_sided"] == 1
    assert first.metrics["pair_audit"]["rejected_noncomplementary_lines"] == 1
    assert first.metrics["all"]["profit_units"] == pytest.approx(2.3)
    assert first.metrics["all"]["roi_pct"] == pytest.approx(115.0)
    assert first.metrics["all"]["max_drawdown_units"] == 0.0
    assert first.metrics["all"]["roi_pct_95_interval"] == second_interval
    assert first.metrics["market_blend"]["enabled"] is False


def _training_frame() -> pd.DataFrame:
    records: list[dict] = []
    feature_positions = {name: index for index, name in enumerate(MART_FEATURE_COLUMNS)}
    for season in range(2016, 2026):
        start = date(season, 4, 1)
        for game_index in range(9):
            class_index = game_index % 3
            if class_index == 0:
                home_score, away_score, signal = 2, 5, -1.0
            elif class_index == 1:
                home_score, away_score, signal = 4, 3, 0.0
            else:
                home_score, away_score, signal = 6, 2, 1.0
            is_doubleheader = game_index in {3, 4}
            record = {
                "retrosheet_game_key": f"{season}-{game_index}",
                "game_date": start + timedelta(days=game_index),
                "season": season,
                "game_number": "1" if game_index == 3 else "2" if game_index == 4 else "0",
                "home_team_id": "HOM",
                "away_team_id": "AWY",
                "home_score": home_score,
                "away_score": away_score,
            }
            for feature_name, position in feature_positions.items():
                record[feature_name] = float(((season + game_index + position) % 11) / 10)
            record["is_doubleheader_game"] = int(is_doubleheader)
            record["season_run_diff_pg_diff"] = signal
            record["last10_run_diff_pg_diff"] = signal * 0.7
            record["last30_run_diff_pg_diff"] = signal * 0.5
            records.append(record)
    tied = dict(records[-1])
    tied["retrosheet_game_key"] = "2025-tied"
    tied["game_date"] = date(2025, 9, 29)
    tied["home_score"] = 1
    tied["away_score"] = 1
    records.append(tied)
    return pd.DataFrame(records)


def _install_identity_v2_odds(conn: duckdb.DuckDBPyConnection, frame: pd.DataFrame) -> None:
    priced_games = frame[
        frame["season"].between(2019, 2021) & (frame["home_score"] != frame["away_score"])
    ]
    odds_rows: list[dict] = []
    for row in priced_games.to_dict("records"):
        odds_rows.extend(
            _runline_pair(
                "fixture",
                str(row["retrosheet_game_key"]),
                str(row["retrosheet_game_key"]),
                row["game_date"],
                "HOM",
                110,
                source_file=f"fixture-{row['season']}.csv",
            )
        )
    odds = pd.DataFrame(odds_rows)
    audit = pd.DataFrame(
        [
            {
                "historical_odds_identity_version": 2,
                "identity_version": 2,
                "built_at": datetime(2026, 8, 18, tzinfo=timezone.utc),
                "raw_rows": len(odds),
                "source_events": len(priced_games),
                "matched_events": len(priced_games),
                "ambiguous_events": 0,
                "unmatched_events": 0,
                "invalid_source_events": 0,
                "duplicate_conflicts": 0,
                "eligible_staged_rows": len(odds),
            }
        ]
    )
    conn.register("identity_v2_odds", odds)
    conn.register("identity_v2_audit", audit)
    conn.execute("CREATE TABLE stg_mlb_historical_odds AS SELECT * FROM identity_v2_odds")
    conn.execute(
        "CREATE TABLE audit_mlb_historical_odds_identity AS SELECT * FROM identity_v2_audit"
    )


def _runline_pair(
    source_id: str,
    event_key: str,
    game_key: str,
    game_date: date,
    favorite_team: str,
    favorite_price: int,
    *,
    source_file: str = "fixture.csv",
) -> list[dict]:
    underdog_team = "AWY" if favorite_team == "HOM" else "HOM"
    underdog_price = -(abs(favorite_price) + 20)
    return [
        _odds_row(
            source_id,
            event_key,
            game_key,
            game_date,
            favorite_team,
            -1.5,
            favorite_price,
            source_file=source_file,
        ),
        _odds_row(
            source_id,
            event_key,
            game_key,
            game_date,
            underdog_team,
            1.5,
            underdog_price,
            source_file=source_file,
        ),
    ]


def _odds_row(
    source_id: str,
    event_key: str,
    game_key: str,
    game_date: date,
    selection_team_id: str,
    line: float,
    close_price: int,
    *,
    source_file: str = "fixture.csv",
) -> dict:
    return {
        "source_id": source_id,
        "source_file": source_file,
        "source_event_key": event_key,
        "game_date": game_date,
        "retrosheet_game_key": game_key,
        "mapping_status": "matched",
        "historical_odds_identity_version": 2,
        "market": "runline",
        "selection_team_id": selection_team_id,
        "line": line,
        "close_price": close_price,
    }


def _live_game() -> dict:
    return {
        "mlb_game_pk": 123,
        "game_date": "2026-08-18",
        "start_time": "2026-08-18T23:00:00Z",
        "status": "Scheduled",
        "home_team_id": 1,
        "away_team_id": 2,
        "home_team_name": "Home Club",
        "away_team_name": "Away Club",
        "home_score": None,
        "away_score": None,
        "metadata": {
            "dayNight": "night",
            "doubleHeader": "N",
            "gameNumber": 1,
            "scheduledInnings": 9,
        },
    }
