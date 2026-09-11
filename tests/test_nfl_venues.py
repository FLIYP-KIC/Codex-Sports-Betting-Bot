from __future__ import annotations

from zoneinfo import ZoneInfo

from nfl_betting_bot.venues import (
    NFL_VENUES,
    get_nfl_venue,
    resolve_nflverse_venue_key,
)


EXPECTED_2026_VENUE_IDS = {
    "ATL97",
    "BAL00",
    "BOS00",
    "BUF00",
    "CAR00",
    "CHI98",
    "CIN00",
    "CLE00",
    "DAL00",
    "DEN00",
    "DET00",
    "GNB00",
    "HOU00",
    "IND00",
    "JAX00",
    "KAN00",
    "LAX01",
    "LON00",
    "LON02",
    "MAD01",
    "MEL00",
    "MEX00",
    "MIA00",
    "MIN01",
    "MUN01",
    "NAS00",
    "NOR00",
    "NYC01",
    "PAR00",
    "PHI00",
    "PHO00",
    "PIT00",
    "RIO00",
    "SEA00",
    "SFO01",
    "TAM00",
    "VEG00",
    "WAS00",
}


def test_registry_covers_every_unique_2026_regular_season_schedule_venue() -> None:
    assert set(NFL_VENUES) == EXPECTED_2026_VENUE_IDS
    assert len(NFL_VENUES) == 38
    for venue in NFL_VENUES.values():
        assert -90 <= venue.latitude <= 90
        assert -180 <= venue.longitude <= 180
        assert ZoneInfo(venue.timezone)
        assert venue.reviewed_at >= venue.valid_from
        assert len(venue.source_urls) >= 3
        assert all(url.startswith("https://") for url in venue.source_urls)


def test_domestic_and_international_venues_preserve_weather_coordinates() -> None:
    assert get_nfl_venue("LAX01").timezone == "America/Los_Angeles"  # type: ignore[union-attr]
    assert get_nfl_venue("MEL00").roof == "outdoors"  # type: ignore[union-attr]
    assert get_nfl_venue("MUN01").timezone == "Europe/Berlin"  # type: ignore[union-attr]
    assert get_nfl_venue("missing") is None


def test_nflverse_stadium_name_resolves_the_2026_jacksonville_id_collision() -> None:
    assert resolve_nflverse_venue_key("JAX00", "EverBank Stadium") == "JAX00"
    assert (
        resolve_nflverse_venue_key("JAX00", "Tottenham Hotspur Stadium") == "LON02"
    )
    assert resolve_nflverse_venue_key(None, "Unknown") is None
