from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol


class Sport(StrEnum):
    MLB = "mlb"
    NFL = "nfl"


class MarketKind(StrEnum):
    MONEYLINE = "moneyline"
    SPREAD = "spread"
    TOTAL = "total"
    PLAYER_PROP = "player_prop"


class SnapshotRole(StrEnum):
    OPEN = "open"
    T72 = "t72"
    T24 = "t24"
    T90 = "t90"
    T30 = "t30"
    T5 = "t5"
    CLOSE = "close"


@dataclass(frozen=True)
class EventRef:
    sport: Sport
    provider: str
    provider_event_id: str

    def __post_init__(self) -> None:
        if not self.provider.strip():
            raise ValueError("provider is required")
        if not self.provider_event_id.strip():
            raise ValueError("provider_event_id is required")

    @property
    def canonical_key(self) -> str:
        return f"{self.sport.value}:{self.provider}:{self.provider_event_id}"


@dataclass(frozen=True)
class MarketQuote:
    event: EventRef
    market: MarketKind
    selection: str
    american_odds: int
    bookmaker: str
    observed_at: datetime
    snapshot_role: SnapshotRole
    line: float | None = None
    participant_key: str | None = None
    period: str = "full_game"
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.american_odds == 0:
            raise ValueError("American odds cannot be zero")
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")
        if not self.selection.strip():
            raise ValueError("selection is required")
        if not self.bookmaker.strip():
            raise ValueError("bookmaker is required")


class SportAdapter(Protocol):
    """Boundary each sport implements without coupling shared pricing to sport data."""

    sport: Sport

    def fetch_events(self, start: datetime, end: datetime) -> list[EventRef]: ...

    def fetch_participants(self, season: int) -> list[dict[str, Any]]: ...

    def build_features(self, event: EventRef, as_of: datetime) -> dict[str, Any]: ...

    def score_markets(
        self,
        event: EventRef,
        features: dict[str, Any],
        quotes: list[MarketQuote],
        as_of: datetime,
    ) -> list[dict[str, Any]]: ...
