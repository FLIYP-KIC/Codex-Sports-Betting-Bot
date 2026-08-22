from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from mlb_betting_bot.ballparks import BALLPARKS, get_ballpark
from mlb_betting_bot.clients.open_meteo import OpenMeteoClient
from mlb_betting_bot.historical_sources import HistoricalSourceError


@dataclass(frozen=True)
class WeatherBuildResult:
    table: str
    source_table: str
    rows: int
    games_seen: int
    games_with_ballpark: int
    games_without_ballpark: int
    requests_made: int
    start_season: int
    end_season: int


def build_open_meteo_forecast_snapshots(
    games: list[dict[str, Any]],
    *,
    forecast_date: date,
    client: OpenMeteoClient | None = None,
) -> list[dict[str, Any]]:
    weather_client = client or OpenMeteoClient()
    rows: list[dict[str, Any]] = []
    for game in games:
        ballpark = find_ballpark_by_venue(game.get("venue_name"))
        if ballpark is None:
            continue
        payload = weather_client.forecast(ballpark.latitude, ballpark.longitude, forecast_date)
        daily = payload.get("daily") or {}
        hourly = _nearest_hourly_weather(payload, game.get("start_time"), forecast_date)
        rows.append(
            {
                "provider": "open_meteo",
                "game_date": game.get("game_date") or forecast_date.isoformat(),
                "mlb_game_pk": game.get("mlb_game_pk"),
                "venue_name": game.get("venue_name"),
                "latitude": ballpark.latitude,
                "longitude": ballpark.longitude,
                "forecast_for": forecast_date,
                "temperature_max_f": _first_float(daily.get("temperature_2m_max")),
                "temperature_min_f": _first_float(daily.get("temperature_2m_min")),
                "precipitation_probability_max": _first_float(
                    daily.get("precipitation_probability_max")
                ),
                "wind_speed_10m_mph": _optional_float(hourly.get("wind_speed_10m")),
                "wind_direction_10m": _optional_float(hourly.get("wind_direction_10m")),
                "roof_type": ballpark.roof_type,
                "forecast_hour_local": hourly.get("time"),
                "temperature_2m_f": _optional_float(hourly.get("temperature_2m")),
                "relative_humidity_2m": _optional_float(
                    hourly.get("relative_humidity_2m")
                ),
                "precipitation_probability": _optional_float(
                    hourly.get("precipitation_probability")
                ),
                "precipitation_in": _optional_float(hourly.get("precipitation")),
                "wind_gusts_10m_mph": _optional_float(hourly.get("wind_gusts_10m")),
                "surface_pressure_hpa": _optional_float(hourly.get("surface_pressure")),
                "raw": payload,
            }
        )
    return rows


def summarize_weather_snapshots(rows: list[dict[str, Any]]) -> dict[str, Any]:
    outdoor = [row for row in rows if row.get("roof_type") == "outdoor"]
    rain_risk = [
        row
        for row in rows
        if (row.get("precipitation_probability_max") or 0) >= 40
        and row.get("roof_type") == "outdoor"
    ]
    return {
        "games": len(rows),
        "outdoor_games": len(outdoor),
        "rain_risk_games": len(rain_risk),
        "missing_ballpark": 0,
    }


def find_ballpark_by_venue(venue_name: Any):
    normalized = _normalize_venue(venue_name)
    if not normalized:
        return None
    for ballpark in BALLPARKS.values():
        if _normalize_venue(ballpark.name) == normalized:
            return ballpark
    aliases = {
        "guaranteedratefield": "CHI11",
        "ratefield": "CHI11",
        "americanfamilyfield": "MIL06",
        "globelifefield": "ARL03",
        "loanDepotpark".lower(): "MIA02",
        "rogerscentre": "TOR02",
        "yankeestadium": "NYC21",
        "citifield": "NYC20",
        "athletics": "SAC01",
        "sutterhealthpark": "SAC01",
        "athleticsballpark": "SAC01",
        "sacramento": "SAC01",
        "steinbrennerfield": "TAM02",
        "georgemsteinbrennerfield": "TAM02",
    }
    return get_ballpark(aliases.get(normalized))


def build_open_meteo_game_weather(
    duckdb_path: Path,
    *,
    start_season: int = 2016,
    end_season: int = 2025,
    source_table: str = "stg_retrosheet_game_logs",
    table_name: str = "stg_open_meteo_game_weather",
    client: OpenMeteoClient | None = None,
    max_requests: int | None = None,
) -> WeatherBuildResult:
    try:
        import duckdb
    except ImportError as exc:
        raise HistoricalSourceError("duckdb is required to build weather features") from exc

    weather_client = client or OpenMeteoClient()
    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        games = conn.execute(
            f"""
            SELECT retrosheet_game_key, game_date, season, park_id, day_night
            FROM "{source_table}"
            WHERE season BETWEEN ? AND ?
            ORDER BY park_id, game_date, retrosheet_game_key
            """,
            [start_season, end_season],
        ).df()

    if games.empty:
        raise HistoricalSourceError(f"No games found in {source_table}")

    games["ballpark_known"] = games["park_id"].map(lambda value: get_ballpark(value) is not None)
    request_groups = _park_groups(games[games["ballpark_known"]])
    rows: list[dict[str, Any]] = []
    requests_made = 0

    for park_id, group in request_groups:
        if max_requests is not None and requests_made >= max_requests:
            break
        ballpark = get_ballpark(park_id)
        if ballpark is None:
            continue

        start = _as_date(group["game_date"].min())
        end = _as_date(group["game_date"].max())
        payload = weather_client.historical_hourly(
            ballpark.latitude,
            ballpark.longitude,
            start,
            end,
        )
        requests_made += 1
        hourly = _hourly_lookup(payload)

        for game in group.to_dict("records"):
            hour_key = f"{_as_date(game['game_date']).isoformat()}T{_estimated_hour(game['day_night']):02d}:00"
            observed = hourly.get(hour_key) or {}
            rows.append(
                {
                    "retrosheet_game_key": game["retrosheet_game_key"],
                    "game_date": _as_date(game["game_date"]).isoformat(),
                    "season": int(game["season"]),
                    "park_id": park_id,
                    "weather_hour_local": hour_key,
                    "latitude": ballpark.latitude,
                    "longitude": ballpark.longitude,
                    "roof_type": ballpark.roof_type,
                    "temperature_2m_f": _optional_float(observed.get("temperature_2m")),
                    "relative_humidity_2m": _optional_float(
                        observed.get("relative_humidity_2m")
                    ),
                    "precipitation_in": _optional_float(observed.get("precipitation")),
                    "wind_speed_10m_mph": _optional_float(observed.get("wind_speed_10m")),
                    "wind_direction_10m": _optional_float(
                        observed.get("wind_direction_10m")
                    ),
                    "surface_pressure_hpa": _optional_float(
                        observed.get("surface_pressure")
                    ),
                }
            )

    frame = pd.DataFrame(rows, columns=_WEATHER_COLUMNS)
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.register("weather_frame", frame)
        conn.execute(f'CREATE OR REPLACE TABLE "{table_name}" AS SELECT * FROM weather_frame')
        row_count = conn.execute(f'SELECT count(*) FROM "{table_name}"').fetchone()[0]

    return WeatherBuildResult(
        table=table_name,
        source_table=source_table,
        rows=int(row_count),
        games_seen=int(len(games)),
        games_with_ballpark=int(games["ballpark_known"].sum()),
        games_without_ballpark=int((~games["ballpark_known"]).sum()),
        requests_made=requests_made,
        start_season=start_season,
        end_season=end_season,
    )


def _park_groups(frame: pd.DataFrame):
    working = frame.copy()
    working["season"] = working["season"].astype(int)
    for key, group in working.groupby("park_id", sort=True):
        yield key, group


def _hourly_lookup(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    lookup: dict[str, dict[str, Any]] = {}
    for index, timestamp in enumerate(times):
        lookup[str(timestamp)] = {
            key: values[index]
            for key, values in hourly.items()
            if key != "time" and isinstance(values, list) and index < len(values)
        }
    return lookup


def _nearest_hourly_weather(
    payload: dict[str, Any],
    start_time: Any,
    forecast_date: date,
) -> dict[str, Any]:
    hourly = _hourly_lookup(payload)
    if not hourly:
        return {}
    target = _parse_start_hour(start_time, forecast_date)
    best_key = min(
        hourly,
        key=lambda key: abs((_parse_hour_key(key) - target).total_seconds()),
    )
    return {"time": best_key, **hourly[best_key]}


def _parse_start_hour(start_time: Any, forecast_date: date) -> datetime:
    if start_time:
        try:
            parsed = datetime.fromisoformat(str(start_time).replace("Z", "+00:00"))
            return parsed.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
        except ValueError:
            pass
    return datetime.combine(forecast_date, time(hour=19), tzinfo=timezone.utc)


def _parse_hour_key(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _estimated_hour(day_night: Any) -> int:
    raw = str(day_night or "").upper()
    if raw in {"D", "DAY"}:
        return 13
    return 19


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if hasattr(value, "date"):
        return value.date()
    return date.fromisoformat(str(value)[:10])


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_float(values: Any) -> float | None:
    if isinstance(values, list) and values:
        return _optional_float(values[0])
    return _optional_float(values)


def _normalize_venue(value: Any) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


_WEATHER_COLUMNS = [
    "retrosheet_game_key",
    "game_date",
    "season",
    "park_id",
    "weather_hour_local",
    "latitude",
    "longitude",
    "roof_type",
    "temperature_2m_f",
    "relative_humidity_2m",
    "precipitation_in",
    "wind_speed_10m_mph",
    "wind_direction_10m",
    "surface_pressure_hpa",
]
