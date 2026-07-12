from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen


@dataclass(frozen=True)
class OpenMeteoClient:
    base_url: str = "https://api.open-meteo.com/v1/forecast"
    archive_base_url: str = "https://archive-api.open-meteo.com/v1/archive"

    def forecast(self, latitude: float, longitude: float, forecast_date: date) -> dict[str, Any]:
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "hourly": (
                "temperature_2m,relative_humidity_2m,precipitation_probability,"
                "precipitation,wind_speed_10m,wind_direction_10m,"
                "wind_gusts_10m,surface_pressure"
            ),
            "timezone": "UTC",
            "temperature_unit": "fahrenheit",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "start_date": forecast_date.isoformat(),
            "end_date": forecast_date.isoformat(),
        }
        with urlopen(f"{self.base_url}?{urlencode(params)}", timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def historical_hourly(
        self,
        latitude: float,
        longitude: float,
        start_date: date,
        end_date: date,
    ) -> dict[str, Any]:
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "hourly": (
                "temperature_2m,relative_humidity_2m,precipitation,"
                "wind_speed_10m,wind_direction_10m,surface_pressure"
            ),
            "temperature_unit": "fahrenheit",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "timezone": "auto",
        }
        with urlopen(f"{self.archive_base_url}?{urlencode(params)}", timeout=45) as response:
            return json.loads(response.read().decode("utf-8"))
