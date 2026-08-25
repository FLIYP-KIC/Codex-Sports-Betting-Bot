from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

import duckdb
import typer
import uvicorn

from mlb_betting_bot.action_strategy import (
    DEFAULT_CAP_LEVELS,
    build_action_cap_diagnostics,
)
from mlb_betting_bot.actual_bets import (
    build_actual_bet_records_from_card_row,
    build_june_5_2026_actual_backfill_records,
    select_latest_priced_cards,
    settle_actual_bets as build_actual_bet_settlements,
    summarize_actual_bets,
)
from mlb_betting_bot.backtesting import DEFAULT_SPLIT, run_baseline_backtest
from mlb_betting_bot.calibration import (
    apply_paper_gate_to_card,
    build_calibration_tables,
    build_ev_policy_metrics,
    default_ev_policy,
    ev_policy_from_backtest_metrics,
    ev_policy_from_store_row,
)
from mlb_betting_bot.clv import build_closing_update, closing_snapshot_for_bet
from mlb_betting_bot.clients.mlb_stats import MLBStatsClient, normalize_schedule_games
from mlb_betting_bot.config import load_settings
from mlb_betting_bot.clients.supabase import SupabaseClient
from mlb_betting_bot.daily import (
    build_daily_preview,
    build_daily_preview_comparison,
    model_echo,
    resolve_runline_model,
    resolve_trained_model,
    runline_model_echo,
)
from mlb_betting_bot.game_context import build_game_context_snapshot, summarize_game_context
from mlb_betting_bot.historical_sources import (
    check_historical_source_connection,
    get_historical_source,
    ingest_historical_source,
    list_historical_sources,
)
from mlb_betting_bot.historical_transform import (
    build_mlb_game_backtest_mart,
    stage_retrosheet_game_logs,
)
from mlb_betting_bot.historical_odds import (
    HISTORICAL_ODDS_BACKTEST_NAME,
    build_historical_odds_stage,
    run_historical_odds_backtest,
)
from mlb_betting_bot.ingestion import ingest_mlb_schedule
from mlb_betting_bot.mart_model import (
    MART_TARGET,
    build_model_run_payload,
    train_mart_baseline_model,
)
from mlb_betting_bot.market_snapshots import build_odds_snapshot_records, summarize_odds_snapshots
from mlb_betting_bot.modern_odds import (
    DEFAULT_SNAPSHOT_ROLES,
    TheOddsAPIHistoricalClient,
    build_backfill_plan,
    build_modern_decision_price_mart,
    load_backfill_artifact_records,
    materialize_modern_odds_records,
    run_historical_backfill,
)
from mlb_betting_bot.odds import TheOddsAPIClient, TheOddsAPIRequestError
from mlb_betting_bot.odds_quota import (
    OddsQuotaBlocked,
    fetch_mlb_odds_with_quota,
    quota_policy_from_settings,
)
from mlb_betting_bot.orchestration import (
    SchedulerConfig,
    run_scheduler_cycle as execute_scheduler_cycle,
    run_scheduler_loop,
)
from mlb_betting_bot.paper import (
    attach_paper_tracking,
    settle_paper_bets as build_paper_bet_settlements,
    summarize_paper_bets,
)
from mlb_betting_bot.polymarket import attach_polymarket_references_to_card, ingest_polymarket_mlb
from mlb_betting_bot.pregame_context import refresh_pregame_context
from mlb_betting_bot.provider_intake import (
    apply_provider_diagnostics_to_card,
    capability_probe,
    collect_provider_intake,
    sharpapi_quotes_to_odds_events,
    sportsgameodds_quotes_to_odds_events,
)
from mlb_betting_bot.runline import build_runline_backtest_diagnostics
from mlb_betting_bot.runline_model import (
    build_runline_model_run_payload,
    train_runline_model,
)
from mlb_betting_bot.scoring import score_daily_card_with_odds
from mlb_betting_bot.security import validate_worker_secret
from mlb_betting_bot.slate_performance import build_slate_performance_report
from mlb_betting_bot.storage import PostgresStore
from mlb_betting_bot.statcast_features import materialize_statcast_cache
from mlb_betting_bot.supabase_log import build_log_record
from mlb_betting_bot.supplemental_context import collect_supplemental_context
from mlb_betting_bot.telegram import format_card_for_telegram
from mlb_betting_bot.telegram_delivery import deliver_telegram_message
from mlb_betting_bot.tightening import (
    apply_tightening_to_card,
    dedupe_correlated_recommendations,
    force_non_actionable_for_operational_failure,
)
from mlb_betting_bot.weather import (
    build_open_meteo_forecast_snapshots,
    build_open_meteo_game_weather,
    summarize_weather_snapshots,
)


app = typer.Typer(help="MLB betting bot local commands.")


@app.command()
def migrate() -> None:
    """Run local Postgres migrations."""
    store = _store()
    store.run_migrations()
    typer.echo("Migrations complete.")


@app.command("ingest-mlb")
def ingest_mlb(
    start_date: str = typer.Option(...),
    end_date: str = typer.Option(...),
) -> None:
    """Ingest MLB schedule/game data from the public MLB Stats API."""
    start = _parse_date_option(start_date, "start-date")
    end = _parse_date_option(end_date, "end-date")
    result = ingest_mlb_schedule(_store(), start, end)
    typer.echo(result)


@app.command("historical-sources")
def historical_sources() -> None:
    """List configured historical source connectors."""
    payload = [
        {
            "source_id": source.source_id,
            "provider": source.provider,
            "title": source.title,
            "primary_use": source.primary_use,
            "method": source.method,
            "auth_env": source.auth_env,
            "requires_season": source.requires_season,
            "requires_date_range": source.requires_date_range,
            "coverage": source.coverage,
            "url": source.url,
        }
        for source in list_historical_sources()
    ]
    typer.echo(json.dumps(payload, indent=2))


@app.command("check-historical-source")
def check_historical_source(
    source_id: str = typer.Argument(...),
    season: int | None = typer.Option(None),
) -> None:
    """Check whether a historical source is reachable without downloading the dataset."""
    result = check_historical_source_connection(source_id, load_settings(), season=season)
    typer.echo(json.dumps(result, indent=2, default=str))


@app.command("ingest-historical")
def ingest_historical(
    source_id: str = typer.Argument(...),
    season: int | None = typer.Option(None),
    start_date: str | None = typer.Option(None),
    end_date: str | None = typer.Option(None),
    extract: bool = typer.Option(True, "--extract/--no-extract"),
    materialize: bool = typer.Option(True, "--materialize/--no-materialize"),
    record_db: bool = typer.Option(False, "--record-db/--no-record-db"),
) -> None:
    """Fetch one historical source into data/, optionally materializing CSVs into DuckDB."""
    settings = load_settings()
    source = get_historical_source(source_id)
    start = _parse_date_option(start_date, "start-date") if start_date else None
    end = _parse_date_option(end_date, "end-date") if end_date else None
    result = ingest_historical_source(
        source_id,
        settings,
        season=season,
        start_date=start,
        end_date=end,
        extract=extract,
        materialize=materialize,
    )

    if record_db:
        store = _store()
        result["postgres_run_id"] = _record_historical_ingestion(store, source, result)

    typer.echo(
        json.dumps(
            {
                "source_id": source.source_id,
                "run_dir": result["run_dir"],
                "downloaded_artifacts": len(result["downloaded_artifacts"]),
                "extracted_artifacts": len(result["extracted_artifacts"]),
                "duckdb_tables": result["duckdb_tables"],
                "manifest": f"{result['run_dir']}/manifest.json",
                "postgres_run_id": result.get("postgres_run_id"),
            },
            indent=2,
        )
    )


@app.command("ingest-historical-range")
def ingest_historical_range(
    source_id: str = typer.Argument(...),
    start_season: int = typer.Option(...),
    end_season: int = typer.Option(...),
    extract: bool = typer.Option(True, "--extract/--no-extract"),
    materialize: bool = typer.Option(True, "--materialize/--no-materialize"),
    record_db: bool = typer.Option(False, "--record-db/--no-record-db"),
) -> None:
    """Fetch a season-based historical source for a contiguous season range."""
    if end_season < start_season:
        raise typer.BadParameter("end-season must be greater than or equal to start-season")

    settings = load_settings()
    source = get_historical_source(source_id)
    if not source.requires_season:
        raise typer.BadParameter(f"{source_id} is not a season-parameterized source")

    store = _store() if record_db else None
    season_results: list[dict] = []
    for season in range(start_season, end_season + 1):
        result = ingest_historical_source(
            source_id,
            settings,
            season=season,
            extract=extract,
            materialize=materialize,
        )
        if store:
            result["postgres_run_id"] = _record_historical_ingestion(store, source, result)
        season_results.append(
            {
                "season": season,
                "run_dir": result["run_dir"],
                "downloaded_artifacts": len(result["downloaded_artifacts"]),
                "extracted_artifacts": len(result["extracted_artifacts"]),
                "duckdb_tables": result["duckdb_tables"],
                "manifest": f"{result['run_dir']}/manifest.json",
                "postgres_run_id": result.get("postgres_run_id"),
            }
        )

    typer.echo(
        json.dumps(
            {
                "source_id": source.source_id,
                "start_season": start_season,
                "end_season": end_season,
                "seasons": len(season_results),
                "downloaded_artifacts": sum(
                    item["downloaded_artifacts"] for item in season_results
                ),
                "extracted_artifacts": sum(
                    item["extracted_artifacts"] for item in season_results
                ),
                "duckdb_tables": sum(len(item["duckdb_tables"]) for item in season_results),
                "season_results": season_results,
            },
            indent=2,
        )
    )


@app.command("stage-retrosheet-game-logs")
def stage_retrosheet_game_logs_command(
    start_season: int = typer.Option(2016),
    end_season: int = typer.Option(2025),
    table_name: str = typer.Option("stg_retrosheet_game_logs"),
    allow_missing: bool = typer.Option(False, "--allow-missing/--require-all"),
) -> None:
    """Build the named Retrosheet game-log staging table in DuckDB."""
    settings = load_settings()
    result = stage_retrosheet_game_logs(
        settings.duckdb_path,
        start_season=start_season,
        end_season=end_season,
        table_name=table_name,
        allow_missing=allow_missing,
    )
    typer.echo(json.dumps(result, indent=2))


@app.command("build-backtest-mart")
def build_backtest_mart(
    start_season: int = typer.Option(2016),
    end_season: int = typer.Option(2025),
    source_table: str = typer.Option("stg_retrosheet_game_logs"),
    table_name: str = typer.Option("mart_mlb_game_backtest"),
    weather_table: str = typer.Option("stg_open_meteo_game_weather"),
) -> None:
    """Build the model-ready MLB game backtest table in DuckDB."""
    settings = load_settings()
    result = build_mlb_game_backtest_mart(
        settings.duckdb_path,
        start_season=start_season,
        end_season=end_season,
        source_table=source_table,
        table_name=table_name,
        weather_table=weather_table,
    )
    typer.echo(json.dumps(result, indent=2))


@app.command("ingest-open-meteo-game-weather")
def ingest_open_meteo_game_weather(
    start_season: int = typer.Option(2016),
    end_season: int = typer.Option(2025),
    source_table: str = typer.Option("stg_retrosheet_game_logs"),
    table_name: str = typer.Option("stg_open_meteo_game_weather"),
    max_requests: int | None = typer.Option(None),
) -> None:
    """Fetch Open-Meteo hourly archive weather for staged Retrosheet games."""
    settings = load_settings()
    result = build_open_meteo_game_weather(
        settings.duckdb_path,
        start_season=start_season,
        end_season=end_season,
        source_table=source_table,
        table_name=table_name,
        max_requests=max_requests,
    )
    typer.echo(json.dumps(result.__dict__, indent=2))


@app.command("rebuild-weather-mart")
def rebuild_weather_mart(
    start_season: int = typer.Option(2016),
    end_season: int = typer.Option(2025),
    source_table: str = typer.Option("stg_retrosheet_game_logs"),
    weather_table: str = typer.Option("stg_open_meteo_game_weather"),
    mart_table: str = typer.Option("mart_mlb_game_backtest"),
    max_requests: int | None = typer.Option(None),
    train: bool = typer.Option(False, "--train/--no-train"),
    record_db: bool = typer.Option(True, "--record-db/--no-record-db"),
) -> None:
    """Backfill Open-Meteo weather, rebuild the mart, and optionally retrain the mart model."""
    settings = load_settings()
    weather_result = build_open_meteo_game_weather(
        settings.duckdb_path,
        start_season=start_season,
        end_season=end_season,
        source_table=source_table,
        table_name=weather_table,
        max_requests=max_requests,
    )
    mart_result = build_mlb_game_backtest_mart(
        settings.duckdb_path,
        start_season=start_season,
        end_season=end_season,
        source_table=source_table,
        table_name=mart_table,
        weather_table=weather_table,
    )
    train_result = None
    model_run_id = None
    if train:
        train_result = train_mart_baseline_model(
            settings.duckdb_path,
            table_name=mart_table,
            artifact_root=Path("data/artifacts/models"),
        )
        if record_db:
            model_run_id = _store().insert_model_run(build_model_run_payload(train_result))
    typer.echo(
        json.dumps(
            {
                "weather": weather_result.__dict__,
                "mart": mart_result,
                "train": {
                    "enabled": train,
                    "model_run_id": model_run_id,
                    "metrics": train_result.metrics["windows"] if train_result else None,
                    "artifact_dir": str(train_result.artifact_dir) if train_result else None,
                },
            },
            indent=2,
            default=str,
        )
    )


@app.command("build-historical-odds")
def build_historical_odds(
    start_season: int = typer.Option(2016),
    end_season: int = typer.Option(2025),
    raw_table: str = typer.Option("raw_historical_odds_import"),
    staged_table: str = typer.Option("stg_mlb_historical_odds"),
) -> None:
    """Build normalized historical MLB odds tables in DuckDB."""
    settings = load_settings()
    result = build_historical_odds_stage(
        settings.duckdb_path,
        settings.data_dir,
        start_season=start_season,
        end_season=end_season,
        raw_table=raw_table,
        staged_table=staged_table,
    )
    typer.echo(json.dumps(result.__dict__, indent=2, default=str))


@app.command("historical-odds-backtest")
def historical_odds_backtest(
    odds_table: str = typer.Option("stg_mlb_historical_odds"),
    mart_table: str = typer.Option("mart_mlb_game_backtest"),
    output_table: str = typer.Option("mart_mlb_priced_backtest"),
    artifact_root: str = typer.Option("data/artifacts/backtests"),
    record_db: bool = typer.Option(True, "--record-db/--no-record-db"),
) -> None:
    """Run the historical closing-line EV backtest for ML and totals."""
    settings = load_settings()
    result = run_historical_odds_backtest(
        settings.duckdb_path,
        odds_table=odds_table,
        mart_table=mart_table,
        output_table=output_table,
        artifact_root=Path(artifact_root),
    )
    backtest_run_id = None
    if record_db:
        backtest_run_id = _store().insert_backtest_run(
            HISTORICAL_ODDS_BACKTEST_NAME,
            config={
                "odds_table": odds_table,
                "mart_table": mart_table,
                "output_table": output_table,
                "entry_price": "closing_price",
            },
            metrics=result.metrics,
        )
    typer.echo(
        json.dumps(
            {
                "backtest_run_id": backtest_run_id,
                "mart_table": result.mart_table,
                "artifact_dir": str(result.artifact_dir),
                "bets_artifact": str(result.bets_artifact),
                "summary_artifact": str(result.summary_artifact),
                "metrics": result.metrics,
            },
            indent=2,
            default=str,
        )
    )


@app.command("backfill-modern-odds")
def backfill_modern_odds(
    start_date: str = typer.Option(..., "--start-date"),
    end_date: str = typer.Option(..., "--end-date"),
    roles: list[str] = typer.Option(list(DEFAULT_SNAPSHOT_ROLES), "--role"),
    markets: list[str] = typer.Option(["h2h", "spreads", "totals"], "--market"),
    output_dir: str | None = typer.Option(None, "--output-dir"),
    execute: bool = typer.Option(False, "--execute/--dry-run"),
    max_credits: int = typer.Option(0, "--max-credits"),
    write_postgres: bool = typer.Option(False, "--write-postgres/--no-write-postgres"),
) -> None:
    """Plan a modern odds backfill; no paid calls occur unless --execute is explicit."""
    settings = load_settings()
    store = _store()
    start = _parse_date_option(start_date, "start-date")
    end = _parse_date_option(end_date, "end-date")
    games = store.fetch_games(start, end)
    if not games:
        raise typer.BadParameter(
            "No local games found for this range. Run ingest-mlb for the range first."
        )
    normalized_markets = tuple(_normalize_odds_markets(markets))
    plan = build_backfill_plan(
        games,
        start_date=start,
        end_date=end,
        roles=tuple(roles),
        markets=normalized_markets,
        local_timezone=settings.timezone,
    )
    if execute and not settings.the_odds_api_key:
        raise typer.BadParameter("THE_ODDS_API_KEY is required with --execute")
    target_dir = Path(output_dir) if output_dir else (
        settings.data_dir / "historical" / "the_odds_api" / f"{start}_{end}"
    )
    result = run_historical_backfill(
        plan,
        client=TheOddsAPIHistoricalClient(settings.the_odds_api_key or ""),
        games=games,
        output_dir=target_dir,
        execute=execute,
        max_credits=max_credits,
    )
    inserted = 0
    if execute and write_postgres:
        inserted = store.insert_odds_snapshots(load_backfill_artifact_records(target_dir))
    typer.echo(
        json.dumps(
            {
                **result.__dict__,
                "output_dir": str(target_dir),
                "roles": roles,
                "markets": normalized_markets,
                "postgres_inserted": inserted,
                "warning": (
                    "Dry run only; no historical API credits were used."
                    if not execute
                    else None
                ),
            },
            indent=2,
            default=str,
        )
    )


@app.command("materialize-modern-odds")
def materialize_modern_odds(
    input_dir: str = typer.Option(..., "--input-dir"),
    staged_table: str = typer.Option("stg_mlb_modern_odds", "--staged-table"),
    mart_table: str = typer.Option("mart_mlb_modern_decision_prices", "--mart-table"),
    minimum_books: int = typer.Option(2, "--minimum-books"),
) -> None:
    """Materialize already-cached modern odds artifacts; this command never calls an API."""
    settings = load_settings()
    records = load_backfill_artifact_records(Path(input_dir))
    if not records:
        raise typer.BadParameter("No snapshot_*.json records found in input-dir")
    staged_rows = materialize_modern_odds_records(
        records,
        settings.duckdb_path,
        table_name=staged_table,
    )
    mart_rows = build_modern_decision_price_mart(
        settings.duckdb_path,
        source_table=staged_table,
        output_table=mart_table,
        minimum_books=minimum_books,
    )
    typer.echo(
        json.dumps(
            {
                "input_dir": input_dir,
                "records_read": len(records),
                "staged_table": staged_table,
                "staged_rows": staged_rows,
                "mart_table": mart_table,
                "mart_rows": mart_rows,
            },
            indent=2,
        )
    )


@app.command("materialize-statcast-cache")
def materialize_statcast_cache_command(
    files: list[Path] = typer.Option(..., "--file", exists=True, dir_okay=False),
    raw_table: str = typer.Option("raw_statcast_pitches", "--raw-table"),
    pitch_table: str = typer.Option("stg_statcast_pitches", "--pitch-table"),
    plate_appearance_table: str = typer.Option(
        "stg_statcast_plate_appearances", "--plate-appearance-table"
    ),
) -> None:
    """Materialize cached Statcast CSVs; this command never downloads data."""
    settings = load_settings()
    result = materialize_statcast_cache(
        files,
        settings.duckdb_path,
        raw_table=raw_table,
        pitch_table=pitch_table,
        plate_appearance_table=plate_appearance_table,
    )
    typer.echo(json.dumps(result.__dict__, indent=2, default=str))


@app.command("calibrate-ev-policy")
def calibrate_ev_policy(
    min_roi_pct: float = typer.Option(0.0),
    min_bets: int = typer.Option(100),
    active: bool = typer.Option(True, "--active/--inactive"),
    priced_bets_path: str | None = typer.Option(None),
) -> None:
    """Create the active paper-gate EV policy from the latest historical odds backtest."""
    store = _store()
    backtest_run = store.latest_backtest_run(HISTORICAL_ODDS_BACKTEST_NAME)
    if not backtest_run:
        raise typer.BadParameter(
            "No historical odds backtest run found. Run historical-odds-backtest first."
        )
    metrics = backtest_run.get("metrics") or {}
    policy = ev_policy_from_backtest_metrics(
        metrics,
        min_roi_pct=min_roi_pct,
        min_bets=min_bets,
    )
    policy_metrics = build_ev_policy_metrics(metrics, policy)
    if priced_bets_path:
        policy_metrics["calibration_tables"] = build_calibration_tables(Path(priced_bets_path))
    policy_id = store.insert_ev_policy_run(
        policy_version=policy.version,
        source_backtest_run_id=backtest_run.get("id"),
        config={
            "min_roi_pct": min_roi_pct,
            "min_sample": min_bets,
            "max_odds_age_minutes": policy.max_odds_age_minutes,
            "source": policy.source,
        },
        thresholds={
            "tracked_thresholds": policy.tracked_thresholds,
            "watchlist_thresholds": policy.watchlist_thresholds,
        },
        metrics=policy_metrics,
        active=active,
    )
    typer.echo(
        json.dumps(
            {
                "policy_id": policy_id,
                "policy": policy.as_dict(),
                "source_backtest_run_id": backtest_run.get("id"),
            },
            indent=2,
            default=str,
        )
    )


@app.command("recalibrate-model-policy")
def recalibrate_model_policy(
    min_roi_pct: float = typer.Option(0.0),
    min_bets: int = typer.Option(100),
    active: bool = typer.Option(True, "--active/--inactive"),
    priced_bets_path: str | None = typer.Option(None),
) -> None:
    """Alias for calibrate-ev-policy used by the model-tightening workflow."""
    calibrate_ev_policy(
        min_roi_pct=min_roi_pct,
        min_bets=min_bets,
        active=active,
        priced_bets_path=priced_bets_path,
    )


@app.command("audit-model-noise")
def audit_model_noise() -> None:
    """Inspect latest cards/backtests for high EV disagreement and duplicate-market noise."""
    store = _store()
    card = store.latest_recommendation_card() or {}
    recommendations = [dict(row) for row in card.get("recommendations") or []]
    _deduped, dedupe_summary = dedupe_correlated_recommendations(recommendations)
    flag_counts: dict[str, int] = {}
    status_counts: dict[str, int] = {}
    high_raw_ev = 0
    high_disagreement = 0
    for rec in recommendations:
        raw_ev = rec.get("raw_ev_pct", rec.get("ev_pct"))
        disagreement = rec.get("market_disagreement_pp")
        if raw_ev is not None and float(raw_ev) > 25:
            high_raw_ev += 1
        if disagreement is not None and float(disagreement) > 10:
            high_disagreement += 1
        status = str(rec.get("adjusted_selection_status") or rec.get("selection_status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
        for flag in rec.get("review_flags") or []:
            flag_counts[str(flag)] = flag_counts.get(str(flag), 0) + 1

    latest_backtest = store.latest_backtest_run(HISTORICAL_ODDS_BACKTEST_NAME)
    payload = {
        "card_date": card.get("card_date"),
        "as_of": card.get("as_of"),
        "recommendations": len(recommendations),
        "dedupe": dedupe_summary,
        "high_raw_ev_candidates": high_raw_ev,
        "high_market_disagreement_candidates": high_disagreement,
        "status_counts": status_counts,
        "review_flag_counts": flag_counts,
        "tightening": card.get("tightening"),
        "latest_backtest": {
            "id": latest_backtest.get("id") if latest_backtest else None,
            "name": latest_backtest.get("name") if latest_backtest else None,
            "status": latest_backtest.get("status") if latest_backtest else None,
            "metrics": latest_backtest.get("metrics") if latest_backtest else None,
        },
    }
    typer.echo(json.dumps(payload, indent=2, default=str))


@app.command("action-cap-diagnostics")
def action_cap_diagnostics(
    days: int = typer.Option(30, min=1),
    cap_level: list[float] = typer.Option(
        list(DEFAULT_CAP_LEVELS),
        "--cap-level",
        help="Daily exposure cap as a decimal, e.g. 0.08 for 8%.",
    ),
) -> None:
    """Compare candidate counts and observed paper outcomes under alternate action caps."""
    store = _store()
    end = date.today()
    start = end - timedelta(days=days - 1)
    cards = store.fetch_recommendation_cards(start, end)
    paper_bets = store.fetch_paper_bets(start_date=start, end_date=end)
    result = build_action_cap_diagnostics(
        cards,
        paper_bets,
        cap_levels=tuple(cap_level),
    )
    typer.echo(
        json.dumps(
            {
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                **result,
            },
            indent=2,
            default=str,
        )
    )


@app.command("slate-performance")
def slate_performance(
    start_date: str = typer.Option(...),
    end_date: str = typer.Option(...),
) -> None:
    """Evaluate every stored card candidate against final game scores."""
    store = _store()
    start = _parse_date_option(start_date, "start-date")
    end = _parse_date_option(end_date, "end-date")
    cards = store.fetch_recommendation_cards(start, end)
    games = store.fetch_games(start, end)
    result = build_slate_performance_report(cards, games)
    typer.echo(
        json.dumps(
            {
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                **result,
            },
            indent=2,
            default=str,
        )
    )


@app.command("train-mart-model")
def train_mart_model(
    table_name: str = typer.Option("mart_mlb_game_backtest"),
    artifact_root: str = typer.Option("data/artifacts/models"),
    record_db: bool = typer.Option(True, "--record-db/--no-record-db"),
) -> None:
    """Train/evaluate the first mart-backed moneyline/totals model."""
    settings = load_settings()
    result = train_mart_baseline_model(
        settings.duckdb_path,
        table_name=table_name,
        artifact_root=Path(artifact_root),
    )
    model_run_id = None
    if record_db:
        model_run_id = _store().insert_model_run(build_model_run_payload(result))

    typer.echo(
        json.dumps(
            {
                "model_run_id": model_run_id,
                "artifact_dir": str(result.artifact_dir),
                "model_artifact": str(result.model_artifact),
                "metrics_artifact": str(result.metrics_artifact),
                "predictions_artifact": str(result.predictions_artifact),
                "metrics": result.metrics["windows"],
            },
            indent=2,
        )
    )


@app.command("train-runline-model")
def train_full_game_runline_model(
    table_name: str = typer.Option("mart_mlb_game_backtest"),
    artifact_root: str = typer.Option("data/artifacts/models"),
    record_db: bool = typer.Option(True, "--record-db/--no-record-db"),
) -> None:
    """Train/evaluate the shadow-only full-game standard +/-1.5 model."""
    settings = load_settings()
    result = train_runline_model(
        settings.duckdb_path,
        table_name=table_name,
        artifact_root=Path(artifact_root),
    )
    model_run_id = None
    if record_db:
        model_run_id = _store().insert_model_run(build_runline_model_run_payload(result))

    typer.echo(
        json.dumps(
            {
                "model_run_id": model_run_id,
                "artifact_dir": str(result.artifact_dir),
                "model_artifact": str(result.model_artifact),
                "metrics_artifact": str(result.metrics_artifact),
                "predictions_artifact": str(result.predictions_artifact),
                "priced_backtest_artifact": str(result.priced_backtest_artifact),
                "model_card_artifact": str(result.model_card_artifact),
                "recommendation_mode": "shadow_watchlist",
                "metrics": result.metrics["windows"],
                "promotion_gate": result.metrics["promotion_gate"],
            },
            indent=2,
        )
    )


@app.command()
def backtest() -> None:
    """Run the baseline moneyline/totals backtest on locally ingested games."""
    store = _store()
    games = store.fetch_games(DEFAULT_SPLIT["train_start"], DEFAULT_SPLIT["holdout_end"])
    result = run_baseline_backtest(games)
    typer.echo(result["metrics"])


@app.command("score-daily")
def score_daily(
    card_date: str = typer.Option(...),
    use_odds: bool = typer.Option(True, "--use-odds/--no-odds"),
    use_trained_model: bool = typer.Option(True, "--use-trained-model/--baseline-model"),
    refresh_context: bool = typer.Option(True, "--refresh-context/--no-refresh-context"),
) -> None:
    """Generate a recommendation-only daily card, using odds when configured."""
    settings = load_settings()
    store = _store()
    card_day = _parse_date_option(card_date, "card-date")
    timestamp = datetime.now(timezone.utc)
    refresh_failed = False
    if refresh_context:
        try:
            refresh_pregame_context(store, card_day)
        except Exception:
            refresh_failed = True
    odds_events, odds_usage = (
        _fetch_current_odds(
            settings,
            store,
            card_date=card_day,
            snapshot_role="manual",
            fetched_at=timestamp,
        )
        if use_odds
        else (None, None)
    )
    model_run_id, model_artifact = resolve_trained_model(store, enabled=use_trained_model)
    runline_model_run_id, runline_model_artifact = resolve_runline_model(
        store,
        enabled=use_trained_model,
    )
    card = score_daily_card_with_odds(
        store.fetch_games(None, card_day),
        card_day,
        odds_events=odds_events,
        bankroll=settings.bankroll,
        model_artifact=model_artifact,
        runline_model_artifact=runline_model_artifact,
        weather_by_game=store.fetch_latest_weather(card_day),
        as_of=timestamp,
    )
    card = apply_paper_gate_to_card(card, policy=_active_ev_policy(store))
    card = _apply_model_tightening(card, store, card_day)
    if refresh_failed:
        card = force_non_actionable_for_operational_failure(
            card,
            reason="pregame_refresh_failed",
        )
    card_id = store.insert_recommendation_card(card)
    store.insert_predictions(
        model_run_id,
        card["predictions"],
        datetime.fromisoformat(card["as_of"]),
        runline_model_run_id=runline_model_run_id,
    )
    typer.echo(
        {
            "card_id": card_id,
            "status": card["status"],
            "summary": card["summary"],
            "odds_usage": odds_usage,
            "model": model_echo(model_run_id, model_artifact),
            "runline_model": runline_model_echo(
                runline_model_run_id,
                runline_model_artifact,
            ),
        }
    )


@app.command("preview-daily")
def preview_daily(
    card_date: str = typer.Option(...),
    use_odds: bool = typer.Option(True, "--use-odds/--no-odds"),
    use_trained_model: bool = typer.Option(True, "--use-trained-model/--baseline-model"),
    use_polymarket: bool = typer.Option(True, "--use-polymarket/--no-polymarket"),
) -> None:
    """Preview the daily card from live schedule/odds without writing dashboard data."""
    settings = load_settings()
    store = _store()
    card_day = _parse_date_option(card_date, "card-date")
    result = build_daily_preview(
        settings=settings,
        store=store,
        card_date=card_day,
        use_odds=use_odds,
        use_trained_model=use_trained_model,
        use_polymarket=use_polymarket,
    )
    typer.echo(json.dumps(result, indent=2, default=str))


@app.command("compare-daily-preview")
def compare_daily_preview(
    card_date: str = typer.Option(...),
    use_odds: bool = typer.Option(True, "--use-odds/--no-odds"),
    use_trained_model: bool = typer.Option(True, "--use-trained-model/--baseline-model"),
    use_polymarket: bool = typer.Option(True, "--use-polymarket/--no-polymarket"),
) -> None:
    """Compare a live dry-run preview against the latest stored card for the same date."""
    settings = load_settings()
    store = _store()
    card_day = _parse_date_option(card_date, "card-date")
    result = build_daily_preview_comparison(
        settings=settings,
        store=store,
        card_date=card_day,
        use_odds=use_odds,
        use_trained_model=use_trained_model,
        use_polymarket=use_polymarket,
    )
    typer.echo(json.dumps(result, indent=2, default=str))


@app.command("ingest-polymarket-mlb")
def ingest_polymarket_mlb_command(
    card_date: str = typer.Option(..., "--date", "--card-date"),
    market_types: list[str] = typer.Option(["moneyline", "total"], "--market-types"),
    write: bool = typer.Option(False, "--write/--dry-run"),
    fetch_bbo: bool = typer.Option(True, "--fetch-bbo/--no-fetch-bbo"),
) -> None:
    """Fetch Polymarket US MLB markets and optionally write normalized snapshots."""
    settings = load_settings()
    store = _store()
    target_date = _parse_date_option(card_date, "date")
    normalized_market_types = tuple(_normalize_polymarket_market_types(market_types))
    result = ingest_polymarket_mlb(
        settings=settings,
        store=store,
        card_date=target_date,
        market_types=normalized_market_types,
        write=write,
        fetch_bbo=fetch_bbo,
    )
    typer.echo(
        json.dumps(
            {
                "date": target_date.isoformat(),
                "write": write,
                "market_types": normalized_market_types,
                "events_available": result["events_available"],
                "events_for_date": result["events_for_date"],
                "coverage": result["coverage"],
                "writes": result["writes"],
                "provider_errors": result["provider_errors"][:10],
            },
            indent=2,
            default=str,
        )
    )


@app.command("ingest-odds-snapshot")
def ingest_odds_snapshot(
    card_date: str | None = typer.Option(None, "--date", "--card-date"),
    markets: list[str] = typer.Option(["h2h", "spreads", "totals"], "--markets"),
    write: bool = typer.Option(False, "--write/--dry-run"),
) -> None:
    """Fetch The Odds API MLB odds and optionally write line snapshots."""
    settings = load_settings()
    if not settings.the_odds_api_key:
        raise typer.BadParameter("THE_ODDS_API_KEY is required")
    store = _store()
    normalized_markets = tuple(_normalize_odds_markets(markets))
    response = fetch_mlb_odds_with_quota(
        client=TheOddsAPIClient(settings.the_odds_api_key),
        store=store,
        policy=quota_policy_from_settings(settings),
        category="manual_snapshot",
        markets=normalized_markets,
    )
    target_date = _parse_date_option(card_date, "date") if card_date else None
    events = [
        event
        for event in response.events
        if target_date is None
        or str(event.get("commence_time") or "").startswith(target_date.isoformat())
    ]
    raw_payload_id = store.save_raw_payload(
        provider="the_odds_api",
        endpoint="/v4/sports/baseball_mlb/odds",
        params={
            "regions": "us",
            "markets": ",".join(normalized_markets),
            "odds_format": "american",
        },
        payload={"events": events, "usage": response.usage},
    ) if write else None
    records = build_odds_snapshot_records(
        events,
        provider="the_odds_api",
        raw_payload_id=raw_payload_id,
        canonical_games=(store.fetch_games(target_date, target_date) if target_date else None),
        snapshot_role="manual",
    )
    inserted = store.insert_odds_snapshots(records) if write else 0
    summary = summarize_odds_snapshots(records)
    if write:
        store.insert_source_health_run(
            source="the_odds_api",
            category="odds",
            status="success",
            metrics={"summary": summary, "usage": response.usage},
        )
    typer.echo(
        json.dumps(
            {
                "write": write,
                "date": target_date.isoformat() if target_date else None,
                "markets": normalized_markets,
                "raw_payload_id": raw_payload_id,
                "inserted": inserted,
                "summary": summary,
                "usage": response.usage,
            },
            indent=2,
            default=str,
        )
    )


@app.command("collect-closing-lines")
def collect_closing_lines(
    bet_date: str = typer.Option(..., "--date"),
    markets: list[str] = typer.Option(["h2h", "spreads", "totals"], "--markets"),
    write: bool = typer.Option(False, "--write/--dry-run"),
    fetch: bool = typer.Option(True, "--fetch/--use-existing"),
    game_pks: list[int] = typer.Option([], "--game-pk"),
) -> None:
    """Collect near-close odds and compute CLV for paper and actual bets on one date."""
    settings = load_settings()
    store = _store()
    target_date = _parse_date_option(bet_date, "date")
    selected_game_pks = {int(value) for value in game_pks}
    cohort_games = [
        game
        for game in store.fetch_games(target_date, target_date)
        if not selected_game_pks or int(game["mlb_game_pk"]) in selected_game_pks
    ]
    normalized_markets = tuple(_normalize_odds_markets(markets))
    paper_bets = [
        bet
        for bet in store.fetch_paper_bets(target_date)
        if not selected_game_pks or int(bet["mlb_game_pk"]) in selected_game_pks
    ]
    actual_bets = [
        bet
        for bet in store.fetch_actual_bets(target_date)
        if not selected_game_pks or int(bet["mlb_game_pk"]) in selected_game_pks
    ]
    pending_bets = [
        bet for bet in [*paper_bets, *actual_bets] if bet.get("closing_odds") is None
    ]
    needed_markets = _odds_markets_for_bets(pending_bets)
    fetch_markets = tuple(
        market for market in normalized_markets if market in needed_markets
    )
    fetch_performed = bool(fetch and fetch_markets)
    records: list[dict[str, Any]] = []
    raw_payload_id = None
    usage = None
    if fetch_performed:
        if not settings.the_odds_api_key:
            raise typer.BadParameter("THE_ODDS_API_KEY is required when --fetch is enabled")
        response = fetch_mlb_odds_with_quota(
            client=TheOddsAPIClient(settings.the_odds_api_key),
            store=store,
            policy=quota_policy_from_settings(settings),
            category="closing_lines",
            markets=fetch_markets,
        )
        events = _events_matching_games(response.events, cohort_games)
        usage = response.usage
        if write:
            raw_payload_id = store.save_raw_payload(
                provider="the_odds_api",
                endpoint="/v4/sports/baseball_mlb/odds",
                params={
                    "regions": "us",
                    "markets": ",".join(fetch_markets),
                    "odds_format": "american",
                    "snapshot_role": "closing",
                },
                payload={"events": events, "usage": response.usage},
            )
        records = build_odds_snapshot_records(
            events,
            provider="the_odds_api",
            raw_payload_id=raw_payload_id,
            canonical_games=cohort_games,
            snapshot_role="closing",
        )
        if write:
            store.insert_odds_snapshots(records)

    snapshots = records if fetch_performed else (
        store.fetch_odds_snapshots_for_date(target_date) if not fetch else []
    )
    if selected_game_pks:
        snapshots = [
            row for row in snapshots if _snapshot_matches_games(row, cohort_games)
        ]
    paper_updates = _closing_updates_for_bets(paper_bets, snapshots)
    actual_updates = _closing_updates_for_bets(actual_bets, snapshots)
    paper_updated = store.update_paper_bet_closing_lines(paper_updates) if write else 0
    actual_updated = store.update_actual_bet_closing_lines(actual_updates) if write else 0
    summary = {
        "date": target_date.isoformat(),
        "write": write,
        "fetch": fetch,
        "fetch_performed": fetch_performed,
        "markets": normalized_markets,
        "fetch_markets": fetch_markets,
        "pending_bets": len(pending_bets),
        "game_pks": sorted(selected_game_pks),
        "raw_payload_id": raw_payload_id,
        "snapshots": len(snapshots),
        "paper_bets": len(paper_bets),
        "actual_bets": len(actual_bets),
        "paper_matches": len(paper_updates),
        "actual_matches": len(actual_updates),
        "paper_updated": paper_updated,
        "actual_updated": actual_updated,
        "usage": usage,
    }
    if write:
        store.insert_source_health_run(
            source="the_odds_api",
            category="closing_lines",
            status="success",
            metrics=summary,
        )
        store.insert_automation_run(
            "local_cli",
            "collect_closing_lines",
            "success",
            {"date": target_date.isoformat(), "markets": normalized_markets, "fetch": fetch},
            summary,
        )
    typer.echo(json.dumps(summary, indent=2, default=str))


@app.command("nightly-learn-report")
def nightly_learn_report(
    report_date: str | None = typer.Option(None, "--date"),
    lookback_days: int = typer.Option(7, min=1),
    clv_days: int = typer.Option(45, min=1),
) -> None:
    """Summarize what recent paper and actual results are teaching the model pipeline."""
    store = _store()
    target_date = (
        _parse_date_option(report_date, "date")
        if report_date
        else (datetime.now().astimezone().date() - timedelta(days=1))
    )
    request = {
        "date": target_date.isoformat(),
        "lookback_days": lookback_days,
        "clv_days": clv_days,
    }
    result = build_nightly_learning_report(
        store,
        target_date=target_date,
        lookback_days=lookback_days,
        clv_days=clv_days,
    )
    store.insert_automation_run("local_cli", "nightly_learn_report", "success", request, result)
    typer.echo(json.dumps(result, indent=2, default=str))


@app.command("nightly-adapt")
def nightly_adapt(
    report_date: str | None = typer.Option(None, "--date"),
    lookback_days: int = typer.Option(7, min=1),
    clv_days: int = typer.Option(45, min=1),
    execute: bool = typer.Option(False, "--execute/--dry-run"),
    min_settled_paper_for_recalibration: int = typer.Option(12, min=1),
    min_settled_actual_for_recalibration: int = typer.Option(6, min=1),
    policy_cooldown_days: int = typer.Option(7, min=0),
    retrain_cooldown_days: int = typer.Option(14, min=0),
    negative_paper_roi_pct: float = typer.Option(-5.0),
    negative_actual_roi_pct: float = typer.Option(-3.0),
    min_negative_clv_samples: int = typer.Option(10, min=1),
    negative_clv_threshold_pct: float = typer.Option(0.0),
    run_backtest_before_recalibrate: bool = typer.Option(False, "--run-backtest-before-recalibrate/--use-latest-backtest"),
    force_recalibrate: bool = typer.Option(False, "--force-recalibrate/--no-force-recalibrate"),
    force_retrain: bool = typer.Option(False, "--force-retrain/--no-force-retrain"),
) -> None:
    """Evaluate and optionally execute scheduled recalibration and retraining rules."""
    settings = load_settings()
    store = _store()
    target_date = (
        _parse_date_option(report_date, "date")
        if report_date
        else (datetime.now().astimezone().date() - timedelta(days=1))
    )
    request = {
        "date": target_date.isoformat(),
        "lookback_days": lookback_days,
        "clv_days": clv_days,
        "execute": execute,
        "min_settled_paper_for_recalibration": min_settled_paper_for_recalibration,
        "min_settled_actual_for_recalibration": min_settled_actual_for_recalibration,
        "policy_cooldown_days": policy_cooldown_days,
        "retrain_cooldown_days": retrain_cooldown_days,
        "negative_paper_roi_pct": negative_paper_roi_pct,
        "negative_actual_roi_pct": negative_actual_roi_pct,
        "min_negative_clv_samples": min_negative_clv_samples,
        "negative_clv_threshold_pct": negative_clv_threshold_pct,
        "run_backtest_before_recalibrate": run_backtest_before_recalibrate,
        "force_recalibrate": force_recalibrate,
        "force_retrain": force_retrain,
    }
    result = run_nightly_adaptation(
        settings=settings,
        store=store,
        target_date=target_date,
        lookback_days=lookback_days,
        clv_days=clv_days,
        execute=execute,
        min_settled_paper_for_recalibration=min_settled_paper_for_recalibration,
        min_settled_actual_for_recalibration=min_settled_actual_for_recalibration,
        policy_cooldown_days=policy_cooldown_days,
        retrain_cooldown_days=retrain_cooldown_days,
        negative_paper_roi_pct=negative_paper_roi_pct,
        negative_actual_roi_pct=negative_actual_roi_pct,
        min_negative_clv_samples=min_negative_clv_samples,
        negative_clv_threshold_pct=negative_clv_threshold_pct,
        run_backtest_before_recalibrate=run_backtest_before_recalibrate,
        force_recalibrate=force_recalibrate,
        force_retrain=force_retrain,
    )
    store.insert_automation_run("local_cli", "nightly_adapt", "success", request, result)
    typer.echo(json.dumps(result, indent=2, default=str))


@app.command("ingest-weather-forecast")
def ingest_weather_forecast(
    card_date: str = typer.Option(..., "--date", "--card-date"),
    write: bool = typer.Option(False, "--write/--dry-run"),
) -> None:
    """Fetch Open-Meteo forecast snapshots for local games on one date."""
    store = _store()
    target_date = _parse_date_option(card_date, "date")
    games = store.fetch_games(target_date, target_date)
    if not games:
        payload = MLBStatsClient().fetch_schedule(target_date, target_date)
        games = normalize_schedule_games(payload)
        if write:
            store.upsert_games(games)
    records = build_open_meteo_forecast_snapshots(games, forecast_date=target_date)
    inserted = store.insert_weather_snapshots(records) if write else 0
    summary = summarize_weather_snapshots(records)
    summary["missing_ballpark"] = max(0, len(games) - len(records))
    if write:
        store.insert_source_health_run(
            source="open_meteo",
            category="weather",
            status="success",
            metrics=summary,
        )
    typer.echo(
        json.dumps(
            {
                "write": write,
                "date": target_date.isoformat(),
                "games": len(games),
                "inserted": inserted,
                "summary": summary,
            },
            indent=2,
            default=str,
        )
    )


@app.command("ingest-game-context")
def ingest_game_context(
    card_date: str = typer.Option(..., "--date", "--card-date"),
    write: bool = typer.Option(False, "--write/--dry-run"),
    fetch_live: bool = typer.Option(True, "--fetch-live/--schedule-only"),
    full: bool = typer.Option(False, "--full"),
    max_games: int | None = typer.Option(None),
) -> None:
    """Fetch MLB Stats API game context snapshots for pitcher/lineup freshness."""
    store = _store()
    target_date = _parse_date_option(card_date, "date")
    client = MLBStatsClient()
    payload = client.fetch_schedule(target_date, target_date)
    games = normalize_schedule_games(payload)
    if max_games is not None:
        games = games[:max_games]
    if write:
        store.upsert_games(games)
    fetch_full_context = fetch_live or full
    transactions = client.fetch_transactions(target_date, target_date) if fetch_full_context else None
    provider_errors: list[dict[str, Any]] = []
    records = []
    for game in games:
        live = boxscore = linescore = None
        if fetch_full_context:
            game_pk = int(game["mlb_game_pk"])
            live = _safe_mlb_game_payload(
                lambda: client.fetch_game_live(game_pk),
                game_pk=game_pk,
                endpoint="feed/live",
                provider_errors=provider_errors,
            )
            boxscore = _safe_mlb_game_payload(
                lambda: client.fetch_game_boxscore(game_pk),
                game_pk=game_pk,
                endpoint="boxscore",
                provider_errors=provider_errors,
            )
            linescore = _safe_mlb_game_payload(
                lambda: client.fetch_game_linescore(game_pk),
                game_pk=game_pk,
                endpoint="linescore",
                provider_errors=provider_errors,
            )
        records.append(
            build_game_context_snapshot(
                game,
                live_payload=live,
                boxscore_payload=boxscore,
                linescore_payload=linescore,
                transactions_payload=transactions,
            )
        )
    inserted = store.insert_game_context_snapshots(records) if write else 0
    summary = summarize_game_context(records)
    if write:
        store.insert_source_health_run(
            source="mlb_stats_api",
            category="game_context",
            status="success" if not provider_errors else "partial",
            metrics={**summary, "provider_errors": provider_errors[:10]},
        )
    typer.echo(
        json.dumps(
            {
                "write": write,
                "date": target_date.isoformat(),
                "mode": "full" if fetch_full_context else "schedule_only",
                "inserted": inserted,
                "summary": summary,
                "provider_errors": provider_errors[:10],
            },
            indent=2,
            default=str,
        )
    )


@app.command("backtest-runline")
def backtest_runline(
    odds_table: str = typer.Option("stg_mlb_historical_odds"),
    artifact_root: str = typer.Option("data/artifacts/backtests"),
    record_db: bool = typer.Option(True, "--record-db/--no-record-db"),
) -> None:
    """Build runline coverage diagnostics; cards stay disabled until a margin model exists."""
    settings = load_settings()
    result = build_runline_backtest_diagnostics(
        settings.duckdb_path,
        odds_table=odds_table,
        artifact_root=Path(artifact_root),
    )
    backtest_run_id = None
    if record_db:
        backtest_run_id = _store().insert_backtest_run(
            "runline_diagnostics",
            config={"odds_table": odds_table, "model_enabled": False},
            metrics=result.metrics,
        )
    typer.echo(
        json.dumps(
            {
                "backtest_run_id": backtest_run_id,
                "artifact_dir": str(result.artifact_dir),
                "summary_artifact": str(result.summary_artifact),
                "metrics": result.metrics,
            },
            indent=2,
            default=str,
        )
    )


@app.command("audit-source-health")
def audit_source_health(
    max_age_minutes: int = typer.Option(120),
    write: bool = typer.Option(True, "--write/--dry-run"),
) -> None:
    """Audit latest source snapshots and log source-health rows."""
    store = _store()
    checks = _source_health_checks(store, max_age_minutes=max_age_minutes)
    inserted = 0
    if write:
        for check in checks:
            store.insert_source_health_run(**check)
            inserted += 1
    typer.echo(json.dumps({"write": write, "inserted": inserted, "checks": checks}, indent=2, default=str))


@app.command("probe-supplemental-providers")
def probe_supplemental_providers(
    record: bool = typer.Option(False, "--record/--read-only"),
) -> None:
    """Probe configured free-tier capabilities without exposing credentials."""
    settings = load_settings()
    store = _store()
    result = capability_probe(settings, store=store)
    if record:
        for provider, payload in result.items():
            store.insert_source_health_run(
                source=provider,
                category="capability_probe",
                status=str(payload.get("status") or "unknown"),
                metrics={key: value for key, value in payload.items() if key != "error"},
                error=payload.get("error"),
            )
    typer.echo(json.dumps({"recorded": record, "providers": result}, indent=2, default=str))


@app.command("odds-credit-status")
def odds_credit_status() -> None:
    """Show the locally reconciled Odds API allowance without network I/O."""

    settings = load_settings()
    store = _store()
    status = store.fetch_provider_credit_summary(
        provider="the_odds_api",
        as_of=datetime.now(timezone.utc),
    )
    status["configured_monthly_limit"] = settings.the_odds_api_monthly_budget
    status["configured_daily_limit"] = settings.the_odds_api_daily_budget
    status["protected_reserve"] = settings.the_odds_api_protected_reserve
    status["network_request_made"] = False
    typer.echo(json.dumps(status, indent=2, default=str))


@app.command("run-daily")
def run_daily(
    card_date: str = typer.Option(...),
    ingest_start_date: str | None = typer.Option(None),
    ingest_end_date: str | None = typer.Option(None),
    send_telegram: bool = typer.Option(True, "--send-telegram/--no-send-telegram"),
    sync_supabase: bool | None = typer.Option(None),
    use_odds: bool = typer.Option(True, "--use-odds/--no-odds"),
    use_trained_model: bool = typer.Option(True, "--use-trained-model/--baseline-model"),
    use_polymarket: bool = typer.Option(True, "--use-polymarket/--no-polymarket"),
    refresh_context: bool = typer.Option(True, "--refresh-context/--no-refresh-context"),
    telegram_notification_key: str | None = typer.Option(None, hidden=True),
    provider_stage: str = typer.Option("morning", hidden=True),
) -> None:
    """Run the local daily analysis pipeline and write the card to the dashboard database."""
    settings = load_settings()
    store = _store()
    card_day = _parse_date_option(card_date, "card-date")
    timestamp = datetime.now(timezone.utc)
    ingest_start = (
        _parse_date_option(ingest_start_date, "ingest-start-date")
        if ingest_start_date
        else None
    )
    ingest_end = (
        _parse_date_option(ingest_end_date, "ingest-end-date")
        if ingest_end_date
        else None
    )
    request = {
        "card_date": card_day.isoformat(),
        "ingest_start_date": ingest_start.isoformat() if ingest_start else None,
        "ingest_end_date": ingest_end.isoformat() if ingest_end else None,
        "send_telegram": send_telegram,
        "use_odds": use_odds,
        "use_trained_model": use_trained_model,
        "use_polymarket": use_polymarket,
        "refresh_context": refresh_context,
        "telegram_notification_key": telegram_notification_key,
        "provider_stage": provider_stage,
    }

    result: dict[str, object] = {}
    refresh_failed = False
    if refresh_context:
        try:
            result["pregame_refresh"] = refresh_pregame_context(store, card_day).as_dict()
        except Exception as exc:
            refresh_failed = True
            result["pregame_refresh"] = {
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
            }
    if ingest_start and ingest_end:
        result["ingest"] = ingest_mlb_schedule(store, ingest_start, ingest_end)

    canonical_games = store.fetch_games(card_day, card_day)
    provider_intake = collect_provider_intake(
        settings=settings,
        store=store,
        card_date=card_day,
        canonical_games=canonical_games,
        stage=provider_stage,
        as_of=timestamp,
    )
    supplemental_context = collect_supplemental_context(
        settings=settings,
        store=store,
        card_date=card_day,
        as_of=timestamp,
    )
    provider_intake["canonical_refresh"] = result.get("pregame_refresh") or {}
    provider_intake["supplemental_context"] = supplemental_context
    result["provider_intake"] = provider_intake
    result["supplemental_context"] = supplemental_context

    odds_events: list[dict] | None = None
    pricing_provider = "unavailable"
    primary_error: str | None = None
    if use_odds:
        try:
            odds_events, odds_usage = _fetch_current_odds(
                settings,
                store,
                card_date=card_day,
                snapshot_role=provider_stage,
                fetched_at=timestamp,
            )
            pricing_provider = "the_odds_api"
            result["odds"] = {
                "events": len(odds_events) if odds_events is not None else 0,
                "usage": odds_usage,
                "source": "live_primary",
                "network_request_made": True,
                "primary_network_request_made": True,
            }
        except (OddsQuotaBlocked, TheOddsAPIRequestError) as exc:
            primary_error = f"{type(exc).__name__}: {exc}"

    if not odds_events:
        auxiliary_quotes = list(provider_intake.get("auxiliary_odds") or [])
        auxiliary_events = sharpapi_quotes_to_odds_events(auxiliary_quotes)
        if auxiliary_events:
            odds_events = auxiliary_events
            pricing_provider = "sharpapi"
            result["odds"] = {
                "events": len(auxiliary_events),
                "usage": (provider_intake.get("providers") or {}).get("sharpapi", {}).get(
                    "provider_usage"
                ),
                "source": "sharpapi_shadow",
                "primary_error": primary_error,
                "network_request_made": True,
                "primary_network_request_made": False,
            }

    if not odds_events:
        auxiliary_events = sportsgameodds_quotes_to_odds_events(
            list(provider_intake.get("auxiliary_odds") or [])
        )
        if auxiliary_events:
            odds_events = auxiliary_events
            pricing_provider = "sportsgameodds"
            result["odds"] = {
                "events": len(auxiliary_events),
                "usage": (provider_intake.get("providers") or {}).get(
                    "sportsgameodds", {}
                ).get("quota"),
                "source": "sportsgameodds_shadow",
                "primary_error": primary_error,
                "network_request_made": True,
                "primary_network_request_made": False,
            }

    if not odds_events:
        cached_odds = store.fetch_latest_raw_payload(
            provider="the_odds_api",
            endpoint="/v4/sports/baseball_mlb/odds",
            fetched_after=datetime.combine(card_day, time.min, tzinfo=timezone.utc),
        )
        cached_payload = cached_odds.get("payload") if cached_odds else {}
        cached_events = cached_payload.get("events") if isinstance(cached_payload, dict) else None
        odds_events = cached_events if isinstance(cached_events, list) else None
        pricing_provider = "the_odds_api_cached" if cached_odds else "unavailable"
        result["odds"] = {
            "events": len(odds_events) if odds_events is not None else 0,
            "usage": cached_payload.get("usage") if isinstance(cached_payload, dict) else None,
            "source": "cached_primary" if cached_odds else "unavailable",
            "fetched_at": (
                cached_odds["fetched_at"].isoformat() if cached_odds else None
            ),
            "primary_error": primary_error,
            "network_request_made": False,
            "primary_network_request_made": False,
        }

    provider_intake["pricing_provider"] = pricing_provider

    model_run_id, model_artifact = resolve_trained_model(store, enabled=use_trained_model)
    runline_model_run_id, runline_model_artifact = resolve_runline_model(
        store,
        enabled=use_trained_model,
    )
    result["model"] = model_echo(model_run_id, model_artifact)
    result["runline_model"] = runline_model_echo(
        runline_model_run_id,
        runline_model_artifact,
    )
    card = score_daily_card_with_odds(
        store.fetch_games(None, card_day),
        card_day,
        odds_events=odds_events,
        bankroll=settings.bankroll,
        model_artifact=model_artifact,
        runline_model_artifact=runline_model_artifact,
        weather_by_game=store.fetch_latest_weather(card_day),
        as_of=timestamp,
    )
    polymarket_result = None
    if use_polymarket and settings.polymarket_enabled:
        polymarket_result = ingest_polymarket_mlb(
            settings=settings,
            store=store,
            card_date=card_day,
            write=True,
        )
        card = attach_polymarket_references_to_card(card, polymarket_result)
        result["polymarket"] = {
            "coverage": polymarket_result["coverage"],
            "writes": polymarket_result["writes"],
            "provider_errors": polymarket_result["provider_errors"][:10],
        }
    card = apply_paper_gate_to_card(card, policy=_active_ev_policy(store))
    card = _apply_model_tightening(card, store, card_day)
    card = apply_provider_diagnostics_to_card(
        card,
        provider_intake,
        shadow_mode=settings.supplemental_provider_shadow_mode,
    )
    if pricing_provider not in {"the_odds_api"}:
        card = force_non_actionable_for_operational_failure(
            card,
            reason=f"unpromoted_pricing_provider:{pricing_provider}",
        )
    if refresh_failed:
        card = force_non_actionable_for_operational_failure(
            card,
            reason="pregame_refresh_failed",
        )
    card = attach_paper_tracking(card)
    card_id = store.insert_recommendation_card(card)
    store.insert_predictions(
        model_run_id,
        card["predictions"],
        datetime.fromisoformat(card["as_of"]),
        runline_model_run_id=runline_model_run_id,
    )
    paper_bets_inserted = store.insert_paper_bets_from_card(
        card_id,
        model_run_id,
        card,
        runline_model_run_id=runline_model_run_id,
    )
    card = attach_paper_tracking(card, inserted=paper_bets_inserted)
    store.update_recommendation_card(card_id, card)
    result["card_id"] = card_id
    result["card_status"] = card["status"]
    result["card_summary"] = card["summary"]
    result["paper_bets"] = {"inserted": paper_bets_inserted}

    if send_telegram:
        if settings.telegram_bot_token and settings.telegram_chat_id:
            message = format_card_for_telegram(card)
            result["telegram"] = deliver_telegram_message(
                store=store,
                bot_token=settings.telegram_bot_token,
                chat_id=settings.telegram_chat_id,
                message_type="daily_card",
                text=message,
                notification_key=telegram_notification_key,
            )
        else:
            result["telegram"] = {"status": "skipped_missing_config"}

    should_sync_supabase = (
        settings.supabase_sync_enabled if sync_supabase is None else sync_supabase
    )
    if should_sync_supabase:
        supabase_response = _supabase_client().insert(
            settings.supabase_log_table,
            build_log_record("daily_card", {"request": request, "result": result, "card": card}),
        )
        result["supabase"] = {"rows": len(supabase_response)}

    store.insert_automation_run("local_cli", "run_daily", "success", request, result)
    typer.echo(result)


@app.command("settle-paper-bets")
def settle_paper_bets(
    bet_date: str = typer.Option(..., "--date"),
) -> None:
    """Refresh game results and settle open paper bets for one MLB date."""
    store = _store()
    target_date = _parse_date_option(bet_date, "date")
    request = {"date": target_date.isoformat()}
    ingest_result = ingest_mlb_schedule(store, target_date, target_date)
    games = store.fetch_games(target_date, target_date)
    open_bets = store.fetch_open_paper_bets(target_date)
    settlements = build_paper_bet_settlements(open_bets, games)
    settled_count = store.settle_paper_bets(settlements)
    all_bets = store.fetch_paper_bets(target_date)
    result = {
        "ingest": ingest_result,
        "open_bets": len(open_bets),
        "settlement_candidates": len(settlements),
        "settled": settled_count,
        "summary": summarize_paper_bets(all_bets),
    }
    store.insert_automation_run("local_cli", "settle_paper_bets", "success", request, result)
    typer.echo(json.dumps(result, indent=2, default=str))


@app.command("backfill-actual-bets")
def backfill_actual_bets(
    start_date: str = typer.Option(...),
    end_date: str = typer.Option(...),
    latest_card_only: bool = typer.Option(True, "--latest-card-only/--all-priced-cards"),
) -> None:
    """Backfill actual-bet ledger rows from latest cards plus locked manual overrides."""
    store = _store()
    start = _parse_date_option(start_date, "start-date")
    end = _parse_date_option(end_date, "end-date")
    if end < start:
        raise typer.BadParameter("end-date must be greater than or equal to start-date")

    request = {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "latest_card_only": latest_card_only,
    }
    ingest_result = ingest_mlb_schedule(store, start, end)
    games = store.fetch_games(start, end)
    cards = store.fetch_recommendation_cards(start, end)
    records: list[dict] = []
    source_counts: dict[str, int] = {}

    for day in _date_range(start, end):
        if day == date(2026, 6, 5):
            day_records = build_june_5_2026_actual_backfill_records(
                [game for game in games if str(game.get("game_date")) == day.isoformat()]
            )
            source_counts[day.isoformat()] = len(day_records)
            records.extend(day_records)
            continue

        card_rows = [
            row for row in cards if str(row.get("card_date") or "") == day.isoformat()
        ]
        selected_cards = select_latest_priced_cards(
            card_rows,
            latest_card_only=latest_card_only,
        )
        day_records = []
        for row in selected_cards:
            day_records.extend(
                build_actual_bet_records_from_card_row(row, source_type="card_backfill")
            )
        source_counts[day.isoformat()] = len(day_records)
        records.extend(day_records)

    inserted = store.insert_actual_bets(records)
    all_bets = store.fetch_actual_bets(start_date=start, end_date=end)
    result = {
        "ingest": ingest_result,
        "candidate_records": len(records),
        "inserted": inserted,
        "by_date": source_counts,
        "summary": summarize_actual_bets(all_bets),
    }
    store.insert_automation_run("local_cli", "backfill_actual_bets", "success", request, result)
    typer.echo(json.dumps(result, indent=2, default=str))


@app.command("settle-actual-bets")
def settle_actual_bets(
    bet_date: str = typer.Option(..., "--date"),
) -> None:
    """Refresh game results and settle open actual bets for one MLB date."""
    store = _store()
    target_date = _parse_date_option(bet_date, "date")
    request = {"date": target_date.isoformat()}
    ingest_result = ingest_mlb_schedule(store, target_date, target_date)
    games = store.fetch_games(target_date, target_date)
    open_bets = store.fetch_open_actual_bets(target_date)
    settlements = build_actual_bet_settlements(open_bets, games)
    settled_count = store.settle_actual_bets(settlements)
    all_bets = store.fetch_actual_bets(target_date)
    result = {
        "ingest": ingest_result,
        "open_bets": len(open_bets),
        "settlement_candidates": len(settlements),
        "settled": settled_count,
        "summary": summarize_actual_bets(all_bets),
    }
    store.insert_automation_run("local_cli", "settle_actual_bets", "success", request, result)
    typer.echo(json.dumps(result, indent=2, default=str))


@app.command("supabase-log-test")
def supabase_log_test() -> None:
    """Write a small test event to the configured Supabase log table."""
    settings = load_settings()
    response = _supabase_client().insert(
        settings.supabase_log_table,
        build_log_record("connection_test", {"ok": True}),
    )
    typer.echo({"ok": True, "rows": len(response), "table": settings.supabase_log_table})


@app.command("run-scheduler-cycle")
def run_scheduler_cycle_command(
    as_of: str | None = typer.Option(None, help="Timezone-aware ISO-8601 test clock."),
    execute: bool = typer.Option(False, "--execute/--dry-run"),
) -> None:
    """Plan or execute one idempotent scheduler cycle."""
    config = SchedulerConfig.from_env()
    timestamp = _parse_scheduler_datetime(as_of, config) if as_of else datetime.now(timezone.utc)
    report = execute_scheduler_cycle(
        _store(),
        _CliSchedulerOperations(),
        as_of=timestamp,
        config=config,
        execute=execute,
    )
    typer.echo(json.dumps(report, indent=2, default=str))


@app.command("scheduler-status")
def scheduler_status() -> None:
    """Show jobs currently due without claiming or executing them."""
    config = SchedulerConfig.from_env()
    report = execute_scheduler_cycle(
        _store(),
        _CliSchedulerOperations(),
        as_of=datetime.now(timezone.utc),
        config=config,
        execute=False,
    )
    typer.echo(json.dumps(report, indent=2, default=str))


@app.command("scheduler")
def scheduler_command() -> None:
    """Run the resilient game-relative scheduler loop."""
    config = SchedulerConfig.from_env()

    def log_cycle(report: dict[str, Any]) -> None:
        if report["due"] or report["failed"]:
            typer.echo(json.dumps(report, default=str))

    run_scheduler_loop(
        _store(),
        _CliSchedulerOperations(),
        config=config,
        on_cycle=log_cycle,
    )


@app.command()
def serve(
    host: str = "127.0.0.1",
    port: int = 8000,
    reload: bool = typer.Option(False, "--reload/--no-reload"),
) -> None:
    """Run the local signed worker API."""
    try:
        validate_worker_secret(load_settings().local_worker_secret)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="LOCAL_WORKER_SECRET") from exc
    uvicorn.run("mlb_betting_bot.worker:app", host=host, port=port, reload=reload)


class _CliSchedulerOperations:
    """Narrow adapter around existing CLI operations; no subprocesses are spawned."""

    def refresh_and_score(
        self,
        *,
        card_date: date,
        stage: str,
        notify: bool,
        notification_key: str | None = None,
    ) -> dict[str, Any]:
        settings = load_settings()
        use_primary_odds = stage in settings.the_odds_api_scheduled_stages
        run_daily(
            card_date=card_date.isoformat(),
            ingest_start_date=None,
            ingest_end_date=None,
            send_telegram=notify,
            sync_supabase=None,
            use_odds=use_primary_odds,
            use_trained_model=True,
            use_polymarket=True,
            refresh_context=True,
            telegram_notification_key=notification_key,
            provider_stage=stage,
        )
        return {
            "stage": stage,
            "card_date": card_date.isoformat(),
            "notify": notify,
            "notification_key": notification_key,
            "primary_odds_requested": use_primary_odds,
        }

    def collect_closing_lines(
        self,
        *,
        card_date: date,
        game_pks: tuple[int, ...] = (),
    ) -> dict[str, Any]:
        collect_closing_lines(
            bet_date=card_date.isoformat(),
            markets=["h2h", "spreads", "totals"],
            write=True,
            fetch=True,
            game_pks=list(game_pks),
        )
        return {
            "card_date": card_date.isoformat(),
            "game_pks": list(game_pks),
            "closing_lines": "completed",
        }

    def nightly(self, *, card_date: date) -> dict[str, Any]:
        settle_paper_bets(bet_date=card_date.isoformat())
        settle_actual_bets(bet_date=card_date.isoformat())
        nightly_learn_report(
            report_date=card_date.isoformat(),
            lookback_days=7,
            clv_days=45,
        )
        return {"card_date": card_date.isoformat(), "nightly": "completed"}


def _parse_scheduler_datetime(raw: str, config: SchedulerConfig) -> datetime:
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=config.timezone) if parsed.tzinfo is None else parsed


def _store() -> PostgresStore:
    settings = load_settings()
    if not settings.database_url:
        raise typer.BadParameter("DATABASE_URL is required")
    return PostgresStore(settings.database_url)


def _supabase_client() -> SupabaseClient:
    settings = load_settings()
    if not settings.supabase_url or not settings.supabase_key:
        raise typer.BadParameter("SUPABASE_URL and SUPABASE_KEY are required")
    return SupabaseClient(settings.supabase_url, settings.supabase_key)


def _record_historical_ingestion(
    store: PostgresStore,
    source,
    result: dict,
) -> str:
    run_id = store.insert_historical_source_run(
        source_id=source.source_id,
        provider=source.provider,
        status="success",
        params=result["params"],
        result={
            "run_dir": result["run_dir"],
            "downloaded_artifacts": len(result["downloaded_artifacts"]),
            "extracted_artifacts": len(result["extracted_artifacts"]),
            "duckdb_tables": result["duckdb_tables"],
        },
        artifact_uri=result["run_dir"],
    )
    store.insert_historical_source_artifacts(
        run_id,
        source.source_id,
        "downloaded",
        result["downloaded_artifacts"],
    )
    store.insert_historical_source_artifacts(
        run_id,
        source.source_id,
        "extracted",
        result["extracted_artifacts"],
    )
    return run_id


def _parse_date_option(value: str, option_name: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise typer.BadParameter(f"{option_name} must use YYYY-MM-DD format") from exc


def _date_range(start: date, end: date):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def _normalize_polymarket_market_types(values: list[str]) -> list[str]:
    normalized: list[str] = []
    for value in values:
        for item in str(value).split(","):
            market_type = item.strip().lower()
            if not market_type:
                continue
            if market_type not in {"moneyline", "total"}:
                raise typer.BadParameter("market-types supports moneyline,total in v1")
            normalized.append(market_type)
    return normalized or ["moneyline", "total"]


def _normalize_odds_markets(values: list[str]) -> list[str]:
    normalized: list[str] = []
    allowed = {"h2h", "totals", "spreads"}
    for value in values:
        for item in str(value).split(","):
            market = item.strip().lower()
            if not market:
                continue
            if market not in allowed:
                raise typer.BadParameter("markets supports h2h,totals,spreads")
            normalized.append(market)
    return normalized or ["h2h", "spreads", "totals"]


def _odds_markets_for_bets(bets: list[dict[str, Any]]) -> set[str]:
    mapping = {
        "side": "h2h",
        "moneyline": "h2h",
        "runline": "spreads",
        "spread": "spreads",
        "total": "totals",
        "totals": "totals",
    }
    return {
        mapping[market_type]
        for bet in bets
        if (market_type := str(bet.get("market_type") or "").lower()) in mapping
    }


def _active_ev_policy(store: PostgresStore):
    try:
        return ev_policy_from_store_row(store.active_ev_policy_run())
    except Exception:
        return default_ev_policy()


def _apply_model_tightening(
    card: dict[str, Any],
    store: PostgresStore,
    card_date: date,
) -> dict[str, Any]:
    try:
        context_by_game = store.fetch_latest_game_context(card_date)
        clv_trends = store.fetch_clv_trends()
    except Exception:
        context_by_game = {}
        clv_trends = {}
    return apply_tightening_to_card(
        card,
        context_by_game=context_by_game,
        clv_trends=clv_trends,
        as_of=datetime.fromisoformat(str(card["as_of"]).replace("Z", "+00:00")),
    )


def build_nightly_learning_report(
    store: PostgresStore,
    *,
    target_date: date,
    lookback_days: int = 7,
    clv_days: int = 45,
) -> dict[str, Any]:
    window_start = target_date - timedelta(days=lookback_days - 1)
    paper_day = store.fetch_paper_bets(target_date)
    actual_day = store.fetch_actual_bets(target_date)
    paper_window = store.fetch_paper_bets(start_date=window_start, end_date=target_date)
    actual_window = store.fetch_actual_bets(start_date=window_start, end_date=target_date)
    active_policy = store.active_ev_policy_run()
    latest_model = store.latest_model_run(MART_TARGET)
    latest_backtest = store.latest_backtest_run(HISTORICAL_ODDS_BACKTEST_NAME)
    clv_trends = store.fetch_clv_trends(days=clv_days)

    paper_day_summary = summarize_paper_bets(paper_day)
    actual_day_summary = summarize_actual_bets(actual_day)
    paper_window_summary = summarize_paper_bets(paper_window)
    actual_window_summary = summarize_actual_bets(actual_window)

    return {
        "report_date": target_date.isoformat(),
        "lookback_days": lookback_days,
        "clv_days": clv_days,
        "paper": {
            "day": paper_day_summary,
            "lookback": paper_window_summary,
            "by_market_day": _market_summary(paper_day, odds_key="odds"),
            "by_market_lookback": _market_summary(paper_window, odds_key="odds"),
        },
        "actual": {
            "day": actual_day_summary,
            "lookback": actual_window_summary,
            "by_market_day": _market_summary(actual_day, odds_key="entry_odds"),
            "by_market_lookback": _market_summary(actual_window, odds_key="entry_odds"),
        },
        "clv": {
            "window_days": clv_days,
            "trends": _sorted_clv_trends(clv_trends),
        },
        "policy": _policy_snapshot(active_policy),
        "model": _model_snapshot(latest_model),
        "backtest": _backtest_snapshot(latest_backtest),
        "learning_notes": _build_learning_notes(
            target_date=target_date,
            paper_day=paper_day_summary,
            actual_day=actual_day_summary,
            paper_window=paper_window_summary,
            actual_window=actual_window_summary,
            clv_trends=clv_trends,
        ),
    }


def _market_summary(bets: list[dict[str, Any]], *, odds_key: str) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for bet in bets:
        market = str(bet.get("market") or "unknown")
        entry = grouped.setdefault(
            market,
            {
                "market": market,
                "bets": 0,
                "settled": 0,
                "open": 0,
                "wins": 0,
                "losses": 0,
                "pushes": 0,
                "voids": 0,
                "net_units": 0.0,
                "avg_ev_pct": 0.0,
                "_ev_count": 0,
            },
        )
        entry["bets"] += 1
        status = str(bet.get("status") or "")
        result = str(bet.get("result") or "")
        if status == "open":
            entry["open"] += 1
        if result in {"win", "loss", "push"}:
            entry["settled"] += 1
        if result == "win":
            entry["wins"] += 1
        elif result == "loss":
            entry["losses"] += 1
        elif result == "push":
            entry["pushes"] += 1
        elif result == "void":
            entry["voids"] += 1
        entry["net_units"] += float(bet.get("profit_units") or 0)
        ev_pct = bet.get("ev_pct")
        if ev_pct not in (None, ""):
            entry["avg_ev_pct"] += float(ev_pct)
            entry["_ev_count"] += 1

    rows = []
    for row in grouped.values():
        ev_count = int(row.pop("_ev_count"))
        row["net_units"] = round(float(row["net_units"]), 4)
        row["avg_ev_pct"] = round(float(row["avg_ev_pct"]) / ev_count, 4) if ev_count else None
        rows.append(row)
    return sorted(rows, key=lambda row: row["market"])


def _sorted_clv_trends(clv_trends: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for key, trend in clv_trends.items():
        rows.append(
            {
                "key": key,
                "market": trend.get("market"),
                "side": trend.get("side"),
                "samples": int(trend.get("samples") or 0),
                "avg_clv_implied_delta_pct": float(trend.get("avg_clv_implied_delta_pct") or 0),
                "positive_clv_count": int(trend.get("positive_clv_count") or 0),
            }
        )
    return sorted(
        rows,
        key=lambda row: (row["avg_clv_implied_delta_pct"], row["samples"]),
        reverse=True,
    )


def _policy_snapshot(policy_row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not policy_row:
        return None
    policy = ev_policy_from_store_row(policy_row)
    return {
        "policy_id": policy_row.get("id"),
        "policy_version": policy.version,
        "source": policy.source,
        "tracked_thresholds": policy.tracked_thresholds,
        "watchlist_thresholds": policy.watchlist_thresholds,
        "min_sample": policy.min_sample,
        "max_odds_age_minutes": policy.max_odds_age_minutes,
        "created_at": policy_row.get("created_at"),
    }


def _model_snapshot(model_row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not model_row:
        return None
    return {
        "model_run_id": model_row.get("id"),
        "model_name": model_row.get("model_name"),
        "model_version": model_row.get("model_version"),
        "target": model_row.get("target"),
        "metrics": model_row.get("metrics"),
        "created_at": model_row.get("created_at"),
        "artifact_uri": model_row.get("artifact_uri"),
    }


def _backtest_snapshot(backtest_row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not backtest_row:
        return None
    metrics = backtest_row.get("metrics") or {}
    all_window = (metrics.get("windows") or {}).get("all") or {}
    return {
        "backtest_run_id": backtest_row.get("id"),
        "name": backtest_row.get("name"),
        "created_at": backtest_row.get("created_at"),
        "simulated_bets": all_window.get("bets"),
        "roi_pct": all_window.get("roi_pct"),
        "hit_rate": all_window.get("hit_rate"),
        "net_units": all_window.get("net_units"),
    }


def _build_learning_notes(
    *,
    target_date: date,
    paper_day: dict[str, Any],
    actual_day: dict[str, Any],
    paper_window: dict[str, Any],
    actual_window: dict[str, Any],
    clv_trends: dict[str, dict[str, Any]],
) -> list[str]:
    notes: list[str] = []
    if paper_day.get("settled", 0):
        notes.append(
            f"Paper bets for {target_date.isoformat()} settled {paper_day['wins']}-{paper_day['losses']}-{paper_day['pushes']} with {paper_day['roi_pct']:.2f}% ROI."
        )
    else:
        notes.append(f"No paper bets settled for {target_date.isoformat()}; wait for results before changing thresholds.")

    if actual_day.get("settled", 0):
        notes.append(
            f"Actual bets for {target_date.isoformat()} settled {actual_day['wins']}-{actual_day['losses']}-{actual_day['pushes']} with {actual_day['roi_pct']:.2f}% ROI."
        )
    else:
        notes.append(f"No actual bets settled for {target_date.isoformat()}.")

    if paper_window.get("settled", 0):
        notes.append(
            f"Paper lookback is {paper_window['wins']}-{paper_window['losses']}-{paper_window['pushes']} across {paper_window['settled']} settled bets for {paper_window['roi_pct']:.2f}% ROI."
        )
    if actual_window.get("settled", 0):
        notes.append(
            f"Actual lookback is {actual_window['wins']}-{actual_window['losses']}-{actual_window['pushes']} across {actual_window['settled']} settled bets for {actual_window['roi_pct']:.2f}% ROI."
        )

    strongest = _strongest_clv_signal(clv_trends, positive=True)
    weakest = _strongest_clv_signal(clv_trends, positive=False)
    if strongest:
        notes.append(
            f"Best recent CLV signal is {strongest['key']} at {strongest['avg_clv_implied_delta_pct']:.2f}% across {strongest['samples']} samples."
        )
    if weakest:
        notes.append(
            f"Weakest recent CLV signal is {weakest['key']} at {weakest['avg_clv_implied_delta_pct']:.2f}% across {weakest['samples']} samples."
        )
    return notes


def _strongest_clv_signal(
    clv_trends: dict[str, dict[str, Any]],
    *,
    positive: bool,
) -> dict[str, Any] | None:
    rows = _sorted_clv_trends(clv_trends)
    filtered = [
        row for row in rows
        if row["samples"] > 0 and ((row["avg_clv_implied_delta_pct"] > 0) if positive else (row["avg_clv_implied_delta_pct"] < 0))
    ]
    if not filtered:
        return None
    return filtered[0] if positive else filtered[-1]


def run_nightly_adaptation(
    *,
    settings,
    store: PostgresStore,
    target_date: date,
    lookback_days: int,
    clv_days: int,
    execute: bool,
    min_settled_paper_for_recalibration: int,
    min_settled_actual_for_recalibration: int,
    policy_cooldown_days: int,
    retrain_cooldown_days: int,
    negative_paper_roi_pct: float,
    negative_actual_roi_pct: float,
    min_negative_clv_samples: int,
    negative_clv_threshold_pct: float,
    run_backtest_before_recalibrate: bool,
    force_recalibrate: bool,
    force_retrain: bool,
) -> dict[str, Any]:
    report = build_nightly_learning_report(
        store,
        target_date=target_date,
        lookback_days=lookback_days,
        clv_days=clv_days,
    )
    mart_snapshot = _duckdb_table_snapshot(settings.duckdb_path, "mart_mlb_game_backtest")
    backtest_input_snapshot = _duckdb_table_snapshot(settings.duckdb_path, "stg_mlb_historical_odds")
    adaptation = evaluate_adaptation_rules(
        report=report,
        mart_snapshot=mart_snapshot,
        backtest_input_snapshot=backtest_input_snapshot,
        min_settled_paper_for_recalibration=min_settled_paper_for_recalibration,
        min_settled_actual_for_recalibration=min_settled_actual_for_recalibration,
        policy_cooldown_days=policy_cooldown_days,
        retrain_cooldown_days=retrain_cooldown_days,
        negative_paper_roi_pct=negative_paper_roi_pct,
        negative_actual_roi_pct=negative_actual_roi_pct,
        min_negative_clv_samples=min_negative_clv_samples,
        negative_clv_threshold_pct=negative_clv_threshold_pct,
        force_recalibrate=force_recalibrate,
        force_retrain=force_retrain,
    )
    execution = {"mode": "dry_run", "steps": []}
    if execute:
        execution = execute_adaptation_plan(
            settings=settings,
            store=store,
            adaptation=adaptation,
            run_backtest_before_recalibrate=run_backtest_before_recalibrate,
        )
    return {
        "report": report,
        "data_freshness": {
            "mart_table": mart_snapshot,
            "historical_odds_table": backtest_input_snapshot,
        },
        "actions": adaptation,
        "execution": execution,
    }


def evaluate_adaptation_rules(
    *,
    report: dict[str, Any],
    mart_snapshot: dict[str, Any] | None,
    backtest_input_snapshot: dict[str, Any] | None,
    min_settled_paper_for_recalibration: int,
    min_settled_actual_for_recalibration: int,
    policy_cooldown_days: int,
    retrain_cooldown_days: int,
    negative_paper_roi_pct: float,
    negative_actual_roi_pct: float,
    min_negative_clv_samples: int,
    negative_clv_threshold_pct: float,
    force_recalibrate: bool,
    force_retrain: bool,
) -> dict[str, Any]:
    today = report["report_date"]
    paper_lookback = report["paper"]["lookback"]
    actual_lookback = report["actual"]["lookback"]
    policy = report.get("policy")
    model = report.get("model")
    backtest = report.get("backtest")
    clv_trends = report["clv"]["trends"]

    paper_signal = (
        int(paper_lookback.get("settled") or 0) >= min_settled_paper_for_recalibration
        and float(paper_lookback.get("roi_pct") or 0) <= negative_paper_roi_pct
    )
    actual_signal = (
        int(actual_lookback.get("settled") or 0) >= min_settled_actual_for_recalibration
        and float(actual_lookback.get("roi_pct") or 0) <= negative_actual_roi_pct
    )
    clv_signal = _negative_clv_signal(
        clv_trends,
        min_samples=min_negative_clv_samples,
        threshold_pct=negative_clv_threshold_pct,
    )
    policy_age_days = _age_days(policy.get("created_at") if policy else None, reference_date=today)
    model_age_days = _age_days(model.get("created_at") if model else None, reference_date=today)
    model_dataset_date_max = (((model or {}).get("metrics") or {}).get("dataset") or {}).get("date_max")
    if not model_dataset_date_max and model:
        model_dataset_date_max = None
    mart_date_max = mart_snapshot.get("date_max") if mart_snapshot else None
    historical_odds_date_max = backtest_input_snapshot.get("date_max") if backtest_input_snapshot else None
    backtest_age_days = _age_days(backtest.get("created_at") if backtest else None, reference_date=today)
    backtest_stale_vs_inputs = bool(backtest and historical_odds_date_max and backtest_age_days is not None and backtest_age_days >= 1)
    new_training_data_available = bool(mart_date_max and (not model_dataset_date_max or mart_date_max > model_dataset_date_max))

    recalibrate_reasons: list[str] = []
    retrain_reasons: list[str] = []

    if force_recalibrate:
        recalibrate_reasons.append("force_recalibrate")
    if not policy:
        recalibrate_reasons.append("no_active_policy")
    if paper_signal:
        recalibrate_reasons.append("negative_paper_roi_signal")
    if actual_signal:
        recalibrate_reasons.append("negative_actual_roi_signal")
    if clv_signal:
        recalibrate_reasons.append("negative_clv_signal")
    if policy_age_days is not None and policy_age_days < policy_cooldown_days and not force_recalibrate:
        recalibrate_reasons = [reason for reason in recalibrate_reasons if reason == "force_recalibrate"]

    if force_retrain:
        retrain_reasons.append("force_retrain")
    if not model:
        retrain_reasons.append("no_existing_model")
    if new_training_data_available:
        retrain_reasons.append("new_mart_training_data")
    if model_age_days is not None and model_age_days < retrain_cooldown_days and not force_retrain:
        retrain_reasons = [reason for reason in retrain_reasons if reason == "force_retrain"]

    should_recalibrate = bool(recalibrate_reasons) and bool(backtest or historical_odds_date_max)
    should_retrain = bool(retrain_reasons)

    return {
        "recalibrate_policy": {
            "should_run": should_recalibrate,
            "reasons": recalibrate_reasons,
            "policy_age_days": policy_age_days,
            "paper_signal": paper_signal,
            "actual_signal": actual_signal,
            "clv_signal": clv_signal,
            "requires_backtest": not bool(backtest),
        },
        "retrain_model": {
            "should_run": should_retrain,
            "reasons": retrain_reasons,
            "model_age_days": model_age_days,
            "new_training_data_available": new_training_data_available,
            "mart_table_date_max": mart_date_max,
            "model_dataset_date_max": model_dataset_date_max,
        },
        "backtest": {
            "latest_available": bool(backtest),
            "age_days": backtest_age_days,
            "stale_vs_input_snapshot": backtest_stale_vs_inputs,
            "historical_odds_date_max": historical_odds_date_max,
        },
    }


def execute_adaptation_plan(
    *,
    settings,
    store: PostgresStore,
    adaptation: dict[str, Any],
    run_backtest_before_recalibrate: bool,
) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    latest_backtest = store.latest_backtest_run(HISTORICAL_ODDS_BACKTEST_NAME)

    if adaptation["retrain_model"]["should_run"]:
        train_result = train_mart_baseline_model(
            settings.duckdb_path,
            table_name="mart_mlb_game_backtest",
            artifact_root=Path("data/artifacts/models"),
        )
        model_run_id = store.insert_model_run(build_model_run_payload(train_result))
        steps.append(
            {
                "step": "retrain_model",
                "status": "success",
                "model_run_id": model_run_id,
                "artifact_dir": str(train_result.artifact_dir),
            }
        )

    if run_backtest_before_recalibrate and adaptation["recalibrate_policy"]["should_run"]:
        backtest_result = run_historical_odds_backtest(
            settings.duckdb_path,
            odds_table="stg_mlb_historical_odds",
            mart_table="mart_mlb_game_backtest",
            output_table="mart_mlb_priced_backtest",
            artifact_root=Path("data/artifacts/backtests"),
        )
        backtest_run_id = store.insert_backtest_run(
            HISTORICAL_ODDS_BACKTEST_NAME,
            config={
                "odds_table": "stg_mlb_historical_odds",
                "mart_table": "mart_mlb_game_backtest",
                "output_table": "mart_mlb_priced_backtest",
                "entry_price": "closing_price",
            },
            metrics=backtest_result.metrics,
        )
        latest_backtest = store.latest_backtest_run(HISTORICAL_ODDS_BACKTEST_NAME)
        steps.append(
            {
                "step": "historical_odds_backtest",
                "status": "success",
                "backtest_run_id": backtest_run_id,
                "artifact_dir": str(backtest_result.artifact_dir),
            }
        )

    if adaptation["recalibrate_policy"]["should_run"]:
        if not latest_backtest:
            steps.append(
                {
                    "step": "recalibrate_policy",
                    "status": "skipped",
                    "reason": "no_historical_backtest_available",
                }
            )
        else:
            metrics = latest_backtest.get("metrics") or {}
            policy = ev_policy_from_backtest_metrics(metrics, min_roi_pct=0.0, min_bets=100)
            policy_metrics = build_ev_policy_metrics(metrics, policy)
            policy_id = store.insert_ev_policy_run(
                policy_version=policy.version,
                source_backtest_run_id=latest_backtest.get("id"),
                config={
                    "min_roi_pct": 0.0,
                    "min_sample": 100,
                    "max_odds_age_minutes": policy.max_odds_age_minutes,
                    "source": policy.source,
                },
                thresholds={
                    "tracked_thresholds": policy.tracked_thresholds,
                    "watchlist_thresholds": policy.watchlist_thresholds,
                },
                metrics=policy_metrics,
                active=True,
            )
            steps.append(
                {
                    "step": "recalibrate_policy",
                    "status": "success",
                    "policy_id": policy_id,
                    "policy_version": policy.version,
                }
            )

    return {"mode": "execute", "steps": steps}


def _duckdb_table_snapshot(duckdb_path: Path, table_name: str) -> dict[str, Any] | None:
    try:
        with duckdb.connect(str(duckdb_path), read_only=True) as conn:
            row = conn.execute(
                f'SELECT min(game_date), max(game_date), count(*) FROM "{table_name}"'
            ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    return {
        "table": table_name,
        "date_min": row[0].isoformat() if hasattr(row[0], "isoformat") else row[0],
        "date_max": row[1].isoformat() if hasattr(row[1], "isoformat") else row[1],
        "rows": int(row[2] or 0),
    }


def _negative_clv_signal(
    clv_trends: list[dict[str, Any]],
    *,
    min_samples: int,
    threshold_pct: float,
) -> dict[str, Any] | None:
    matches = [
        trend
        for trend in clv_trends
        if int(trend.get("samples") or 0) >= min_samples
        and float(trend.get("avg_clv_implied_delta_pct") or 0) <= threshold_pct
    ]
    if not matches:
        return None
    return sorted(matches, key=lambda trend: float(trend.get("avg_clv_implied_delta_pct") or 0))[0]


def _age_days(timestamp: str | None, *, reference_date: str) -> int | None:
    if not timestamp:
        return None
    try:
        created = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00")).date()
        reference = date.fromisoformat(reference_date)
    except ValueError:
        return None
    return (reference - created).days


def _closing_updates_for_bets(
    bets: list[dict[str, Any]],
    snapshots: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    updates: list[dict[str, Any]] = []
    for bet in bets:
        if bet.get("closing_odds") is not None:
            continue
        snapshot = closing_snapshot_for_bet(bet, snapshots)
        if not snapshot:
            continue
        try:
            updates.append(build_closing_update(bet, snapshot))
        except (KeyError, TypeError, ValueError):
            continue
    return updates


def _event_matches_games(event: dict[str, Any], games: list[dict[str, Any]]) -> bool:
    event_home = _normalized_team_name(event.get("home_team"))
    event_away = _normalized_team_name(event.get("away_team"))
    event_time = _optional_datetime(event.get("commence_time"))
    for game in games:
        if _normalized_team_name(game.get("home_team_name")) != event_home:
            continue
        if _normalized_team_name(game.get("away_team_name")) != event_away:
            continue
        game_time = _optional_datetime(game.get("start_time"))
        if event_time is None or game_time is None:
            return True
        if abs((event_time - game_time).total_seconds()) <= 30 * 60:
            return True
    return False


def _events_matching_games(
    events: list[dict[str, Any]],
    games: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [event for event in events if _event_matches_games(event, games)]


def _snapshot_matches_games(snapshot: dict[str, Any], games: list[dict[str, Any]]) -> bool:
    game_pk = snapshot.get("mlb_game_pk")
    if game_pk is not None:
        return any(int(game["mlb_game_pk"]) == int(game_pk) for game in games)
    return _event_matches_games(snapshot, games)


def _normalized_team_name(value: Any) -> str:
    return "".join(character for character in str(value or "").lower() if character.isalnum())


def _optional_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _safe_mlb_game_payload(
    fetch_fn,
    *,
    game_pk: int,
    endpoint: str,
    provider_errors: list[dict[str, Any]],
) -> dict[str, Any] | None:
    try:
        return fetch_fn()
    except Exception as exc:
        provider_errors.append(
            {
                "game_pk": game_pk,
                "endpoint": endpoint,
                "error": str(exc),
            }
        )
        return None


def _fetch_current_odds(
    settings,
    store: PostgresStore,
    *,
    card_date: date,
    snapshot_role: str,
    fetched_at: datetime,
) -> tuple[list[dict] | None, dict[str, int | None] | None]:
    if not settings.the_odds_api_key:
        return None, None
    response = fetch_mlb_odds_with_quota(
        client=TheOddsAPIClient(settings.the_odds_api_key),
        store=store,
        policy=quota_policy_from_settings(settings),
        category=snapshot_role,
        markets=("h2h", "spreads", "totals"),
        requested_at=fetched_at,
    )
    raw_payload_id = store.save_raw_payload(
        provider="the_odds_api",
        endpoint="/v4/sports/baseball_mlb/odds",
        params={
            "regions": "us",
            "markets": "h2h,spreads,totals",
            "odds_format": "american",
            "snapshot_role": snapshot_role,
        },
        payload={"events": response.events, "usage": response.usage},
    )
    records = build_odds_snapshot_records(
        response.events,
        provider="the_odds_api",
        raw_payload_id=raw_payload_id,
        canonical_games=store.fetch_games(card_date, card_date),
        snapshot_role=snapshot_role,
        fetched_at=fetched_at,
    )
    store.insert_odds_snapshots(records)
    store.insert_source_health_run(
        source="the_odds_api",
        category="odds",
        status="success",
        metrics={"summary": summarize_odds_snapshots(records), "usage": response.usage},
    )
    return response.events, response.usage


def _source_health_checks(store: PostgresStore, *, max_age_minutes: int) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    with store._connect() as conn:
        rows = conn.execute(
            """
            SELECT 'the_odds_api' AS source, 'odds' AS category, max(fetched_at) AS last_seen,
                   count(*)::int AS rows
            FROM odds_snapshots
            UNION ALL
            SELECT 'open_meteo', 'weather', max(fetched_at), count(*)::int
            FROM weather_snapshots
            UNION ALL
            SELECT 'mlb_stats_api', 'game_context', max(fetched_at), count(*)::int
            FROM game_context_snapshots
            UNION ALL
            SELECT 'polymarket_us', 'prediction_market', max(fetched_at), count(*)::int
            FROM polymarket_price_snapshots
            UNION ALL
            SELECT provider, 'supplemental_game_data', max(fetched_at), count(*)::int
            FROM provider_game_observations
            GROUP BY provider
            UNION ALL
            SELECT 'supplemental_crawlers', 'supplemental_context', max(fetched_at), count(*)::int
            FROM supplemental_context_signals
            """
        ).fetchall()
    now = datetime.now().astimezone()
    for source, category, last_seen, row_count in rows:
        freshness = None
        status = "missing"
        if last_seen:
            freshness = max(0.0, (now - last_seen.astimezone()).total_seconds() / 60)
            status = "success" if freshness <= max_age_minutes else "stale"
        checks.append(
            {
                "source": source,
                "category": category,
                "status": status,
                "freshness_minutes": round(freshness, 2) if freshness is not None else None,
                "metrics": {"rows": row_count, "max_age_minutes": max_age_minutes},
                "error": None if status != "missing" else "no snapshots found",
            }
        )
    return checks


if __name__ == "__main__":
    app()
