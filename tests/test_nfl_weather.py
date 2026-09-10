from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

import nfl_betting_bot.cli as nfl_cli
from nfl_betting_bot.cli import app
from nfl_betting_bot.context import NFLContextResponse, ingest_nfl_context_snapshot
from nfl_betting_bot.venues import get_nfl_venue
from nfl_betting_bot.weather import (
    NFLWeatherContractError,
    build_manual_nfl_venue_payload,
    build_open_meteo_nfl_weather_payload,
)


KICKOFF = datetime(2026, 9, 11, 0, 35, tzinfo=timezone.utc)
EVENT = {
    "id": "11111111-1111-1111-1111-111111111111",
    "provider": "nflverse",
    "provider_event_id": "2026_01_SF_LA",
    "canonical_key": "nfl:nflverse:2026_01_SF_LA",
    "scheduled_start": KICKOFF,
    "home_participant_key": "nfl:team:LA",
    "away_participant_key": "nfl:team:SF",
    "venue_key": "MEL00",
}
FORECAST = {
    "latitude": -37.82,
    "longitude": 144.98,
    "timezone": "GMT",
    "hourly_units": {
        "time": "iso8601",
        "temperature_2m": "°F",
        "precipitation_probability": "%",
        "wind_speed_10m": "mp/h",
    },
    "hourly": {
        "time": ["2026-09-11T00:00", "2026-09-11T01:00"],
        "temperature_2m": [58.0, 57.0],
        "precipitation_probability": [20, 30],
        "wind_speed_10m": [12.0, 14.0],
    },
}


def test_open_meteo_payload_preserves_first_known_time_and_applicable_hour() -> None:
    venue = get_nfl_venue("MEL00")
    assert venue is not None
    fetched_at = datetime(2026, 9, 10, 22, 45, tzinfo=timezone.utc)

    acquisition = build_open_meteo_nfl_weather_payload(
        EVENT,
        venue,
        provider_payload=FORECAST,
        fetched_at=fetched_at,
    )
    record = acquisition.context_payload["records"][0]

    assert acquisition.provider_requests_made == 1
    assert acquisition.paid_credits_used == 0
    assert record["published_at"] == fetched_at.isoformat()
    assert record["observed_at"] == fetched_at.isoformat()
    assert record["valid_from"] == "2026-09-11T00:00:00+00:00"
    assert record["facts"]["forecast_valid_at"] == KICKOFF.isoformat()
    assert record["facts"]["temperature_f"] == 58.0
    assert record["facts"]["wind_mph"] == 12.0
    assert record["facts"]["precipitation_probability"] == 0.2
    assert record["facts"]["source_payload"] == FORECAST

    manual = build_manual_nfl_venue_payload(EVENT, venue)["records"][0]
    assert manual["facts"]["roof"] == "outdoors"
    assert manual["facts"]["surface"] == "grass"
    assert manual["venue"]["canonical_key"] == "MEL00"


def test_weather_payload_fails_closed_on_venue_or_schema_drift() -> None:
    venue = get_nfl_venue("MEL00")
    assert venue is not None
    fetched_at = datetime(2026, 9, 10, 22, 45, tzinfo=timezone.utc)

    with pytest.raises(NFLWeatherContractError, match="venue does not match"):
        build_open_meteo_nfl_weather_payload(
            {**EVENT, "venue_key": "LAX01"},
            venue,
            provider_payload=FORECAST,
            fetched_at=fetched_at,
        )
    with pytest.raises(NFLWeatherContractError, match="hourly response is incomplete"):
        build_open_meteo_nfl_weather_payload(
            EVENT,
            venue,
            provider_payload={"hourly": {}},
            fetched_at=fetched_at,
        )
    with pytest.raises(NFLWeatherContractError, match="must precede kickoff"):
        build_open_meteo_nfl_weather_payload(
            EVENT,
            venue,
            provider_payload=FORECAST,
            fetched_at=KICKOFF,
        )


def test_generated_venue_and_weather_records_pass_context_ingestion() -> None:
    venue = get_nfl_venue("MEL00")
    assert venue is not None
    fetched_at = datetime(2026, 9, 10, 22, 45, tzinfo=timezone.utc)
    weather = build_open_meteo_nfl_weather_payload(
        EVENT,
        venue,
        provider_payload=FORECAST,
        fetched_at=fetched_at,
    )

    class Store:
        def __init__(self) -> None:
            self.snapshots = []

        def save_raw_payload(self, *_args, **_kwargs):
            return 1

        def fetch_canonical_sports_events(self, **_kwargs):
            return [EVENT]

        def fetch_sports_provider_identity_mappings(self, **_kwargs):
            return []

        def upsert_sports_provider_identity_mappings(self, records):
            return len(list(records))

        def fetch_nfl_context_identity_overrides(self, **_kwargs):
            return []

        def insert_nfl_context_snapshots(self, records):
            incoming = list(records)
            self.snapshots.extend(incoming)
            return len(incoming)

        def insert_nfl_context_ingest_quarantine(self, _records):
            raise AssertionError("valid weather must not be quarantined")

    store = Store()
    venue_result = ingest_nfl_context_snapshot(
        NFLContextResponse(
            payload=build_manual_nfl_venue_payload(EVENT, venue),
            fetched_at=fetched_at,
        ),
        store=store,
        source_key="nfl_context_manual",
        endpoint="/registry/nfl-venues/v1",
    )
    weather_result = ingest_nfl_context_snapshot(
        NFLContextResponse(payload=weather.context_payload, fetched_at=fetched_at),
        store=store,
        source_key="open_meteo",
        endpoint="/v1/forecast",
    )

    assert venue_result.snapshots_inserted == 1
    assert weather_result.snapshots_inserted == 1
    assert [row["context_family"] for row in store.snapshots] == ["venue", "weather"]


def test_weather_cli_is_dry_run_first_and_live_path_is_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Store:
        def __init__(self, _database_url: str):
            pass

        def fetch_canonical_sports_events(self, **_kwargs):
            return [EVENT]

    class Client:
        calls = 0

        def forecast(self, *_args):
            Client.calls += 1
            return FORECAST

    ingested = []

    def fake_ingest(response, **kwargs):
        ingested.append((response, kwargs))
        return SimpleNamespace(
            raw_provider_payload_id=len(ingested),
            records_seen=1,
            snapshots_inserted=1,
            duplicate_snapshots=0,
            quarantined=0,
        )

    monkeypatch.setattr(
        nfl_cli,
        "load_settings",
        lambda: SimpleNamespace(database_url="postgresql://fixture.invalid/test"),
    )
    monkeypatch.setattr(nfl_cli, "PostgresStore", Store)
    monkeypatch.setattr(nfl_cli, "OpenMeteoClient", Client)
    monkeypatch.setattr(nfl_cli, "ingest_nfl_context_snapshot", fake_ingest)
    monkeypatch.setattr(
        nfl_cli,
        "_utc_now",
        lambda: datetime(2026, 9, 10, 22, 45, tzinfo=timezone.utc),
    )

    base_args = [
        "collect-open-meteo-weather",
        "--start-at",
        "2026-09-10T22:00:00Z",
        "--end-at",
        "2026-09-11T01:00:00Z",
    ]
    dry_run = CliRunner().invoke(app, base_args)
    assert dry_run.exit_code == 0, dry_run.output
    dry_payload = json.loads(dry_run.stdout)
    assert dry_payload["mode"] == "dry_run"
    assert len(dry_payload["eligible_events"]) == 1
    assert dry_payload["provider_requests_made"] == 0
    assert Client.calls == 0

    executed = CliRunner().invoke(app, [*base_args, "--execute"])
    assert executed.exit_code == 0, executed.output
    live_payload = json.loads(executed.stdout)
    assert live_payload["provider_requests_made"] == 1
    assert live_payload["paid_credits_used"] == 0
    assert len(live_payload["acquired"]) == 1
    assert Client.calls == 1
    assert [kwargs["source_key"] for _, kwargs in ingested] == [
        "nfl_context_manual",
        "open_meteo",
    ]


def test_open_meteo_context_migration_is_additive_and_free() -> None:
    sql = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "postgres"
        / "migrations"
        / "021_nfl_live_weather.sql"
    ).read_text().lower()

    assert "insert into data_source_registry" in sql
    assert "'open_meteo'" in sql
    assert '"automated_acquisition":true' in sql
    assert "drop table" not in sql
