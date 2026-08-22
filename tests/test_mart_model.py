from __future__ import annotations

from datetime import date, datetime, timezone

import duckdb

from mlb_betting_bot.artifact_security import artifact_sha256
from mlb_betting_bot.historical_transform import (
    build_mlb_game_backtest_mart,
    stage_retrosheet_game_logs,
)
from mlb_betting_bot.mart_model import (
    MART_FEATURE_COLUMNS,
    build_live_mart_feature_rows,
    predict_live_games_with_artifact,
    train_mart_baseline_model,
)


def test_train_mart_baseline_model_writes_artifacts(tmp_path) -> None:
    result = _build_training_fixture(tmp_path)

    assert result.model_artifact.exists()
    assert result.metrics_artifact.exists()
    assert result.predictions_artifact.exists()
    assert result.metrics["windows"]["train"]["games"] == 11
    assert result.metrics["windows"]["validation"]["games"] == 4
    assert result.metrics["windows"]["holdout"]["games"] == 4
    assert result.metrics["feature_columns"] == MART_FEATURE_COLUMNS


def test_live_mart_feature_rows_use_prior_dates_only() -> None:
    rows = build_live_mart_feature_rows(
        [
            _live_game(1, "2026-04-01", "2026-04-01T17:00:00Z", 5, 3),
            _live_game(2, "2026-04-02", "2026-04-02T15:00:00Z", 1, 9),
            _live_game(3, "2026-04-02", "2026-04-02T23:00:00Z", None, None),
        ],
        date(2026, 4, 2),
        as_of=datetime(2026, 4, 2, 22, tzinfo=timezone.utc),
    )

    late_game = next(row for row in rows if row.mlb_game_pk == 3)

    assert late_game.features["home_season_games_prior"] == 1
    assert late_game.features["away_season_games_prior"] == 1
    assert late_game.features["home_season_run_diff_pg_prior"] == 2
    assert late_game.features["away_season_run_diff_pg_prior"] == -2
    assert late_game.features["home_last10_games_prior"] == 1
    assert late_game.features["away_last10_games_prior"] == 1


def test_predict_live_games_with_artifact_uses_saved_model(tmp_path) -> None:
    result = _build_training_fixture(tmp_path)
    predictions = predict_live_games_with_artifact(
        [
            _live_game(1, "2026-04-01", "2026-04-01T17:00:00Z", 5, 3),
            _live_game(2, "2026-04-02", "2026-04-02T23:00:00Z", None, None),
        ],
        date(2026, 4, 2),
        result.model_artifact,
        as_of=datetime(2026, 4, 2, 12, tzinfo=timezone.utc),
        expected_sha256=artifact_sha256(result.model_artifact),
    )

    assert len(predictions) == 1
    assert predictions[0].mlb_game_pk == 2
    assert 0 < predictions[0].home_win_probability < 1
    assert predictions[0].expected_total_runs > 0


def test_mart_artifact_is_verified_before_deserialization(tmp_path) -> None:
    result = _build_training_fixture(tmp_path)
    trusted_digest = artifact_sha256(result.model_artifact)
    result.model_artifact.write_bytes(result.model_artifact.read_bytes() + b"tampered")

    try:
        predict_live_games_with_artifact(
            [_live_game(2, "2026-04-02", "2026-04-02T23:00:00Z", None, None)],
            date(2026, 4, 2),
            result.model_artifact,
            expected_sha256=trusted_digest,
        )
    except ValueError as exc:
        assert "SHA-256" in str(exc)
    else:
        raise AssertionError("tampered model artifact must be rejected")


def test_live_mart_feature_rows_use_fresh_weather_snapshot() -> None:
    game = _live_game(3, "2026-04-02", "2026-04-02T23:00:00Z", None, None)
    game["venue_name"] = "Kauffman Stadium"
    rows = build_live_mart_feature_rows(
        [game],
        date(2026, 4, 2),
        weather_by_game={
            3: {
                "fresh": True,
                "roof_type": "outdoor",
                "temperature_2m_f": 84.0,
                "relative_humidity_2m": 62.0,
                "precipitation_in": 0.02,
                "wind_speed_10m_mph": 12.0,
                "wind_direction_10m": 180.0,
                "surface_pressure_hpa": 1005.0,
            }
        },
    )

    features = rows[0].features
    assert features["weather_temperature_2m_f"] == 84.0
    assert features["weather_relative_humidity_2m"] == 62.0
    assert features["weather_has_precipitation"] == 1
    assert features["weather_is_missing"] == 0


def test_live_mart_feature_rows_reject_stale_weather_snapshot() -> None:
    game = _live_game(3, "2026-04-02", "2026-04-02T23:00:00Z", None, None)
    rows = build_live_mart_feature_rows(
        [game],
        date(2026, 4, 2),
        weather_by_game={3: {"fresh": False, "temperature_2m_f": 99.0}},
    )

    assert rows[0].features["weather_temperature_2m_f"] == 70.0
    assert rows[0].features["weather_is_missing"] == 1


def _build_training_fixture(tmp_path):
    duckdb_path = tmp_path / "historical.duckdb"
    _create_raw_game_log_table(
        duckdb_path,
        2023,
        rows=[
            _game_row(f"202304{day:02d}", "0", "NYN", "KCA", day % 8 + 1, day % 6 + 2)
            for day in range(1, 12)
        ],
    )
    _create_raw_game_log_table(
        duckdb_path,
        2024,
        rows=[
            _game_row(f"202404{day:02d}", "0", "NYN", "KCA", day % 5 + 2, day % 7 + 1)
            for day in range(1, 5)
        ],
    )
    _create_raw_game_log_table(
        duckdb_path,
        2025,
        rows=[
            _game_row(f"202504{day:02d}", "0", "NYN", "KCA", day % 4 + 1, day % 9 + 2)
            for day in range(1, 5)
        ],
    )
    stage_retrosheet_game_logs(
        duckdb_path,
        start_season=2023,
        end_season=2025,
    )
    build_mlb_game_backtest_mart(
        duckdb_path,
        start_season=2023,
        end_season=2025,
    )
    return train_mart_baseline_model(
        duckdb_path,
        artifact_root=tmp_path / "artifacts",
    )


def _live_game(
    game_pk: int,
    game_date: str,
    start_time: str,
    home_score: int | None,
    away_score: int | None,
) -> dict:
    return {
        "mlb_game_pk": game_pk,
        "game_date": game_date,
        "start_time": start_time,
        "status": "Final" if home_score is not None else "Scheduled",
        "home_team_id": 1,
        "away_team_id": 2,
        "home_team_name": "Home Club",
        "away_team_name": "Away Club",
        "home_score": home_score,
        "away_score": away_score,
        "metadata": {"dayNight": "night", "gameNumber": 1},
    }


def _create_raw_game_log_table(
    duckdb_path,
    season: int,
    rows: list[list[str | None]] | None = None,
) -> None:
    rows = rows or [_game_row()]
    columns = ", ".join([f"column{index:03d} VARCHAR" for index in range(161)])
    placeholders = ", ".join(["?"] * 162)
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.execute(
            f"""
            CREATE TABLE raw_retrosheet_game_logs_gl{season} (
                {columns},
                filename VARCHAR
            )
            """
        )
        for values in rows:
            conn.execute(
                f"INSERT INTO raw_retrosheet_game_logs_gl{season} VALUES ({placeholders})",
                values + [f"gl{season}.txt"],
            )


def _game_row(
    game_date: str = "20160403",
    game_number: str = "0",
    away_team: str = "NYN",
    home_team: str = "KCA",
    away_score: int = 3,
    home_score: int = 4,
) -> list[str | None]:
    values: list[str | None] = [None] * 161
    values[0] = game_date
    values[1] = game_number
    values[2] = "Sun"
    values[3] = away_team
    values[4] = "NL"
    values[5] = "1"
    values[6] = home_team
    values[7] = "AL"
    values[8] = "1"
    values[9] = str(away_score)
    values[10] = str(home_score)
    values[11] = "51"
    values[12] = "N"
    values[16] = "KAN06"
    values[17] = "40030"
    values[18] = "193"
    values[77] = "ump001"
    values[78] = "Umpire One"
    values[101] = "away_sp"
    values[102] = "Away Starter"
    values[103] = "home_sp"
    values[104] = "Home Starter"
    values[160] = "Y"
    return values
