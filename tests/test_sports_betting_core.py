from __future__ import annotations

from datetime import datetime, timezone

import pytest

from mlb_betting_bot.ev import ev_percent as mlb_ev_percent
from sports_betting_core.domain import EventRef, MarketKind, MarketQuote, SnapshotRole, Sport
from sports_betting_core.pricing import ev_percent, no_vig_probabilities


def test_shared_pricing_preserves_mlb_behavior() -> None:
    assert ev_percent(0.56, -110) == mlb_ev_percent(0.56, -110)
    first, second = no_vig_probabilities((-110, -110))
    assert first == pytest.approx(0.5)
    assert second == pytest.approx(0.5)


def test_market_quote_requires_aware_timestamp_and_stable_event_key() -> None:
    event = EventRef(Sport.NFL, "nflverse", "2026_01_NE_SEA")
    quote = MarketQuote(
        event=event,
        market=MarketKind.SPREAD,
        selection="SEA",
        line=-3.0,
        american_odds=-110,
        bookmaker="example",
        observed_at=datetime(2026, 9, 9, 22, 30, tzinfo=timezone.utc),
        snapshot_role=SnapshotRole.T90,
    )
    assert event.canonical_key == "nfl:nflverse:2026_01_NE_SEA"
    assert quote.market is MarketKind.SPREAD

    with pytest.raises(ValueError, match="timezone-aware"):
        MarketQuote(
            event=event,
            market=MarketKind.MONEYLINE,
            selection="SEA",
            american_odds=-150,
            bookmaker="example",
            observed_at=datetime(2026, 9, 9, 22, 30),
            snapshot_role=SnapshotRole.T90,
        )
