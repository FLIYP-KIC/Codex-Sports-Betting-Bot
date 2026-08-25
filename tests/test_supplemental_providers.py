from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from urllib.error import URLError

import pytest

from mlb_betting_bot.clients.api_sports import APISportsClient
from mlb_betting_bot.clients.balldontlie import BallDontLieClient
from mlb_betting_bot.clients.provider_http import (
    ProviderHTTPError,
    ProviderResponse,
    request_json,
)
from mlb_betting_bot.clients.sharpapi import SharpAPIClient
from mlb_betting_bot.clients.sportsdataio import SportsDataIOTrialClient
from mlb_betting_bot.provider_intake import (
    apply_provider_diagnostics_to_card,
    capability_probe,
    normalize_api_sports_odds,
    normalize_sharpapi_main_odds,
    normalize_sharpapi_runlines,
    reconcile_game_observations,
    resolve_api_sports_league,
    sharpapi_quotes_to_odds_events,
)
from mlb_betting_bot.storage import provider_request_allowed


def test_sharpapi_probe_reserves_retry_budget_before_network_call() -> None:
    claims: list[dict] = []

    class QuotaStore:
        def claim_provider_requests(self, **kwargs):
            claims.append(kwargs)
            return {"allowed": False}

    network_called = False

    def transport(request, timeout):
        nonlocal network_called
        network_called = True
        raise AssertionError("quota rejection must happen before network access")

    settings = SimpleNamespace(
        balldontlie_api_key=None,
        api_sports_api_key=None,
        sharpapi_enabled=True,
        sharpapi_key="secret",
        sharpapi_api_url="https://api.sharpapi.io",
        sharpapi_daily_budget=24,
        sportsdataio_api_key=None,
        sportsdataio_contract_test_enabled=True,
    )
    result = capability_probe(
        settings,
        store=QuotaStore(),
        sharpapi_client=SharpAPIClient("secret", retries=1, transport=transport),
    )

    assert claims[0]["requests"] == 4
    assert result["sharpapi"]["status"] == "skipped_quota"
    assert network_called is False


def test_balldontlie_uses_authorization_header_and_free_games_endpoint() -> None:
    seen = {}

    def transport(request, timeout):
        seen["url"] = request.full_url
        seen["authorization"] = request.headers["Authorization"]
        return ProviderResponse({"data": []}, {}, 200)

    client = BallDontLieClient("secret", transport=transport)
    client.fetch_games(date(2026, 8, 17))

    assert seen["authorization"] == "secret"
    assert "/games?" in seen["url"]
    assert "dates%5B%5D=2026-08-17" in seen["url"]


def test_balldontlie_paginates_players_without_calling_paid_endpoints() -> None:
    urls = []

    def transport(request, timeout):
        urls.append(request.full_url)
        if "cursor=" in request.full_url:
            return ProviderResponse({"data": [{"id": 2}], "meta": {}}, {}, 200)
        return ProviderResponse(
            {"data": [{"id": 1}], "meta": {"next_cursor": 22}}, {}, 200
        )

    rows = BallDontLieClient("secret", transport=transport).fetch_players(team_ids=[1])

    assert [row["id"] for row in rows] == [1, 2]
    assert all("/players?" in url for url in urls)
    assert all(not any(part in url for part in ("injuries", "lineups", "stats", "odds")) for url in urls)


def test_balldontlie_parses_rate_limit_headers() -> None:
    response = ProviderResponse(
        {},
        {"ratelimit-remaining": "4", "ratelimit-limit": "5", "retry-after": "12"},
    )

    assert BallDontLieClient.usage(response) == {
        "requests_remaining": 4,
        "requests_limit": 5,
        "retry_after_seconds": 12,
    }


def test_api_sports_uses_header_and_exposes_rate_limit_usage() -> None:
    def transport(request, timeout):
        assert request.headers["X-apisports-key"] == "secret"
        return ProviderResponse(
            {"response": []},
            {"x-ratelimit-requests-remaining": "77", "x-ratelimit-requests-limit": "100"},
            200,
        )

    response = APISportsClient("secret", transport=transport).fetch_leagues()

    assert APISportsClient.usage(response) == {
        "requests_remaining": 77,
        "requests_limit": 100,
    }


def test_sharpapi_uses_free_runline_filters_and_parses_usage_headers() -> None:
    seen = {}

    def transport(request, timeout):
        seen["url"] = request.full_url
        seen["key"] = request.headers["X-api-key"]
        return ProviderResponse(
            {"data": []},
            {
                "x-ratelimit-remaining": "11",
                "x-ratelimit-limit": "12",
                "x-ratelimit-reset": "123",
                "x-data-delay": "60",
            },
            200,
        )

    response = SharpAPIClient("secret", transport=transport).fetch_mlb_run_lines()

    assert seen["key"] == "secret"
    assert "league=mlb" in seen["url"]
    assert "market=run_line" in seen["url"]
    assert "is_live=false" in seen["url"]
    assert SharpAPIClient.usage(response) == {
        "requests_remaining": 11,
        "requests_limit_per_minute": 12,
        "reset_epoch": 123,
        "data_delay_seconds": 60,
    }


def test_sharpapi_main_market_fetch_uses_bounded_cursor_pagination() -> None:
    seen_urls = []

    def transport(request, timeout):
        seen_urls.append(request.full_url)
        if len(seen_urls) == 1:
            return ProviderResponse(
                {
                    "data": [{"id": "one"}],
                    "pagination": {"has_more": True, "next_cursor": "cursor-2"},
                },
                {"x-data-delay": "60"},
                200,
            )
        return ProviderResponse(
            {"data": [{"id": "two"}], "pagination": {"has_more": False}},
            {"x-data-delay": "60"},
            200,
        )

    response = SharpAPIClient("secret", transport=transport).fetch_mlb_main_odds(
        max_pages=2
    )

    assert [row["id"] for row in SharpAPIClient.rows(response)] == ["one", "two"]
    assert "market=main" in seen_urls[0]
    assert "cursor=cursor-2" in seen_urls[1]
    assert response.payload["pagination"]["pages_fetched"] == 2


def test_api_sports_resolves_mlb_league_and_season_from_discovery() -> None:
    payload = {
        "response": [
            {
                "id": 1,
                "name": "MLB",
                "seasons": [
                    {
                        "season": 2026,
                        "current": True,
                        "start": "2026-03-25",
                        "end": "2026-11-01",
                    }
                ],
            }
        ]
    }

    league_id, season, metadata = resolve_api_sports_league(
        payload,
        card_date=date(2026, 8, 17),
        configured_id=1,
    )

    assert (league_id, season) == (1, 2026)
    assert metadata["source"] == "api_sports_leagues"


def test_api_sports_normalizes_permitted_standard_run_line_market() -> None:
    timestamp = datetime(2026, 8, 17, 12, tzinfo=timezone.utc)
    observations = [
        {
            "provider_game_id": "88",
            "mlb_game_pk": 10,
            "mapping_status": "matched",
            "mapping_reason": "unique team/time match",
            "game_date": "2026-08-17",
            "start_time": "2026-08-17T23:05:00Z",
            "home_team_name": "Home Club",
            "away_team_name": "Away Club",
        }
    ]
    rows = [
        {
            "game": {"id": 88},
            "teams": {
                "home": {"name": "Home Club"},
                "away": {"name": "Away Club"},
            },
            "bookmakers": [
                {
                    "name": "API Sports Book",
                    "bets": [
                        {
                            "name": "Run Line",
                            "values": [
                                {"value": "Home -1.5", "odd": "2.40"},
                                {"value": "Away +1.5", "odd": "1.60"},
                            ],
                        }
                    ],
                }
            ],
        }
    ]

    quotes = normalize_api_sports_odds(rows, observations, timestamp, raw_payload_id=7)

    assert {(quote["market"], quote["selection"], quote["line"]) for quote in quotes} == {
        ("spreads", "Home Club", -1.5),
        ("spreads", "Away Club", 1.5),
    }
    assert all(quote["snapshot_role"] == "supplemental" for quote in quotes)


def test_sharpapi_normalizes_only_main_full_game_standard_runline() -> None:
    timestamp = datetime(2026, 8, 17, 20, tzinfo=timezone.utc)
    canonical = [_canonical(start_time="2026-08-17T23:05:00Z")]
    base = {
        "event_id": "sharp-event",
        "event_uuid": "canonical-sharp-event",
        "sportsbook": "draftkings",
        "sport": "baseball",
        "league": "mlb",
        "home_team": "Home Club",
        "away_team": "Away Club",
        "market_type": "run_line",
        "market_segment": "full_game",
        "selection": "Home Club",
        "line": -1.5,
        "odds_american": 145,
        "is_main_line": True,
        "is_alternate_line": False,
        "event_start_time": "2026-08-17T23:05:00Z",
        "timestamp": "2026-08-17T19:59:00Z",
        "is_live": False,
        "is_active": True,
    }

    quotes = normalize_sharpapi_runlines(
        [
            base,
            base | {"selection": "Away Club", "line": 1.5, "odds_american": -165},
            base | {"line": -2.5, "is_alternate_line": True, "is_main_line": False},
            base | {"market_segment": "1st_half"},
        ],
        canonical,
        timestamp,
        raw_payload_id=9,
    )

    assert {(quote["selection"], quote["line"]) for quote in quotes} == {
        ("Home Club", -1.5),
        ("Away Club", 1.5),
    }
    assert all(quote["mlb_game_pk"] == 10 for quote in quotes)
    assert all(quote["provider"] == "sharpapi" for quote in quotes)


def test_sharpapi_normalizes_main_moneyline_total_and_builds_complete_events() -> None:
    timestamp = datetime(2026, 8, 17, 20, tzinfo=timezone.utc)
    canonical = [_canonical(start_time="2026-08-17T23:05:00Z")]
    base = {
        "event_id": "sharp-event",
        "event_uuid": "canonical-sharp-event",
        "sportsbook": "draftkings",
        "home_team": "Home Club",
        "away_team": "Away Club",
        "market_segment": "full_game",
        "is_main_line": True,
        "is_alternate_line": False,
        "event_start_time": "2026-08-17T23:05:00Z",
        "timestamp": "2026-08-17T19:59:00Z",
        "is_live": False,
        "is_active": True,
    }
    rows = [
        base | {"market_type": "moneyline", "selection": "Home Club", "odds_american": -120, "line": None},
        base | {"market_type": "moneyline", "selection": "Away Club", "odds_american": 110, "line": None},
        base | {"market_type": "total_runs", "selection": "Over", "odds_american": -105, "line": 8.5},
        base | {"market_type": "total_runs", "selection": "Under", "odds_american": -115, "line": 8.5},
        base | {"market_type": "run_line", "selection": "Home Club", "odds_american": 145, "line": -1.5},
        base | {"market_type": "run_line", "selection": "Away Club", "odds_american": -165, "line": 1.5},
    ]

    quotes = normalize_sharpapi_main_odds(
        rows,
        canonical,
        timestamp,
        raw_payload_id=9,
    )
    events = sharpapi_quotes_to_odds_events(quotes)

    assert {quote["market"] for quote in quotes} == {"h2h", "spreads", "totals"}
    assert len(events) == 1
    assert {market["key"] for market in events[0]["bookmakers"][0]["markets"]} == {
        "h2h",
        "spreads",
        "totals",
    }


def test_sharpapi_event_builder_rejects_single_sided_market() -> None:
    event_rows = [
        {
            "provider": "sharpapi",
            "provider_event_id": "event",
            "mlb_game_pk": 10,
            "mapping_status": "matched",
            "book_key": "draftkings",
            "book": "DraftKings",
            "market": "totals",
            "selection": "Over",
            "line": 8.5,
            "odds": -110,
            "home_team": "Home Club",
            "away_team": "Away Club",
            "commence_time": "2026-08-17T23:05:00Z",
        }
    ]

    assert sharpapi_quotes_to_odds_events(event_rows) == []


def test_sportsdataio_probe_keeps_only_contract_shape() -> None:
    def transport(request, timeout):
        assert request.headers["Ocp-apim-subscription-key"] == "secret"
        return ProviderResponse([{"StadiumID": 1, "Name": "scrambled"}], {}, 200)

    result = SportsDataIOTrialClient("secret", transport=transport).probe_contract()

    assert result["non_production"] is True
    assert result["contract_test_only"] is True
    assert "scrambled" not in str(result)
    assert result["shape"]["type"] == "list"


def test_provider_http_retries_transient_failures_and_redacts_credentials(monkeypatch) -> None:
    attempts = 0

    def transient_transport(request, timeout):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ProviderHTTPError("test", 429, "retry later")
        return ProviderResponse({"ok": True}, {}, 200)

    monkeypatch.setattr("mlb_betting_bot.clients.provider_http.time.sleep", lambda _: None)
    response = request_json(
        provider="test",
        base_url="https://provider.test",
        path="games",
        transport=transient_transport,
    )

    assert response.payload == {"ok": True}
    assert attempts == 2

    def credential_error(request, timeout):
        raise URLError("https://provider.test?api_key=do-not-leak")

    with pytest.raises(ProviderHTTPError) as exc_info:
        request_json(
            provider="test",
            base_url="https://provider.test",
            path="games",
            retries=0,
            transport=credential_error,
        )
    assert "do-not-leak" not in str(exc_info.value)
    assert "redacted" in str(exc_info.value)

    def echoed_header_error(request, timeout):
        raise ProviderHTTPError("test", 401, "credential secret-header-value rejected")

    with pytest.raises(ProviderHTTPError) as header_exc:
        request_json(
            provider="test",
            base_url="https://provider.test",
            path="games",
            headers={"Authorization": "secret-header-value"},
            retries=0,
            transport=echoed_header_error,
        )
    assert "secret-header-value" not in str(header_exc.value)


def test_reconciliation_matches_exact_game_and_flags_status_disagreement() -> None:
    observation = _observation(status="Final")
    canonical = [_canonical(status="Preview")]

    [result] = reconcile_game_observations([observation], canonical)

    assert result["mapping_status"] == "matched"
    assert result["mlb_game_pk"] == 10
    assert result["conflict_flags"] == ["status_disagreement"]


def test_reconciliation_keeps_unresolved_doubleheader_ambiguous() -> None:
    observation = _observation(start_time=None)
    canonical = [
        _canonical(game_pk=10, start_time="2026-08-17T17:00:00Z"),
        _canonical(game_pk=11, start_time="2026-08-17T23:00:00Z"),
    ]

    [result] = reconcile_game_observations([observation], canonical)

    assert result["mapping_status"] == "ambiguous"
    assert result["mlb_game_pk"] is None


def test_reconciliation_keeps_unmatched_game_out_of_canonical_scoring() -> None:
    [result] = reconcile_game_observations(
        [_observation()],
        [_canonical() | {"home_team_name": "Different Club"}],
    )

    assert result["mapping_status"] == "unmatched"
    assert result["mlb_game_pk"] is None


def test_reconciliation_prefers_mapped_team_ids_over_name_variants() -> None:
    observation = _observation() | {
        "home_team_name": "Name Variant A",
        "away_team_name": "Name Variant B",
        "mapped_home_team_id": "100",
        "mapped_away_team_id": "200",
    }
    canonical = _canonical() | {"home_team_id": 100, "away_team_id": 200}

    [result] = reconcile_game_observations([observation], [canonical])

    assert result["mapping_status"] == "matched"
    assert result["mapping_reason"] == "mapped team IDs and local game date matched"


def test_reconciliation_flags_postponed_status_and_probable_pitcher_conflicts() -> None:
    observation = _observation(status="Postponed") | {
        "home_probable_pitcher_name": "Wrong Starter"
    }
    canonical = _canonical(status="Scheduled")
    canonical["metadata"] = {
        "teams": {"home": {"probablePitcher": {"fullName": "Right Starter"}}}
    }

    [result] = reconcile_game_observations([observation], [canonical])

    assert result["conflict_flags"] == [
        "status_disagreement",
        "home_probable_pitcher_disagreement",
    ]


def test_provider_disagreement_is_diagnostic_in_shadow_and_blocks_when_promoted() -> None:
    card = {
        "recommendations": [
            {
                "mlb_game_pk": 10,
                "market": "moneyline",
                "selection": "Home",
                "selection_status": "tracked",
                "adjusted_selection_status": "tracked",
                "calibration": {"odds_age_minutes": 1, "max_odds_age_minutes": 15},
            }
        ]
    }
    intake = {
        "mode": "shadow",
        "providers": {},
        "errors": [],
        "summary": {"coverage": 1.0, "conflicts": 1, "conflict_game_pks": [10]},
        "auxiliary_odds": [],
        "canonical_refresh": {"games": 1},
    }

    shadow = apply_provider_diagnostics_to_card(card, intake, shadow_mode=True)
    active = apply_provider_diagnostics_to_card(card, intake, shadow_mode=False)

    assert shadow["recommendations"][0]["adjusted_selection_status"] == "tracked"
    assert shadow["recommendations"][0]["actionable"] is True
    assert "provider_disagreement" in shadow["recommendations"][0]["review_flags"]
    assert active["recommendations"][0]["adjusted_selection_status"] == "watchlist"
    assert active["recommendations"][0]["selection_status"] == "watchlist"
    assert active["recommendations"][0]["actionable"] is False


def test_runline_card_receives_exact_sharpapi_auxiliary_reference() -> None:
    card = {
        "recommendations": [
            {
                "mlb_game_pk": 10,
                "market": "runline",
                "selection": "Home Club",
                "line": -1.5,
                "selection_status": "watchlist",
                "adjusted_selection_status": "watchlist",
                "calibration": {"odds_age_minutes": 1, "max_odds_age_minutes": 15},
            }
        ]
    }
    intake = {
        "mode": "shadow",
        "providers": {"sharpapi": {"status": "success", "quota": {"allowed": True}}},
        "errors": [],
        "summary": {"coverage": 1.0, "conflicts": 0, "conflict_game_pks": []},
        "auxiliary_odds": [
            {
                "provider": "sharpapi",
                "mlb_game_pk": 10,
                "market": "spreads",
                "selection": "Home Club",
                "line": -1.5,
                "odds": 150,
                "book": "DraftKings",
                "fetched_at": "2026-08-17T20:00:00Z",
            },
            {
                "provider": "sharpapi",
                "mlb_game_pk": 10,
                "market": "spreads",
                "selection": "Home Club",
                "line": -2.5,
                "odds": 300,
                "book": "DraftKings",
                "fetched_at": "2026-08-17T20:00:00Z",
            },
        ],
        "canonical_refresh": {"games": 1},
    }

    result = apply_provider_diagnostics_to_card(card, intake, shadow_mode=True)

    assert result["recommendations"][0]["auxiliary_odds_reference"] == {
        "book": "DraftKings",
        "odds": 150,
        "line": -1.5,
        "provider": "sharpapi",
        "fetched_at": "2026-08-17T20:00:00Z",
    }


def test_unpromoted_sharpapi_pricing_is_forced_to_watchlist() -> None:
    card = {
        "recommendations": [
            {
                "mlb_game_pk": 10,
                "selection_status": "tracked",
                "adjusted_selection_status": "tracked",
                "stake": 10.0,
                "stake_units": 0.1,
                "calibration": {"odds_age_minutes": 1, "max_odds_age_minutes": 15},
            }
        ]
    }
    intake = {
        "mode": "shadow",
        "pricing_provider": "sharpapi",
        "providers": {"sharpapi": {"status": "success"}},
        "errors": [],
        "summary": {"coverage": 1.0, "conflicts": 0, "conflict_game_pks": []},
        "canonical_refresh": {"games": 1},
    }

    result = apply_provider_diagnostics_to_card(card, intake, shadow_mode=True)
    recommendation = result["recommendations"][0]

    assert recommendation["actionable"] is False
    assert recommendation["adjusted_selection_status"] == "watchlist"
    assert recommendation["stake_units"] == 0.0
    assert "unpromoted_auxiliary_pricing" in recommendation["review_flags"]


def test_provider_conflict_is_scoped_to_the_affected_game() -> None:
    recommendation = {
        "market": "moneyline",
        "selection_status": "tracked",
        "adjusted_selection_status": "tracked",
        "calibration": {"odds_age_minutes": 1, "max_odds_age_minutes": 15},
    }
    card = {
        "recommendations": [
            recommendation | {"mlb_game_pk": 10, "selection": "Home"},
            recommendation | {"mlb_game_pk": 20, "selection": "Away"},
        ]
    }
    intake = {
        "mode": "active",
        "providers": {},
        "errors": [],
        "summary": {"coverage": 1.0, "conflicts": 1, "conflict_game_pks": [10]},
        "auxiliary_odds": [],
        "canonical_refresh": {"games": 2},
    }

    result = apply_provider_diagnostics_to_card(card, intake, shadow_mode=False)

    assert result["recommendations"][0]["actionable"] is False
    assert result["recommendations"][1]["actionable"] is True


@pytest.mark.parametrize(
    ("canonical_refresh", "odds_age", "expected_flag"),
    [
        ({"status": "failed", "games": 0}, 1, "stale_canonical_data"),
        ({"games": 1}, 30, "stale_primary_odds"),
    ],
)
def test_stale_required_sources_force_non_actionable_output(
    canonical_refresh, odds_age, expected_flag
) -> None:
    card = {
        "recommendations": [
            {
                "mlb_game_pk": 10,
                "market": "moneyline",
                "selection": "Home",
                "selection_status": "tracked",
                "adjusted_selection_status": "tracked",
                "stake": 10,
                "calibration": {
                    "odds_age_minutes": odds_age,
                    "max_odds_age_minutes": 15,
                },
            }
        ]
    }
    intake = {
        "mode": "shadow",
        "providers": {},
        "errors": [],
        "summary": {"coverage": 0, "conflicts": 0, "conflict_game_pks": []},
        "auxiliary_odds": [],
        "canonical_refresh": canonical_refresh,
    }

    [recommendation] = apply_provider_diagnostics_to_card(
        card, intake, shadow_mode=True
    )["recommendations"]

    assert recommendation["selection_status"] == "watchlist"
    assert recommendation["actionable"] is False
    assert recommendation["stake"] == 0
    assert expected_flag in recommendation["review_flags"]


def test_api_sports_budget_preserves_recovery_reserve_and_category_caps() -> None:
    assert provider_request_allowed(
        total_used=78,
        category_used=18,
        requested=2,
        requests_limit=100,
        recovery_reserve=20,
        category_limit=20,
    )
    assert not provider_request_allowed(
        total_used=80,
        category_used=20,
        requested=1,
        requests_limit=100,
        recovery_reserve=20,
        category_limit=20,
    )
    assert provider_request_allowed(
        total_used=80,
        category_used=0,
        requested=20,
        requests_limit=100,
        recovery_reserve=20,
        category_limit=20,
        recovery=True,
    )


def _observation(*, status="Preview", start_time="2026-08-17T23:00:00Z"):
    return {
        "provider": "test",
        "provider_game_id": "abc",
        "game_date": "2026-08-17",
        "start_time": start_time,
        "home_team_name": "Home Club",
        "away_team_name": "Away Club",
        "status": status,
        "fetched_at": datetime(2026, 8, 17, 12, tzinfo=timezone.utc),
    }


def _canonical(*, game_pk=10, status="Preview", start_time="2026-08-17T23:00:00Z"):
    return {
        "mlb_game_pk": game_pk,
        "game_date": "2026-08-17",
        "start_time": start_time,
        "home_team_name": "Home Club",
        "away_team_name": "Away Club",
        "status": status,
    }
