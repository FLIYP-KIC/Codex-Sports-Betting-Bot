from __future__ import annotations

from datetime import datetime, timezone

from mlb_betting_bot.storage import PostgresStore


class RecordingConnection:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, sql, params):
        self.calls.append((sql, params))
        return self


class RecordingStore(PostgresStore):
    def __init__(self) -> None:
        self.database_url = "postgresql://example"
        self.connection = RecordingConnection()

    def _connect(self):
        return self.connection


def test_insert_predictions_persists_three_runline_classes_under_runline_model() -> None:
    store = RecordingStore()
    prediction = {
        "mlb_game_pk": 123,
        "moneyline_lean": "HOME",
        "home_win_probability": 0.55,
        "expected_total_runs": 8.7,
        "runline_projection": {
            "away_2_plus_probability": 0.31,
            "one_run_probability": 0.27,
            "home_2_plus_probability": 0.42,
            "component_weights": {
                "multinomial_logistic": 0.42,
                "hist_gradient_boosting": 0.5,
                "negative_binomial_score": 0.08,
            },
            "calibration_method": "temperature",
            "model_version": "0.1.0",
            "as_of": "2026-08-18T14:00:00+00:00",
        },
    }

    inserted = store.insert_predictions(
        "moneyline-model",
        [prediction],
        datetime(2026, 8, 18, 14, tzinfo=timezone.utc),
        runline_model_run_id="runline-model",
    )

    assert inserted == 4
    assert store.connection.calls[0][1][0] == "moneyline-model"
    assert [call[1][3] for call in store.connection.calls[1:]] == [
        "AWAY_2_PLUS",
        "ONE_RUN_GAME",
        "HOME_2_PLUS",
    ]
    assert {call[1][0] for call in store.connection.calls[1:]} == {"runline-model"}
    assert [call[1][4] for call in store.connection.calls[1:]] == [0.31, 0.27, 0.42]
