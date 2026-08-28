from __future__ import annotations

from datetime import date, datetime, timezone
from urllib.parse import parse_qs, urlsplit

from mlb_betting_bot.clients.provider_http import ProviderResponse
from mlb_betting_bot.clients.sportsgameodds import MAIN_ODD_IDS, SportsGameOddsClient
from mlb_betting_bot.provider_intake import (
    normalize_sportsgameodds_main_odds,
    sportsgameodds_quotes_to_odds_events,
)
from mlb_betting_bot.storage import provider_object_request_allowed


def test_client_requests_only_bounded_mlb_main_markets_with_header_auth() -> None:
    seen = {}

    def transport(request, timeout):
        seen["url"] = request.full_url
        seen["key"] = request.headers["X-api-key"]
        return ProviderResponse({"success": True, "data": []}, {}, 200)

    response = SportsGameOddsClient("secret", transport=transport).fetch_mlb_events(
        date(2026, 8, 24),
        limit=30,
    )

    assert SportsGameOddsClient.rows(response) == []
    assert seen["key"] == "secret"
    assert "leagueID=MLB" in seen["url"]
    assert "includeAltLines=false" in seen["url"]
    assert "limit=30" in seen["url"]
    assert tuple(parse_qs(urlsplit(seen["url"]).query)["oddID"][0].split(",")) == MAIN_ODD_IDS


def test_usage_endpoint_parses_monthly_object_metadata() -> None:
    payload = {
        "success": True,
        "data": {
            "rateLimits": {
                "per-month": {"max-entities": 2500, "current-entities": 120}
            }
        },
    }
    client = SportsGameOddsClient(
        "secret",
        transport=lambda *_args: ProviderResponse(payload, {}, 200),
    )

    response = client.fetch_usage()

    assert SportsGameOddsClient.usage_metadata(response)["per-month"] == {
        "max-entities": 2500,
        "current-entities": 120,
    }


def test_normalizer_and_event_builder_require_complete_standard_pairs() -> None:
    canonical = [
        {
            "mlb_game_pk": 10,
            "game_date": "2026-08-24",
            "start_time": "2026-08-24T23:05:00Z",
            "home_team_name": "Home Club",
            "away_team_name": "Away Club",
        }
    ]
    common_book = {
        "available": True,
        "lastUpdatedAt": "2026-08-24T20:00:00Z",
    }
    event = {
        "eventID": "sgo-event",
        "status": {
            "startsAt": "2026-08-24T23:05:00Z",
            "started": False,
            "ended": False,
        },
        "teams": {
            "home": {"names": {"long": "Home Club"}},
            "away": {"names": {"long": "Away Club"}},
        },
        "odds": {
            "home-ml": {
                "periodID": "game",
                "betTypeID": "ml",
                "statEntityID": "home",
                "sideID": "home",
                "byBookmaker": {"draftkings": common_book | {"odds": "-120"}},
            },
            "away-ml": {
                "periodID": "game",
                "betTypeID": "ml",
                "statEntityID": "away",
                "sideID": "away",
                "byBookmaker": {"draftkings": common_book | {"odds": "+110"}},
            },
            "home-spread": {
                "periodID": "game",
                "betTypeID": "sp",
                "statEntityID": "home",
                "sideID": "home",
                "byBookmaker": {
                    "draftkings": common_book | {"odds": "+145", "spread": "-1.5"}
                },
            },
            "away-spread": {
                "periodID": "game",
                "betTypeID": "sp",
                "statEntityID": "away",
                "sideID": "away",
                "byBookmaker": {
                    "draftkings": common_book | {"odds": "-165", "spread": "+1.5"}
                },
            },
            "over": {
                "periodID": "game",
                "betTypeID": "ou",
                "statEntityID": "all",
                "sideID": "over",
                "byBookmaker": {
                    "draftkings": common_book | {"odds": "-105", "overUnder": "8.5"}
                },
            },
            "under": {
                "periodID": "game",
                "betTypeID": "ou",
                "statEntityID": "all",
                "sideID": "under",
                "byBookmaker": {
                    "draftkings": common_book | {"odds": "-115", "overUnder": "8.5"}
                },
            },
        },
    }

    quotes = normalize_sportsgameodds_main_odds(
        [event],
        canonical,
        datetime(2026, 8, 24, 20, 1, tzinfo=timezone.utc),
        raw_payload_id=4,
    )
    events = sportsgameodds_quotes_to_odds_events(quotes)

    assert len(quotes) == 6
    assert {quote["market"] for quote in quotes} == {"h2h", "spreads", "totals"}
    assert len(events) == 1
    assert {market["key"] for market in events[0]["bookmakers"][0]["markets"]} == {
        "h2h",
        "spreads",
        "totals",
    }


def test_object_budget_blocks_monthly_and_daily_overruns() -> None:
    assert provider_object_request_allowed(
        period_objects=2450,
        daily_requests=1,
        expected_objects=30,
        monthly_object_limit=2500,
        daily_request_limit=3,
    ) == (True, None)
    assert provider_object_request_allowed(
        period_objects=2480,
        daily_requests=1,
        expected_objects=30,
        monthly_object_limit=2500,
        daily_request_limit=3,
    ) == (False, "monthly_object_limit")
    assert provider_object_request_allowed(
        period_objects=100,
        daily_requests=3,
        expected_objects=30,
        monthly_object_limit=2500,
        daily_request_limit=3,
    ) == (False, "daily_request_limit")
