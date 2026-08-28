from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from typing import Any

from mlb_betting_bot.clients.api_sports import APISportsClient
from mlb_betting_bot.clients.balldontlie import BallDontLieClient
from mlb_betting_bot.clients.sharpapi import SharpAPIClient
from mlb_betting_bot.clients.sportsgameodds import SportsGameOddsClient
from mlb_betting_bot.clients.sportsdataio import SportsDataIOTrialClient


API_SPORTS_CATEGORY_LIMITS = {
    "discovery": 10,
    "morning": 20,
    "pregame": 50,
    "recovery": 20,
}


def collect_provider_intake(
    *,
    settings,
    store,
    card_date: date,
    canonical_games: list[dict[str, Any]],
    stage: str = "morning",
    balldontlie_client: BallDontLieClient | None = None,
    api_sports_client: APISportsClient | None = None,
    sharpapi_client: SharpAPIClient | None = None,
    sportsgameodds_client: SportsGameOddsClient | None = None,
    sportsdataio_client: SportsDataIOTrialClient | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    timestamp = _aware(as_of or datetime.now(timezone.utc))
    result: dict[str, Any] = {
        "mode": "shadow" if settings.supplemental_provider_shadow_mode else "active",
        "providers": {},
        "auxiliary_odds": [],
        "errors": [],
    }
    if settings.balldontlie_enabled and settings.balldontlie_api_key:
        client = balldontlie_client or BallDontLieClient(
            settings.balldontlie_api_key,
            settings.balldontlie_api_url,
        )
        bdl_requests = (3 if stage == "morning" else 1) * (
            int(getattr(client, "retries", 0)) + 1
        )
        bdl_claim = store.claim_provider_requests(
            provider="balldontlie",
            usage_date=timestamp.astimezone(timezone.utc).date(),
            category="morning" if stage == "morning" else "pregame",
            requests=bdl_requests,
            requests_limit=settings.balldontlie_daily_budget,
            recovery_reserve=0,
            category_limit=settings.balldontlie_daily_budget,
        )
        if bdl_claim["allowed"]:
            result["providers"]["balldontlie"] = _collect_balldontlie(
                store,
                client,
                card_date,
                canonical_games,
                timestamp,
                stage,
                result["errors"],
                bdl_claim,
            )
        else:
            result["providers"]["balldontlie"] = {
                "status": "skipped_quota",
                "quota": bdl_claim,
            }
    else:
        result["providers"]["balldontlie"] = {"status": "skipped_missing_config"}

    if settings.api_sports_enabled and settings.api_sports_api_key:
        client = api_sports_client or APISportsClient(
            settings.api_sports_api_key,
            settings.api_sports_api_url,
        )
        provider_result, quotes = _collect_api_sports(
            settings, store, client, card_date, canonical_games, timestamp, stage, result["errors"]
        )
        result["providers"]["api_sports"] = provider_result
        result["auxiliary_odds"].extend(quotes)
    else:
        result["providers"]["api_sports"] = {"status": "skipped_missing_config"}

    if settings.sharpapi_enabled and settings.sharpapi_key:
        client = sharpapi_client or SharpAPIClient(
            settings.sharpapi_key,
            settings.sharpapi_api_url,
        )
        provider_result, quotes = _collect_sharpapi(
            settings,
            store,
            client,
            canonical_games,
            timestamp,
            stage,
            result["errors"],
        )
        result["providers"]["sharpapi"] = provider_result
        result["auxiliary_odds"].extend(quotes)
    else:
        result["providers"]["sharpapi"] = {"status": "skipped_missing_config"}

    if getattr(settings, "sportsgameodds_enabled", True) and getattr(
        settings, "sportsgameodds_api_key", None
    ):
        client = sportsgameodds_client or SportsGameOddsClient(
            settings.sportsgameodds_api_key,
            getattr(
                settings,
                "sportsgameodds_api_url",
                "https://api.sportsgameodds.com/v2",
            ),
        )
        provider_result, quotes = _collect_sportsgameodds(
            settings,
            store,
            client,
            card_date,
            canonical_games,
            timestamp,
            stage,
            result["errors"],
        )
        result["providers"]["sportsgameodds"] = provider_result
        result["auxiliary_odds"].extend(quotes)
    else:
        result["providers"]["sportsgameodds"] = {"status": "skipped_missing_config"}

    if (
        stage == "morning"
        and settings.sportsdataio_contract_test_enabled
        and settings.sportsdataio_api_key
    ):
        sportsdataio_claim = store.claim_provider_requests(
            provider="sportsdataio_trial",
            usage_date=timestamp.astimezone(timezone.utc).date(),
            category="contract_test",
            requests=1,
            requests_limit=settings.sportsdataio_daily_budget,
            recovery_reserve=0,
            category_limit=settings.sportsdataio_daily_budget,
        )
        if sportsdataio_claim["allowed"]:
            client = sportsdataio_client or SportsDataIOTrialClient(
                settings.sportsdataio_api_key,
                settings.sportsdataio_api_url,
            )
            result["providers"]["sportsdataio_trial"] = _probe_sportsdataio(
                store, client, result["errors"], sportsdataio_claim
            )
        else:
            result["providers"]["sportsdataio_trial"] = {
                "status": "skipped_quota",
                "non_production": True,
                "quota": sportsdataio_claim,
            }
    else:
        result["providers"]["sportsdataio_trial"] = {
            "status": "skipped_contract_test",
            "non_production": True,
        }
    result["summary"] = _provider_summary(result)
    return result


def apply_provider_diagnostics_to_card(
    card: dict[str, Any],
    intake: dict[str, Any] | None,
    *,
    shadow_mode: bool,
) -> dict[str, Any]:
    if not intake:
        return card
    updated = dict(card)
    summary = intake.get("summary") or {}
    conflict_game_pks = {int(value) for value in summary.get("conflict_game_pks") or []}
    context_result = intake.get("supplemental_context") or {}
    canonical_refresh = intake.get("canonical_refresh") or {}
    pricing_provider = str(intake.get("pricing_provider") or "the_odds_api")
    canonical_fresh = (
        canonical_refresh.get("status") != "failed"
        and int(canonical_refresh.get("games") or 0) > 0
    )
    diagnostics = {
        "mode": intake.get("mode"),
        "coverage": summary.get("coverage", 0),
        "conflicts": summary.get("conflicts", 0),
        "providers": intake.get("providers", {}),
        "quota": _quota_echo(intake),
        "canonical_fresh": canonical_fresh,
        "supplemental_context": context_result,
        "errors": intake.get("errors", []),
    }
    updated["provider_intake"] = diagnostics
    quotes = intake.get("auxiliary_odds") or []
    recommendations = []
    for recommendation in list(card.get("recommendations") or []):
        rec = dict(recommendation)
        game_pk = int(rec.get("mlb_game_pk") or 0)
        provider_conflict = game_pk in conflict_game_pks
        calibration = rec.get("calibration") or {}
        odds_age = calibration.get("odds_age_minutes")
        max_odds_age = calibration.get("max_odds_age_minutes")
        primary_odds_fresh = (
            odds_age is not None
            and max_odds_age is not None
            and float(odds_age) <= float(max_odds_age)
        )
        context_status = rec.get("context_status") or {}
        rec["data_provenance"] = {
            "canonical": "mlb_stats_api",
            "primary_odds": "the_odds_api",
            "pricing_provider": pricing_provider,
            "canonical_fresh": canonical_fresh,
            "primary_odds_fresh": primary_odds_fresh,
            "supplemental_coverage": summary.get("coverage", 0),
            "provider_agreement": "conflict" if provider_conflict else "clear",
            "pitcher_confirmed": context_status.get("pitcher_confirmed"),
            "lineup_confirmed": context_status.get("lineup_confirmed"),
            "scrape_signals": context_result.get("signals", 0),
            "scrape_corroborated": context_result.get("scoring_eligible", 0),
            "quota_status": _quota_echo(intake),
            "provider_intake_mode": intake.get("mode"),
        }
        quote = _best_auxiliary_quote(rec, quotes)
        if quote:
            rec["auxiliary_odds_reference"] = quote
            if quote.get("provider") == "api_sports":
                rec["api_sports_reference"] = quote
        if "unconfirmed_scraped_context" in (context_result.get("review_flags") or []):
            rec["review_flags"] = sorted(
                set([*(rec.get("review_flags") or []), "unconfirmed_scraped_context"])
            )
        if provider_conflict:
            flags = list(rec.get("review_flags") or [])
            if "provider_disagreement" not in flags:
                flags.append("provider_disagreement")
            rec["review_flags"] = flags
            if not shadow_mode:
                rec["selection_status"] = "watchlist"
                rec["adjusted_selection_status"] = "watchlist"
                rec["stake"] = 0.0
                rec["stake_units"] = 0.0
                rec["tightening_rationale"] = "Supplemental providers disagree with canonical game context."
        if pricing_provider not in {"the_odds_api"}:
            rec["review_flags"] = sorted(
                set([*(rec.get("review_flags") or []), "unpromoted_auxiliary_pricing"])
            )
            rec["selection_status"] = "watchlist"
            rec["adjusted_selection_status"] = "watchlist"
            rec["stake"] = 0.0
            rec["stake_units"] = 0.0
        freshness_flags = []
        if not canonical_fresh:
            freshness_flags.append("stale_canonical_data")
        if not primary_odds_fresh:
            freshness_flags.append("stale_primary_odds")
        if freshness_flags:
            rec["review_flags"] = sorted(set([*(rec.get("review_flags") or []), *freshness_flags]))
            rec["selection_status"] = "watchlist"
            rec["adjusted_selection_status"] = "watchlist"
            rec["stake"] = 0.0
            rec["stake_units"] = 0.0
            rec["tightening_rationale"] = "Canonical game data and primary odds must both be fresh."
        rec["actionable"] = (
            rec.get("adjusted_selection_status") == "tracked"
            and canonical_fresh
            and primary_odds_fresh
            and (shadow_mode or not provider_conflict)
        )
        recommendations.append(rec)
    updated["recommendations"] = recommendations
    if recommendations and not any(rec.get("actionable") for rec in recommendations):
        updated["status"] = "WATCHLIST"
    return updated


def capability_probe(
    settings,
    *,
    store=None,
    balldontlie_client: BallDontLieClient | None = None,
    api_sports_client: APISportsClient | None = None,
    sharpapi_client: SharpAPIClient | None = None,
    sportsgameodds_client: SportsGameOddsClient | None = None,
    sportsdataio_client: SportsDataIOTrialClient | None = None,
) -> dict[str, Any]:
    probe_date = datetime.now(timezone.utc).date()
    result: dict[str, Any] = {}
    if settings.balldontlie_api_key:
        quota = _probe_quota(
            store,
            provider="balldontlie",
            usage_date=probe_date,
            requests=3,
            requests_limit=settings.balldontlie_daily_budget,
        )
        if quota is not None and not quota["allowed"]:
            result["balldontlie"] = {"status": "skipped_quota", "quota": quota}
        else:
            client = balldontlie_client or BallDontLieClient(
                settings.balldontlie_api_key, settings.balldontlie_api_url
            )
            endpoints = {
                "teams": _probe_endpoint(
                    client.fetch_teams,
                    row_parser=_payload_rows,
                    usage_parser=BallDontLieClient.usage,
                ),
                "players": _probe_endpoint(
                    client.fetch_players_page,
                    row_parser=_payload_rows,
                    usage_parser=BallDontLieClient.usage,
                ),
                "games": _probe_endpoint(
                    lambda: client.fetch_games(probe_date),
                    row_parser=_payload_rows,
                    usage_parser=BallDontLieClient.usage,
                ),
            }
            result["balldontlie"] = {
                "status": _probe_status(endpoints),
                "permitted_endpoints": _permitted_endpoints(endpoints),
                "endpoints": endpoints,
                "quota": quota,
            }
    else:
        result["balldontlie"] = {"status": "missing_key"}
    if settings.api_sports_api_key:
        client = api_sports_client or APISportsClient(
            settings.api_sports_api_key, settings.api_sports_api_url
        )
        quota = None
        if store is not None:
            quota = store.claim_provider_requests(
                provider="api_sports",
                usage_date=probe_date,
                category="discovery",
                requests=4 * (int(getattr(client, "retries", 1)) + 1),
                requests_limit=settings.api_sports_daily_budget,
                recovery_reserve=settings.api_sports_recovery_reserve,
                category_limit=API_SPORTS_CATEGORY_LIMITS["discovery"],
            )
        if quota is not None and not quota["allowed"]:
            result["api_sports"] = {"status": "skipped_quota", "quota": quota}
        else:
            league = settings.api_sports_mlb_league_id
            endpoints = {
                "leagues": _probe_endpoint(
                    client.fetch_leagues,
                    row_parser=_api_sports_rows,
                    usage_parser=APISportsClient.usage,
                ),
                "games": _probe_endpoint(
                    lambda: client.fetch_games(probe_date, league_id=league, season=probe_date.year),
                    row_parser=_api_sports_rows,
                    usage_parser=APISportsClient.usage,
                ),
                "standings": _probe_endpoint(
                    lambda: client.fetch_standings(league_id=league, season=probe_date.year),
                    row_parser=_api_sports_rows,
                    usage_parser=APISportsClient.usage,
                ),
                "odds": _probe_endpoint(
                    lambda: client.fetch_odds(probe_date, league_id=league, season=probe_date.year),
                    row_parser=_api_sports_rows,
                    usage_parser=APISportsClient.usage,
                ),
            }
            result["api_sports"] = {
                "status": _probe_status(endpoints),
                "permitted_endpoints": _permitted_endpoints(endpoints),
                "endpoints": endpoints,
                "quota": quota,
            }
    else:
        result["api_sports"] = {"status": "missing_key"}
    if settings.sharpapi_enabled and settings.sharpapi_key:
        client = sharpapi_client or SharpAPIClient(
            settings.sharpapi_key,
            settings.sharpapi_api_url,
        )
        quota = _probe_quota(
            store,
            provider="sharpapi",
            usage_date=probe_date,
            requests=int(getattr(settings, "sharpapi_max_pages", 2))
            * (int(getattr(client, "retries", 0)) + 1),
            requests_limit=settings.sharpapi_daily_budget,
        )
        if quota is not None and not quota["allowed"]:
            result["sharpapi"] = {"status": "skipped_quota", "quota": quota}
        else:
            endpoints = {
                "main_market_odds": _probe_endpoint(
                    lambda: client.fetch_mlb_main_odds(
                        max_pages=int(getattr(settings, "sharpapi_max_pages", 2))
                    ),
                    row_parser=lambda payload: (
                        payload.get("data", []) if isinstance(payload, dict) else []
                    ),
                    usage_parser=SharpAPIClient.usage,
                )
            }
            result["sharpapi"] = {
                "status": _probe_status(endpoints),
                "permitted_endpoints": _permitted_endpoints(endpoints),
                "endpoints": endpoints,
                "quota": quota,
                "role": "auxiliary_delayed_main_markets",
            }
    else:
        result["sharpapi"] = {"status": "missing_key"}
    if getattr(settings, "sportsgameodds_api_key", None):
        client = sportsgameodds_client or SportsGameOddsClient(
            settings.sportsgameodds_api_key,
            getattr(
                settings,
                "sportsgameodds_api_url",
                "https://api.sportsgameodds.com/v2",
            ),
        )
        usage = _probe_endpoint(
            client.fetch_usage,
            row_parser=lambda payload: (
                [payload.get("data")]
                if isinstance(payload, dict) and isinstance(payload.get("data"), dict)
                else []
            ),
            usage_parser=SportsGameOddsClient.usage_metadata,
        )
        result["sportsgameodds"] = {
            "status": usage["status"],
            "permitted_endpoints": ["usage"] if usage["status"] == "success" else [],
            "endpoints": {"usage": usage},
            "role": "shadow_main_market_pricing",
            "event_objects_consumed": 0,
        }
    else:
        result["sportsgameodds"] = {"status": "missing_key"}
    if settings.sportsdataio_api_key and settings.sportsdataio_contract_test_enabled:
        quota = _probe_quota(
            store,
            provider="sportsdataio_trial",
            usage_date=probe_date,
            requests=1,
            requests_limit=settings.sportsdataio_daily_budget,
        )
        if quota is not None and not quota["allowed"]:
            result["sportsdataio_trial"] = {
                "status": "skipped_quota",
                "non_production": True,
                "quota": quota,
            }
        else:
            client = sportsdataio_client or SportsDataIOTrialClient(
                settings.sportsdataio_api_key, settings.sportsdataio_api_url
            )
            contract = _probe_contract_endpoint(client.probe_contract)
            result["sportsdataio_trial"] = {
                "status": contract["status"],
                "non_production": True,
                "contract": contract,
                "quota": quota,
            }
    else:
        result["sportsdataio_trial"] = {"status": "missing_key", "non_production": True}
    return result


def _probe_endpoint(call, *, row_parser, usage_parser):
    try:
        response = call()
        return {
            "status": "permitted",
            "rows": len(row_parser(response.payload)),
            "rate_limit": usage_parser(response),
        }
    except Exception as exc:  # noqa: BLE001 - capability boundary
        return {"status": "denied_or_error", "error": _error(exc)}


def _probe_contract_endpoint(call):
    try:
        return {"status": "permitted", **call()}
    except Exception as exc:  # noqa: BLE001 - capability boundary
        return {"status": "denied_or_error", "non_production": True, "error": _error(exc)}


def _probe_status(endpoints):
    allowed = len(_permitted_endpoints(endpoints))
    if allowed == len(endpoints):
        return "success"
    return "partial" if allowed else "error"


def _permitted_endpoints(endpoints):
    return sorted(name for name, row in endpoints.items() if row.get("status") == "permitted")


def _probe_quota(store, *, provider, usage_date, requests, requests_limit):
    if store is None:
        return None
    return store.claim_provider_requests(
        provider=provider,
        usage_date=usage_date,
        category="discovery",
        requests=requests,
        requests_limit=requests_limit,
        recovery_reserve=0,
        category_limit=requests_limit,
    )


def _collect_balldontlie(store, client, card_date, canonical, timestamp, stage, errors, claim):
    try:
        mappings: list[dict[str, Any]] = []
        team_id_map: dict[str, str] = {}
        if stage == "morning":
            teams_response = client.fetch_teams()
            raw_id = store.save_raw_payload(
                "balldontlie", "/mlb/v1/teams", {}, teams_response.payload
            )
            mappings = _team_mappings(
                "balldontlie", _payload_rows(teams_response.payload), canonical
            )
            team_ids = [
                int(row["id"])
                for row in _payload_rows(teams_response.payload)
                if row.get("id") is not None
                and _normalize_team(str(row.get("display_name") or row.get("name") or ""))
                in _canonical_teams(canonical)
            ]
            players_response = client.fetch_players_page(team_ids=team_ids)
            store.save_raw_payload(
                "balldontlie",
                "/mlb/v1/players",
                {"team_ids": team_ids, "per_page": 100, "bounded_refresh": True},
                players_response.payload,
            )
            player_mappings = _player_mappings(
                "balldontlie", _payload_rows(players_response.payload), canonical
            )
            mappings.extend(player_mappings)
            store.upsert_provider_entity_mappings(mappings)
            team_id_map = _mapping_id_map(mappings, entity_type="team")
        elif hasattr(store, "fetch_provider_entity_mappings"):
            team_id_map = store.fetch_provider_entity_mappings(
                provider="balldontlie",
                entity_type="team",
            )
        games_response = client.fetch_games(card_date)
        raw_id = store.save_raw_payload(
            "balldontlie",
            "/mlb/v1/games",
            {"date": card_date.isoformat()},
            games_response.payload,
        )
        observations = [
            _normalize_balldontlie_game(row, card_date, timestamp, raw_id)
            for row in _payload_rows(games_response.payload)
        ]
        observations = _attach_mapped_team_ids(observations, team_id_map)
        reconciled = reconcile_game_observations(observations, canonical)
        inserted = store.insert_provider_game_observations(reconciled)
        metrics = _observation_metrics(reconciled)
        store.insert_source_health_run(
            source="balldontlie", category="supplemental_game_data", status="success", metrics=metrics
        )
        return {
            "status": "success",
            "inserted": inserted,
            "mappings": len(mappings),
            "quota": claim,
            "provider_usage": BallDontLieClient.usage(games_response),
            "conflict_game_pks": _conflict_game_pks(reconciled),
            **metrics,
        }
    except Exception as exc:  # noqa: BLE001 - provider isolation
        error = _error(exc)
        errors.append({"provider": "balldontlie", "error": error})
        store.insert_source_health_run(
            source="balldontlie",
            category="supplemental_game_data",
            status="error",
            metrics={},
            error=error,
        )
        return {"status": "error", "error": error, "quota": claim}


def _collect_api_sports(settings, store, client, card_date, canonical, timestamp, stage, errors):
    category = "morning" if stage == "morning" else "pregame"
    logical_requests = 4 if stage == "morning" else 2
    request_count = logical_requests * (int(getattr(client, "retries", 1)) + 1)
    claim = store.claim_provider_requests(
        provider="api_sports",
        usage_date=timestamp.astimezone(timezone.utc).date(),
        category=category,
        requests=request_count,
        requests_limit=settings.api_sports_daily_budget,
        recovery_reserve=settings.api_sports_recovery_reserve,
        category_limit=API_SPORTS_CATEGORY_LIMITS[category],
    )
    if not claim["allowed"]:
        store.insert_source_health_run(
            source="api_sports",
            category="quota",
            status="exhausted",
            metrics=claim,
            error="daily request budget or category allocation exhausted",
        )
        return {"status": "skipped_quota", "quota": claim}, []
    try:
        league_id = settings.api_sports_mlb_league_id
        season = card_date.year
        league_resolution = {
            "source": "configured_fallback",
            "league_id": league_id,
            "season": season,
        }
        if stage == "morning":
            leagues_response = client.fetch_leagues()
            store.save_raw_payload(
                "api_sports",
                "/leagues",
                {"search": "MLB"},
                leagues_response.payload,
            )
            league_id, season, league_resolution = resolve_api_sports_league(
                leagues_response.payload,
                card_date=card_date,
                configured_id=league_id,
            )
        elif hasattr(store, "fetch_provider_entity_mapping"):
            persisted = store.fetch_provider_entity_mapping(
                provider="api_sports",
                entity_type="league",
                mlb_entity_id="mlb",
            )
            if persisted:
                league_id = int(persisted["provider_entity_id"])
                season = int((persisted.get("metadata") or {}).get("season") or season)
                league_resolution = {
                    "source": "persisted_mapping",
                    "league_id": league_id,
                    "season": season,
                }
        game_response = client.fetch_games(
            card_date,
            league_id=league_id,
            season=season,
        )
        raw_id = store.save_raw_payload(
            "api_sports",
            "/games",
            {
                "date": card_date.isoformat(),
                "league": league_id,
                "season": season,
            },
            game_response.payload,
        )
        observations = [
            _normalize_api_sports_game(row, card_date, timestamp, raw_id)
            for row in _api_sports_rows(game_response.payload)
        ]
        mappings = _api_sports_mappings(_api_sports_rows(game_response.payload), canonical)
        observations = _attach_mapped_team_ids(
            observations,
            _mapping_id_map(mappings, entity_type="team"),
        )
        reconciled = reconcile_game_observations(observations, canonical)
        inserted = store.insert_provider_game_observations(reconciled)
        mappings.append(
            {
                "provider": "api_sports",
                "entity_type": "league",
                "provider_entity_id": str(league_id),
                "mlb_entity_id": "mlb",
                "canonical_name": "Major League Baseball",
                "confidence": 1.0,
                "match_status": "configured",
                "match_reason": str(league_resolution["source"]),
                "metadata": {**league_resolution, "season": season},
            }
        )
        store.upsert_provider_entity_mappings(mappings)

        if stage == "morning":
            standings_response = client.fetch_standings(
                league_id=league_id,
                season=season,
            )
            store.save_raw_payload(
                "api_sports",
                "/standings",
                {"league": league_id, "season": season},
                standings_response.payload,
            )

        odds_response = client.fetch_odds(
            card_date,
            league_id=league_id,
            season=season,
        )
        odds_raw_id = store.save_raw_payload(
            "api_sports",
            "/odds",
            {"date": card_date.isoformat(), "league": league_id, "season": season},
            odds_response.payload,
        )
        quotes = normalize_api_sports_odds(
            _api_sports_rows(odds_response.payload), reconciled, timestamp, odds_raw_id
        )
        if quotes:
            store.insert_odds_snapshots(quotes)
        metrics = {
            **_observation_metrics(reconciled),
            "auxiliary_quotes": len(quotes),
            "quota": claim,
            "provider_usage": APISportsClient.usage(odds_response),
            "league_resolution": league_resolution,
        }
        store.insert_source_health_run(
            source="api_sports", category="supplemental_game_and_odds", status="success", metrics=metrics
        )
        return {
            "status": "success",
            "inserted": inserted,
            "mappings": len(mappings),
            "conflict_game_pks": _conflict_game_pks(reconciled),
            **metrics,
        }, quotes
    except Exception as exc:  # noqa: BLE001 - provider isolation
        error = _error(exc)
        errors.append({"provider": "api_sports", "error": error})
        store.insert_source_health_run(
            source="api_sports",
            category="supplemental_game_and_odds",
            status="error",
            metrics={"quota": claim},
            error=error,
        )
        return {"status": "error", "error": error, "quota": claim}, []


def _collect_sharpapi(settings, store, client, canonical, timestamp, stage, errors):
    category = "morning" if stage == "morning" else "pregame"
    claim = store.claim_provider_requests(
        provider="sharpapi",
        usage_date=timestamp.astimezone(timezone.utc).date(),
        category=category,
        requests=int(getattr(settings, "sharpapi_max_pages", 2))
        * (int(getattr(client, "retries", 1)) + 1),
        requests_limit=settings.sharpapi_daily_budget,
        recovery_reserve=0,
        category_limit=settings.sharpapi_daily_budget,
    )
    if not claim["allowed"]:
        return {"status": "skipped_quota", "quota": claim}, []
    try:
        response = client.fetch_mlb_main_odds(
            max_pages=int(getattr(settings, "sharpapi_max_pages", 2))
        )
        raw_id = store.save_raw_payload(
            "sharpapi",
            "/api/v1/odds",
            {
                "league": "mlb",
                "market": "main",
                "is_live": False,
                "free_tier": True,
            },
            response.payload,
        )
        quotes = normalize_sharpapi_main_odds(
            SharpAPIClient.rows(response),
            canonical,
            timestamp,
            raw_payload_id=raw_id,
        )
        if quotes:
            store.insert_odds_snapshots(quotes)
        usage = SharpAPIClient.usage(response)
        metrics = {
            "auxiliary_quotes": len(quotes),
            "quota": claim,
            "provider_usage": usage,
            "data_delay_seconds": usage.get("data_delay_seconds"),
            "books": sorted({quote["book_key"] for quote in quotes}),
            "markets": sorted({quote["market"] for quote in quotes}),
            "role": "auxiliary_delayed_main_markets",
        }
        store.insert_source_health_run(
            source="sharpapi",
            category="supplemental_main_market_odds",
            status="success",
            metrics=metrics,
        )
        return {"status": "success", **metrics}, quotes
    except Exception as exc:  # noqa: BLE001 - provider isolation
        error = _error(exc)
        errors.append({"provider": "sharpapi", "error": error})
        store.insert_source_health_run(
            source="sharpapi",
            category="supplemental_main_market_odds",
            status="error",
            metrics={"quota": claim},
            error=error,
        )
        return {"status": "error", "error": error, "quota": claim}, []


def _collect_sportsgameodds(
    settings,
    store,
    client,
    card_date,
    canonical,
    timestamp,
    stage,
    errors,
):
    max_events = int(getattr(settings, "sportsgameodds_max_events", 30))
    claim = store.claim_provider_object_request(
        provider="sportsgameodds",
        consumer_id="mlb-betting-bot",
        category="morning" if stage == "morning" else "pregame",
        expected_objects=max_events,
        monthly_object_limit=int(
            getattr(settings, "sportsgameodds_monthly_object_budget", 2500)
        ),
        daily_request_limit=int(
            getattr(settings, "sportsgameodds_daily_request_budget", 3)
        ),
        requested_at=timestamp,
    )
    if not claim["allowed"]:
        return {"status": "skipped_quota", "quota": claim}, []
    request_id = str(claim["request_id"])
    try:
        response = client.fetch_mlb_events(card_date, limit=max_events)
        rows = SportsGameOddsClient.rows(response)
        next_cursor = SportsGameOddsClient.next_cursor(response)
        store.finish_provider_object_request(
            request_id,
            status="success",
            actual_objects=len(rows),
            metadata={"next_cursor_present": bool(next_cursor)},
        )
        raw_id = store.save_raw_payload(
            "sportsgameodds",
            "/v2/events",
            {
                "leagueID": "MLB",
                "main_markets_only": True,
                "max_events": max_events,
                "free_tier": True,
            },
            response.payload,
        )
        quotes = normalize_sportsgameodds_main_odds(
            rows,
            canonical,
            timestamp,
            raw_payload_id=raw_id,
        )
        if quotes:
            store.insert_odds_snapshots(quotes)
        metrics = {
            "events": len(rows),
            "auxiliary_quotes": len(quotes),
            "quota": claim,
            "books": sorted({quote["book_key"] for quote in quotes}),
            "markets": sorted({quote["market"] for quote in quotes}),
            "truncated": bool(next_cursor),
            "role": "shadow_main_market_pricing",
        }
        store.insert_source_health_run(
            source="sportsgameodds",
            category="supplemental_main_market_odds",
            status="success",
            metrics=metrics,
        )
        return {"status": "success", **metrics}, quotes
    except Exception as exc:  # noqa: BLE001 - provider isolation
        error = _error(exc)
        store.finish_provider_object_request(
            request_id,
            status="error",
            actual_objects=None,
            error_code=type(exc).__name__,
        )
        errors.append({"provider": "sportsgameodds", "error": error})
        store.insert_source_health_run(
            source="sportsgameodds",
            category="supplemental_main_market_odds",
            status="error",
            metrics={"quota": claim},
            error=error,
        )
        return {"status": "error", "error": error, "quota": claim}, []


def _probe_sportsdataio(store, client, errors, claim):
    try:
        contract = client.probe_contract()
        store.save_raw_payload(
            "sportsdataio_trial",
            "/scores/json/Stadiums",
            {"non_production": True, "contract_test_only": True},
            contract,
        )
        store.insert_source_health_run(
            source="sportsdataio_trial", category="contract_test", status="success", metrics=contract
        )
        return {"status": "success", "quota": claim, **contract}
    except Exception as exc:  # noqa: BLE001 - provider isolation
        error = _error(exc)
        errors.append({"provider": "sportsdataio_trial", "error": error})
        store.insert_source_health_run(
            source="sportsdataio_trial",
            category="contract_test",
            status="error",
            metrics={"non_production": True},
            error=error,
        )
        return {
            "status": "error",
            "error": error,
            "non_production": True,
            "quota": claim,
        }


def reconcile_game_observations(
    observations: list[dict[str, Any]], canonical_games: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    results = []
    for observation in observations:
        candidates = [
            game
            for game in canonical_games
            if str(game.get("game_date"))[:10] == str(observation["game_date"])[:10]
            and _game_identity_matches(observation, game)
        ]
        mapping_status = "unmatched"
        mapping_reason = "no canonical team/date match"
        selected = None
        if len(candidates) == 1:
            selected = candidates[0]
            mapping_status = "matched"
            mapping_reason = (
                "mapped team IDs and local game date matched"
                if observation.get("mapped_home_team_id")
                and observation.get("mapped_away_team_id")
                else "team names and local game date matched"
            )
        elif len(candidates) > 1:
            selected = _closest_start(observation.get("start_time"), candidates)
            if selected:
                mapping_status = "matched"
                mapping_reason = "doubleheader resolved by start time"
            else:
                mapping_status = "ambiguous"
                mapping_reason = "multiple canonical games matched without a unique start time"
        conflicts = _conflicts(observation, selected) if selected else []
        result = {
            **observation,
            "mlb_game_pk": int(selected["mlb_game_pk"]) if selected else None,
            "mapping_status": mapping_status,
            "mapping_reason": mapping_reason,
            "conflict_flags": conflicts,
        }
        result["observation_fingerprint"] = _fingerprint(
            observation["provider"],
            observation["provider_game_id"],
            str(observation["fetched_at"])[:16],
            json.dumps(conflicts, sort_keys=True),
        )
        results.append(result)
    return results


def normalize_api_sports_odds(rows, observations, timestamp, raw_payload_id):
    mapping = {
        str(row["provider_game_id"]): row
        for row in observations
        if row.get("mapping_status") == "matched"
    }
    records = []
    for row in rows:
        game = row.get("game") or {}
        observation = mapping.get(str(game.get("id") or row.get("id") or ""))
        if not observation:
            continue
        teams = row.get("teams") or game.get("teams") or {}
        home_name = str((teams.get("home") or {}).get("name") or observation["home_team_name"])
        away_name = str((teams.get("away") or {}).get("name") or observation["away_team_name"])
        for bookmaker in row.get("bookmakers") or []:
            book = str(bookmaker.get("name") or bookmaker.get("title") or "API-Sports")
            for bet in bookmaker.get("bets") or []:
                market_name = str(bet.get("name") or "").lower()
                for value in bet.get("values") or []:
                    selection = str(value.get("value") or value.get("name") or "")
                    normalized = _normalize_aux_market(market_name, selection, home_name, away_name)
                    decimal = _float(value.get("odd") or value.get("odds"))
                    if not normalized or not decimal or decimal <= 1:
                        continue
                    market, selection_name, line = normalized
                    american = _decimal_to_american(decimal)
                    fingerprint = _fingerprint(
                        "api_sports",
                        str(game.get("id") or row.get("id")),
                        book,
                        market,
                        selection_name,
                        str(line),
                        str(american),
                        timestamp.isoformat(timespec="minutes"),
                    )
                    records.append(
                        {
                            "provider": "api_sports",
                            "provider_event_id": str(game.get("id") or row.get("id")),
                            "game_date": observation["game_date"],
                            "commence_time": observation.get("start_time"),
                            "home_team": home_name,
                            "away_team": away_name,
                            "book": book,
                            "book_key": _slug(book),
                            "market": market,
                            "selection": selection_name,
                            "line": line,
                            "odds": american,
                            "last_update": timestamp,
                            "fetched_at": timestamp,
                            "raw_payload_id": raw_payload_id,
                            "raw": value,
                            "mlb_game_pk": observation["mlb_game_pk"],
                            "provider_snapshot_at": timestamp,
                            "requested_snapshot_at": timestamp,
                            "snapshot_role": "supplemental",
                            "mapping_status": "matched",
                            "mapping_reason": observation["mapping_reason"],
                            "record_fingerprint": fingerprint,
                        }
                    )
    return records


def normalize_sharpapi_main_odds(
    rows: list[dict[str, Any]],
    canonical_games: list[dict[str, Any]],
    timestamp: datetime,
    *,
    raw_payload_id: int | None,
) -> list[dict[str, Any]]:
    """Normalize free-tier pregame full-game main moneyline, run line, and total."""
    from mlb_betting_bot.modern_odds import match_event_to_mlb_game

    records: list[dict[str, Any]] = []
    market_map = {
        "moneyline": "h2h",
        "run_line": "spreads",
        "total_runs": "totals",
        "total": "totals",
    }
    canonical_by_pk = {int(game["mlb_game_pk"]): game for game in canonical_games}
    for row in rows:
        market = market_map.get(str(row.get("market_type") or "").lower())
        if market is None:
            continue
        if str(row.get("market_segment") or "full_game").lower() != "full_game":
            continue
        if bool(row.get("is_live")) or row.get("is_active") is False:
            continue
        if row.get("is_main_line") is not True or bool(row.get("is_alternate_line")):
            continue
        if bool(row.get("is_stale_pregame_price")):
            continue
        line = _float(row.get("line"))
        odds = _integer(row.get("odds_american"))
        if odds is None or abs(odds) < 100:
            continue
        if market == "spreads" and (line is None or abs(line) != 1.5):
            continue
        if market == "totals" and (line is None or line <= 0):
            continue
        if market == "h2h" and line is not None:
            continue
        event = {
            "id": row.get("event_uuid") or row.get("event_id"),
            "commence_time": row.get("event_start_time"),
            "home_team": row.get("home_team"),
            "away_team": row.get("away_team"),
        }
        mapping = match_event_to_mlb_game(event, canonical_games, tolerance_minutes=90)
        if mapping["status"] != "matched":
            continue
        provider_time = _datetime(row.get("timestamp")) or timestamp
        provider_event_id = str(row.get("event_uuid") or row.get("event_id") or "")
        book_key = str(row.get("sportsbook") or "").lower()
        selection = str(row.get("selection") or "")
        normalized_selection = selection.strip().lower()
        team_selections = {
            str(row.get("home_team") or "").strip().lower(),
            str(row.get("away_team") or "").strip().lower(),
        }
        if market in {"h2h", "spreads"} and normalized_selection not in team_selections:
            continue
        if market == "totals" and normalized_selection not in {"over", "under"}:
            continue
        fingerprint = _fingerprint(
            "sharpapi",
            provider_event_id,
            book_key,
            market,
            selection,
            f"{line:g}" if line is not None else "",
            str(odds),
            provider_time.isoformat(timespec="minutes"),
        )
        records.append(
            {
                "provider": "sharpapi",
                "provider_event_id": provider_event_id,
                "game_date": str(
                    canonical_by_pk[int(mapping["mlb_game_pk"])].get("game_date") or ""
                ),
                "commence_time": row.get("event_start_time"),
                "home_team": row.get("home_team"),
                "away_team": row.get("away_team"),
                "book": row.get("sportsbook_ref", {}).get("name")
                if isinstance(row.get("sportsbook_ref"), dict)
                else row.get("sportsbook"),
                "book_key": book_key,
                "market": market,
                "selection": selection,
                "line": line,
                "odds": odds,
                "last_update": provider_time,
                "fetched_at": timestamp,
                "raw_payload_id": raw_payload_id,
                "raw": row,
                "mlb_game_pk": mapping["mlb_game_pk"],
                "provider_snapshot_at": provider_time,
                "requested_snapshot_at": timestamp,
                "snapshot_role": "supplemental",
                "mapping_status": "matched",
                "mapping_reason": "oriented teams and unique start time within 90 minutes",
                "record_fingerprint": fingerprint,
            }
        )
    return records


def normalize_sharpapi_runlines(
    rows: list[dict[str, Any]],
    canonical_games: list[dict[str, Any]],
    timestamp: datetime,
    *,
    raw_payload_id: int | None,
) -> list[dict[str, Any]]:
    """Backward-compatible standard run-line-only view."""

    return [
        quote
        for quote in normalize_sharpapi_main_odds(
            rows,
            canonical_games,
            timestamp,
            raw_payload_id=raw_payload_id,
        )
        if quote["market"] == "spreads"
    ]


def sharpapi_quotes_to_odds_events(
    quotes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return _auxiliary_quotes_to_odds_events(quotes, provider="sharpapi")


def _auxiliary_quotes_to_odds_events(
    quotes: list[dict[str, Any]],
    *,
    provider: str,
) -> list[dict[str, Any]]:
    """Build pricing-compatible events from complete provider book/market pairs."""

    grouped: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for quote in quotes:
        if quote.get("provider") != provider or quote.get("mapping_status") != "matched":
            continue
        key = (int(quote["mlb_game_pk"]), str(quote.get("book_key") or ""))
        grouped.setdefault(key, []).append(quote)

    events: dict[int, dict[str, Any]] = {}
    for (game_pk, book_key), book_quotes in grouped.items():
        markets: list[dict[str, Any]] = []
        for market_key in ("h2h", "spreads", "totals"):
            rows = [quote for quote in book_quotes if quote.get("market") == market_key]
            valid = _complete_auxiliary_market(rows, market_key)
            if not valid:
                continue
            markets.append(
                {
                    "key": market_key,
                    "last_update": max(
                        str(row.get("provider_snapshot_at") or row.get("last_update") or "")
                        for row in valid
                    ),
                    "outcomes": [
                        {
                            "name": row["selection"],
                            "price": row["odds"],
                            **({"point": row["line"]} if row.get("line") is not None else {}),
                        }
                        for row in valid
                    ],
                }
            )
        if not markets:
            continue
        first = book_quotes[0]
        event = events.setdefault(
            game_pk,
            {
                "id": str(first.get("provider_event_id") or f"{provider}-{game_pk}"),
                "mlb_game_pk": game_pk,
                "commence_time": first.get("commence_time"),
                "home_team": first.get("home_team"),
                "away_team": first.get("away_team"),
                "bookmakers": [],
            },
        )
        event["bookmakers"].append(
            {
                "key": book_key,
                "title": first.get("book") or book_key,
                "markets": markets,
            }
        )
    return list(events.values())


def _complete_auxiliary_market(
    rows: list[dict[str, Any]],
    market: str,
) -> list[dict[str, Any]]:
    if len(rows) != 2:
        return []
    if market == "totals":
        selections = {str(row.get("selection") or "").lower() for row in rows}
        lines = {_float(row.get("line")) for row in rows}
        return rows if selections == {"over", "under"} and len(lines) == 1 else []
    selections = {str(row.get("selection") or "").lower() for row in rows}
    if len(selections) != 2:
        return []
    if market == "spreads":
        lines = sorted(_float(row.get("line")) for row in rows)
        return rows if lines == [-1.5, 1.5] else []
    return rows


def normalize_sportsgameodds_main_odds(
    rows: list[dict[str, Any]],
    canonical_games: list[dict[str, Any]],
    timestamp: datetime,
    *,
    raw_payload_id: int | None,
) -> list[dict[str, Any]]:
    """Normalize only active full-game MLB main markets from individual books."""

    from mlb_betting_bot.modern_odds import match_event_to_mlb_game

    records: list[dict[str, Any]] = []
    canonical_by_pk = {int(game["mlb_game_pk"]): game for game in canonical_games}
    for event in rows:
        status = event.get("status") if isinstance(event.get("status"), dict) else {}
        if bool(status.get("started")) or bool(status.get("ended")):
            continue
        teams = event.get("teams") if isinstance(event.get("teams"), dict) else {}
        home_team = _sportsgameodds_team_name(teams.get("home"))
        away_team = _sportsgameodds_team_name(teams.get("away"))
        start_time = status.get("startsAt") or event.get("startTime")
        mapping = match_event_to_mlb_game(
            {
                "id": event.get("eventID"),
                "commence_time": start_time,
                "home_team": home_team,
                "away_team": away_team,
            },
            canonical_games,
            tolerance_minutes=90,
        )
        if mapping["status"] != "matched":
            continue
        odds = event.get("odds") if isinstance(event.get("odds"), dict) else {}
        for value in odds.values():
            if not isinstance(value, dict) or str(value.get("periodID")) != "game":
                continue
            if bool(value.get("started")) or bool(value.get("ended")):
                continue
            market, selection = _sportsgameodds_market_selection(
                value,
                home_team=home_team,
                away_team=away_team,
            )
            if market is None or selection is None:
                continue
            by_book = value.get("byBookmaker")
            if not isinstance(by_book, dict):
                continue
            for book_key, book_value in by_book.items():
                if not isinstance(book_value, dict) or book_value.get("available") is not True:
                    continue
                american = _integer(book_value.get("odds"))
                line = _sportsgameodds_line(market, book_value)
                if american is None or abs(american) < 100:
                    continue
                if market == "spreads" and (line is None or abs(line) != 1.5):
                    continue
                if market == "totals" and (line is None or line <= 0):
                    continue
                provider_time = _datetime(book_value.get("lastUpdatedAt")) or timestamp
                provider_event_id = str(event.get("eventID") or "")
                fingerprint = _fingerprint(
                    "sportsgameodds",
                    provider_event_id,
                    str(book_key),
                    market,
                    selection,
                    f"{line:g}" if line is not None else "",
                    str(american),
                    provider_time.isoformat(timespec="minutes"),
                )
                game_pk = int(mapping["mlb_game_pk"])
                records.append(
                    {
                        "provider": "sportsgameodds",
                        "provider_event_id": provider_event_id,
                        "game_date": str(canonical_by_pk[game_pk].get("game_date") or ""),
                        "commence_time": start_time,
                        "home_team": home_team,
                        "away_team": away_team,
                        "book": str(book_key),
                        "book_key": str(book_key).lower(),
                        "market": market,
                        "selection": selection,
                        "line": line,
                        "odds": american,
                        "last_update": provider_time,
                        "fetched_at": timestamp,
                        "raw_payload_id": raw_payload_id,
                        "raw": {"odd": value, "book": book_value},
                        "mlb_game_pk": game_pk,
                        "provider_snapshot_at": provider_time,
                        "requested_snapshot_at": timestamp,
                        "snapshot_role": "supplemental",
                        "mapping_status": "matched",
                        "mapping_reason": (
                            "oriented teams and unique start time within 90 minutes"
                        ),
                        "record_fingerprint": fingerprint,
                    }
                )
    return records


def sportsgameodds_quotes_to_odds_events(
    quotes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return _auxiliary_quotes_to_odds_events(quotes, provider="sportsgameodds")


def _sportsgameodds_team_name(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    names = value.get("names") if isinstance(value.get("names"), dict) else {}
    return str(names.get("long") or value.get("name") or "")


def _sportsgameodds_market_selection(
    value: dict[str, Any],
    *,
    home_team: str,
    away_team: str,
) -> tuple[str | None, str | None]:
    bet_type = str(value.get("betTypeID") or "")
    entity = str(value.get("statEntityID") or "")
    side = str(value.get("sideID") or "")
    if bet_type == "ml" and side in {"home", "away"}:
        return "h2h", home_team if side == "home" else away_team
    if bet_type == "sp" and side in {"home", "away"}:
        return "spreads", home_team if side == "home" else away_team
    if bet_type == "ou" and entity == "all" and side in {"over", "under"}:
        return "totals", side.title()
    return None, None


def _sportsgameodds_line(market: str, book_value: dict[str, Any]) -> float | None:
    if market == "spreads":
        return _float(book_value.get("spread"))
    if market == "totals":
        return _float(book_value.get("overUnder"))
    return None


def _normalize_balldontlie_game(row, card_date, timestamp, raw_id):
    home = row.get("home_team") or {}
    away = row.get("away_team") or {}
    home_data = row.get("home_team_data") or {}
    away_data = row.get("away_team_data") or {}
    return {
        "provider": "balldontlie",
        "provider_game_id": str(row.get("id")),
        # The request is filtered by BALLDONTLIE's official dates[] game-date
        # parameter; the response's date field is an UTC start timestamp.
        "game_date": card_date.isoformat(),
        "start_time": row.get("datetime") or row.get("start_time") or row.get("date"),
        "home_team_id": _optional_text(home.get("id")),
        "away_team_id": _optional_text(away.get("id")),
        "home_team_name": str(home.get("display_name") or row.get("home_team_name") or ""),
        "away_team_name": str(away.get("display_name") or row.get("away_team_name") or ""),
        "status": row.get("status_state") or row.get("status"),
        "home_score": _integer(
            row.get("home_team_score")
            if row.get("home_team_score") is not None
            else row.get("home_score")
            if row.get("home_score") is not None
            else home_data.get("runs")
        ),
        "away_score": _integer(
            row.get("away_team_score")
            if row.get("away_team_score") is not None
            else row.get("away_score")
            if row.get("away_score") is not None
            else away_data.get("runs")
        ),
        "home_probable_pitcher_name": _provider_pitcher_name(row, "home"),
        "away_probable_pitcher_name": _provider_pitcher_name(row, "away"),
        "fetched_at": timestamp,
        "raw_payload_id": raw_id,
        "raw": row,
    }


def _normalize_api_sports_game(row, card_date, timestamp, raw_id):
    game = row.get("game") or row
    teams = row.get("teams") or game.get("teams") or {}
    scores = row.get("scores") or game.get("scores") or {}
    home = teams.get("home") or {}
    away = teams.get("away") or {}
    status = row.get("status") or game.get("status") or {}
    return {
        "provider": "api_sports",
        "provider_game_id": str(game.get("id") or row.get("id")),
        "game_date": str(game.get("date") or row.get("date") or card_date.isoformat())[:10],
        "start_time": game.get("date") or row.get("date"),
        "home_team_id": _optional_text(home.get("id")),
        "away_team_id": _optional_text(away.get("id")),
        "home_team_name": str(home.get("name") or ""),
        "away_team_name": str(away.get("name") or ""),
        "status": status.get("long") if isinstance(status, dict) else status,
        "home_score": _integer((scores.get("home") or {}).get("total") if isinstance(scores.get("home"), dict) else scores.get("home")),
        "away_score": _integer((scores.get("away") or {}).get("total") if isinstance(scores.get("away"), dict) else scores.get("away")),
        "home_probable_pitcher_name": _provider_pitcher_name(row, "home"),
        "away_probable_pitcher_name": _provider_pitcher_name(row, "away"),
        "fetched_at": timestamp,
        "raw_payload_id": raw_id,
        "raw": row,
    }


def _team_mappings(provider, rows, canonical):
    canonical_teams = _canonical_teams(canonical)
    records = []
    for row in rows:
        name = str(row.get("display_name") or row.get("name") or "")
        match = canonical_teams.get(_normalize_team(name))
        records.append(
            {
                "provider": provider,
                "entity_type": "team",
                "provider_entity_id": str(row.get("id")),
                "mlb_entity_id": str(match[0]) if match else None,
                "canonical_name": match[1] if match else name,
                "confidence": 1.0 if match else 0.0,
                "match_status": "matched" if match else "unmatched",
                "match_reason": "normalized team name matched" if match else "no canonical team name match",
                "metadata": {"provider_name": name},
            }
        )
    return records


def _api_sports_mappings(rows, canonical):
    teams = {}
    for row in rows:
        source = row.get("teams") or (row.get("game") or {}).get("teams") or {}
        for side in ("home", "away"):
            team = source.get(side) or {}
            if team.get("id") is not None:
                teams[str(team["id"])] = team
    return _team_mappings("api_sports", list(teams.values()), canonical)


def _player_mappings(provider, rows, canonical):
    canonical_players = _canonical_probable_pitchers(canonical)
    records = []
    for row in rows:
        name = str(row.get("full_name") or "").strip()
        match = canonical_players.get(_normalize_team(name))
        records.append(
            {
                "provider": provider,
                "entity_type": "player",
                "provider_entity_id": str(row.get("id")),
                "mlb_entity_id": str(match[0]) if match else None,
                "canonical_name": match[1] if match else name,
                "confidence": 1.0 if match else 0.0,
                "match_status": "matched" if match else "unmatched",
                "match_reason": "probable pitcher name matched" if match else "not on current probable-pitcher slate",
                "metadata": {
                    "provider_name": name,
                    "team_id": (row.get("team") or {}).get("id"),
                    "bounded_refresh": True,
                },
            }
        )
    return records


def _mapping_id_map(records, *, entity_type):
    return {
        str(row["provider_entity_id"]): str(row["mlb_entity_id"])
        for row in records
        if row.get("entity_type") == entity_type
        and row.get("match_status") == "matched"
        and row.get("mlb_entity_id") is not None
    }


def _attach_mapped_team_ids(observations, mapping):
    return [
        {
            **row,
            "mapped_home_team_id": mapping.get(str(row.get("home_team_id"))),
            "mapped_away_team_id": mapping.get(str(row.get("away_team_id"))),
        }
        for row in observations
    ]


def _canonical_teams(games):
    result = {}
    for game in games:
        for side in ("home", "away"):
            name = str(game.get(f"{side}_team_name") or "")
            result[_normalize_team(name)] = (game.get(f"{side}_team_id"), name)
    return result


def _canonical_probable_pitchers(games):
    result = {}
    for game in games:
        metadata = game.get("metadata") or {}
        teams = metadata.get("teams") if isinstance(metadata, dict) else {}
        for side in ("home", "away"):
            pitcher = ((teams or {}).get(side) or {}).get("probablePitcher") or {}
            pitcher_id = game.get(f"probable_{side}_pitcher_id") or pitcher.get("id")
            name = str(pitcher.get("fullName") or "").strip()
            if pitcher_id and name:
                result[_normalize_team(name)] = (pitcher_id, name)
    return result


def _observation_metrics(rows):
    return {
        "observations": len(rows),
        "matched": sum(row.get("mapping_status") == "matched" for row in rows),
        "ambiguous": sum(row.get("mapping_status") == "ambiguous" for row in rows),
        "unmatched": sum(row.get("mapping_status") == "unmatched" for row in rows),
        "conflicts": sum(bool(row.get("conflict_flags")) for row in rows),
    }


def _provider_summary(result):
    providers = result.get("providers") or {}
    observed = sum(int(row.get("observations") or 0) for row in providers.values())
    matched = sum(int(row.get("matched") or 0) for row in providers.values())
    return {
        "observations": observed,
        "matched": matched,
        "coverage": round(matched / observed, 4) if observed else 0.0,
        "conflicts": sum(int(row.get("conflicts") or 0) for row in providers.values()),
        "conflict_game_pks": sorted(
            {
                int(game_pk)
                for row in providers.values()
                for game_pk in row.get("conflict_game_pks") or []
            }
        ),
        "errors": len(result.get("errors") or []),
    }


def _conflict_game_pks(rows):
    return sorted(
        {
            int(row["mlb_game_pk"])
            for row in rows
            if row.get("mlb_game_pk") is not None and row.get("conflict_flags")
        }
    )


def _quota_echo(intake):
    return {
        provider: row.get("quota")
        for provider, row in (intake.get("providers") or {}).items()
        if isinstance(row, dict) and row.get("quota") is not None
    }


def _best_auxiliary_quote(rec, quotes):
    rec_market = str(rec.get("market") or "").lower()
    provider_markets = {
        "moneyline": {"moneyline", "h2h"},
        "total": {"total", "totals"},
        "runline": {"runline", "run_line", "spread", "spreads"},
    }.get(rec_market, {rec_market})
    rec_line = _float(rec.get("line"))
    candidates = [
        row
        for row in quotes
        if int(row.get("mlb_game_pk") or 0) == int(rec.get("mlb_game_pk") or -1)
        and str(row.get("market") or "").lower() in provider_markets
        and _normalize_team(str(row.get("selection") or ""))
        == _normalize_team(str(rec.get("selection") or ""))
        and (
            rec_market != "runline"
            or rec_line is None
            or _float(row.get("line")) == rec_line
        )
    ]
    if not candidates:
        return None
    best = max(candidates, key=lambda row: int(row.get("odds") or -100000))
    return {
        "book": best.get("book"),
        "odds": best.get("odds"),
        "line": best.get("line"),
        "provider": best.get("provider"),
        "fetched_at": str(best.get("fetched_at")),
    }


def _conflicts(observation, canonical):
    conflicts = []
    observed_state = _status_state(observation.get("status"))
    canonical_state = _status_state(canonical.get("status"))
    if observed_state != "unknown" and canonical_state != "unknown" and observed_state != canonical_state:
        conflicts.append("status_disagreement")
    observed_time = _datetime(observation.get("start_time"))
    canonical_time = _datetime(canonical.get("start_time"))
    if observed_time and canonical_time and abs((observed_time - canonical_time).total_seconds()) > 900:
        conflicts.append("start_time_disagreement")
    for side in ("home", "away"):
        observed_pitcher = observation.get(f"{side}_probable_pitcher_name")
        canonical_pitcher = _canonical_pitcher_name(canonical, side)
        if (
            observed_pitcher
            and canonical_pitcher
            and _normalize_team(str(observed_pitcher)) != _normalize_team(str(canonical_pitcher))
        ):
            conflicts.append(f"{side}_probable_pitcher_disagreement")
    return conflicts


def _provider_pitcher_name(row, side):
    candidates = [
        row.get(f"{side}_pitcher"),
        row.get(f"{side}_probable_pitcher"),
        (row.get("pitchers") or {}).get(side) if isinstance(row.get("pitchers"), dict) else None,
        ((row.get("game") or {}).get("pitchers") or {}).get(side)
        if isinstance((row.get("game") or {}).get("pitchers"), dict)
        else None,
    ]
    for value in candidates:
        if isinstance(value, dict):
            name = value.get("name") or value.get("full_name") or value.get("fullName")
        else:
            name = value
        if name:
            return str(name)
    return None


def _canonical_pitcher_name(game, side):
    metadata = game.get("metadata") or {}
    teams = metadata.get("teams") if isinstance(metadata, dict) else {}
    pitcher = ((teams or {}).get(side) or {}).get("probablePitcher") or {}
    return pitcher.get("fullName") or pitcher.get("name")


def _closest_start(value, candidates):
    target = _datetime(value)
    if not target:
        return None
    ranked = []
    for candidate in candidates:
        candidate_time = _datetime(candidate.get("start_time"))
        if candidate_time:
            ranked.append((abs((candidate_time - target).total_seconds()), candidate))
    ranked = sorted(item for item in ranked if item[0] <= 5400)
    if len(ranked) != 1:
        return None
    return ranked[0][1]


def _normalize_aux_market(market, selection, home, away):
    text = selection.strip()
    lower = text.lower()
    if "home/away" in market or "moneyline" in market or "winner" in market:
        if lower in {"home", home.lower()}:
            return "moneyline", home, None
        if lower in {"away", away.lower()}:
            return "moneyline", away, None
    if "total" in market or "over/under" in market:
        match = re.search(r"(over|under)\s*([0-9]+(?:\.[0-9]+)?)", lower)
        if match:
            line = float(match.group(2))
            return "total", f"{match.group(1).title()} {line:g}", line
    if any(token in market for token in ("handicap", "run line", "runline", "spread")):
        line_match = re.search(r"([+-]?\d+(?:\.\d+)?)", lower)
        if not line_match:
            return None
        line = float(line_match.group(1))
        normalized_home = _normalize_team(home)
        normalized_away = _normalize_team(away)
        normalized_selection = _normalize_team(
            re.sub(r"[()+\-]?\d+(?:\.\d+)?", "", text)
        )
        if lower.startswith("home") or normalized_selection == normalized_home:
            return "spreads", home, line
        if lower.startswith("away") or normalized_selection == normalized_away:
            return "spreads", away, line
    return None


def _team_pair(game):
    return (
        _normalize_team(str(game.get("home_team_name") or "")),
        _normalize_team(str(game.get("away_team_name") or "")),
    )


def _observation_pair(observation):
    return (
        _normalize_team(observation["home_team_name"]),
        _normalize_team(observation["away_team_name"]),
    )


def _game_identity_matches(observation, game):
    mapped_home = observation.get("mapped_home_team_id")
    mapped_away = observation.get("mapped_away_team_id")
    if mapped_home and mapped_away and game.get("home_team_id") and game.get("away_team_id"):
        return (str(mapped_home), str(mapped_away)) == (
            str(game["home_team_id"]),
            str(game["away_team_id"]),
        )
    return _team_pair(game) == _observation_pair(observation)


def _normalize_team(value):
    aliases = {"dbacks": "arizona diamondbacks", "athletics": "oakland athletics"}
    normalized = re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()
    return aliases.get(normalized, normalized)


def _status_state(value):
    text = str(value or "").lower()
    if any(token in text for token in ("final", "finished", "completed")):
        return "final"
    if any(token in text for token in ("progress", "live", "inning")):
        return "in_progress"
    if any(token in text for token in ("postpon", "cancel", "suspend", "delay")):
        return "disrupted"
    if any(token in text for token in ("scheduled", "preview", "pre-game", "not started")):
        return "scheduled"
    return "unknown"


def _payload_rows(payload):
    if isinstance(payload, dict):
        return list(payload.get("data") or payload.get("response") or [])
    return list(payload) if isinstance(payload, list) else []


def _api_sports_rows(payload):
    return list(payload.get("response") or []) if isinstance(payload, dict) else []


def resolve_api_sports_league(payload, *, card_date, configured_id):
    rows = _api_sports_rows(payload)
    candidates = [
        row
        for row in rows
        if str(row.get("name") or "").strip().lower()
        in {"mlb", "major league baseball"}
    ]
    selected = next(
        (row for row in candidates if _integer(row.get("id")) == int(configured_id)),
        candidates[0] if candidates else None,
    )
    if not selected:
        return int(configured_id), card_date.year, {
            "source": "configured_fallback",
            "league_id": int(configured_id),
            "season": card_date.year,
            "candidate_count": 0,
        }
    league_id = int(selected["id"])
    seasons = selected.get("seasons") or []
    matching = next(
        (
            row
            for row in seasons
            if str(row.get("start") or "")[:10] <= card_date.isoformat()
            <= str(row.get("end") or "")[:10]
        ),
        None,
    )
    current = next((row for row in seasons if row.get("current") is True), None)
    season = _integer((matching or current or {}).get("season")) or card_date.year
    return league_id, season, {
        "source": "api_sports_leagues",
        "league_id": league_id,
        "season": season,
        "candidate_count": len(candidates),
        "league_name": selected.get("name"),
    }


def _datetime(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return _aware(value)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return _aware(parsed)
    except ValueError:
        return None


def _aware(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _integer(value):
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _float(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _optional_text(value):
    return str(value) if value not in (None, "") else None


def _decimal_to_american(decimal):
    return round((decimal - 1) * 100) if decimal >= 2 else round(-100 / (decimal - 1))


def _slug(value):
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def _fingerprint(*values):
    return hashlib.sha256("|".join(values).encode("utf-8")).hexdigest()


def _error(exc):
    return f"{type(exc).__name__}: {str(exc)[:300]}"
