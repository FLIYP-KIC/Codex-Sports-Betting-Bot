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


# The registry is intentionally explicit and version controlled. It begins with the
# 2026 Week 1 international venue needed by the live collector and expands only
# through reviewed additive changes; an unknown venue remains a reported gap.
NFL_VENUES: dict[str, NFLVenue] = {
    "MEL00": NFLVenue(
        canonical_key="MEL00",
        name="Melbourne Cricket Ground",
        latitude=-37.819961,
        longitude=144.983214,
        timezone="Australia/Melbourne",
        roof="outdoors",
        surface="grass",
        valid_from=datetime(2026, 1, 1, tzinfo=timezone.utc),
        valid_to=None,
        reviewed_at=datetime(2026, 9, 10, 22, 36, tzinfo=timezone.utc),
        source_urls=(
            "https://www.mcg.org.au/",
            "https://www.vic.gov.au/sites/default/files/2023-09/"
            "CommonwealthGames2026BusinessCaseAppendices_1.pdf",
            "https://www.wikidata.org/wiki/Q330136",
        ),
    ),
}


def get_nfl_venue(canonical_key: str | None) -> NFLVenue | None:
    if not canonical_key:
        return None
    return NFL_VENUES.get(str(canonical_key))


def list_nfl_venues(venues: Iterable[NFLVenue] | None = None) -> list[dict[str, Any]]:
    selected = venues if venues is not None else NFL_VENUES.values()
    return [venue.as_dict() for venue in sorted(selected, key=lambda item: item.canonical_key)]
