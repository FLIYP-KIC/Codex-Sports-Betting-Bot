from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Iterable


@dataclass(frozen=True)
class NFLVenue:
    canonical_key: str
    name: str
    latitude: float
    longitude: float
    timezone: str
    roof: str
    surface: str
    valid_from: datetime
    valid_to: datetime | None
    reviewed_at: datetime
    source_urls: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


_REVIEWED_AT = datetime(2026, 9, 11, 1, 30, tzinfo=timezone.utc)
_VALID_FROM = datetime(2026, 1, 1, tzinfo=timezone.utc)
_STADIUM_REGISTRY_SOURCE = (
    "https://github.com/greerreNFL/stadiums/blob/"
    "69efd546218337d947cb40c097fc3bb7caa88d76/data/stadiums.csv"
)
_NFLVERSE_SCHEDULE_SOURCE = (
    "https://github.com/nflverse/nflverse-data/releases/tag/schedules"
)


def _venue(
    canonical_key: str,
    name: str,
    latitude: float,
    longitude: float,
    venue_timezone: str,
    roof: str,
    surface: str,
    *source_urls: str,
    reviewed_at: datetime = _REVIEWED_AT,
) -> NFLVenue:
    return NFLVenue(
        canonical_key=canonical_key,
        name=name,
        latitude=latitude,
        longitude=longitude,
        timezone=venue_timezone,
        roof=roof,
        surface=surface,
        valid_from=_VALID_FROM,
        valid_to=None,
        reviewed_at=reviewed_at,
        source_urls=(
            _NFLVERSE_SCHEDULE_SOURCE,
            _STADIUM_REGISTRY_SOURCE,
            *source_urls,
        ),
    )


# Version-controlled 2026 regular-season venue coverage. Stadium IDs are the
# nflverse schedule identifiers. Coordinates/timezones are pinned to a reviewed
# open registry commit and retain a venue-owned or league/team source where one
# was reviewed. Unknown IDs remain explicit collection gaps.
NFL_VENUES: dict[str, NFLVenue] = {
    venue.canonical_key: venue
    for venue in (
        _venue(
            "ATL97",
            "Mercedes-Benz Stadium",
            33.7555052,
            -84.4008484,
            "America/New_York",
            "retractable",
            "fieldturf",
            "https://mercedesbenzstadium.com/",
        ),
        _venue(
            "BAL00",
            "M&T Bank Stadium",
            39.277958,
            -76.6227221,
            "America/New_York",
            "outdoors",
            "grass",
            "https://www.baltimoreravens.com/stadium/",
        ),
        _venue(
            "BOS00",
            "Gillette Stadium",
            42.0909217,
            -71.2643321,
            "America/New_York",
            "outdoors",
            "fieldturf",
            "https://www.gillettestadium.com/",
        ),
        _venue(
            "BUF00",
            "Highmark Stadium",
            42.7737531,
            -78.786954,
            "America/New_York",
            "outdoors",
            "a_turf",
            "https://www.buffalobills.com/stadium/",
        ),
        _venue(
            "CAR00",
            "Bank of America Stadium",
            35.2258152,
            -80.8528376,
            "America/New_York",
            "outdoors",
            "grass",
            "https://www.panthers.com/stadium/",
        ),
        _venue(
            "CHI98",
            "Soldier Field",
            41.8624598,
            -87.6167762,
            "America/Chicago",
            "outdoors",
            "grass",
            "https://www.soldierfield.com/",
        ),
        _venue(
            "CIN00",
            "Paycor Stadium",
            39.0954306,
            -84.5160435,
            "America/New_York",
            "outdoors",
            "fieldturf",
            "https://www.bengals.com/stadium/",
        ),
        _venue(
            "CLE00",
            "Huntington Bank Field",
            41.5060371,
            -81.699586,
            "America/New_York",
            "outdoors",
            "grass",
            "https://huntingtonbankfield.com/",
        ),
        _venue(
            "DAL00",
            "AT&T Stadium",
            32.7479723,
            -97.0928461,
            "America/Chicago",
            "retractable",
            "matrixturf",
            "https://attstadium.com/",
        ),
        _venue(
            "DEN00",
            "Empower Field at Mile High",
            39.7439402,
            -105.0201065,
            "America/Denver",
            "outdoors",
            "grass",
            "https://www.empowerfieldatmilehigh.com/",
        ),
        _venue(
            "DET00",
            "Ford Field",
            42.3401334,
            -83.0456783,
            "America/Detroit",
            "dome",
            "fieldturf",
            "https://www.fordfield.com/",
        ),
        _venue(
            "GNB00",
            "Lambeau Field",
            44.5014769,
            -88.0621617,
            "America/Chicago",
            "outdoors",
            "grass",
            "https://www.packers.com/lambeau-field/",
        ),
        _venue(
            "HOU00",
            "NRG Stadium",
            29.6849239,
            -95.41082,
            "America/Chicago",
            "retractable",
            "astroturf",
            "https://www.nrgpark.com/nrg-park-facilities-2/nrg-stadium/",
        ),
        _venue(
            "IND00",
            "Lucas Oil Stadium",
            39.7602037,
            -86.1638068,
            "America/Indiana/Indianapolis",
            "retractable",
            "fieldturf",
            "https://www.lucasoilstadium.com/",
        ),
        _venue(
            "JAX00",
            "EverBank Stadium",
            30.3239164,
            -81.6373486,
            "America/New_York",
            "outdoors",
            "grass",
            "https://everbankstadium.com/",
        ),
        _venue(
            "KAN00",
            "GEHA Field at Arrowhead Stadium",
            39.0489275,
            -94.4839962,
            "America/Chicago",
            "outdoors",
            "grass",
            "https://www.chiefs.com/stadium/",
        ),
        _venue(
            "LAX01",
            "SoFi Stadium",
            33.953485,
            -118.3390307,
            "America/Los_Angeles",
            "canopy",
            "matrixturf",
            "https://www.sofistadium.com/",
        ),
        _venue(
            "LON00",
            "Wembley Stadium",
            51.5559836,
            -0.2795903,
            "Europe/London",
            "outdoors",
            "grass",
            "https://www.wembleystadium.com/",
        ),
        _venue(
            "LON02",
            "Tottenham Hotspur Stadium",
            51.6042151,
            -0.0662246,
            "Europe/London",
            "outdoors",
            "grass",
            "https://www.tottenhamhotspurstadium.com/",
        ),
        _venue(
            "MAD01",
            "Santiago Bernabeu Stadium",
            40.45306,
            -3.68835,
            "Europe/Madrid",
            "retractable",
            "grass",
            "https://bernabeu.realmadrid.com/en-US",
        ),
        _venue(
            "MEL00",
            "Melbourne Cricket Ground",
            -37.819943,
            144.983447,
            "Australia/Melbourne",
            "outdoors",
            "grass",
            "https://www.mcg.org.au/",
            reviewed_at=datetime(2026, 9, 10, 22, 36, tzinfo=timezone.utc),
        ),
        _venue(
            "MEX00",
            "Estadio Banorte",
            19.3029718,
            -99.150481,
            "America/Mexico_City",
            "outdoors",
            "grass",
            "https://www.estadioazteca.com.mx/",
        ),
        _venue(
            "MIA00",
            "Hard Rock Stadium",
            25.9579623,
            -80.2388423,
            "America/New_York",
            "outdoors",
            "grass",
            "https://www.hardrockstadium.com/",
        ),
        _venue(
            "MIN01",
            "U.S. Bank Stadium",
            44.9736273,
            -93.2574111,
            "America/Chicago",
            "dome",
            "sportturf",
            "https://www.usbankstadium.com/",
        ),
        _venue(
            "MUN01",
            "Allianz Arena",
            48.2188932,
            11.6247241,
            "Europe/Berlin",
            "outdoors",
            "grass",
            "https://allianz-arena.com/",
        ),
        _venue(
            "NAS00",
            "Nissan Stadium",
            36.1664774,
            -86.7712938,
            "America/Chicago",
            "outdoors",
            "grass",
            "https://nissanstadium.com/",
        ),
        _venue(
            "NOR00",
            "Caesars Superdome",
            29.9511425,
            -90.0810779,
            "America/Chicago",
            "dome",
            "sportturf",
            "https://www.caesarssuperdome.com/",
        ),
        _venue(
            "NYC01",
            "MetLife Stadium",
            40.813507465,
            -74.074342406,
            "America/New_York",
            "outdoors",
            "fieldturf",
            "https://www.metlifestadium.com/",
        ),
        _venue(
            "PAR00",
            "Stade de France",
            48.9244444,
            2.36,
            "Europe/Paris",
            "outdoors",
            "grass",
            "https://www.stadefrance.com/en",
        ),
        _venue(
            "PHI00",
            "Lincoln Financial Field",
            39.9007914,
            -75.1674645,
            "America/New_York",
            "outdoors",
            "grass",
            "https://www.lincolnfinancialfield.com/",
        ),
        _venue(
            "PHO00",
            "State Farm Stadium",
            33.5277555,
            -112.2625948,
            "America/Phoenix",
            "retractable",
            "grass",
            "https://www.statefarmstadium.com/",
        ),
        _venue(
            "PIT00",
            "Acrisure Stadium",
            40.4467883,
            -80.0157692,
            "America/New_York",
            "outdoors",
            "grass",
            "https://acrisurestadium.com/",
        ),
        _venue(
            "RIO00",
            "Maracana Stadium",
            -22.9122222,
            -43.2302778,
            "America/Sao_Paulo",
            "outdoors",
            "grass",
            "https://www.nfl.com/international/",
        ),
        _venue(
            "SEA00",
            "Lumen Field",
            47.5951513,
            -122.3316259,
            "America/Los_Angeles",
            "outdoors",
            "fieldturf",
            "https://www.lumenfield.com/",
        ),
        _venue(
            "SFO01",
            "Levi's Stadium",
            37.4031837,
            -121.9698094,
            "America/Los_Angeles",
            "outdoors",
            "grass",
            "https://www.levisstadium.com/",
        ),
        _venue(
            "TAM00",
            "Raymond James Stadium",
            27.9759691,
            -82.503356,
            "America/New_York",
            "outdoors",
            "grass",
            "https://raymondjamesstadium.com/",
        ),
        _venue(
            "VEG00",
            "Allegiant Stadium",
            36.0908515,
            -115.1833441,
            "America/Los_Angeles",
            "dome",
            "grass",
            "https://www.allegiantstadium.com/",
        ),
        _venue(
            "WAS00",
            "Northwest Stadium",
            38.907703,
            -76.8645083,
            "America/New_York",
            "outdoors",
            "grass",
            "https://www.commanders.com/stadium/",
        ),
    )
}


_NFLVERSE_STADIUM_NAME_OVERRIDES = {
    # The 2026 schedule currently labels one Tottenham game with JAX00, the
    # Jaguars' domestic ID. Resolve the collision by the supplied stadium name.
    ("JAX00", "tottenham hotspur stadium"): "LON02",
}


def resolve_nflverse_venue_key(
    stadium_id: str | None, stadium_name: str | None = None
) -> str | None:
    """Resolve known nflverse ID/name collisions without guessing unknown venues."""

    if stadium_id in (None, ""):
        return None
    key = str(stadium_id)
    normalized_name = " ".join(str(stadium_name or "").lower().split())
    return _NFLVERSE_STADIUM_NAME_OVERRIDES.get((key, normalized_name), key)


def get_nfl_venue(canonical_key: str | None) -> NFLVenue | None:
    if not canonical_key:
        return None
    return NFL_VENUES.get(str(canonical_key))


def list_nfl_venues(venues: Iterable[NFLVenue] | None = None) -> list[dict[str, Any]]:
    selected = venues if venues is not None else NFL_VENUES.values()
    return [venue.as_dict() for venue in sorted(selected, key=lambda item: item.canonical_key)]
