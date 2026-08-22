from __future__ import annotations

from datetime import date

import duckdb

from mlb_betting_bot.weather import (
    build_open_meteo_forecast_snapshots,
    build_open_meteo_game_weather,
)


class FakeOpenMeteoClient:
    def historical_hourly(self, latitude, longitude, start_date, end_date):
        assert latitude
        assert longitude
        assert start_date == date(2016, 4, 3)
        assert end_date == date(2016, 4, 4)
        return {
            "hourly": {
                "time": [
                    "2016-04-03T19:00",
                    "2016-04-04T13:00",
                ],
                "temperature_2m": [61.2, 68.5],
                "relative_humidity_2m": [52, 45],
                "precipitation": [0.0, 0.02],
                "wind_speed_10m": [8.1, 12.3],
                "wind_direction_10m": [180, 210],
                "surface_pressure": [1009.1, 1011.4],
            }
        }

    def forecast(self, latitude, longitude, forecast_date):
        return {
            "daily": {
                "temperature_2m_max": [82.0],
                "temperature_2m_min": [71.0],
                "precipitation_probability_max": [35],
            },
            "hourly": {
                "time": ["2026-06-09T22:00", "2026-06-09T23:00"],
                "temperature_2m": [78.0, 76.5],
                "relative_humidity_2m": [44.0, 51.0],
                "precipitation_probability": [10, 25],
                "precipitation": [0.0, 0.01],
                "wind_speed_10m": [6.5, 9.2],
                "wind_direction_10m": [170, 190],
                "wind_gusts_10m": [11.0, 14.0],
                "surface_pressure": [1008.0, 1007.0],
            }
        }


def test_build_open_meteo_game_weather_stages_game_rows(tmp_path) -> None:
    duckdb_path = tmp_path / "weather.duckdb"
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.execute(
            """
            CREATE TABLE stg_retrosheet_game_logs (
                retrosheet_game_key VARCHAR,
                game_date DATE,
                season INTEGER,
                park_id VARCHAR,
                day_night VARCHAR
            )
            """
        )
        conn.execute(
            """
            INSERT INTO stg_retrosheet_game_logs VALUES
              ('g1', DATE '2016-04-03', 2016, 'KAN06', 'N'),
              ('g2', DATE '2016-04-04', 2016, 'KAN06', 'D'),
              ('g3', DATE '2016-04-04', 2016, 'UNKNOWN', 'D')
            """
        )

    result = build_open_meteo_game_weather(
        duckdb_path,
        start_season=2016,
        end_season=2016,
        client=FakeOpenMeteoClient(),
    )

    assert result.rows == 2
    assert result.games_seen == 3
    assert result.games_with_ballpark == 2
    assert result.games_without_ballpark == 1
    assert result.requests_made == 1

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        rows = conn.execute(
            """
            SELECT retrosheet_game_key, weather_hour_local, temperature_2m_f,
                   precipitation_in, wind_speed_10m_mph
            FROM stg_open_meteo_game_weather
            ORDER BY retrosheet_game_key
            """
        ).fetchall()

    assert rows == [
        ("g1", "2016-04-03T19:00", 61.2, 0.0, 8.1),
        ("g2", "2016-04-04T13:00", 68.5, 0.02, 12.3),
    ]


def test_build_open_meteo_forecast_snapshots_maps_venue() -> None:
    rows = build_open_meteo_forecast_snapshots(
        [
            {
                "game_date": "2026-06-09",
                "mlb_game_pk": 123,
                "venue_name": "Kauffman Stadium",
                "start_time": "2026-06-09T23:10:00Z",
            }
        ],
        forecast_date=date(2026, 6, 9),
        client=FakeOpenMeteoClient(),
    )

    assert len(rows) == 1
    assert rows[0]["temperature_max_f"] == 82.0
    assert rows[0]["forecast_hour_local"] == "2026-06-09T23:00"
    assert rows[0]["temperature_2m_f"] == 76.5
    assert rows[0]["wind_speed_10m_mph"] == 9.2
    assert rows[0]["relative_humidity_2m"] == 51.0
    assert rows[0]["surface_pressure_hpa"] == 1007.0
    assert rows[0]["wind_gusts_10m_mph"] == 14.0
    assert rows[0]["roof_type"] == "outdoor"
