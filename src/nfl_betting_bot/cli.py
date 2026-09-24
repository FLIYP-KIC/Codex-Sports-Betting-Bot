from __future__ import annotations

import json
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError

import pandas as pd
import typer

from mlb_betting_bot.config import load_settings
from mlb_betting_bot.clients.open_meteo import OpenMeteoClient
from mlb_betting_bot.clients.sportradar_nfl import SportradarNFLClient
from mlb_betting_bot.odds import TheOddsAPIClient, TheOddsAPIRequestError
from mlb_betting_bot.odds_quota import quota_policy_from_settings
from mlb_betting_bot.storage import PostgresStore
from nfl_betting_bot.context import (
    NFLContextResponse,
    ingest_nfl_context_snapshot,
    list_nfl_context_sources,
)
from nfl_betting_bot.calibration_challenger import (
    NFLCalibrationChallengerConfig,
    run_nfl_calibration_challenger,
    save_nfl_calibration_challenger_artifacts,
)
from nfl_betting_bot.coupled_simulation import (
    NFL_COUPLED_EVIDENCE_KINDS,
    NFLCoupledSimulationConfig,
    build_nfl_efficiency_history,
    run_nfl_coupled_simulation,
    save_nfl_coupled_simulation_artifacts,
)
from nfl_betting_bot.defensive_coupling import (
    NFL_DEFENSIVE_COUPLING_EVIDENCE_KINDS,
    NFLDefensiveCouplingConfig,
    run_nfl_defensive_coupling,
    save_nfl_defensive_coupling_artifacts,
)
from nfl_betting_bot.defensive_props import (
    NFL_DEFENSIVE_PROP_EVIDENCE_KINDS,
    NFLDefensivePropConfig,
    run_nfl_defensive_prop_evaluation,
    save_nfl_defensive_prop_artifacts,
)
from nfl_betting_bot.evidence import (
    NFLPhase4EvidenceError,
    audit_nfl_phase4_evidence_inventory,
    collect_nfl_phase4_evidence,
    load_nflverse_schedule_outcomes,
    save_nfl_phase4_evidence,
)
from nfl_betting_bot.features import (
    NFL_FEATURE_VERSION,
    build_nfl_game_feature_mart,
    feature_mart_payload,
)
from nfl_betting_bot.historical import (
    materialization_payload,
    materialize_nflverse_history,
)
from nfl_betting_bot.identity import is_nflverse_game_id, sync_nfl_identity_spine
from nfl_betting_bot.modeling import (
    artifact_files_payload,
    load_nfl_feature_mart,
    save_nfl_training_artifacts,
    train_nfl_game_distribution_model,
)
from nfl_betting_bot.decisions import (
    NFLBetPassContractError,
    NFLBetPassPolicy,
    build_nfl_bet_pass_decision,
)
from nfl_betting_bot.model_card import (
    NFL_MODEL_CARD_EVIDENCE_KINDS,
    review_nfl_walk_forward_artifacts,
    save_nfl_model_card,
)
from nfl_betting_bot.nflverse import (
    download_nflverse_asset,
    list_nflverse_datasets,
)
from nfl_betting_bot.nflverse_refresh import (
    NFLVERSE_REFRESH_ROLES,
    NFLverseRefreshConfig,
    NFLverseRefreshJob,
    audit_nflverse_game_completeness,
    execute_nflverse_refresh_job,
    run_nflverse_refresh_scheduler_cycle,
)
from nfl_betting_bot.nflverse_context import (
    NFLVERSE_CONTEXT_SOURCE_KEY,
    NFLverseContextBuild,
    build_nflverse_depth_chart_context,
    build_nflverse_injury_context,
)
from nfl_betting_bot.opportunity import (
    NFL_OPPORTUNITY_EVIDENCE_KINDS,
    NFLOpportunityConfig,
    build_nfl_opportunity_labels,
    run_nfl_opportunity_evaluation,
    save_nfl_opportunity_artifacts,
)
from nfl_betting_bot.passing_props import (
    NFL_PASSING_PROP_EVIDENCE_KINDS,
    NFLPassingPropConfig,
    run_nfl_passing_prop_evaluation,
    save_nfl_passing_prop_artifacts,
)
from nfl_betting_bot.paper_predictions import (
    NFLPaperPredictionContractError,
    build_nfl_paper_prediction_batch,
    load_nfl_paper_prediction_policy,
    load_trusted_nfl_paper_artifact,
    nfl_paper_prediction_cutoff,
)
from nfl_betting_bot.paper_cards import (
    NFLPaperCardContractError,
    build_nfl_paper_card,
    load_nfl_paper_card_policy,
)
from nfl_betting_bot.paper_settlement import (
    NFLPaperOfficialOutcome,
    NFLPaperSettlementContractError,
    NFLPaperSettlementPolicy,
    build_nfl_moneyline_paper_settlements,
    evaluate_nfl_paper_settlements,
    latest_nflverse_moneyline_outcomes,
    load_nfl_paper_settlement_policy,
    load_nflverse_moneyline_outcomes,
    save_nfl_paper_evaluation_report,
)
from nfl_betting_bot.rushing_props import (
    NFL_RUSHING_PROP_EVIDENCE_KINDS,
    NFLRushingPropConfig,
    run_nfl_rushing_prop_evaluation,
    save_nfl_rushing_prop_artifacts,
)
from nfl_betting_bot.receiving_props import (
    NFL_RECEIVING_PROP_EVIDENCE_KINDS,
    NFLReceivingPropConfig,
    run_nfl_receiving_prop_evaluation,
    save_nfl_receiving_prop_artifacts,
)
from nfl_betting_bot.kicking_props import (
    NFL_KICKING_PROP_EVIDENCE_KINDS,
    NFLKickingPropConfig,
    run_nfl_kicking_prop_evaluation,
    save_nfl_kicking_prop_artifacts,
)
from nfl_betting_bot.touchdown_props import (
    NFL_TOUCHDOWN_PROP_EVIDENCE_KINDS,
    NFLTouchdownPropConfig,
    run_nfl_touchdown_prop_evaluation,
    save_nfl_touchdown_prop_artifacts,
)
from nfl_betting_bot.defensive_labels import (
    NFLDefensiveSourceAuditConfig,
    run_nfl_defensive_source_audit,
    save_nfl_defensive_source_audit,
)
from nfl_betting_bot.defensive_opportunity import (
    NFL_DEFENSIVE_OPPORTUNITY_EVIDENCE_KINDS,
    NFLDefensiveOpportunityConfig,
    build_nfl_defensive_opportunity_labels,
    run_nfl_defensive_opportunity_evaluation,
    save_nfl_defensive_opportunity_artifacts,
)
from nfl_betting_bot.odds_snapshots import (
    NFL_FEATURED_MARKETS,
    NFL_PLAYER_PROP_MARKETS,
    estimate_nfl_historical_snapshot_credits,
    estimate_nfl_snapshot_credits,
)
from nfl_betting_bot.pregame_features import build_nfl_pregame_feature_snapshot
from nfl_betting_bot.polymarket import (
    NFLPolymarketContractError,
    ingest_polymarket_nfl,
    plan_nfl_polymarket_capture,
)
from nfl_betting_bot.polymarket_scheduler import (
    NFLPolymarketCaptureJob,
    build_nfl_polymarket_cutoff_plan,
    due_nfl_polymarket_jobs,
    execute_nfl_polymarket_capture_job,
)
from nfl_betting_bot.prospective import (
    NFLProspectiveCaptureBlocked,
    NFLProspectiveCapturePlan,
    NFLProspectiveContractError,
    build_nfl_prospective_capture_plan,
    build_nfl_prospective_cohort_manifest,
    build_nfl_prospective_credit_authorization,
    dependency_file_record,
    due_nfl_prospective_requests,
    execute_nfl_prospective_capture,
    load_nfl_prospective_cohort_manifest,
    nfl_prospective_credit_authorization_from_record,
    save_nfl_prospective_cohort_manifest,
    summarize_nfl_prospective_operations,
)
from nfl_betting_bot.prospective_props import (
    audit_nfl_prospective_prop_collection,
    save_nfl_prospective_prop_audit,
)
from nfl_betting_bot.prop_readiness import (
    NFLPropReadinessContractError,
    build_nfl_prop_readiness_ledger,
    load_nfl_prop_family_cards,
    save_nfl_prop_readiness_ledger,
)
from nfl_betting_bot.sportradar_inactives import (
    SPORTRADAR_NFL_SOURCE_KEY,
    plan_sportradar_inactive_capture,
    run_sportradar_inactive_cycle,
)
from nfl_betting_bot.walk_forward import (
    NFLWalkForwardConfig,
    load_nfl_walk_forward_frame,
    run_nfl_walk_forward_benchmarks,
    save_nfl_walk_forward_artifacts,
)
from nfl_betting_bot.venues import get_nfl_venue, list_nfl_venues
from nfl_betting_bot.weather import (
    NFLWeatherContractError,
    OPEN_METEO_ENDPOINT,
    OPEN_METEO_SOURCE_KEY,
    build_manual_nfl_venue_payload,
    build_open_meteo_nfl_weather_payload,
)
from sports_betting_core.domain import SnapshotRole


app = typer.Typer(help="NFL research, nflverse ingestion, and zero-stake shadow model commands.")
_NFLVERSE_SEASON_WEEK = re.compile(r"^(\d{4})_(\d{2})_[A-Z]{2,3}_[A-Z]{2,3}$")


@app.command("sources")
def sources() -> None:
    """List the approved nflverse release-asset contracts."""
    typer.echo(json.dumps(list_nflverse_datasets(), indent=2))


@app.command("context-sources")
def context_sources() -> None:
    """List reviewed Phase 3 context contracts without provider I/O."""

    typer.echo(
        json.dumps(
            {
                "sources": list_nfl_context_sources(),
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("ingest-context-fixture")
def ingest_context_fixture(
    fixture_file: Path = typer.Option(..., exists=True, dir_okay=False),
    fetched_at: datetime = typer.Option(..., help="Timezone-aware local capture timestamp."),
    endpoint: str = typer.Option(
        "/fixtures/nfl-context/manual.json",
        help="Credential-free provenance path stored with the raw payload.",
    ),
) -> None:
    """Persist an injected context fixture; this command performs no provider request."""

    if fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
        raise typer.BadParameter("--fetched-at must include a timezone")
    payload = json.loads(fixture_file.read_text())
    if not isinstance(payload, dict) or not isinstance(payload.get("source_key"), str):
        raise typer.BadParameter("fixture must contain a source_key")
    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    result = ingest_nfl_context_snapshot(
        NFLContextResponse(payload=payload, fetched_at=fetched_at),
        store=PostgresStore(settings.database_url),
        source_key=payload["source_key"],
        endpoint=endpoint,
    )
    typer.echo(
        json.dumps(
            {
                **result.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("collect-open-meteo-weather")
def collect_open_meteo_weather(
    start_at: str = typer.Option(..., help="Timezone-aware collection window start."),
    end_at: str = typer.Option(..., help="Timezone-aware collection window end."),
    execute: bool = typer.Option(
        False,
        "--execute",
        help="Contact the free Open-Meteo API. The default is a zero-network plan.",
    ),
) -> None:
    """Collect cutoff-safe global NFL forecasts for reviewed venue coordinates."""

    parsed_start = _parse_aware_timestamp(start_at, "--start-at")
    parsed_end = _parse_aware_timestamp(end_at, "--end-at")
    if parsed_end <= parsed_start:
        raise typer.BadParameter("--end-at must follow --start-at")
    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    store = PostgresStore(settings.database_url)
    events = store.fetch_canonical_sports_events(
        sport_key="nfl",
        start_at=parsed_start,
        end_at=parsed_end,
    )
    events = [event for event in events if is_nflverse_game_id(event["provider_event_id"])]
    eligible = []
    missing_venues = []
    for event in events:
        venue = get_nfl_venue(event.get("venue_key"))
        if venue is None:
            missing_venues.append(
                {
                    "provider_event_id": event.get("provider_event_id"),
                    "venue_key": event.get("venue_key"),
                }
            )
        else:
            eligible.append((event, venue))

    if not execute:
        typer.echo(
            json.dumps(
                {
                    "mode": "dry_run",
                    "events_seen": len(events),
                    "eligible_events": [
                        {
                            "provider_event_id": event["provider_event_id"],
                            "scheduled_start": event["scheduled_start"],
                            "venue": venue.as_dict(),
                        }
                        for event, venue in eligible
                    ],
                    "missing_venues": missing_venues,
                    "provider_requests_made": 0,
                    "paid_credits_used": 0,
                    "stakes_enabled": False,
                    "stake_units": 0,
                },
                indent=2,
                default=str,
            )
        )
        return

    client = OpenMeteoClient()
    acquired = []
    provider_requests_made = 0
    for event, venue in eligible:
        fetched_at = _utc_now()
        if fetched_at >= event["scheduled_start"]:
            continue
        provider_payload = client.forecast(
            venue.latitude,
            venue.longitude,
            event["scheduled_start"].astimezone(timezone.utc).date(),
        )
        provider_requests_made += 1
        try:
            weather = build_open_meteo_nfl_weather_payload(
                event,
                venue,
                provider_payload=provider_payload,
                fetched_at=fetched_at,
            )
            venue_result = ingest_nfl_context_snapshot(
                NFLContextResponse(
                    payload=build_manual_nfl_venue_payload(event, venue),
                    fetched_at=fetched_at,
                ),
                store=store,
                source_key="nfl_context_manual",
                endpoint="/registry/nfl-venues/v1",
            )
            weather_result = ingest_nfl_context_snapshot(
                NFLContextResponse(payload=weather.context_payload, fetched_at=fetched_at),
                store=store,
                source_key=OPEN_METEO_SOURCE_KEY,
                endpoint=OPEN_METEO_ENDPOINT,
            )
        except NFLWeatherContractError as exc:
            raise typer.BadParameter(str(exc)) from exc
        acquired.append(
            {
                "provider_event_id": event["provider_event_id"],
                "venue_key": venue.canonical_key,
                "venue_snapshot": venue_result.__dict__,
                "weather_snapshot": weather_result.__dict__,
            }
        )
    typer.echo(
        json.dumps(
            {
                "mode": "execute",
                "events_seen": len(events),
                "acquired": acquired,
                "missing_venues": missing_venues,
                "provider_requests_made": provider_requests_made,
                "paid_credits_used": 0,
                "stakes_enabled": False,
                "stake_units": 0,
            },
            indent=2,
            default=str,
        )
    )


@app.command("collect-nflverse-context")
def collect_nflverse_context(
    injuries_file: Path = typer.Option(..., exists=True, dir_okay=False),
    depth_charts_file: Path = typer.Option(..., exists=True, dir_okay=False),
    start_at: str = typer.Option(..., help="Timezone-aware event-window start."),
    end_at: str = typer.Option(..., help="Timezone-aware event-window end."),
    persist: bool = typer.Option(
        False,
        "--persist",
        help="Append validated context to Postgres. Default is a zero-write plan.",
    ),
) -> None:
    """Normalize local nflverse injury/depth assets into cutoff-safe context."""

    parsed_start = _parse_aware_timestamp(start_at, "--start-at")
    parsed_end = _parse_aware_timestamp(end_at, "--end-at")
    if parsed_end <= parsed_start:
        raise typer.BadParameter("--end-at must follow --start-at")
    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    store = PostgresStore(settings.database_url)
    events = store.fetch_canonical_sports_events(
        sport_key="nfl",
        start_at=parsed_start,
        end_at=parsed_end,
    )
    fetched_at = _utc_now()
    builds = {
        "injuries": build_nflverse_injury_context(
            events,
            injuries_file=injuries_file,
            fetched_at=fetched_at,
        ),
        "depth_charts": build_nflverse_depth_chart_context(
            events,
            depth_charts_file=depth_charts_file,
            fetched_at=fetched_at,
        ),
    }
    ingested: dict[str, dict[str, object]] = {}
    if persist:
        for dataset, build in builds.items():
            if build.payload is None:
                continue
            result = ingest_nfl_context_snapshot(
                NFLContextResponse(payload=build.payload, fetched_at=fetched_at),
                store=store,
                source_key=NFLVERSE_CONTEXT_SOURCE_KEY,
                endpoint=f"/nflverse/releases/{dataset}",
            )
            ingested[dataset] = result.__dict__
    typer.echo(
        json.dumps(
            {
                "mode": "persist" if persist else "dry_run",
                "fetched_at": fetched_at,
                "events_seen": len(events),
                "builds": {
                    dataset: _nflverse_context_build_summary(build)
                    for dataset, build in builds.items()
                },
                "ingested": ingested,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
                "stakes_enabled": False,
                "stake_units": 0,
            },
            indent=2,
            default=str,
        )
    )


@app.command("venues")
def venues() -> None:
    """List version-controlled NFL venue facts without network access."""

    typer.echo(
        json.dumps(
            {
                "venues": list_nfl_venues(),
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
            default=str,
        )
    )


@app.command("fetch-nflverse")
def fetch_nflverse(
    dataset: str = typer.Argument(..., help="One dataset listed by the sources command."),
    season: int | None = typer.Option(None, help="Required for season-scoped datasets."),
    output_dir: Path = typer.Option(Path("data/nflverse")),
) -> None:
    """Download and hash one explicit nflverse GitHub release asset."""
    result = download_nflverse_asset(dataset, output_dir, season=season)
    typer.echo(json.dumps(result.__dict__, indent=2))


@app.command("refresh-current-season-nflverse")
def refresh_current_season_nflverse(
    season: int = typer.Option(datetime.now(timezone.utc).year),
    role: str = typer.Option("overnight"),
    output_dir: Path = typer.Option(Path("data/nflverse"), file_okay=False),
    as_of: str | None = typer.Option(
        None,
        help="Aware ISO-8601 audit time; defaults to the current UTC time.",
    ),
) -> None:
    """Refresh one current-season public-data role and audit every final game."""

    if role not in NFLVERSE_REFRESH_ROLES:
        raise typer.BadParameter("--role must be one of: " + ", ".join(NFLVERSE_REFRESH_ROLES))
    now = _parse_aware_timestamp(as_of, "--as-of") if as_of else _utc_now()
    job = NFLverseRefreshJob(
        run_key=f"nflverse:{season}:{role}:manual:{now.astimezone(timezone.utc).isoformat()}",
        role=role,
        scheduled_for=now.astimezone(timezone.utc),
        expires_at=now.astimezone(timezone.utc),
        game_ids=(),
    )
    execution = execute_nflverse_refresh_job(
        job,
        output_dir=output_dir,
        config=NFLverseRefreshConfig(season=season),
        as_of=now,
    )
    typer.echo(
        json.dumps(
            {
                "refresh_version": execution.report["refresh_version"],
                "season": season,
                "role": role,
                "summary": execution.report["summary"],
                "report_path": execution.report_path,
                "report_sha256": execution.report_sha256,
                "public_nflverse_requests_made": execution.public_nflverse_requests_made,
                "sportsbook_provider_requests_made": 0,
                "paid_credits_used": 0,
                "stakes_enabled": False,
                "stake_units": 0,
            },
            indent=2,
        )
    )


@app.command("audit-current-season-nflverse")
def audit_current_season_nflverse(
    season: int = typer.Option(datetime.now(timezone.utc).year),
    output_dir: Path = typer.Option(Path("data/nflverse"), file_okay=False),
    as_of: str | None = typer.Option(
        None,
        help="Aware ISO-8601 audit time; defaults to the current UTC time.",
    ),
    completeness_grace_hours: int = typer.Option(36, min=1, max=168),
) -> None:
    """Audit local current-season PBP, unified player stats, and snap counts."""

    paths = {
        "schedules": output_dir / "schedules" / "games.parquet",
        "pbp": output_dir / "pbp" / str(season) / f"play_by_play_{season}.parquet",
        "player_stats": output_dir
        / "player_stats"
        / str(season)
        / f"stats_player_week_{season}.parquet",
        "snap_counts": output_dir
        / "snap_counts"
        / str(season)
        / f"snap_counts_{season}.parquet",
    }
    missing = [f"{name}={path}" for name, path in paths.items() if not path.is_file()]
    if missing:
        raise typer.BadParameter("missing local NFLVerse files: " + ", ".join(missing))
    now = _parse_aware_timestamp(as_of, "--as-of") if as_of else _utc_now()
    report = audit_nflverse_game_completeness(
        pd.read_parquet(paths["schedules"]),
        pd.read_parquet(paths["pbp"]),
        pd.read_parquet(paths["player_stats"]),
        pd.read_parquet(paths["snap_counts"]),
        config=NFLverseRefreshConfig(
            season=season,
            completeness_grace_hours=completeness_grace_hours,
        ),
        as_of=now,
    )
    typer.echo(json.dumps(report, indent=2, default=str))


@app.command("current-season-nflverse-scheduler")
def current_season_nflverse_scheduler(
    season: int = typer.Option(
        datetime.now(timezone.utc).year,
        envvar="NFLVERSE_REFRESH_SEASON",
    ),
    output_dir: Path = typer.Option(
        Path("data/nflverse"),
        file_okay=False,
        envvar="NFLVERSE_REFRESH_OUTPUT_DIR",
    ),
    enabled: bool = typer.Option(
        False,
        "--enabled",
        envvar="NFLVERSE_REFRESH_ENABLED",
        help="Required activation switch for public NFLVerse release downloads.",
    ),
    poll_seconds: int = typer.Option(
        300,
        min=60,
        envvar="NFLVERSE_REFRESH_POLL_SECONDS",
    ),
    once: bool = typer.Option(False, "--once", help="Run one scheduler cycle and exit."),
) -> None:
    """Run coalesced postgame, overnight, and Thursday correction refreshes."""

    if not enabled:
        typer.echo(
            json.dumps(
                {
                    "status": "disabled",
                    "public_nflverse_requests_made": 0,
                    "sportsbook_provider_requests_made": 0,
                    "paid_credits_used": 0,
                    "stakes_enabled": False,
                    "stake_units": 0,
                },
                indent=2,
            )
        )
        return
    config = NFLverseRefreshConfig(season=season)
    while True:
        try:
            report = run_nflverse_refresh_scheduler_cycle(
                output_dir=output_dir,
                config=config,
                as_of=_utc_now(),
            )
        except (OSError, URLError) as exc:
            typer.echo(
                json.dumps(
                    {
                        "status": "transient_public_source_error",
                        "error_type": type(exc).__name__,
                        "public_nflverse_requests_made": None,
                        "sportsbook_provider_requests_made": 0,
                        "paid_credits_used": 0,
                        "stakes_enabled": False,
                        "stake_units": 0,
                    },
                    indent=2,
                )
            )
            if once:
                raise typer.Exit(code=1) from exc
        else:
            typer.echo(json.dumps(report, indent=2, default=str))
        if once:
            return
        time.sleep(poll_seconds)


@app.command("sportradar-inactives-cycle")
def sportradar_inactives_cycle(
    season: int = typer.Option(
        datetime.now(timezone.utc).year,
        min=1999,
        envvar="SPORTRADAR_NFL_SEASON",
    ),
    season_type: str = typer.Option("REG", envvar="SPORTRADAR_NFL_SEASON_TYPE"),
    week: int = typer.Option(..., min=1, max=23),
    as_of: str | None = typer.Option(
        None,
        help="Timezone-aware audit time; defaults to now.",
    ),
    execute: bool = typer.Option(
        False,
        "--execute",
        help="Contact the licensed provider for due work; the default is zero-I/O planning.",
    ),
) -> None:
    """Plan or execute official T-75 NFL inactive collection for one week."""

    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    normalized_type = _sportradar_season_type(season_type)
    now = _parse_aware_timestamp(as_of, "--as-of") if as_of else _utc_now()
    store = PostgresStore(settings.database_url)
    events = _load_nfl_week_events(store, season=season, week=week)
    mappings = store.fetch_sports_provider_event_mappings(
        sport_key="nfl",
        provider=SPORTRADAR_NFL_SOURCE_KEY,
        canonical_keys=tuple(str(event["canonical_key"]) for event in events),
    )
    plan = plan_sportradar_inactive_capture(events, mappings)
    configured = bool(settings.sportradar_nfl_enabled and settings.sportradar_nfl_api_key)
    if not execute:
        typer.echo(
            json.dumps(
                {
                    "schema_version": 1,
                    "mode": "dry_run",
                    "as_of": now.isoformat(),
                    "season": season,
                    "season_type": normalized_type,
                    "week": week,
                    "scheduled_games": len(events),
                    "mapped_games": len(plan.jobs),
                    "mapping_blockers": list(plan.blockers),
                    "jobs": [_inactive_job_plan_payload(job, now=now) for job in plan.jobs],
                    "licensed_feed_configured": configured,
                    "activation_ready": configured and len(plan.blockers) == 0,
                    "remaining_gap": (
                        None if configured else "production_sportradar_license_and_api_key"
                    ),
                    "provider_requests_made": 0,
                    "paid_credits_used": 0,
                    "stakes_enabled": False,
                    "stake_units": 0,
                },
                indent=2,
            )
        )
        return
    _validate_sportradar_activation(settings)
    report = run_sportradar_inactive_cycle(
        store=store,
        client=SportradarNFLClient(
            settings.sportradar_nfl_api_key or "",
            base_url=settings.sportradar_nfl_api_url,
        ),
        canonical_events=events,
        season=season,
        season_type=normalized_type,
        week=week,
        as_of=now,
        daily_request_budget=settings.sportradar_nfl_daily_request_budget,
        recovery_reserve=settings.sportradar_nfl_recovery_reserve,
    )
    typer.echo(json.dumps(report, indent=2, default=str))
    if report["status"] != "ok":
        raise typer.Exit(code=1)


@app.command("sportradar-inactives-scheduler")
def sportradar_inactives_scheduler(
    season: int = typer.Option(
        datetime.now(timezone.utc).year,
        min=1999,
        envvar="SPORTRADAR_NFL_SEASON",
    ),
    season_type: str = typer.Option("REG", envvar="SPORTRADAR_NFL_SEASON_TYPE"),
    enabled: bool = typer.Option(
        False,
        "--enabled",
        envvar="SPORTRADAR_NFL_ENABLED",
        help="Required activation switch for the licensed official NFL feed.",
    ),
    poll_seconds: int = typer.Option(
        60,
        min=60,
        envvar="SPORTRADAR_NFL_POLL_SECONDS",
    ),
    lookahead_days: int = typer.Option(
        8,
        min=1,
        max=14,
        envvar="SPORTRADAR_NFL_LOOKAHEAD_DAYS",
    ),
    once: bool = typer.Option(False, "--once", help="Run one scheduler cycle and exit."),
) -> None:
    """Poll durable weekly mappings and one official inactive roster per game."""

    settings = load_settings()
    if not enabled:
        typer.echo(json.dumps(_inactive_scheduler_disabled_payload(), indent=2))
        return
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    _validate_sportradar_activation(settings, enabled=enabled)
    normalized_type = _sportradar_season_type(season_type)
    store = PostgresStore(settings.database_url)
    client = SportradarNFLClient(
        settings.sportradar_nfl_api_key or "",
        base_url=settings.sportradar_nfl_api_url,
    )
    while True:
        now = _utc_now()
        all_events = _load_nfl_season_events(store, season=season)
        nearby = [
            event
            for event in all_events
            if now - timedelta(hours=3)
            <= event["scheduled_start"]
            <= now + timedelta(days=lookahead_days)
        ]
        due_weeks = sorted(
            {
                identity[1]
                for event in nearby
                if (identity := _nflverse_season_week(event.get("provider_event_id"))) is not None
                and identity[0] == season
            }
        )
        reports: list[dict[str, object]] = []
        for current_week in due_weeks:
            weekly_events = [
                event
                for event in all_events
                if _nflverse_season_week(event.get("provider_event_id")) == (season, current_week)
            ]
            reports.append(
                run_sportradar_inactive_cycle(
                    store=store,
                    client=client,
                    canonical_events=weekly_events,
                    season=season,
                    season_type=normalized_type,
                    week=current_week,
                    as_of=now,
                    daily_request_budget=settings.sportradar_nfl_daily_request_budget,
                    recovery_reserve=settings.sportradar_nfl_recovery_reserve,
                )
            )
        provider_requests = sum(int(report["provider_requests_made"]) for report in reports)
        status = (
            "no_events"
            if not reports
            else "error"
            if any(report["status"] == "error" for report in reports)
            else "mapping_blocked"
            if any(report["status"] == "mapping_blocked" for report in reports)
            else "ok"
        )
        typer.echo(
            json.dumps(
                {
                    "schema_version": 1,
                    "scheduler_status": status,
                    "as_of": now.isoformat(),
                    "season": season,
                    "season_type": normalized_type,
                    "weeks_polled": due_weeks,
                    "reports": reports,
                    "provider_requests_made": provider_requests,
                    "licensed_provider_requests_made": provider_requests,
                    "paid_credits_used": 0,
                    "stakes_enabled": False,
                    "stake_units": 0,
                },
                indent=2,
                default=str,
            )
        )
        if once:
            if status not in {"ok", "no_events"}:
                raise typer.Exit(code=1)
            return
        time.sleep(poll_seconds)


@app.command("materialize-nflverse")
def materialize_nflverse(
    schedules_file: Path = typer.Option(..., exists=True, dir_okay=False),
    pbp_file: list[Path] = typer.Option(..., "--pbp-file", exists=True, dir_okay=False),
    duckdb_path: Path = typer.Option(Path("data/nfl/nfl_betting.duckdb")),
) -> None:
    """Build canonical local schedule and play tables from downloaded parquet assets."""
    result = materialize_nflverse_history(
        duckdb_path,
        schedules_file=schedules_file,
        pbp_files=pbp_file,
    )
    typer.echo(json.dumps(materialization_payload(result), indent=2))


@app.command("sync-canonical-identities")
def sync_canonical_identities(
    duckdb_path: Path = typer.Option(
        Path("data/nfl/nfl_betting.duckdb"), exists=True, dir_okay=False
    ),
    players_file: Path | None = typer.Option(None, exists=True, dir_okay=False),
) -> None:
    """Sync local nflverse teams, events, and optional players into canonical Postgres."""

    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    result = sync_nfl_identity_spine(
        PostgresStore(settings.database_url),
        duckdb_path=duckdb_path,
        players_file=players_file,
    )
    typer.echo(json.dumps(result.__dict__, indent=2))


@app.command("odds-credit-estimate")
def odds_credit_estimate(
    event_count: int = typer.Option(..., min=1),
    kickoff_clusters: int | None = typer.Option(
        None,
        min=1,
        help="Distinct kickoff groups; omit for the conservative one-call-per-event ceiling.",
    ),
    player_prop_market: list[str] = typer.Option(
        [],
        "--player-prop-market",
        help="Repeat for each event-level NFL prop market to include.",
    ),
    regions: str = typer.Option("us"),
) -> None:
    """Print the seven-role credit ceiling without credentials or network I/O."""

    estimate = estimate_nfl_snapshot_credits(
        event_count=event_count,
        kickoff_clusters=kickoff_clusters,
        player_prop_markets=tuple(player_prop_market),
        regions=regions,
    )
    payload = estimate.as_dict()
    payload["provider_requests_made"] = 0
    payload["cataloged_base_prop_market_count"] = len(NFL_PLAYER_PROP_MARKETS)
    typer.echo(json.dumps(payload, indent=2))


@app.command("historical-odds-credit-estimate")
def historical_odds_credit_estimate(
    event_count: int = typer.Option(..., min=1),
    kickoff_clusters: int = typer.Option(
        ...,
        min=1,
        help="Distinct kickoff timestamps that require sport-level historical requests.",
    ),
    snapshot_role: list[str] = typer.Option(
        [],
        "--snapshot-role",
        help="Repeat for each fixed cutoff role; defaults to t24 only.",
    ),
    player_prop_market: list[str] = typer.Option(
        [],
        "--player-prop-market",
        help="Repeat for each event-level historical prop market.",
    ),
    regions: str = typer.Option("us"),
) -> None:
    """Print a zero-I/O historical evidence credit ceiling."""

    estimate = estimate_nfl_historical_snapshot_credits(
        event_count=event_count,
        kickoff_clusters=kickoff_clusters,
        player_prop_markets=tuple(player_prop_market),
        snapshot_roles=tuple(snapshot_role or ["t24"]),
        regions=regions,
    )
    payload = estimate.as_dict()
    payload["provider_requests_made"] = 0
    payload["paid_credits_used"] = 0
    payload["cost_contract"] = "10 credits per region per market returned"
    typer.echo(json.dumps(payload, indent=2))


@app.command("build-pregame-feature-fixture")
def build_pregame_feature_fixture(
    fixture_file: Path = typer.Option(..., exists=True, dir_okay=False),
    persist: bool = typer.Option(
        False,
        help="Persist the immutable snapshot to Postgres after fixture-only construction.",
    ),
) -> None:
    """Reproduce a Phase 3 snapshot from an injected fixture with zero provider I/O."""

    payload = json.loads(fixture_file.read_text())
    if not isinstance(payload, dict):
        raise typer.BadParameter("fixture must contain a JSON object")
    required = {
        "event",
        "cutoff_role",
        "baseline_features",
        "baseline_source_cutoff",
        "context_records",
        "market_quotes",
        "prior_schedule_records",
    }
    missing = sorted(required - payload.keys())
    if missing:
        raise typer.BadParameter("fixture missing fields: " + ", ".join(missing))
    try:
        cutoff_role = SnapshotRole(str(payload["cutoff_role"]))
    except ValueError as exc:
        raise typer.BadParameter("fixture cutoff_role is invalid") from exc
    snapshot = build_nfl_pregame_feature_snapshot(
        event=payload["event"],
        cutoff_role=cutoff_role,
        baseline_features=payload["baseline_features"],
        baseline_source_cutoff=payload["baseline_source_cutoff"],
        context_records=payload["context_records"],
        market_quotes=payload["market_quotes"],
        prior_schedule_records=payload["prior_schedule_records"],
        as_of=payload.get("as_of"),
        baseline_feature_version=payload.get("baseline_feature_version", NFL_FEATURE_VERSION),
    )
    inserted = 0
    if persist:
        settings = load_settings()
        if not settings.database_url:
            raise typer.BadParameter("DATABASE_URL is required with --persist")
        inserted = PostgresStore(settings.database_url).insert_sports_feature_snapshot(
            snapshot.as_record()
        )
    typer.echo(
        json.dumps(
            {
                "snapshot": snapshot.as_record(),
                "source_manifest_sha256": snapshot.source_manifest_sha256,
                "feature_sha256": snapshot.feature_sha256,
                "persisted": persist,
                "inserted": inserted,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
            default=str,
        )
    )


@app.command("walk-forward-benchmarks")
def walk_forward_benchmarks(
    input_file: Path = typer.Option(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    test_season: list[int] = typer.Option(
        [],
        "--test-season",
        help="Repeat for each untouched test season; the prior season calibrates.",
    ),
    embargo_days: int = typer.Option(7, min=0),
    simulation_samples: int = typer.Option(1000, min=250),
    tree_max_iter: int = typer.Option(150, min=10),
) -> None:
    """Run offline Phase 4.1 benchmark folds and write sanitized evidence."""

    seasons = tuple(sorted(set(test_season)))
    if not seasons:
        raise typer.BadParameter("at least one --test-season is required")
    frame = load_nfl_walk_forward_frame(input_file)
    config = NFLWalkForwardConfig(
        test_seasons=seasons,
        embargo_days=embargo_days,
        simulation_samples=simulation_samples,
        tree_max_iter=tree_max_iter,
    )
    result = run_nfl_walk_forward_benchmarks(frame, config=config)
    files = save_nfl_walk_forward_artifacts(
        result,
        output_dir,
        source_commit=_git_commit(),
    )
    typer.echo(
        json.dumps(
            {
                "benchmark_version": result.metrics["benchmark_version"],
                "operating_mode": result.metrics["operating_mode"],
                "stake_units": 0,
                "input_sha256": result.input_sha256,
                "split_manifest_sha256": result.split_manifest_sha256,
                "predictions_sha256": result.predictions_sha256,
                "candidate_ranking": result.metrics["candidate_ranking"],
                "gate_results": result.metrics["gate_results"],
                "artifacts": files.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("assemble-phase4-evidence")
def assemble_phase4_evidence(
    schedules_file: Path = typer.Option(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    start_season: int | None = typer.Option(None, min=1999),
    end_season: int | None = typer.Option(None, min=1999),
) -> None:
    """Assemble stored immutable features and nflverse outcomes without provider I/O."""

    if start_season is not None and end_season is not None and start_season > end_season:
        raise typer.BadParameter("--start-season cannot exceed --end-season")
    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    try:
        assembly = collect_nfl_phase4_evidence(
            PostgresStore(settings.database_url),
            schedule_outcomes=load_nflverse_schedule_outcomes(schedules_file),
            start_season=start_season,
            end_season=end_season,
        )
    except NFLPhase4EvidenceError as exc:
        raise typer.BadParameter(str(exc)) from exc
    files = save_nfl_phase4_evidence(
        assembly,
        output_dir,
        source_commit=source_commit,
    )
    typer.echo(
        json.dumps(
            {
                "report": assembly.report,
                "artifacts": files.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("phase4-evidence-status")
def phase4_evidence_status(
    start_season: int | None = typer.Option(None, min=1999),
    end_season: int | None = typer.Option(None, min=1999),
) -> None:
    """Report local Phase 4 evidence availability without network I/O."""

    if start_season is not None and end_season is not None and start_season > end_season:
        raise typer.BadParameter("--start-season cannot exceed --end-season")
    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    rows = PostgresStore(settings.database_url).fetch_nfl_walk_forward_feature_snapshots(
        start_season=start_season,
        end_season=end_season,
    )
    typer.echo(json.dumps(audit_nfl_phase4_evidence_inventory(rows), indent=2))


@app.command("prop-readiness-ledger")
def prop_readiness_ledger(
    as_of: str = typer.Option(..., help="Timezone-aware audit timestamp."),
    output_file: Path = typer.Option(..., dir_okay=False),
    passing_card: Path = typer.Option(
        Path("docs/model-cards/nfl-passing-props-v0.1.0-readiness.json"),
        exists=True,
        dir_okay=False,
    ),
    rushing_card: Path = typer.Option(
        Path("docs/model-cards/nfl-rushing-props-v0.1.0-readiness.json"),
        exists=True,
        dir_okay=False,
    ),
    receiving_card: Path = typer.Option(
        Path("docs/model-cards/nfl-receiving-props-v0.1.0-readiness.json"),
        exists=True,
        dir_okay=False,
    ),
    kicking_card: Path = typer.Option(
        Path("docs/model-cards/nfl-kicking-props-v0.1.0-readiness.json"),
        exists=True,
        dir_okay=False,
    ),
    touchdown_card: Path = typer.Option(
        Path("docs/model-cards/nfl-touchdown-props-v0.1.0-readiness.json"),
        exists=True,
        dir_okay=False,
    ),
    defensive_card: Path = typer.Option(
        Path("docs/model-cards/nfl-defensive-props-v0.1.0-readiness.json"),
        exists=True,
        dir_okay=False,
    ),
) -> None:
    """Build the zero-I/O six-family Phase 6 readiness ledger."""

    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    try:
        cards = load_nfl_prop_family_cards(
            {
                "passing": passing_card,
                "rushing": rushing_card,
                "receiving": receiving_card,
                "kicking": kicking_card,
                "touchdown": touchdown_card,
                "defensive": defensive_card,
            }
        )
        ledger = build_nfl_prop_readiness_ledger(
            cards,
            as_of=_parse_aware_timestamp(as_of, "--as-of"),
            source_commit=source_commit,
        )
        file_sha256 = save_nfl_prop_readiness_ledger(ledger, output_file)
    except NFLPropReadinessContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        json.dumps(
            {
                "readiness_version": ledger["readiness_version"],
                "summary": ledger["summary"],
                "capture_boundary": ledger["capture_boundary"],
                "promotion": ledger["promotion"],
                "ledger_sha256": ledger["ledger_sha256"],
                "output_file": str(output_file),
                "file_sha256": file_sha256,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("prepare-prospective-cohort")
def prepare_prospective_cohort(
    cohort_key: str = typer.Option(...),
    season: int = typer.Option(..., min=1999),
    starts_at: str = typer.Option(..., help="Timezone-aware ISO 8601 cohort start."),
    ends_at: str = typer.Option(..., help="Timezone-aware ISO 8601 cohort end."),
    output_file: Path = typer.Option(..., dir_okay=False),
    phase4_model_card: Path = typer.Option(
        Path("docs/model-cards/nfl-game-distribution-v0.2.0-readiness.json"),
        exists=True,
        dir_okay=False,
    ),
    phase5_opportunity_card: Path = typer.Option(
        Path("docs/model-cards/nfl-player-opportunity-v0.1.0-readiness.json"),
        exists=True,
        dir_okay=False,
    ),
    phase5_coupled_card: Path = typer.Option(
        Path("docs/model-cards/nfl-player-coupled-simulation-v0.1.0-readiness.json"),
        exists=True,
        dir_okay=False,
    ),
    snapshot_role: list[str] = typer.Option([], "--snapshot-role"),
    nflverse_game_id: list[str] = typer.Option(
        [],
        "--nflverse-game-id",
        help="Exact nflverse game ID allowlist; repeat once per game.",
    ),
    include_featured: bool = typer.Option(
        True,
        "--include-featured/--no-featured",
        help="Include the complete h2h/spreads/totals request bundle.",
    ),
    player_prop_market: list[str] = typer.Option([], "--player-prop-market"),
    regions: str = typer.Option("us"),
    bookmaker: list[str] = typer.Option([], "--bookmaker"),
) -> None:
    """Freeze a create-once zero-stake cohort manifest with no provider I/O."""

    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    dependencies = {
        "phase4_model_card": dependency_file_record(phase4_model_card),
        "phase5_opportunity_card": dependency_file_record(phase5_opportunity_card),
        "phase5_coupled_card": dependency_file_record(phase5_coupled_card),
    }
    try:
        manifest = build_nfl_prospective_cohort_manifest(
            cohort_key=cohort_key,
            season=season,
            starts_at=starts_at,
            ends_at=ends_at,
            dependencies=dependencies,
            source_commit=source_commit,
            nflverse_game_ids=tuple(nflverse_game_id),
            snapshot_roles=tuple(
                snapshot_role or [role.value for role in SnapshotRole]
            ),
            featured_markets=NFL_FEATURED_MARKETS if include_featured else (),
            player_prop_markets=tuple(player_prop_market),
            regions=regions,
            bookmakers=tuple(bookmaker),
        )
        file_sha256 = save_nfl_prospective_cohort_manifest(manifest, output_file)
    except NFLProspectiveContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        json.dumps(
            {
                "manifest": manifest,
                "output_file": str(output_file),
                "file_sha256": file_sha256,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("register-prospective-cohort")
def register_prospective_cohort(
    manifest_file: Path = typer.Option(..., exists=True, dir_okay=False),
) -> None:
    """Register an immutable cohort without authorizing or contacting a provider."""

    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    try:
        manifest = load_nfl_prospective_cohort_manifest(manifest_file)
    except NFLProspectiveContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    inserted = PostgresStore(settings.database_url).insert_nfl_prospective_cohort(manifest)
    typer.echo(
        json.dumps(
            {
                "cohort_key": manifest["cohort_key"],
                "manifest_sha256": manifest["manifest_sha256"],
                "inserted": inserted,
                "provider_authorized": False,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
                "stakes_enabled": False,
                "stake_units": 0,
            },
            indent=2,
        )
    )


@app.command("paper-shadow-predictions")
def paper_shadow_predictions(
    manifest_file: Path = typer.Option(..., exists=True, dir_okay=False),
    nflverse_game_id: str = typer.Option(...),
    snapshot_role: str = typer.Option("t90"),
    policy_file: Path = typer.Option(
        Path("docs/model-policies/nfl-paper-moneyline-v0.1.0.json"),
        exists=True,
        dir_okay=False,
    ),
    model_artifact: Path | None = typer.Option(None, dir_okay=False),
    observed_at: str | None = typer.Option(
        None,
        help="Dry-run execution time; --write always uses the system clock.",
    ),
    write: bool = typer.Option(False, "--write"),
) -> None:
    """Build one provider-free, research-only NFL moneyline prediction batch."""

    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    if write and observed_at is not None:
        raise typer.BadParameter("--observed-at is dry-run only; --write uses the system clock")
    try:
        manifest = load_nfl_prospective_cohort_manifest(manifest_file)
        policy = load_nfl_paper_prediction_policy(policy_file)
        if nflverse_game_id not in manifest["nflverse_game_ids"]:
            raise NFLPaperPredictionContractError(
                "requested game is outside the frozen exact-game cohort"
            )
        store = PostgresStore(settings.database_url)
        events = store.fetch_canonical_sports_events(
            sport_key="nfl",
            start_at=datetime.fromisoformat(str(manifest["starts_at"])),
            end_at=datetime.fromisoformat(str(manifest["ends_at"])),
        )
        matches = [
            event
            for event in events
            if event.get("provider") == "nflverse"
            and event.get("provider_event_id") == nflverse_game_id
        ]
        if len(matches) != 1:
            raise NFLPaperPredictionContractError(
                "requested game must resolve to exactly one canonical NFL event"
            )
        event = matches[0]
        cutoff = nfl_paper_prediction_cutoff(
            kickoff=event["scheduled_start"],
            snapshot_role=snapshot_role,
        )
        feature_snapshot = store.fetch_sports_feature_snapshot(
            canonical_event_id=str(event["id"]),
            feature_version=policy.snapshot_feature_version,
            cutoff_role=snapshot_role,
            as_of=cutoff,
        )
        artifact_load = load_trusted_nfl_paper_artifact(
            model_artifact,
            policy=policy,
        )
        batch = build_nfl_paper_prediction_batch(
            cohort_manifest=manifest,
            policy=policy,
            event=event,
            snapshot_role=snapshot_role,
            feature_snapshot=feature_snapshot,
            artifact_load=artifact_load,
            observed_at=_parse_aware_timestamp(observed_at, "--observed-at")
            if observed_at
            else _utc_now(),
        )
        inserted_run = 0
        inserted_predictions = 0
        if write:
            inserted_run = store.insert_nfl_paper_run(batch.run)
            inserted_predictions = store.insert_nfl_paper_predictions(batch.predictions)
    except (NFLPaperPredictionContractError, NFLProspectiveContractError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        json.dumps(
            {
                "mode": "write" if write else "dry_run",
                "summary": batch.summary,
                "run": batch.run,
                "predictions": list(batch.predictions),
                "writes": {
                    "runs_inserted": inserted_run,
                    "predictions_inserted": inserted_predictions,
                },
                "provider_requests_made": 0,
                "paid_credits_used": 0,
                "authenticated_api_used": False,
                "cash_stakes_enabled": False,
                "order_submission_enabled": False,
            },
            indent=2,
            default=str,
        )
    )


@app.command("paper-card")
def paper_card(
    run_key: str = typer.Option(...),
    policy_file: Path = typer.Option(
        Path("docs/model-policies/nfl-paper-moneyline-v0.1.0.json"),
        exists=True,
        dir_okay=False,
    ),
    evaluated_at: str | None = typer.Option(
        None,
        help="Dry-run clock; --write always uses the system clock.",
    ),
    write: bool = typer.Option(False, "--write"),
) -> None:
    """Build an idempotent zero-dollar card from stored predictions and quotes."""

    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    if write and evaluated_at is not None:
        raise typer.BadParameter("--evaluated-at is dry-run only; --write uses the system clock")
    try:
        policy = load_nfl_paper_card_policy(policy_file)
        store = PostgresStore(settings.database_url)
        payload = _stored_nfl_paper_card(
            store=store,
            run_key=run_key,
            policy=policy,
            evaluated_at=(
                _parse_aware_timestamp(evaluated_at, "--evaluated-at")
                if evaluated_at
                else _utc_now()
            ),
            write=write,
        )
    except (NFLPaperCardContractError, NFLPaperPredictionContractError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        json.dumps(
            {
                "mode": "write" if write else "dry_run",
                **payload,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
                "authenticated_api_used": False,
                "cash_stakes_enabled": False,
                "order_submission_enabled": False,
            },
            indent=2,
            default=str,
        )
    )


@app.command("paper-card-cycle")
def paper_card_cycle(
    cohort_key: str = typer.Option(...),
    policy_file: Path = typer.Option(
        Path("docs/model-policies/nfl-paper-moneyline-v0.1.0.json"),
        exists=True,
        dir_okay=False,
    ),
    as_of: str | None = typer.Option(
        None,
        help="Dry-run clock; --execute always uses the system clock.",
    ),
    execute: bool = typer.Option(False, "--execute"),
) -> None:
    """Process every due stored T-90 run in one prospective cohort."""

    if execute and as_of is not None:
        raise typer.BadParameter("--as-of is dry-run only; --execute uses the system clock")
    try:
        payload = _nfl_paper_card_cycle_payload(
            cohort_key=cohort_key,
            policy_file=policy_file,
            as_of=_parse_aware_timestamp(as_of, "--as-of") if as_of else _utc_now(),
            write=execute,
        )
    except (NFLPaperCardContractError, NFLPaperPredictionContractError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(payload, indent=2, default=str))


@app.command("paper-card-scheduler")
def paper_card_scheduler(
    cohort_key: str = typer.Option(..., envvar="NFL_PAPER_CARD_COHORT_KEY"),
    policy_file: Path = typer.Option(
        Path("docs/model-policies/nfl-paper-moneyline-v0.1.0.json"),
        exists=True,
        dir_okay=False,
    ),
    enabled: bool = typer.Option(
        False,
        "--enabled",
        envvar="NFL_PAPER_CARD_ENABLED",
    ),
    poll_seconds: int = typer.Option(
        30,
        min=15,
        envvar="NFL_PAPER_CARD_POLL_SECONDS",
    ),
    once: bool = typer.Option(False, "--once"),
) -> None:
    """Poll stored paper runs and append each terminal card at most once."""

    if not enabled:
        typer.echo(
            json.dumps(
                {
                    "status": "disabled",
                    "provider_requests_made": 0,
                    "paid_credits_used": 0,
                    "cash_stakes_enabled": False,
                    "order_submission_enabled": False,
                },
                indent=2,
            )
        )
        return
    while True:
        try:
            payload = _nfl_paper_card_cycle_payload(
                cohort_key=cohort_key,
                policy_file=policy_file,
                as_of=_utc_now(),
                write=True,
            )
        except (NFLPaperCardContractError, NFLPaperPredictionContractError) as exc:
            payload = {
                "status": "cycle_error",
                "cohort_key": cohort_key,
                "reason": str(exc),
                "provider_requests_made": 0,
                "paid_credits_used": 0,
                "cash_stakes_enabled": False,
                "order_submission_enabled": False,
            }
        typer.echo(json.dumps(payload, indent=2, default=str))
        if once:
            return
        time.sleep(poll_seconds)


@app.command("paper-settlement")
def paper_settlement(
    run_key: str = typer.Option(...),
    refresh_report: list[Path] = typer.Option(
        ...,
        "--refresh-report",
        exists=True,
        dir_okay=False,
        help="Immutable NFLVerse refresh report; repeat for correction versions.",
    ),
    policy_file: Path = typer.Option(
        Path("docs/model-policies/nfl-paper-settlement-v0.1.0.json"),
        exists=True,
        dir_okay=False,
    ),
    settled_at: str | None = typer.Option(
        None,
        help="Dry-run clock; --write always uses the system clock.",
    ),
    write: bool = typer.Option(False, "--write"),
) -> None:
    """Grade one stored moneyline run from hash-bound public NFL evidence."""

    if write and settled_at is not None:
        raise typer.BadParameter("--settled-at is dry-run only; --write uses the system clock")
    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    try:
        policy = load_nfl_paper_settlement_policy(policy_file)
        settlement_clock = (
            _parse_aware_timestamp(settled_at, "--settled-at")
            if settled_at
            else _utc_now()
        )
        outcomes = latest_nflverse_moneyline_outcomes(
            outcome
            for outcome in load_nflverse_moneyline_outcomes(
                refresh_report, policy=policy
            )
            if outcome.observed_at <= settlement_clock
        )
        store = PostgresStore(settings.database_url)
        payload = _stored_nfl_paper_settlement(
            store=store,
            run_key=run_key,
            outcomes=outcomes,
            policy=policy,
            settled_at=settlement_clock,
            write=write,
        )
    except NFLPaperSettlementContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        json.dumps(
            {
                "mode": "write" if write else "dry_run",
                **payload,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
                "authenticated_api_used": False,
                "cash_stakes_enabled": False,
                "order_submission_enabled": False,
            },
            indent=2,
            default=str,
        )
    )


@app.command("paper-settlement-cycle")
def paper_settlement_cycle(
    cohort_key: str = typer.Option(...),
    refresh_report: list[Path] = typer.Option(
        ...,
        "--refresh-report",
        exists=True,
        dir_okay=False,
    ),
    policy_file: Path = typer.Option(
        Path("docs/model-policies/nfl-paper-settlement-v0.1.0.json"),
        exists=True,
        dir_okay=False,
    ),
    as_of: str | None = typer.Option(
        None,
        help="Dry-run clock; --execute always uses the system clock.",
    ),
    execute: bool = typer.Option(False, "--execute"),
) -> None:
    """Settle every completed stored run in a cohort without provider I/O."""

    if execute and as_of is not None:
        raise typer.BadParameter("--as-of is dry-run only; --execute uses the system clock")
    try:
        payload = _nfl_paper_settlement_cycle_payload(
            cohort_key=cohort_key,
            report_paths=refresh_report,
            policy_file=policy_file,
            as_of=_parse_aware_timestamp(as_of, "--as-of") if as_of else _utc_now(),
            write=execute,
        )
    except NFLPaperSettlementContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(payload, indent=2, default=str))


@app.command("paper-settlement-scheduler")
def paper_settlement_scheduler(
    cohort_key: str = typer.Option(..., envvar="NFL_PAPER_SETTLEMENT_COHORT_KEY"),
    nflverse_output_dir: Path = typer.Option(
        Path("data/nflverse"),
        envvar="NFLVERSE_REFRESH_OUTPUT_DIR",
        file_okay=False,
    ),
    policy_file: Path = typer.Option(
        Path("docs/model-policies/nfl-paper-settlement-v0.1.0.json"),
        exists=True,
        dir_okay=False,
    ),
    enabled: bool = typer.Option(
        False,
        "--enabled",
        envvar="NFL_PAPER_SETTLEMENT_ENABLED",
    ),
    poll_seconds: int = typer.Option(
        300,
        min=60,
        envvar="NFL_PAPER_SETTLEMENT_POLL_SECONDS",
    ),
    once: bool = typer.Option(False, "--once"),
) -> None:
    """Poll immutable NFLVerse reports and append settlements or corrections."""

    if not enabled:
        typer.echo(
            json.dumps(
                {
                    "status": "disabled",
                    "provider_requests_made": 0,
                    "paid_credits_used": 0,
                    "cash_stakes_enabled": False,
                    "order_submission_enabled": False,
                },
                indent=2,
            )
        )
        return
    while True:
        reports = _nflverse_refresh_report_paths(nflverse_output_dir)
        try:
            payload = _nfl_paper_settlement_cycle_payload(
                cohort_key=cohort_key,
                report_paths=reports,
                policy_file=policy_file,
                as_of=_utc_now(),
                write=True,
            )
        except NFLPaperSettlementContractError as exc:
            payload = {
                "status": "cycle_error",
                "cohort_key": cohort_key,
                "reason": str(exc),
                "refresh_reports_seen": len(reports),
                "provider_requests_made": 0,
                "paid_credits_used": 0,
                "cash_stakes_enabled": False,
                "order_submission_enabled": False,
            }
        typer.echo(json.dumps(payload, indent=2, default=str))
        if once:
            return
        time.sleep(poll_seconds)


@app.command("paper-evaluation")
def paper_evaluation(
    cohort_key: str = typer.Option(...),
    policy_file: Path = typer.Option(
        Path("docs/model-policies/nfl-paper-settlement-v0.1.0.json"),
        exists=True,
        dir_okay=False,
    ),
    output_file: Path | None = typer.Option(None, dir_okay=False),
    evaluated_at: str | None = typer.Option(None),
) -> None:
    """Report prospective scoring, CLV, availability, returns, and drawdown."""

    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    try:
        policy = load_nfl_paper_settlement_policy(policy_file)
        store = PostgresStore(settings.database_url)
        runs = store.fetch_nfl_paper_runs(cohort_key=cohort_key, limit=500)
        decisions: list[dict[str, object]] = []
        settlements: list[dict[str, object]] = []
        for run in runs:
            run_key = str(run["run_key"])
            decisions.extend(store.fetch_nfl_paper_decisions(run_key=run_key))
            settlements.extend(
                store.fetch_nfl_paper_settlements(
                    run_key=run_key,
                    latest_only=False,
                    limit=500,
                )
            )
        report = evaluate_nfl_paper_settlements(
            decisions=decisions,
            settlements=settlements,
            policy=policy,
            evaluated_at=(
                _parse_aware_timestamp(evaluated_at, "--evaluated-at")
                if evaluated_at
                else _utc_now()
            ),
            cohort_key=cohort_key,
        )
        file_sha256 = (
            save_nfl_paper_evaluation_report(report, output_file)
            if output_file is not None
            else None
        )
    except NFLPaperSettlementContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        json.dumps(
            {
                "report": report,
                "output_file": str(output_file) if output_file else None,
                "file_sha256": file_sha256,
            },
            indent=2,
            default=str,
        )
    )


@app.command("register-prospective-authorization")
def register_prospective_authorization(
    manifest_file: Path = typer.Option(..., exists=True, dir_okay=False),
    hard_credit_budget: int = typer.Option(..., min=1),
    approved_at: str = typer.Option(..., help="Timezone-aware ISO 8601 approval timestamp."),
    approved_by: str = typer.Option(...),
    approval_reference: str = typer.Option(...),
    valid_until: str = typer.Option(..., help="Timezone-aware ISO 8601 authorization expiry."),
) -> None:
    """Persist a bounded human approval without contacting the odds provider."""

    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    try:
        manifest = load_nfl_prospective_cohort_manifest(manifest_file)
        authorization = build_nfl_prospective_credit_authorization(
            manifest,
            hard_credit_budget=hard_credit_budget,
            approved_at=_parse_aware_timestamp(approved_at, "--approved-at"),
            approved_by=approved_by,
            approval_reference=approval_reference,
            valid_until=_parse_aware_timestamp(valid_until, "--valid-until"),
        )
        inserted = PostgresStore(
            settings.database_url
        ).insert_nfl_prospective_credit_authorization(authorization.as_record())
    except NFLProspectiveContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        json.dumps(
            {
                "cohort_key": authorization.cohort_key,
                "cohort_manifest_sha256": authorization.cohort_manifest_sha256,
                "authorization_sha256": authorization.authorization_sha256,
                "hard_credit_budget": authorization.hard_credit_budget,
                "approved_at": authorization.approved_at,
                "approved_by": authorization.approved_by,
                "approval_reference": authorization.approval_reference,
                "valid_until": authorization.valid_until,
                "inserted": inserted,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
                "stakes_enabled": False,
                "stake_units": 0,
            },
            indent=2,
            default=str,
        )
    )


@app.command("prospective-capture-plan")
def prospective_capture_plan(
    manifest_file: Path = typer.Option(..., exists=True, dir_okay=False),
    as_of: str = typer.Option(..., help="Timezone-aware ISO 8601 planning timestamp."),
) -> None:
    """Plan fixed-cutoff requests and report local coverage with zero provider I/O."""

    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    try:
        manifest = load_nfl_prospective_cohort_manifest(manifest_file)
        store = PostgresStore(settings.database_url)
        plan = _load_prospective_capture_plan(store, manifest)
        results = store.fetch_nfl_prospective_capture_results(
            cohort_key=str(manifest["cohort_key"])
        )
        operations = summarize_nfl_prospective_operations(plan, results, as_of=as_of)
    except NFLProspectiveContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        json.dumps(
            {
                "cohort_key": manifest["cohort_key"],
                "plan": plan.as_dict(),
                "operations": operations,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
            default=str,
        )
    )


@app.command("run-prospective-capture-cycle")
def run_prospective_capture_cycle(
    manifest_file: Path = typer.Option(..., exists=True, dir_okay=False),
    as_of: str | None = typer.Option(
        None,
        help="Timezone-aware ISO 8601 clock override. Defaults to current UTC time.",
    ),
    execute: bool = typer.Option(
        False,
        "--execute",
        help="Execute due requests. The default is a provider-free dry run.",
    ),
) -> None:
    """Run one at-most-once prospective capture cycle through both credit gates."""

    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    now = (
        _parse_aware_timestamp(as_of, "--as-of")
        if as_of is not None
        else _utc_now()
    )
    try:
        manifest = load_nfl_prospective_cohort_manifest(manifest_file)
        store = PostgresStore(settings.database_url)
        plan = _load_prospective_capture_plan(store, manifest)
        prior_results = store.fetch_nfl_prospective_capture_results(
            cohort_key=str(manifest["cohort_key"])
        )
        completed_keys = {str(row["request_key"]) for row in prior_results}
        due = due_nfl_prospective_requests(
            plan,
            as_of=now,
            completed_request_keys=completed_keys,
        )
    except NFLProspectiveContractError as exc:
        raise typer.BadParameter(str(exc)) from exc

    if not execute:
        typer.echo(
            json.dumps(
                {
                    "cohort_key": manifest["cohort_key"],
                    "as_of": now,
                    "mode": "dry_run",
                    "due_requests": [request.as_dict() for request in due],
                    "due_credit_ceiling": sum(request.expected_credits for request in due),
                    "provider_requests_made": 0,
                    "paid_credits_used": 0,
                    "stakes_enabled": False,
                    "stake_units": 0,
                },
                indent=2,
                default=str,
            )
        )
        return

    if not due:
        typer.echo(
            json.dumps(
                {
                    "cohort_key": manifest["cohort_key"],
                    "as_of": now,
                    "mode": "execute",
                    "status": "no_due_requests",
                    "provider_requests_made": 0,
                    "paid_credits_used": 0,
                    "stakes_enabled": False,
                    "stake_units": 0,
                },
                indent=2,
                default=str,
            )
        )
        return
    if not settings.the_odds_api_key:
        raise typer.BadParameter("THE_ODDS_API_KEY is required for --execute")
    authorization_record = store.fetch_nfl_prospective_credit_authorization(
        cohort_key=str(manifest["cohort_key"])
    )
    if authorization_record is None:
        raise typer.BadParameter(
            "a registered prospective credit authorization is required for --execute"
        )
    try:
        authorization = nfl_prospective_credit_authorization_from_record(
            authorization_record
        )
    except NFLProspectiveContractError as exc:
        raise typer.BadParameter(str(exc)) from exc

    client = TheOddsAPIClient(settings.the_odds_api_key)
    policy = quota_policy_from_settings(settings)
    captures = []
    blocked_reason: str | None = None
    provider_error: str | None = None
    for request in due:
        try:
            captures.append(
                execute_nfl_prospective_capture(
                    request,
                    store=store,
                    client=client,
                    quota_policy=policy,
                    authorization=authorization,
                    as_of=now,
                )
            )
        except NFLProspectiveCaptureBlocked as exc:
            blocked_reason = str(exc)
            break
        except TheOddsAPIRequestError as exc:
            provider_error = str(exc)
            break

    final_results = store.fetch_nfl_prospective_capture_results(
        cohort_key=str(manifest["cohort_key"])
    )
    new_results = [
        row for row in final_results if str(row["request_key"]) not in completed_keys
    ]
    payload = {
        "cohort_key": manifest["cohort_key"],
        "as_of": now,
        "mode": "execute",
        "status": "blocked" if blocked_reason else "provider_error" if provider_error else "ok",
        "due_request_count": len(due),
        "capture_results": new_results,
        "blocked_reason": blocked_reason,
        "provider_error": provider_error,
        "provider_requests_made": sum(
            1 for row in new_results if int(row.get("actual_credits") or 0) > 0
        ),
        "paid_credits_used": sum(int(row.get("actual_credits") or 0) for row in new_results),
        "stakes_enabled": False,
        "stake_units": 0,
    }
    typer.echo(json.dumps(payload, indent=2, default=str))
    if blocked_reason or provider_error:
        raise typer.Exit(code=1)


@app.command("prospective-prop-collection-audit")
def prospective_prop_collection_audit(
    manifest_file: Path = typer.Option(..., exists=True, dir_okay=False),
    as_of: str | None = typer.Option(
        None,
        help="Timezone-aware ISO 8601 audit clock. Defaults to current UTC time.",
    ),
    output_file: Path | None = typer.Option(None, dir_okay=False),
    minimum_identified_players_per_market: int = typer.Option(
        2,
        min=1,
        help="Minimum canonical players required separately in every market.",
    ),
) -> None:
    """Audit stored prop quotes and player identities without provider I/O."""

    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    now = (
        _parse_aware_timestamp(as_of, "--as-of")
        if as_of is not None
        else _utc_now()
    )
    try:
        manifest = load_nfl_prospective_cohort_manifest(manifest_file)
        store = PostgresStore(settings.database_url)
        plan = _load_prospective_capture_plan(store, manifest)
        results = store.fetch_nfl_prospective_capture_results(
            cohort_key=str(manifest["cohort_key"])
        )
        quotes = store.fetch_nfl_prospective_capture_quotes(
            cohort_key=str(manifest["cohort_key"])
        )
        audit = audit_nfl_prospective_prop_collection(
            manifest,
            plan,
            results,
            quotes,
            as_of=now,
            minimum_identified_players_per_market=(
                minimum_identified_players_per_market
            ),
        )
        file_sha256 = (
            save_nfl_prospective_prop_audit(audit, output_file)
            if output_file is not None
            else None
        )
    except NFLProspectiveContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        json.dumps(
            {
                **audit,
                "output_file": str(output_file) if output_file is not None else None,
                "file_sha256": file_sha256,
                "network_request_made": False,
            },
            indent=2,
        )
    )


def _prospective_scheduler_manifest_files(
    primary_manifest_file: Path,
    *,
    additional_manifest_files: str | None,
) -> tuple[Path, ...]:
    paths = [primary_manifest_file]
    if additional_manifest_files:
        paths.extend(
            Path(value.strip())
            for value in additional_manifest_files.split(",")
            if value.strip()
        )
    if len(paths) > 8:
        raise NFLProspectiveContractError(
            "prospective scheduler supports at most eight exact manifests"
        )

    resolved_paths: list[Path] = []
    manifests: list[dict[str, object]] = []
    seen_paths: set[Path] = set()
    seen_cohorts: set[str] = set()
    for path in paths:
        if not path.is_file():
            raise NFLProspectiveContractError(
                f"prospective scheduler manifest does not exist: {path}"
            )
        resolved = path.resolve()
        if resolved in seen_paths:
            raise NFLProspectiveContractError(
                "prospective scheduler manifest paths must be unique"
            )
        manifest = load_nfl_prospective_cohort_manifest(resolved)
        cohort_key = str(manifest["cohort_key"])
        if cohort_key in seen_cohorts:
            raise NFLProspectiveContractError(
                "prospective scheduler cohort keys must be unique"
            )
        seen_paths.add(resolved)
        seen_cohorts.add(cohort_key)
        resolved_paths.append(resolved)
        manifests.append(manifest)

    for index, left in enumerate(manifests):
        for right in manifests[index + 1 :]:
            same_game = set(left.get("nflverse_game_ids") or ()) & set(
                right.get("nflverse_game_ids") or ()
            )
            same_role = set(left["snapshot_roles"]) & set(right["snapshot_roles"])
            left_markets = set(left["featured_markets"]) | set(
                left["player_prop_markets"]
            )
            right_markets = set(right["featured_markets"]) | set(
                right["player_prop_markets"]
            )
            same_market = left_markets & right_markets
            if same_game and same_role and same_market:
                raise NFLProspectiveContractError(
                    "scheduler scopes overlap on game, role, and market"
                )
    return tuple(resolved_paths)


@app.command("prospective-capture-scheduler")
def prospective_capture_scheduler(
    manifest_file: Path = typer.Option(..., dir_okay=False),
    additional_manifest_files: str | None = typer.Option(
        None,
        "--additional-manifest-files",
        envvar="NFL_PROSPECTIVE_ADDITIONAL_MANIFEST_FILES",
        help="Comma-separated additional exact cohort manifests.",
    ),
    enabled: bool = typer.Option(
        False,
        "--enabled",
        envvar="NFL_PROSPECTIVE_CAPTURE_ENABLED",
        help="Required activation switch; disabled by default.",
    ),
    poll_seconds: int = typer.Option(
        30,
        min=15,
        envvar="NFL_PROSPECTIVE_POLL_SECONDS",
    ),
    once: bool = typer.Option(False, "--once", help="Run one cycle and exit."),
) -> None:
    """Poll the immutable plan while leaving all authorization gates authoritative."""

    if not enabled:
        typer.echo(
            json.dumps(
                {
                    "status": "disabled",
                    "provider_requests_made": 0,
                    "paid_credits_used": 0,
                    "stakes_enabled": False,
                    "stake_units": 0,
                },
                indent=2,
            )
        )
        return
    try:
        manifest_files = _prospective_scheduler_manifest_files(
            manifest_file,
            additional_manifest_files=additional_manifest_files,
        )
    except NFLProspectiveContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    while True:
        for scheduled_manifest_file in manifest_files:
            try:
                run_prospective_capture_cycle(
                    manifest_file=scheduled_manifest_file,
                    as_of=None,
                    execute=True,
                )
            except typer.BadParameter as exc:
                # A blocked cohort cannot suppress a later independent cohort. Every
                # request still passes its immutable authorization and shared quota gate.
                typer.echo(
                    json.dumps(
                        {
                            "scheduler_status": "cohort_cycle_blocked",
                            "manifest_file": str(scheduled_manifest_file),
                            "reason": str(exc),
                            "provider_requests_made": 0,
                            "paid_credits_used": 0,
                            "stakes_enabled": False,
                            "stake_units": 0,
                        },
                        indent=2,
                    )
                )
            except typer.Exit:
                # The cycle already emitted its sanitized terminal result and usage.
                pass
        if once:
            return
        time.sleep(poll_seconds)


@app.command("polymarket-nfl-cycle")
def polymarket_nfl_cycle(
    manifest_file: Path = typer.Option(..., exists=True, dir_okay=False),
    additional_manifest_files: str | None = typer.Option(
        None,
        "--additional-manifest-files",
        envvar="NFL_POLYMARKET_ADDITIONAL_MANIFEST_FILES",
        help="Comma-separated additional exact prospective cohort manifests.",
    ),
    as_of: str | None = typer.Option(
        None,
        help="Timezone-aware ISO 8601 clock override. Defaults to current UTC time.",
    ),
    execute: bool = typer.Option(
        False,
        "--execute",
        help="Claim due jobs and persist public Polymarket snapshots.",
    ),
) -> None:
    """Plan or execute one at-most-once public Polymarket cutoff cycle."""

    try:
        manifest_files = _prospective_scheduler_manifest_files(
            manifest_file,
            additional_manifest_files=additional_manifest_files,
        )
        payload = _run_polymarket_nfl_cycle(
            manifest_files,
            as_of=(
                _parse_aware_timestamp(as_of, "--as-of")
                if as_of is not None
                else _utc_now()
            ),
            execute=execute,
        )
    except (NFLProspectiveContractError, NFLPolymarketContractError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(payload, indent=2, default=str))


@app.command("polymarket-nfl-scheduler")
def polymarket_nfl_scheduler(
    manifest_file: Path = typer.Option(..., dir_okay=False),
    additional_manifest_files: str | None = typer.Option(
        None,
        "--additional-manifest-files",
        envvar="NFL_POLYMARKET_ADDITIONAL_MANIFEST_FILES",
        help="Comma-separated additional exact prospective cohort manifests.",
    ),
    enabled: bool = typer.Option(
        False,
        "--enabled",
        envvar="NFL_POLYMARKET_CAPTURE_ENABLED",
        help="Required activation switch; disabled by default.",
    ),
    poll_seconds: int = typer.Option(
        30,
        min=15,
        envvar="NFL_POLYMARKET_POLL_SECONDS",
    ),
    once: bool = typer.Option(False, "--once", help="Run one scheduler cycle and exit."),
) -> None:
    """Poll exact cohort cutoffs for free, public, durable main-market snapshots."""

    if not enabled:
        typer.echo(
            json.dumps(
                {
                    "status": "disabled",
                    "provider_requests_made": 0,
                    "paid_credits_used": 0,
                    "authenticated_api_used": False,
                    "order_submission_enabled": False,
                },
                indent=2,
            )
        )
        return
    try:
        manifest_files = _prospective_scheduler_manifest_files(
            manifest_file,
            additional_manifest_files=additional_manifest_files,
        )
    except NFLProspectiveContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    while True:
        try:
            payload = _run_polymarket_nfl_cycle(
                manifest_files,
                as_of=_utc_now(),
                execute=True,
            )
        except (NFLProspectiveContractError, NFLPolymarketContractError) as exc:
            payload = {
                "status": "cycle_blocked",
                "reason": str(exc),
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            }
        typer.echo(json.dumps(payload, indent=2, default=str))
        if once:
            return
        time.sleep(poll_seconds)


@app.command("model-card-review")
def model_card_review(
    artifact_dir: Path = typer.Option(..., exists=True, file_okay=False),
    output_file: Path = typer.Option(..., dir_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help="synthetic_fixture or real_timestamp_matched; never inferred automatically.",
    ),
    selected_benchmark: str = typer.Option("phase3_context_blend"),
    reviewer: str = typer.Option("automated-artifact-review"),
    reviewed_at: str = typer.Option(..., help="Timezone-aware ISO 8601 review timestamp."),
    expected_source_commit: str | None = typer.Option(None),
) -> None:
    """Verify Phase 4 evidence and write a fail-closed zero-stake model card."""

    if evidence_kind not in NFL_MODEL_CARD_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: " + ", ".join(NFL_MODEL_CARD_EVIDENCE_KINDS)
        )
    try:
        parsed_reviewed_at = datetime.fromisoformat(reviewed_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise typer.BadParameter("--reviewed-at must be an ISO 8601 timestamp") from exc
    if parsed_reviewed_at.tzinfo is None or parsed_reviewed_at.utcoffset() is None:
        raise typer.BadParameter("--reviewed-at must include a timezone")
    review = review_nfl_walk_forward_artifacts(
        artifact_dir,
        evidence_kind=evidence_kind,
        selected_benchmark=selected_benchmark,
        reviewer=reviewer,
        reviewed_at=parsed_reviewed_at,
        expected_source_commit=expected_source_commit,
    )
    saved = save_nfl_model_card(review, output_file)
    typer.echo(
        json.dumps(
            {
                "model_card": saved.__dict__,
                "evidence_kind": evidence_kind,
                "selected_benchmark": selected_benchmark,
                "phase5_game_environment_dependency": review.card[
                    "phase5_game_environment_dependency"
                ],
                "promotion": review.card["promotion"],
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("opportunity-benchmarks")
def opportunity_benchmarks(
    schedules_file: Path = typer.Option(..., exists=True, dir_okay=False),
    weekly_rosters_file: list[Path] = typer.Option(
        ..., "--weekly-rosters-file", exists=True, dir_okay=False
    ),
    players_file: Path = typer.Option(..., exists=True, dir_okay=False),
    player_stats_file: list[Path] = typer.Option(
        ..., "--player-stats-file", exists=True, dir_okay=False
    ),
    snap_counts_file: list[Path] = typer.Option(
        ..., "--snap-counts-file", exists=True, dir_okay=False
    ),
    kicking_stats_file: list[Path] = typer.Option(
        ..., "--kicking-stats-file", exists=True, dir_okay=False
    ),
    output_dir: Path = typer.Option(..., file_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help="synthetic_fixture or real_nflverse; never inferred automatically.",
    ),
    test_season: list[int] = typer.Option(
        [], "--test-season", help="Repeat for each untouched season holdout."
    ),
    minimum_train_player_rows: int = typer.Option(500, min=1),
    minimum_train_position_rows: int = typer.Option(50, min=1),
    minimum_train_team_rows: int = typer.Option(16, min=1),
    minimum_test_target_rows: int = typer.Option(25, min=1),
) -> None:
    """Build and evaluate Phase 5.1 opportunity distributions using local files only."""

    seasons = tuple(sorted(set(test_season)))
    if not seasons:
        raise typer.BadParameter("at least one --test-season is required")
    if evidence_kind not in NFL_OPPORTUNITY_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: " + ", ".join(NFL_OPPORTUNITY_EVIDENCE_KINDS)
        )
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    labels = build_nfl_opportunity_labels(
        _load_local_frame(schedules_file),
        _load_local_frames(weekly_rosters_file, "weekly rosters"),
        _load_local_frame(players_file),
        _load_local_frames(player_stats_file, "player stats"),
        _load_local_frames(snap_counts_file, "snap counts"),
        kicking_stats=_load_local_frames(kicking_stats_file, "kicking stats"),
    )
    config = NFLOpportunityConfig(
        test_seasons=seasons,
        minimum_train_player_rows=minimum_train_player_rows,
        minimum_train_position_rows=minimum_train_position_rows,
        minimum_train_team_rows=minimum_train_team_rows,
        minimum_test_target_rows=minimum_test_target_rows,
    )
    evaluation = run_nfl_opportunity_evaluation(
        labels,
        config=config,
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )
    artifacts = save_nfl_opportunity_artifacts(evaluation, output_dir)
    typer.echo(
        json.dumps(
            {
                "label_version": evaluation.metrics["label_version"],
                "model_version": evaluation.metrics["model_version"],
                "evidence_kind": evidence_kind,
                "operating_mode": evaluation.metrics["operating_mode"],
                "stake_units": 0,
                "coverage": evaluation.metrics["coverage"],
                "gate_results": evaluation.metrics["gate_results"],
                "phase5_2_dependency": evaluation.metrics["phase5_2_dependency"],
                "promotion": evaluation.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("coupled-player-simulation")
def coupled_player_simulation(
    player_opportunity_predictions_file: Path = typer.Option(
        ..., exists=True, dir_okay=False
    ),
    team_volume_predictions_file: Path = typer.Option(..., exists=True, dir_okay=False),
    player_stats_file: list[Path] = typer.Option(
        ..., "--player-stats-file", exists=True, dir_okay=False
    ),
    kicking_stats_file: list[Path] = typer.Option(
        ..., "--kicking-stats-file", exists=True, dir_okay=False
    ),
    game_environment_draws_file: Path = typer.Option(..., exists=True, dir_okay=False),
    phase4_model_card_file: Path = typer.Option(..., exists=True, dir_okay=False),
    phase5_1_readiness_card_file: Path = typer.Option(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help=(
            "synthetic_fixture, real_nflverse_unqualified, or real_timestamp_matched; "
            "never inferred automatically."
        ),
    ),
    simulation_samples: int = typer.Option(500, min=10),
    minimum_position_opportunities: int = typer.Option(25, min=1),
    minimum_efficiency_availability: float = typer.Option(0.75, min=0.0, max=1.0),
    random_seed: int = typer.Option(52),
) -> None:
    """Run the offline Phase 5.2 efficiency and coupled player simulation."""

    if evidence_kind not in NFL_COUPLED_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: " + ", ".join(NFL_COUPLED_EVIDENCE_KINDS)
        )
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    phase4_model_card = json.loads(phase4_model_card_file.read_text())
    if not isinstance(phase4_model_card, dict):
        raise typer.BadParameter("Phase 4 model card must contain a JSON object")
    phase5_1_readiness_card = json.loads(phase5_1_readiness_card_file.read_text())
    if not isinstance(phase5_1_readiness_card, dict):
        raise typer.BadParameter("Phase 5.1 readiness card must contain a JSON object")
    efficiency_history = build_nfl_efficiency_history(
        _load_local_frames(player_stats_file, "player stats"),
        _load_local_frames(kicking_stats_file, "kicking stats"),
    )
    evaluation = run_nfl_coupled_simulation(
        _load_local_frame(player_opportunity_predictions_file),
        _load_local_frame(team_volume_predictions_file),
        efficiency_history,
        _load_local_frame(game_environment_draws_file),
        phase4_model_card=phase4_model_card,
        phase5_1_readiness_card=phase5_1_readiness_card,
        config=NFLCoupledSimulationConfig(
            simulation_samples=simulation_samples,
            minimum_position_opportunities=minimum_position_opportunities,
            minimum_efficiency_availability=minimum_efficiency_availability,
            random_seed=random_seed,
        ),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )
    artifacts = save_nfl_coupled_simulation_artifacts(evaluation, output_dir)
    typer.echo(
        json.dumps(
            {
                "simulation_version": evaluation.metrics["simulation_version"],
                "efficiency_model_version": evaluation.metrics["efficiency_model_version"],
                "evidence_kind": evidence_kind,
                "operating_mode": evaluation.metrics["operating_mode"],
                "stake_units": 0,
                "coverage": evaluation.metrics["coverage"],
                "research_gate_results": evaluation.metrics["research_gate_results"],
                "phase4_dependency": evaluation.metrics["phase4_dependency"],
                "family_readiness": evaluation.metrics["family_readiness"],
                "promotion": evaluation.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("defensive-coupled-simulation")
def defensive_coupled_simulation(
    player_draws_file: Path = typer.Option(..., exists=True, dir_okay=False),
    team_draws_file: Path = typer.Option(..., exists=True, dir_okay=False),
    defensive_opportunity_predictions_file: Path = typer.Option(
        ..., exists=True, dir_okay=False
    ),
    phase5_2_readiness_card_file: Path = typer.Option(..., exists=True, dir_okay=False),
    defensive_opportunity_readiness_card_file: Path = typer.Option(
        ..., exists=True, dir_okay=False
    ),
    output_dir: Path = typer.Option(..., file_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help=(
            "synthetic_fixture, real_nflverse_unqualified, or real_timestamp_matched; "
            "never inferred automatically."
        ),
    ),
    random_seed: int = typer.Option(53),
    half_sack_event_probability: float = typer.Option(0.12, min=0.0, max=1.0),
) -> None:
    """Couple defensive player draws to existing Phase 5.2 offensive draws."""

    if evidence_kind not in NFL_DEFENSIVE_COUPLING_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: "
            + ", ".join(NFL_DEFENSIVE_COUPLING_EVIDENCE_KINDS)
        )
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    phase5_2_readiness_card = json.loads(phase5_2_readiness_card_file.read_text())
    defensive_opportunity_readiness_card = json.loads(
        defensive_opportunity_readiness_card_file.read_text()
    )
    if not isinstance(phase5_2_readiness_card, dict):
        raise typer.BadParameter("Phase 5.2 readiness card must contain a JSON object")
    if not isinstance(defensive_opportunity_readiness_card, dict):
        raise typer.BadParameter(
            "defensive opportunity readiness card must contain a JSON object"
        )
    evaluation = run_nfl_defensive_coupling(
        _load_local_frame(player_draws_file),
        _load_local_frame(team_draws_file),
        _load_local_frame(defensive_opportunity_predictions_file),
        phase5_2_readiness_card=phase5_2_readiness_card,
        defensive_opportunity_readiness_card=defensive_opportunity_readiness_card,
        config=NFLDefensiveCouplingConfig(
            random_seed=random_seed,
            half_sack_event_probability=half_sack_event_probability,
        ),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )
    artifacts = save_nfl_defensive_coupling_artifacts(evaluation, output_dir)
    typer.echo(
        json.dumps(
            {
                "coupling_version": evaluation.metrics["coupling_version"],
                "evidence_kind": evidence_kind,
                "operating_mode": evaluation.metrics["operating_mode"],
                "stake_units": 0,
                "coverage": evaluation.metrics["coverage"],
                "research_gate_results": evaluation.metrics["research_gate_results"],
                "phase5_3_dependency": evaluation.metrics["phase5_3_dependency"],
                "family_readiness": evaluation.metrics["family_readiness"],
                "promotion": evaluation.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("passing-prop-evaluation")
def passing_prop_evaluation(
    player_draws_file: Path = typer.Option(..., exists=True, dir_okay=False),
    market_quotes_file: Path = typer.Option(..., exists=True, dir_okay=False),
    phase5_2_readiness_card_file: Path = typer.Option(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    outcomes_file: Path | None = typer.Option(None, exists=True, dir_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help=(
            "synthetic_fixture, real_nflverse_unqualified, or real_timestamp_matched; "
            "never inferred automatically."
        ),
    ),
    minimum_outcome_rows_per_market: int = typer.Option(200, min=1),
    minimum_players_per_market: int = typer.Option(20, min=1),
    minimum_priced_quotes_per_market: int = typer.Option(200, min=1),
    minimum_identity_coverage: float = typer.Option(0.98, min=0.0, max=1.0),
    maximum_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_interval_80_coverage: float = typer.Option(0.72, min=0.0, max=1.0),
    maximum_interval_80_coverage: float = typer.Option(0.88, min=0.0, max=1.0),
    maximum_tail_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_calibration_bin_rows: int = typer.Option(20, min=1),
) -> None:
    """Run the offline, zero-stake Phase 5.3 passing-family evaluation."""

    if evidence_kind not in NFL_PASSING_PROP_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: "
            + ", ".join(NFL_PASSING_PROP_EVIDENCE_KINDS)
        )
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    phase5_2_readiness_card = json.loads(phase5_2_readiness_card_file.read_text())
    if not isinstance(phase5_2_readiness_card, dict):
        raise typer.BadParameter("Phase 5.2 readiness card must contain a JSON object")
    evaluation = run_nfl_passing_prop_evaluation(
        _load_local_frame(player_draws_file),
        _load_local_frame(market_quotes_file),
        _load_local_frame(outcomes_file) if outcomes_file is not None else None,
        phase5_2_readiness_card=phase5_2_readiness_card,
        config=NFLPassingPropConfig(
            minimum_outcome_rows_per_market=minimum_outcome_rows_per_market,
            minimum_players_per_market=minimum_players_per_market,
            minimum_priced_quotes_per_market=minimum_priced_quotes_per_market,
            minimum_identity_coverage=minimum_identity_coverage,
            maximum_calibration_error=maximum_calibration_error,
            minimum_interval_80_coverage=minimum_interval_80_coverage,
            maximum_interval_80_coverage=maximum_interval_80_coverage,
            maximum_tail_calibration_error=maximum_tail_calibration_error,
            minimum_calibration_bin_rows=minimum_calibration_bin_rows,
        ),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )
    artifacts = save_nfl_passing_prop_artifacts(evaluation, output_dir)
    typer.echo(
        json.dumps(
            {
                "passing_prop_version": evaluation.metrics["passing_prop_version"],
                "evidence_kind": evidence_kind,
                "operating_mode": evaluation.metrics["operating_mode"],
                "stake_units": 0,
                "coverage": evaluation.metrics["coverage"],
                "phase5_2_dependency": evaluation.metrics["phase5_2_dependency"],
                "family_readiness": evaluation.metrics["family_readiness"],
                "promotion": evaluation.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("rushing-prop-evaluation")
def rushing_prop_evaluation(
    player_draws_file: Path = typer.Option(..., exists=True, dir_okay=False),
    market_quotes_file: Path = typer.Option(..., exists=True, dir_okay=False),
    phase5_2_readiness_card_file: Path = typer.Option(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    outcomes_file: Path | None = typer.Option(None, exists=True, dir_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help=(
            "synthetic_fixture, real_nflverse_unqualified, or real_timestamp_matched; "
            "never inferred automatically."
        ),
    ),
    minimum_outcome_rows_per_market: int = typer.Option(200, min=1),
    minimum_players_per_market: int = typer.Option(20, min=1),
    minimum_priced_quotes_per_market: int = typer.Option(200, min=1),
    minimum_identity_coverage: float = typer.Option(0.98, min=0.0, max=1.0),
    maximum_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_interval_80_coverage: float = typer.Option(0.72, min=0.0, max=1.0),
    maximum_interval_80_coverage: float = typer.Option(0.88, min=0.0, max=1.0),
    maximum_tail_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_calibration_bin_rows: int = typer.Option(20, min=1),
) -> None:
    """Run the offline, zero-stake Phase 5.3 rushing-family evaluation."""

    if evidence_kind not in NFL_RUSHING_PROP_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: "
            + ", ".join(NFL_RUSHING_PROP_EVIDENCE_KINDS)
        )
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    phase5_2_readiness_card = json.loads(phase5_2_readiness_card_file.read_text())
    if not isinstance(phase5_2_readiness_card, dict):
        raise typer.BadParameter("Phase 5.2 readiness card must contain a JSON object")
    evaluation = run_nfl_rushing_prop_evaluation(
        _load_local_frame(player_draws_file),
        _load_local_frame(market_quotes_file),
        _load_local_frame(outcomes_file) if outcomes_file is not None else None,
        phase5_2_readiness_card=phase5_2_readiness_card,
        config=NFLRushingPropConfig(
            minimum_outcome_rows_per_market=minimum_outcome_rows_per_market,
            minimum_players_per_market=minimum_players_per_market,
            minimum_priced_quotes_per_market=minimum_priced_quotes_per_market,
            minimum_identity_coverage=minimum_identity_coverage,
            maximum_calibration_error=maximum_calibration_error,
            minimum_interval_80_coverage=minimum_interval_80_coverage,
            maximum_interval_80_coverage=maximum_interval_80_coverage,
            maximum_tail_calibration_error=maximum_tail_calibration_error,
            minimum_calibration_bin_rows=minimum_calibration_bin_rows,
        ),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )
    artifacts = save_nfl_rushing_prop_artifacts(evaluation, output_dir)
    typer.echo(
        json.dumps(
            {
                "rushing_prop_version": evaluation.metrics["rushing_prop_version"],
                "evidence_kind": evidence_kind,
                "operating_mode": evaluation.metrics["operating_mode"],
                "stake_units": 0,
                "coverage": evaluation.metrics["coverage"],
                "phase5_2_dependency": evaluation.metrics["phase5_2_dependency"],
                "family_readiness": evaluation.metrics["family_readiness"],
                "promotion": evaluation.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("receiving-prop-evaluation")
def receiving_prop_evaluation(
    player_draws_file: Path = typer.Option(..., exists=True, dir_okay=False),
    market_quotes_file: Path = typer.Option(..., exists=True, dir_okay=False),
    phase5_2_readiness_card_file: Path = typer.Option(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    outcomes_file: Path | None = typer.Option(None, exists=True, dir_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help=(
            "synthetic_fixture, real_nflverse_unqualified, or real_timestamp_matched; "
            "never inferred automatically."
        ),
    ),
    minimum_outcome_rows_per_market: int = typer.Option(200, min=1),
    minimum_players_per_market: int = typer.Option(20, min=1),
    minimum_priced_quotes_per_market: int = typer.Option(200, min=1),
    minimum_identity_coverage: float = typer.Option(0.98, min=0.0, max=1.0),
    maximum_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_interval_80_coverage: float = typer.Option(0.72, min=0.0, max=1.0),
    maximum_interval_80_coverage: float = typer.Option(0.88, min=0.0, max=1.0),
    maximum_tail_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_calibration_bin_rows: int = typer.Option(20, min=1),
) -> None:
    """Run the offline, zero-stake Phase 5.3 receiving-family evaluation."""

    if evidence_kind not in NFL_RECEIVING_PROP_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: "
            + ", ".join(NFL_RECEIVING_PROP_EVIDENCE_KINDS)
        )
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    phase5_2_readiness_card = json.loads(phase5_2_readiness_card_file.read_text())
    if not isinstance(phase5_2_readiness_card, dict):
        raise typer.BadParameter("Phase 5.2 readiness card must contain a JSON object")
    evaluation = run_nfl_receiving_prop_evaluation(
        _load_local_frame(player_draws_file),
        _load_local_frame(market_quotes_file),
        _load_local_frame(outcomes_file) if outcomes_file is not None else None,
        phase5_2_readiness_card=phase5_2_readiness_card,
        config=NFLReceivingPropConfig(
            minimum_outcome_rows_per_market=minimum_outcome_rows_per_market,
            minimum_players_per_market=minimum_players_per_market,
            minimum_priced_quotes_per_market=minimum_priced_quotes_per_market,
            minimum_identity_coverage=minimum_identity_coverage,
            maximum_calibration_error=maximum_calibration_error,
            minimum_interval_80_coverage=minimum_interval_80_coverage,
            maximum_interval_80_coverage=maximum_interval_80_coverage,
            maximum_tail_calibration_error=maximum_tail_calibration_error,
            minimum_calibration_bin_rows=minimum_calibration_bin_rows,
        ),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )
    artifacts = save_nfl_receiving_prop_artifacts(evaluation, output_dir)
    typer.echo(
        json.dumps(
            {
                "receiving_prop_version": evaluation.metrics["receiving_prop_version"],
                "evidence_kind": evidence_kind,
                "operating_mode": evaluation.metrics["operating_mode"],
                "stake_units": 0,
                "coverage": evaluation.metrics["coverage"],
                "phase5_2_dependency": evaluation.metrics["phase5_2_dependency"],
                "family_readiness": evaluation.metrics["family_readiness"],
                "promotion": evaluation.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("kicking-prop-evaluation")
def kicking_prop_evaluation(
    player_draws_file: Path = typer.Option(..., exists=True, dir_okay=False),
    market_quotes_file: Path = typer.Option(..., exists=True, dir_okay=False),
    phase5_2_readiness_card_file: Path = typer.Option(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    outcomes_file: Path | None = typer.Option(None, exists=True, dir_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help=(
            "synthetic_fixture, real_nflverse_unqualified, or real_timestamp_matched; "
            "never inferred automatically."
        ),
    ),
    minimum_outcome_rows_per_market: int = typer.Option(200, min=1),
    minimum_players_per_market: int = typer.Option(20, min=1),
    minimum_priced_quotes_per_market: int = typer.Option(200, min=1),
    minimum_identity_coverage: float = typer.Option(0.98, min=0.0, max=1.0),
    maximum_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_interval_80_coverage: float = typer.Option(0.72, min=0.0, max=1.0),
    maximum_interval_80_coverage: float = typer.Option(0.88, min=0.0, max=1.0),
    maximum_tail_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_calibration_bin_rows: int = typer.Option(20, min=1),
) -> None:
    """Run the offline, zero-stake Phase 5.3 kicking-family evaluation."""

    if evidence_kind not in NFL_KICKING_PROP_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: "
            + ", ".join(NFL_KICKING_PROP_EVIDENCE_KINDS)
        )
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    phase5_2_readiness_card = json.loads(phase5_2_readiness_card_file.read_text())
    if not isinstance(phase5_2_readiness_card, dict):
        raise typer.BadParameter("Phase 5.2 readiness card must contain a JSON object")
    evaluation = run_nfl_kicking_prop_evaluation(
        _load_local_frame(player_draws_file),
        _load_local_frame(market_quotes_file),
        _load_local_frame(outcomes_file) if outcomes_file is not None else None,
        phase5_2_readiness_card=phase5_2_readiness_card,
        config=NFLKickingPropConfig(
            minimum_outcome_rows_per_market=minimum_outcome_rows_per_market,
            minimum_players_per_market=minimum_players_per_market,
            minimum_priced_quotes_per_market=minimum_priced_quotes_per_market,
            minimum_identity_coverage=minimum_identity_coverage,
            maximum_calibration_error=maximum_calibration_error,
            minimum_interval_80_coverage=minimum_interval_80_coverage,
            maximum_interval_80_coverage=maximum_interval_80_coverage,
            maximum_tail_calibration_error=maximum_tail_calibration_error,
            minimum_calibration_bin_rows=minimum_calibration_bin_rows,
        ),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )
    artifacts = save_nfl_kicking_prop_artifacts(evaluation, output_dir)
    typer.echo(
        json.dumps(
            {
                "kicking_prop_version": evaluation.metrics["kicking_prop_version"],
                "evidence_kind": evidence_kind,
                "operating_mode": evaluation.metrics["operating_mode"],
                "stake_units": 0,
                "coverage": evaluation.metrics["coverage"],
                "phase5_2_dependency": evaluation.metrics["phase5_2_dependency"],
                "family_readiness": evaluation.metrics["family_readiness"],
                "promotion": evaluation.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("defensive-prop-evaluation")
def defensive_prop_evaluation(
    defensive_player_draws_file: Path = typer.Option(..., exists=True, dir_okay=False),
    market_quotes_file: Path = typer.Option(..., exists=True, dir_okay=False),
    defensive_coupling_readiness_card_file: Path = typer.Option(
        ..., exists=True, dir_okay=False
    ),
    output_dir: Path = typer.Option(..., file_okay=False),
    outcomes_file: Path | None = typer.Option(None, exists=True, dir_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help=(
            "synthetic_fixture, real_nflverse_unqualified, or real_timestamp_matched; "
            "never inferred automatically."
        ),
    ),
    minimum_outcome_rows_per_market: int = typer.Option(200, min=1),
    minimum_players_per_market: int = typer.Option(20, min=1),
    minimum_priced_quotes_per_market: int = typer.Option(200, min=1),
    minimum_identity_coverage: float = typer.Option(0.98, min=0.0, max=1.0),
    maximum_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_interval_80_coverage: float = typer.Option(0.72, min=0.0, max=1.0),
    maximum_interval_80_coverage: float = typer.Option(0.88, min=0.0, max=1.0),
    maximum_tail_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_calibration_bin_rows: int = typer.Option(20, min=1),
) -> None:
    """Run the offline, zero-stake Phase 5.3 defensive-family evaluation."""

    if evidence_kind not in NFL_DEFENSIVE_PROP_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: "
            + ", ".join(NFL_DEFENSIVE_PROP_EVIDENCE_KINDS)
        )
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    readiness_card = json.loads(defensive_coupling_readiness_card_file.read_text())
    if not isinstance(readiness_card, dict):
        raise typer.BadParameter(
            "defensive coupling readiness card must contain a JSON object"
        )
    evaluation = run_nfl_defensive_prop_evaluation(
        _load_local_frame(defensive_player_draws_file),
        _load_local_frame(market_quotes_file),
        _load_local_frame(outcomes_file) if outcomes_file is not None else None,
        defensive_coupling_readiness_card=readiness_card,
        config=NFLDefensivePropConfig(
            minimum_outcome_rows_per_market=minimum_outcome_rows_per_market,
            minimum_players_per_market=minimum_players_per_market,
            minimum_priced_quotes_per_market=minimum_priced_quotes_per_market,
            minimum_identity_coverage=minimum_identity_coverage,
            maximum_calibration_error=maximum_calibration_error,
            minimum_interval_80_coverage=minimum_interval_80_coverage,
            maximum_interval_80_coverage=maximum_interval_80_coverage,
            maximum_tail_calibration_error=maximum_tail_calibration_error,
            minimum_calibration_bin_rows=minimum_calibration_bin_rows,
        ),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )
    artifacts = save_nfl_defensive_prop_artifacts(evaluation, output_dir)
    typer.echo(
        json.dumps(
            {
                "defensive_prop_version": evaluation.metrics[
                    "defensive_prop_version"
                ],
                "evidence_kind": evidence_kind,
                "operating_mode": evaluation.metrics["operating_mode"],
                "stake_units": 0,
                "coverage": evaluation.metrics["coverage"],
                "defensive_coupling_dependency": evaluation.metrics[
                    "defensive_coupling_dependency"
                ],
                "family_readiness": evaluation.metrics["family_readiness"],
                "promotion": evaluation.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("touchdown-prop-evaluation")
def touchdown_prop_evaluation(
    player_draws_file: Path = typer.Option(..., exists=True, dir_okay=False),
    market_quotes_file: Path = typer.Option(..., exists=True, dir_okay=False),
    phase5_2_readiness_card_file: Path = typer.Option(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    outcomes_file: Path | None = typer.Option(None, exists=True, dir_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help=(
            "synthetic_fixture, real_nflverse_unqualified, or real_timestamp_matched; "
            "never inferred automatically."
        ),
    ),
    minimum_outcome_rows_per_market: int = typer.Option(200, min=1),
    minimum_players_per_market: int = typer.Option(20, min=1),
    minimum_priced_quotes_per_market: int = typer.Option(200, min=1),
    minimum_identity_coverage: float = typer.Option(0.98, min=0.0, max=1.0),
    maximum_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_interval_80_coverage: float = typer.Option(0.72, min=0.0, max=1.0),
    maximum_interval_80_coverage: float = typer.Option(0.88, min=0.0, max=1.0),
    maximum_tail_calibration_error: float = typer.Option(0.08, min=0.0, max=1.0),
    minimum_calibration_bin_rows: int = typer.Option(20, min=1),
) -> None:
    """Run the offline, zero-stake Phase 5.3 touchdown-family evaluation."""

    if evidence_kind not in NFL_TOUCHDOWN_PROP_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: "
            + ", ".join(NFL_TOUCHDOWN_PROP_EVIDENCE_KINDS)
        )
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    phase5_2_readiness_card = json.loads(phase5_2_readiness_card_file.read_text())
    if not isinstance(phase5_2_readiness_card, dict):
        raise typer.BadParameter("Phase 5.2 readiness card must contain a JSON object")
    evaluation = run_nfl_touchdown_prop_evaluation(
        _load_local_frame(player_draws_file),
        _load_local_frame(market_quotes_file),
        _load_local_frame(outcomes_file) if outcomes_file is not None else None,
        phase5_2_readiness_card=phase5_2_readiness_card,
        config=NFLTouchdownPropConfig(
            minimum_outcome_rows_per_market=minimum_outcome_rows_per_market,
            minimum_players_per_market=minimum_players_per_market,
            minimum_priced_quotes_per_market=minimum_priced_quotes_per_market,
            minimum_identity_coverage=minimum_identity_coverage,
            maximum_calibration_error=maximum_calibration_error,
            minimum_interval_80_coverage=minimum_interval_80_coverage,
            maximum_interval_80_coverage=maximum_interval_80_coverage,
            maximum_tail_calibration_error=maximum_tail_calibration_error,
            minimum_calibration_bin_rows=minimum_calibration_bin_rows,
        ),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )
    artifacts = save_nfl_touchdown_prop_artifacts(evaluation, output_dir)
    typer.echo(
        json.dumps(
            {
                "touchdown_prop_version": evaluation.metrics["touchdown_prop_version"],
                "evidence_kind": evidence_kind,
                "operating_mode": evaluation.metrics["operating_mode"],
                "stake_units": 0,
                "coverage": evaluation.metrics["coverage"],
                "phase5_2_dependency": evaluation.metrics["phase5_2_dependency"],
                "family_readiness": evaluation.metrics["family_readiness"],
                "promotion": evaluation.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("defensive-source-audit")
def defensive_source_audit(
    pbp_file: Path = typer.Option(..., exists=True, dir_okay=False),
    published_defensive_stats_file: Path = typer.Option(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    minimum_comparable_nonzero_rows: int = typer.Option(250, min=1),
    minimum_exact_match_rate: float = typer.Option(0.995, min=0.0, max=1.0),
    maximum_mean_absolute_error: float = typer.Option(0.005, min=0.0, max=1.0),
    maximum_aggregate_relative_error: float = typer.Option(0.001, min=0.0, max=1.0),
) -> None:
    """Audit nflverse PBP defensive labels against its published weekly table."""

    result = run_nfl_defensive_source_audit(
        _load_local_frame(pbp_file),
        _load_local_frame(published_defensive_stats_file),
        config=NFLDefensiveSourceAuditConfig(
            minimum_comparable_nonzero_rows=minimum_comparable_nonzero_rows,
            minimum_exact_match_rate=minimum_exact_match_rate,
            maximum_mean_absolute_error=maximum_mean_absolute_error,
            maximum_aggregate_relative_error=maximum_aggregate_relative_error,
        ),
    )
    hashes = save_nfl_defensive_source_audit(result, output_dir)
    typer.echo(
        json.dumps(
            {
                "audit_version": result.metrics["audit_version"],
                "operating_mode": result.metrics["operating_mode"],
                "stake_units": 0,
                "source_gate_decision": result.metrics["source_gate_decision"],
                "market_metrics": result.metrics["market_metrics"],
                "phase5_dependencies": result.metrics["phase5_dependencies"],
                "artifact_hashes": hashes,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("defensive-opportunity-benchmarks")
def defensive_opportunity_benchmarks(
    schedules_file: Path = typer.Option(..., exists=True, dir_okay=False),
    weekly_rosters_file: list[Path] = typer.Option(
        ..., "--weekly-rosters-file", exists=True, dir_okay=False
    ),
    players_file: Path = typer.Option(..., exists=True, dir_okay=False),
    snap_counts_file: list[Path] = typer.Option(
        ..., "--snap-counts-file", exists=True, dir_okay=False
    ),
    pbp_file: list[Path] = typer.Option(..., "--pbp-file", exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    evidence_kind: str = typer.Option(
        ...,
        help="synthetic_fixture or real_nflverse; never inferred automatically.",
    ),
    test_season: list[int] = typer.Option(
        [], "--test-season", help="Repeat for each untouched season holdout."
    ),
    minimum_train_rows: int = typer.Option(1_000, min=1),
    minimum_train_position_rows: int = typer.Option(250, min=1),
    minimum_test_rows: int = typer.Option(500, min=1),
) -> None:
    """Evaluate defensive participation and opportunity using local files only."""

    seasons = tuple(sorted(set(test_season)))
    if not seasons:
        raise typer.BadParameter("at least one --test-season is required")
    if evidence_kind not in NFL_DEFENSIVE_OPPORTUNITY_EVIDENCE_KINDS:
        raise typer.BadParameter(
            "--evidence-kind must be one of: "
            + ", ".join(NFL_DEFENSIVE_OPPORTUNITY_EVIDENCE_KINDS)
        )
    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    labels = build_nfl_defensive_opportunity_labels(
        _load_local_frame(schedules_file),
        _load_local_frames(weekly_rosters_file, "weekly rosters"),
        _load_local_frame(players_file),
        _load_local_frames(snap_counts_file, "snap counts"),
        _load_local_frames(pbp_file, "play-by-play"),
    )
    evaluation = run_nfl_defensive_opportunity_evaluation(
        labels,
        config=NFLDefensiveOpportunityConfig(
            test_seasons=seasons,
            minimum_train_rows=minimum_train_rows,
            minimum_train_position_rows=minimum_train_position_rows,
            minimum_test_rows=minimum_test_rows,
        ),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )
    artifacts = save_nfl_defensive_opportunity_artifacts(evaluation, output_dir)
    typer.echo(
        json.dumps(
            {
                "label_version": evaluation.metrics["label_version"],
                "model_version": evaluation.metrics["model_version"],
                "evidence_kind": evidence_kind,
                "operating_mode": evaluation.metrics["operating_mode"],
                "stake_units": 0,
                "coverage": evaluation.metrics["coverage"],
                "gate_results": evaluation.metrics["gate_results"],
                "phase5_2_dependency": evaluation.metrics["phase5_2_dependency"],
                "promotion": evaluation.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("build-feature-mart")
def build_feature_mart(
    duckdb_path: Path = typer.Option(Path("data/nfl/nfl_betting.duckdb")),
    start_season: int = typer.Option(2016),
    end_season: int = typer.Option(2025),
) -> None:
    """Build the leakage-safe NFL game feature mart."""
    result = build_nfl_game_feature_mart(
        duckdb_path,
        start_season=start_season,
        end_season=end_season,
    )
    typer.echo(json.dumps(feature_mart_payload(result), indent=2))


@app.command("collect-polymarket-nfl")
def collect_polymarket_nfl(
    start_at: str = typer.Option(..., help="Timezone-aware canonical game window start."),
    end_at: str = typer.Option(..., help="Timezone-aware canonical game window end."),
    snapshot_role: str = typer.Option("manual"),
    requested_snapshot_at: str | None = typer.Option(
        None,
        help="Exact policy cutoff; defaults to the current time for the manual role.",
    ),
    execute: bool = typer.Option(
        False,
        "--execute",
        help="Contact only the public, unauthenticated Polymarket US API.",
    ),
    write: bool = typer.Option(
        False,
        "--write",
        help="Persist immutable snapshots; requires --execute.",
    ),
) -> None:
    """Plan or capture efficient NFL Polymarket main-market snapshots."""

    parsed_start = _parse_aware_timestamp(start_at, "--start-at")
    parsed_end = _parse_aware_timestamp(end_at, "--end-at")
    parsed_requested = (
        _parse_aware_timestamp(requested_snapshot_at, "--requested-snapshot-at")
        if requested_snapshot_at
        else _utc_now()
    )
    if write and not execute:
        raise typer.BadParameter("--write requires --execute")
    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    store = PostgresStore(settings.database_url)
    events = store.fetch_canonical_sports_events(
        sport_key="nfl",
        start_at=parsed_start,
        end_at=parsed_end,
    )
    plan = plan_nfl_polymarket_capture(events)
    if not execute:
        typer.echo(
            json.dumps(
                {
                    "mode": "dry_run",
                    "snapshot_role": snapshot_role,
                    "requested_snapshot_at": parsed_requested.isoformat(),
                    **plan,
                },
                indent=2,
                default=str,
            )
        )
        return
    if not settings.polymarket_enabled:
        raise typer.BadParameter("POLYMARKET_ENABLED must be true")
    try:
        result = ingest_polymarket_nfl(
            settings=settings,
            store=store,
            start_at=parsed_start,
            end_at=parsed_end,
            snapshot_role=snapshot_role,
            requested_snapshot_at=parsed_requested,
            write=write,
            canonical_events=events,
        )
    except NFLPolymarketContractError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        json.dumps(
            {
                "mode": "capture",
                "coverage": result["coverage"],
                "provider_errors": result["provider_errors"],
                "writes": result["writes"],
                "provider_requests_made": result["provider_requests_made"],
                "paid_credits_used": 0,
                "authenticated_api_used": False,
                "order_submission_enabled": False,
            },
            indent=2,
            default=str,
        )
    )


@app.command("bet-pass-decision")
def bet_pass_decision(
    candidate_file: Path = typer.Option(..., exists=True, dir_okay=False),
    quote_file: Path = typer.Option(..., exists=True, dir_okay=False),
    maximum_risk_usd: float = typer.Option(..., min=0.01),
    write: bool = typer.Option(False, "--write"),
) -> None:
    """Issue and optionally persist a manual-execution-only NFL BET/PASS decision."""

    settings = load_settings()
    try:
        candidate = json.loads(candidate_file.read_text())
        quote = json.loads(quote_file.read_text())
        decision = build_nfl_bet_pass_decision(
            candidate=candidate,
            quote=quote,
            policy=NFLBetPassPolicy(
                bankroll_usd=settings.bankroll,
                maximum_risk_usd=maximum_risk_usd,
            ),
        )
    except (json.JSONDecodeError, NFLBetPassContractError, KeyError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    inserted = 0
    if write:
        if not settings.database_url:
            raise typer.BadParameter("DATABASE_URL is required for --write")
        inserted = PostgresStore(settings.database_url).insert_nfl_bet_pass_decision(decision)
    typer.echo(
        json.dumps(
            {
                **decision,
                "persisted": bool(inserted),
                "manual_execution_required": True,
                "order_submission_enabled": False,
            },
            indent=2,
            default=str,
        )
    )


@app.command("calibration-challenger")
def calibration_challenger(
    duckdb_path: Path = typer.Option(
        Path("data/nfl/nfl_betting.duckdb"), exists=True, dir_okay=False
    ),
    output_dir: Path = typer.Option(..., file_okay=False),
    test_season: list[int] = typer.Option([], "--test-season"),
    simulation_samples: int = typer.Option(3000, min=250),
    raw_probability_weight: float = typer.Option(0.90, min=0.0, max=1.0),
    maximum_moneyline_home_ece: float = typer.Option(0.08, min=0.0, max=1.0),
    maximum_multiclass_brier_regression: float = typer.Option(
        0.01, min=0.0, max=1.0
    ),
    maximum_log_loss_regression: float = typer.Option(0.02, min=0.0, max=1.0),
    minimum_holdout_games: int = typer.Option(200, min=25),
) -> None:
    """Evaluate the locked Phase 4 calibration challenger without provider I/O."""

    source_commit = _git_commit()
    if source_commit is None:
        raise typer.BadParameter("an exact Git source commit is required")
    result = run_nfl_calibration_challenger(
        load_nfl_feature_mart(duckdb_path),
        config=NFLCalibrationChallengerConfig(
            test_seasons=tuple(test_season or (2024, 2025)),
            simulation_samples=simulation_samples,
            raw_probability_weight=raw_probability_weight,
            maximum_moneyline_home_ece=maximum_moneyline_home_ece,
            maximum_multiclass_brier_regression=maximum_multiclass_brier_regression,
            maximum_log_loss_regression=maximum_log_loss_regression,
            minimum_holdout_games=minimum_holdout_games,
        ),
        source_commit=source_commit,
    )
    artifacts = save_nfl_calibration_challenger_artifacts(result, output_dir)
    typer.echo(
        json.dumps(
            {
                "challenger_version": result.metrics["challenger_version"],
                "evidence_kind": result.metrics["evidence_kind"],
                "folds": result.metrics["folds"],
                "retrospective_development_gate": result.metrics[
                    "retrospective_development_gate"
                ],
                "phase4_readiness": result.metrics["phase4_readiness"],
                "promotion": result.metrics["promotion"],
                "artifacts": artifacts.__dict__,
                "provider_requests_made": 0,
                "paid_credits_used": 0,
            },
            indent=2,
        )
    )


@app.command("train-game-model")
def train_game_model(
    duckdb_path: Path = typer.Option(Path("data/nfl/nfl_betting.duckdb")),
    output_dir: Path = typer.Option(Path("data/artifacts/models")),
    train_end_season: int = typer.Option(2023),
    calibration_season: int = typer.Option(2024),
    holdout_season: int = typer.Option(2025),
    simulation_samples: int = typer.Option(4000, min=250),
) -> None:
    """Train and audit the zero-stake NFL moneyline/spread/total distribution model."""
    frame = load_nfl_feature_mart(duckdb_path)
    result = train_nfl_game_distribution_model(
        frame,
        train_end_season=train_end_season,
        calibration_season=calibration_season,
        holdout_season=holdout_season,
        simulation_samples=simulation_samples,
    )
    files = save_nfl_training_artifacts(
        result,
        output_dir,
        source_commit=_git_commit(),
    )
    typer.echo(
        json.dumps(
            {
                "artifacts": artifact_files_payload(files),
                "metrics": result.metrics,
            },
            indent=2,
        )
    )


def _load_prospective_capture_plan(
    store: PostgresStore, manifest: dict[str, object]
) -> NFLProspectiveCapturePlan:
    start = datetime.fromisoformat(str(manifest["starts_at"]))
    end = datetime.fromisoformat(str(manifest["ends_at"]))
    events = store.fetch_canonical_sports_events(
        sport_key="nfl",
        start_at=start,
        end_at=end,
    )
    mappings = store.fetch_sports_provider_event_mappings(
        sport_key="nfl",
        provider="the_odds_api",
        canonical_keys=tuple(str(event["canonical_key"]) for event in events),
    )
    provider_ids_by_key: dict[str, list[str]] = {}
    for mapping in mappings:
        if mapping["mapping_status"] == "matched":
            provider_ids_by_key.setdefault(str(mapping["canonical_key"]), []).append(
                str(mapping["provider_id"])
            )
    mapped_events = [
        {
            **event,
            **(
                {"odds_provider_event_id": provider_ids_by_key[event["canonical_key"]][0]}
                if len(provider_ids_by_key.get(event["canonical_key"], [])) == 1
                else {}
            ),
        }
        for event in events
    ]
    return build_nfl_prospective_capture_plan(mapped_events, manifest=manifest)


def _run_polymarket_nfl_cycle(
    manifest_files: tuple[Path, ...],
    *,
    as_of: datetime,
    execute: bool,
) -> dict[str, object]:
    settings = load_settings()
    if not settings.database_url:
        raise NFLPolymarketContractError("DATABASE_URL is required")
    if execute and not settings.polymarket_enabled:
        raise NFLPolymarketContractError("POLYMARKET_ENABLED must be true")
    store = PostgresStore(settings.database_url)
    due_jobs: list[tuple[NFLPolymarketCaptureJob, list[dict[str, object]]]] = []
    planned_jobs = 0
    blockers: list[dict[str, object]] = []
    cohorts: list[str] = []
    for manifest_file in manifest_files:
        manifest = load_nfl_prospective_cohort_manifest(manifest_file)
        cohorts.append(str(manifest["cohort_key"]))
        start = datetime.fromisoformat(str(manifest["starts_at"]))
        end = datetime.fromisoformat(str(manifest["ends_at"]))
        events = store.fetch_canonical_sports_events(
            sport_key="nfl",
            start_at=start,
            end_at=end,
        )
        plan = build_nfl_polymarket_cutoff_plan(events, manifest=manifest)
        planned_jobs += len(plan.jobs)
        blockers.extend(
            {"cohort_key": manifest["cohort_key"], **blocker}
            for blocker in plan.blockers
        )
        events_by_id = {str(event["id"]): event for event in events}
        for job in due_nfl_polymarket_jobs(plan, as_of=as_of):
            due_jobs.append(
                (
                    job,
                    [events_by_id[event_id] for event_id in job.canonical_event_ids],
                )
            )

    if not execute:
        return {
            "status": "dry_run",
            "as_of": as_of,
            "cohorts": cohorts,
            "planned_jobs": planned_jobs,
            "due_jobs": [job.as_dict() for job, _events in due_jobs],
            "blockers": blockers,
            "provider_requests_made": 0,
            "paid_credits_used": 0,
            "authenticated_api_used": False,
            "order_submission_enabled": False,
        }

    results = [
        execute_nfl_polymarket_capture_job(
            job,
            settings=settings,
            store=store,
            canonical_events=events,
            as_of=as_of,
        )
        for job, events in due_jobs
    ]
    return {
        "status": "error" if any(row["status"] == "error" for row in results) else "ok",
        "as_of": as_of,
        "cohorts": cohorts,
        "planned_jobs": planned_jobs,
        "due_job_count": len(due_jobs),
        "results": results,
        "blockers": blockers,
        "provider_requests_made": sum(
            int(row.get("provider_requests_made") or 0) for row in results
        ),
        "paid_credits_used": 0,
        "authenticated_api_used": False,
        "order_submission_enabled": False,
    }


def _stored_nfl_paper_card(
    *,
    store: PostgresStore,
    run_key: str,
    policy: object,
    evaluated_at: datetime,
    write: bool,
) -> dict[str, object]:
    runs = store.fetch_nfl_paper_runs(run_key=run_key, limit=2)
    if len(runs) != 1:
        raise NFLPaperCardContractError("run key must resolve to one paper run")
    predictions = store.fetch_nfl_paper_predictions(run_key=run_key)
    existing = store.fetch_nfl_paper_decisions(run_key=run_key)
    existing_prediction_ids = {
        str(decision["paper_prediction_id"]) for decision in existing
    }
    quotes = store.fetch_nfl_paper_polymarket_quote_candidates(run_key=run_key)
    batch = build_nfl_paper_card(
        run=runs[0],
        predictions=predictions,
        quote_candidates=quotes,
        policy=policy,
        evaluated_at=evaluated_at,
        terminal_prediction_ids=existing_prediction_ids,
    )
    inserted = store.insert_nfl_paper_decisions(batch.decisions) if write else 0
    return {
        "summary": batch.summary,
        "existing_decisions": existing,
        "new_decisions": list(batch.decisions),
        "pending_prediction_ids": list(batch.pending_prediction_ids),
        "writes": {"decisions_inserted": inserted},
    }


def _nfl_paper_card_cycle_payload(
    *,
    cohort_key: str,
    policy_file: Path,
    as_of: datetime,
    write: bool,
) -> dict[str, object]:
    settings = load_settings()
    if not settings.database_url:
        raise NFLPaperCardContractError("DATABASE_URL is required")
    policy = load_nfl_paper_card_policy(policy_file)
    store = PostgresStore(settings.database_url)
    now = as_of.astimezone(timezone.utc)
    runs = store.fetch_nfl_paper_runs(cohort_key=cohort_key, limit=500)
    results: list[dict[str, object]] = []
    for run in sorted(runs, key=lambda row: (row["scheduled_for"], row["run_key"])):
        scheduled_for = run["scheduled_for"].astimezone(timezone.utc)
        kickoff = scheduled_for + timedelta(minutes=90)
        existing = store.fetch_nfl_paper_decisions(run_key=str(run["run_key"]))
        if now < scheduled_for:
            results.append(
                {
                    "run_key": run["run_key"],
                    "status": "not_due",
                    "scheduled_for": scheduled_for,
                    "kickoff": kickoff,
                    "terminal_decision_count": len(existing),
                }
            )
            continue
        if now >= kickoff:
            results.append(
                {
                    "run_key": run["run_key"],
                    "status": "complete" if len(existing) == 2 else "expired_incomplete",
                    "scheduled_for": scheduled_for,
                    "kickoff": kickoff,
                    "terminal_decision_count": len(existing),
                }
            )
            continue
        try:
            payload = _stored_nfl_paper_card(
                store=store,
                run_key=str(run["run_key"]),
                policy=policy,
                evaluated_at=now,
                write=write,
            )
        except NFLPaperCardContractError as exc:
            results.append(
                {
                    "run_key": run["run_key"],
                    "status": "error",
                    "reason": str(exc),
                }
            )
            continue
        summary = payload["summary"]
        results.append(
            {
                "run_key": run["run_key"],
                "status": "pending"
                if summary["pending_count"]
                else "complete",
                **payload,
            }
        )
    unhealthy = {"error", "expired_incomplete"}
    return {
        "status": "attention_required"
        if any(str(row["status"]) in unhealthy for row in results)
        else "ok",
        "mode": "write" if write else "dry_run",
        "cohort_key": cohort_key,
        "as_of": now,
        "runs_seen": len(runs),
        "results": results,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "authenticated_api_used": False,
        "cash_stakes_enabled": False,
        "order_submission_enabled": False,
    }


def _stored_nfl_paper_settlement(
    *,
    store: PostgresStore,
    run_key: str,
    outcomes: dict[str, NFLPaperOfficialOutcome],
    policy: NFLPaperSettlementPolicy,
    settled_at: datetime,
    write: bool,
) -> dict[str, object]:
    runs = store.fetch_nfl_paper_runs(run_key=run_key, limit=2)
    if len(runs) != 1:
        raise NFLPaperSettlementContractError("run key must resolve to one paper run")
    run = runs[0]
    manifest = run.get("run_manifest")
    if not isinstance(manifest, dict):
        raise NFLPaperSettlementContractError("paper run manifest is invalid")
    game_id = str(manifest.get("nflverse_game_id") or "")
    outcome = outcomes.get(game_id)
    if outcome is None:
        raise NFLPaperSettlementContractError(
            "no complete official NFLVerse outcome is available for the paper run"
        )
    scheduled_for = run["scheduled_for"].astimezone(timezone.utc)
    kickoff = scheduled_for + timedelta(minutes=90)
    events = store.fetch_canonical_sports_events(
        sport_key="nfl",
        start_at=kickoff - timedelta(seconds=1),
        end_at=kickoff + timedelta(seconds=1),
    )
    event_id = str(manifest.get("canonical_event_id") or "")
    matches = [
        event
        for event in events
        if str(event.get("id")) == event_id
        and event.get("provider") == "nflverse"
        and event.get("provider_event_id") == game_id
    ]
    if len(matches) != 1:
        raise NFLPaperSettlementContractError(
            "paper run must resolve to one canonical NFL event"
        )
    predictions = store.fetch_nfl_paper_predictions(run_key=run_key)
    decisions = store.fetch_nfl_paper_decisions(run_key=run_key)
    existing = store.fetch_nfl_paper_settlements(
        run_key=run_key,
        latest_only=False,
        limit=500,
    )
    closes = store.fetch_nfl_paper_closing_quote_candidates(run_key=run_key)
    batch = build_nfl_moneyline_paper_settlements(
        run=run,
        event=matches[0],
        predictions=predictions,
        decisions=decisions,
        existing_settlements=existing,
        closing_quote_candidates=closes,
        outcome=outcome,
        policy=policy,
        settled_at=settled_at,
    )
    inserted = store.insert_nfl_paper_settlements(batch.settlements) if write else 0
    return {
        "summary": batch.summary,
        "new_settlements": list(batch.settlements),
        "unchanged_decision_keys": list(batch.unchanged_decision_keys),
        "writes": {"settlements_inserted": inserted},
    }


def _nfl_paper_settlement_cycle_payload(
    *,
    cohort_key: str,
    report_paths: list[Path],
    policy_file: Path,
    as_of: datetime,
    write: bool,
) -> dict[str, object]:
    settings = load_settings()
    if not settings.database_url:
        raise NFLPaperSettlementContractError("DATABASE_URL is required")
    policy = load_nfl_paper_settlement_policy(policy_file)
    now = as_of.astimezone(timezone.utc)
    eligible_outcomes = [
        outcome
        for outcome in load_nflverse_moneyline_outcomes(report_paths, policy=policy)
        if outcome.observed_at <= now
    ]
    outcomes = latest_nflverse_moneyline_outcomes(eligible_outcomes)
    store = PostgresStore(settings.database_url)
    runs = store.fetch_nfl_paper_runs(cohort_key=cohort_key, limit=500)
    results: list[dict[str, object]] = []
    for run in sorted(runs, key=lambda row: (row["scheduled_for"], row["run_key"])):
        manifest = run.get("run_manifest")
        game_id = (
            str(manifest.get("nflverse_game_id") or "")
            if isinstance(manifest, dict)
            else ""
        )
        kickoff = run["scheduled_for"].astimezone(timezone.utc) + timedelta(minutes=90)
        if now < kickoff:
            results.append(
                {
                    "run_key": run["run_key"],
                    "nflverse_game_id": game_id,
                    "status": "not_final",
                    "kickoff": kickoff,
                }
            )
            continue
        if game_id not in outcomes:
            results.append(
                {
                    "run_key": run["run_key"],
                    "nflverse_game_id": game_id,
                    "status": "pending_official_outcome",
                }
            )
            continue
        try:
            payload = _stored_nfl_paper_settlement(
                store=store,
                run_key=str(run["run_key"]),
                outcomes=outcomes,
                policy=policy,
                settled_at=now,
                write=write,
            )
        except NFLPaperSettlementContractError as exc:
            results.append(
                {
                    "run_key": run["run_key"],
                    "nflverse_game_id": game_id,
                    "status": "error",
                    "reason": str(exc),
                }
            )
            continue
        results.append(
            {
                "run_key": run["run_key"],
                "nflverse_game_id": game_id,
                "status": (
                    "settled"
                    if payload["summary"]["new_settlement_count"]
                    else "unchanged"
                ),
                **payload,
            }
        )
    unhealthy = {"error"}
    return {
        "status": (
            "attention_required"
            if any(str(row["status"]) in unhealthy for row in results)
            else "ok"
        ),
        "mode": "write" if write else "dry_run",
        "cohort_key": cohort_key,
        "as_of": now,
        "refresh_reports_seen": len(report_paths),
        "official_games_available": len(outcomes),
        "runs_seen": len(runs),
        "results": results,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "authenticated_api_used": False,
        "cash_stakes_enabled": False,
        "order_submission_enabled": False,
    }


def _nflverse_refresh_report_paths(output_dir: Path) -> list[Path]:
    root = output_dir / "current_season"
    if not root.is_dir():
        return []
    return sorted(
        path
        for path in root.glob("*/audits/*/*.json")
        if path.name != "latest.json" and path.is_file()
    )


def _nflverse_context_build_summary(build: NFLverseContextBuild) -> dict[str, object]:
    return {
        "source_url": build.source_url,
        "source_rows_seen": build.source_rows_seen,
        "records_built": build.records_built,
        "events_covered": build.events_covered,
        "rows_skipped": build.rows_skipped,
        "timestamp_semantics": build.timestamp_semantics,
    }


def _load_nfl_season_events(store: PostgresStore, *, season: int) -> list[dict[str, object]]:
    events = store.fetch_canonical_sports_events(
        sport_key="nfl",
        start_at=datetime(season, 7, 1, tzinfo=timezone.utc),
        end_at=datetime(season + 1, 3, 15, 23, 59, tzinfo=timezone.utc),
    )
    return [
        event
        for event in events
        if (identity := _nflverse_season_week(event.get("provider_event_id"))) is not None
        and identity[0] == season
    ]


def _load_nfl_week_events(
    store: PostgresStore, *, season: int, week: int
) -> list[dict[str, object]]:
    return [
        event
        for event in _load_nfl_season_events(store, season=season)
        if _nflverse_season_week(event.get("provider_event_id")) == (season, week)
    ]


def _nflverse_season_week(value: object) -> tuple[int, int] | None:
    match = _NFLVERSE_SEASON_WEEK.fullmatch(str(value or ""))
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def _sportradar_season_type(value: str) -> str:
    normalized = value.strip().upper()
    if normalized not in {"PRE", "REG", "PST"}:
        raise typer.BadParameter("season type must be PRE, REG, or PST")
    return normalized


def _validate_sportradar_activation(settings: object, *, enabled: bool | None = None) -> None:
    activation_enabled = (
        bool(getattr(settings, "sportradar_nfl_enabled")) if enabled is None else enabled
    )
    if not activation_enabled:
        raise typer.BadParameter("SPORTRADAR_NFL_ENABLED=true is required")
    if not getattr(settings, "sportradar_nfl_api_key"):
        raise typer.BadParameter("a licensed production SPORTRADAR_NFL_API_KEY is required")
    daily_budget = int(getattr(settings, "sportradar_nfl_daily_request_budget"))
    recovery_reserve = int(getattr(settings, "sportradar_nfl_recovery_reserve"))
    if daily_budget < 2:
        raise typer.BadParameter("SPORTRADAR_NFL_DAILY_REQUEST_BUDGET must be at least 2")
    if not 1 <= recovery_reserve < daily_budget:
        raise typer.BadParameter(
            "SPORTRADAR_NFL_RECOVERY_RESERVE must be positive and below the daily budget"
        )


def _inactive_job_plan_payload(job: object, *, now: datetime) -> dict[str, object]:
    dispatch_at = getattr(job, "dispatch_at")
    expires_at = getattr(job, "expires_at")
    status = "missed" if now > expires_at else "due" if now >= dispatch_at else "pending"
    return {
        "nflverse_game_id": getattr(job, "nflverse_game_id"),
        "provider_event_id": getattr(job, "provider_event_id"),
        "kickoff": getattr(job, "kickoff").isoformat(),
        "dispatch_at": dispatch_at.isoformat(),
        "expires_at": expires_at.isoformat(),
        "status": status,
    }


def _inactive_scheduler_disabled_payload() -> dict[str, object]:
    return {
        "schema_version": 1,
        "scheduler_status": "disabled",
        "licensed_feed_configured": False,
        "provider_requests_made": 0,
        "licensed_provider_requests_made": 0,
        "paid_credits_used": 0,
        "stakes_enabled": False,
        "stake_units": 0,
    }


def _parse_aware_timestamp(value: str, option_name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise typer.BadParameter(f"{option_name} must be an ISO 8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise typer.BadParameter(f"{option_name} must include a timezone")
    return parsed


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _git_commit() -> str | None:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    return completed.stdout.strip() if completed.returncode == 0 else None


def _load_local_frames(paths: list[Path], label: str) -> pd.DataFrame:
    if not paths:
        raise typer.BadParameter(f"at least one {label} file is required")
    return pd.concat([_load_local_frame(path) for path in paths], ignore_index=True)


def _load_local_frame(path: Path) -> pd.DataFrame:
    if path.suffix.lower() == ".parquet":
        return pd.read_parquet(path)
    if path.suffix.lower() == ".csv":
        return pd.read_csv(path)
    raise typer.BadParameter(f"unsupported local table format: {path.suffix}")


if __name__ == "__main__":
    app()
