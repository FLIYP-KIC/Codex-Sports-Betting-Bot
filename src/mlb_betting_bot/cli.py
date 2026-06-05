from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import typer
import uvicorn

from mlb_betting_bot.backtesting import DEFAULT_SPLIT, run_baseline_backtest
from mlb_betting_bot.config import load_settings
from mlb_betting_bot.clients.supabase import SupabaseClient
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
from mlb_betting_bot.odds import TheOddsAPIClient
from mlb_betting_bot.scoring import score_daily_card_with_odds
from mlb_betting_bot.storage import PostgresStore
from mlb_betting_bot.supabase_log import build_log_record
from mlb_betting_bot.telegram import format_card_for_telegram, send_telegram_message
from mlb_betting_bot.weather import build_open_meteo_game_weather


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
) -> None:
    """Generate a recommendation-only daily card, using odds when configured."""
    settings = load_settings()
    store = _store()
    card_day = _parse_date_option(card_date, "card-date")
    odds_events, odds_usage = _fetch_current_odds(settings, store) if use_odds else (None, None)
    model_run_id, model_artifact = _resolve_trained_model(store, enabled=use_trained_model)
    card = score_daily_card_with_odds(
        store.fetch_games(None, card_day),
        card_day,
        odds_events=odds_events,
        bankroll=settings.bankroll,
        model_artifact=model_artifact,
    )
    card_id = store.insert_recommendation_card(card)
    store.insert_predictions(model_run_id, card["predictions"], datetime.fromisoformat(card["as_of"]))
    typer.echo(
        {
            "card_id": card_id,
            "status": card["status"],
            "summary": card["summary"],
            "odds_usage": odds_usage,
            "model": _model_echo(model_run_id, model_artifact),
        }
    )


@app.command("run-daily")
def run_daily(
    card_date: str = typer.Option(...),
    ingest_start_date: str | None = typer.Option(None),
    ingest_end_date: str | None = typer.Option(None),
    send_telegram: bool = typer.Option(False),
    sync_supabase: bool | None = typer.Option(None),
    use_odds: bool = typer.Option(True, "--use-odds/--no-odds"),
    use_trained_model: bool = typer.Option(True, "--use-trained-model/--baseline-model"),
) -> None:
    """Run the local daily analysis pipeline and write the card to the dashboard database."""
    settings = load_settings()
    store = _store()
    card_day = _parse_date_option(card_date, "card-date")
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
    }

    result: dict[str, object] = {}
    if ingest_start and ingest_end:
        result["ingest"] = ingest_mlb_schedule(store, ingest_start, ingest_end)

    odds_events: list[dict] | None = None
    if use_odds:
        odds_events, odds_usage = _fetch_current_odds(settings, store)
        result["odds"] = {
            "events": len(odds_events) if odds_events is not None else 0,
            "usage": odds_usage,
        }

    model_run_id, model_artifact = _resolve_trained_model(store, enabled=use_trained_model)
    result["model"] = _model_echo(model_run_id, model_artifact)
    card = score_daily_card_with_odds(
        store.fetch_games(None, card_day),
        card_day,
        odds_events=odds_events,
        bankroll=settings.bankroll,
        model_artifact=model_artifact,
    )
    card_id = store.insert_recommendation_card(card)
    store.insert_predictions(model_run_id, card["predictions"], datetime.fromisoformat(card["as_of"]))
    result["card_id"] = card_id
    result["card_status"] = card["status"]
    result["card_summary"] = card["summary"]

    if send_telegram:
        if not settings.telegram_bot_token or not settings.telegram_chat_id:
            raise typer.BadParameter("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required")
        message = format_card_for_telegram(card)
        telegram_response = send_telegram_message(
            settings.telegram_bot_token,
            settings.telegram_chat_id,
            message,
        )
        message_id = str((telegram_response.get("result") or {}).get("message_id", ""))
        store.insert_telegram_message(
            settings.telegram_chat_id,
            "daily_card",
            message,
            "sent",
            telegram_message_id=message_id,
        )
        result["telegram"] = {"message_id": message_id}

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


@app.command("supabase-log-test")
def supabase_log_test() -> None:
    """Write a small test event to the configured Supabase log table."""
    settings = load_settings()
    response = _supabase_client().insert(
        settings.supabase_log_table,
        build_log_record("connection_test", {"ok": True}),
    )
    typer.echo({"ok": True, "rows": len(response), "table": settings.supabase_log_table})


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Run the local signed worker API."""
    uvicorn.run("mlb_betting_bot.worker:app", host=host, port=port, reload=True)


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


def _fetch_current_odds(
    settings,
    store: PostgresStore,
) -> tuple[list[dict] | None, dict[str, int | None] | None]:
    if not settings.the_odds_api_key:
        return None, None
    response = TheOddsAPIClient(settings.the_odds_api_key).fetch_mlb_odds_with_usage(
        markets=("h2h", "totals"),
    )
    store.save_raw_payload(
        provider="the_odds_api",
        endpoint="/v4/sports/baseball_mlb/odds",
        params={"regions": "us", "markets": "h2h,totals", "odds_format": "american"},
        payload={"events": response.events, "usage": response.usage},
    )
    return response.events, response.usage


def _resolve_trained_model(
    store: PostgresStore,
    *,
    enabled: bool,
) -> tuple[str | None, Path | None]:
    if not enabled:
        return None, None
    model_run = store.latest_model_run(MART_TARGET)
    if not model_run or not model_run.get("artifact_uri"):
        return None, None

    artifact_uri = Path(str(model_run["artifact_uri"]))
    model_artifact = artifact_uri if artifact_uri.is_file() else artifact_uri / "model.joblib"
    if not model_artifact.exists():
        return None, None
    return str(model_run["id"]), model_artifact


def _model_echo(model_run_id: str | None, model_artifact: Path | None) -> dict[str, str | None]:
    return {
        "mode": "trained_mart" if model_artifact else "baseline",
        "model_run_id": model_run_id,
        "artifact": str(model_artifact) if model_artifact else None,
    }


if __name__ == "__main__":
    app()
