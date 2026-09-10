from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from nfl_betting_bot.identity import team_display_name
from nfl_betting_bot.venues import NFLVenue


OPEN_METEO_SOURCE_KEY = "open_meteo"
OPEN_METEO_ENDPOINT = "/v1/forecast"
OPEN_METEO_SOURCE_URL = "https://api.open-meteo.com/v1/forecast"


class NFLWeatherContractError(ValueError):
    """Raised before context persistence when a weather response drifts."""


class OpenMeteoForecastClient(Protocol):
    def forecast(
        self, latitude: float, longitude: float, forecast_date: Any
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class NFLWeatherAcquisition:
    context_payload: dict[str, Any]
    provider_requests_made: int
    paid_credits_used: int = 0


def build_open_meteo_nfl_weather_payload(
    event: dict[str, Any],
    venue: NFLVenue,
    *,
    provider_payload: dict[str, Any],
    fetched_at: datetime,
) -> NFLWeatherAcquisition:
    """Normalize one already-fetched global forecast into the Phase 3 contract."""

    captured = _aware(fetched_at, "fetched_at").astimezone(timezone.utc)
    kickoff = _aware(event.get("scheduled_start"), "scheduled_start").astimezone(timezone.utc)
    if captured >= kickoff:
        raise NFLWeatherContractError("weather collection must precede kickoff")
    if str(event.get("venue_key") or "") != venue.canonical_key:
        raise NFLWeatherContractError("event venue does not match the reviewed venue registry")

    provider_event_id = str(event.get("provider_event_id") or "").strip()
    home_key = str(event.get("home_participant_key") or "")
    away_key = str(event.get("away_participant_key") or "")
    home_name = team_display_name(home_key)
    away_name = team_display_name(away_key)
    if not provider_event_id or home_name is None or away_name is None:
        raise NFLWeatherContractError("canonical event identity is incomplete")

    point = _nearest_hour(provider_payload, kickoff)
    valid_from = point["time"]
    probability = point["precipitation_probability"]
    context_payload = {
        "schema_version": 1,
        "sport_key": "nfl",
        "source_key": OPEN_METEO_SOURCE_KEY,
        "source_url": OPEN_METEO_SOURCE_URL,
        "records": [
            {
                "record_id": f"{provider_event_id}:{captured.strftime('%Y%m%dT%H%M%SZ')}",
                "family": "weather",
                # Open-Meteo's generic endpoint does not expose a model-run issue
                # timestamp. Capture time is the conservative first-known time.
                "published_at": captured.isoformat(),
                "observed_at": captured.isoformat(),
                "provider_updated_at": None,
                "valid_from": valid_from.isoformat(),
                "valid_to": (valid_from + timedelta(hours=1)).isoformat(),
                "event": {
                    "provider_event_id": f"open-meteo:{provider_event_id}",
                    "commence_time": kickoff.isoformat(),
                    "home_team": home_name,
                    "away_team": away_name,
                },
                "team": {"provider_id": home_key.rsplit(":", 1)[-1], "name": home_name},
                "player": None,
                "venue": {
                    "provider_id": (
                        f"open-meteo:{venue.latitude:.6f},{venue.longitude:.6f}"
                    ),
                    "name": venue.name,
                    "canonical_key": venue.canonical_key,
                },
                "facts": {
                    "forecast_issued_at": captured.isoformat(),
                    "forecast_valid_at": kickoff.isoformat(),
                    "temperature_f": point["temperature_2m"],
                    "wind_mph": point["wind_speed_10m"],
                    "precipitation_probability": probability / 100.0,
                    "issue_time_semantics": "capture_time_provider_issue_unavailable",
                    "source_payload": provider_payload,
                },
            }
        ],
    }
    return NFLWeatherAcquisition(
        context_payload=context_payload,
        provider_requests_made=1,
    )


def build_manual_nfl_venue_payload(
    event: dict[str, Any], venue: NFLVenue
) -> dict[str, Any]:
    """Build the zero-network venue fact paired with a live weather capture."""

    kickoff = _aware(event.get("scheduled_start"), "scheduled_start").astimezone(timezone.utc)
    provider_event_id = str(event.get("provider_event_id") or "").strip()
    home_key = str(event.get("home_participant_key") or "")
    away_key = str(event.get("away_participant_key") or "")
    home_name = team_display_name(home_key)
    away_name = team_display_name(away_key)
    if not provider_event_id or home_name is None or away_name is None:
        raise NFLWeatherContractError("canonical event identity is incomplete")
    return {
        "schema_version": 1,
        "sport_key": "nfl",
        "source_key": "nfl_context_manual",
        "source_url": "repo://src/nfl_betting_bot/venues.py",
        "records": [
            {
                "record_id": f"venue:{venue.canonical_key}:{provider_event_id}:v1",
                "family": "venue",
                "published_at": venue.reviewed_at.isoformat(),
                "observed_at": venue.reviewed_at.isoformat(),
                "provider_updated_at": None,
                "valid_from": venue.valid_from.isoformat(),
                "valid_to": venue.valid_to.isoformat() if venue.valid_to else None,
                "event": {
                    "provider_event_id": f"venue-registry:{provider_event_id}",
                    "commence_time": kickoff.isoformat(),
                    "home_team": home_name,
                    "away_team": away_name,
                },
                "team": {"provider_id": home_key.rsplit(":", 1)[-1], "name": home_name},
                "player": None,
                "venue": {
                    "provider_id": f"venue-registry:{venue.canonical_key}",
                    "name": venue.name,
                    "canonical_key": venue.canonical_key,
                },
                "facts": {
                    "timezone": venue.timezone,
                    "latitude": venue.latitude,
                    "longitude": venue.longitude,
                    "roof": venue.roof,
                    "surface": venue.surface,
                    "source_urls": list(venue.source_urls),
                },
            }
        ],
    }


def _nearest_hour(payload: dict[str, Any], kickoff: datetime) -> dict[str, Any]:
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        raise NFLWeatherContractError("Open-Meteo response is missing hourly data")
    fields = (
        "time",
        "temperature_2m",
        "wind_speed_10m",
        "precipitation_probability",
    )
    values = {field: hourly.get(field) for field in fields}
    if any(not isinstance(value, list) or not value for value in values.values()):
        raise NFLWeatherContractError("Open-Meteo hourly response is incomplete")
    lengths = {len(value) for value in values.values()}
    if len(lengths) != 1:
        raise NFLWeatherContractError("Open-Meteo hourly arrays have different lengths")

    times = [_open_meteo_time(value) for value in values["time"]]
    prior_indices = [item for item, value in enumerate(times) if value <= kickoff]
    index = max(prior_indices, key=lambda item: times[item]) if prior_indices else 0
    temperature = _number(values["temperature_2m"][index], "temperature_2m")
    wind = _number(values["wind_speed_10m"][index], "wind_speed_10m")
    precipitation = _number(
        values["precipitation_probability"][index], "precipitation_probability"
    )
    if not 0 <= precipitation <= 100:
        raise NFLWeatherContractError("precipitation_probability must be between 0 and 100")
    return {
        "time": times[index],
        "temperature_2m": temperature,
        "wind_speed_10m": wind,
        "precipitation_probability": precipitation,
    }


def _open_meteo_time(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise NFLWeatherContractError("Open-Meteo hourly time is invalid") from exc
    # The request fixes timezone=UTC, whose response values omit an offset.
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(
        timezone.utc
    )


def _aware(value: object, label: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise NFLWeatherContractError(f"{label} must be a timezone-aware datetime")
    return value


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise NFLWeatherContractError(f"Open-Meteo {label} must be numeric")
    return float(value)
