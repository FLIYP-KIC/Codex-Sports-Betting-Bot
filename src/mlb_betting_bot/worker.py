from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, AsyncIterator
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request

from mlb_betting_bot.backtesting import DEFAULT_SPLIT, run_baseline_backtest
from mlb_betting_bot.calibration import (
    apply_paper_gate_to_card,
    default_ev_policy,
    ev_policy_from_store_row,
)
from mlb_betting_bot.config import Settings, load_settings
from mlb_betting_bot.daily import resolve_runline_model, runline_model_echo
from mlb_betting_bot.ingestion import ingest_mlb_schedule
from mlb_betting_bot.mart_model import MART_TARGET
from mlb_betting_bot.market_snapshots import build_odds_snapshot_records, summarize_odds_snapshots
from mlb_betting_bot.odds import TheOddsAPIClient, TheOddsAPIRequestError
from mlb_betting_bot.odds_quota import (
    OddsQuotaBlocked,
    fetch_mlb_odds_with_quota,
    quota_policy_from_settings,
)
from mlb_betting_bot.paper import attach_paper_tracking
from mlb_betting_bot.polymarket import attach_polymarket_references_to_card, ingest_polymarket_mlb
from mlb_betting_bot.pregame_context import refresh_pregame_context
from mlb_betting_bot.provider_intake import (
    apply_provider_diagnostics_to_card,
    collect_provider_intake,
    sharpapi_quotes_to_odds_events,
    sportsgameodds_quotes_to_odds_events,
)
from mlb_betting_bot.scoring import score_daily_card_with_odds
from mlb_betting_bot.security import (
    WORKER_SIGNATURE_TOLERANCE_SECONDS,
    NonceReplayGuard,
    validate_worker_secret,
    verify_signature,
)
from mlb_betting_bot.storage import PostgresStore
from mlb_betting_bot.supplemental_context import collect_supplemental_context
from mlb_betting_bot.telegram import format_card_for_telegram, send_telegram_message
from mlb_betting_bot.telegram_delivery import deliver_telegram_message
from mlb_betting_bot.tightening import (
    apply_tightening_to_card,
    force_non_actionable_for_operational_failure,
)


MAX_SIGNED_REQUEST_BYTES = 1_048_576
_nonce_guard = NonceReplayGuard()


@asynccontextmanager
async def _worker_lifespan(_: FastAPI) -> AsyncIterator[None]:
    validate_worker_secret(_settings().local_worker_secret)
    yield


app = FastAPI(
    title="MLB Betting Bot Local Worker",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=_worker_lifespan,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    app.state.settings = settings or load_settings()
    return app


create_app()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
async def ready() -> dict[str, str]:
    settings = _settings()
    try:
        validate_worker_secret(settings.local_worker_secret)
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Worker authentication is unavailable",
        ) from exc
    store = _store(settings)
    try:
        store.fetch_games(_today(settings), _today(settings))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Postgres is unavailable") from exc
    _, model_artifact = _resolve_trained_model(store)
    if model_artifact is None:
        raise HTTPException(status_code=503, detail="A trained model artifact is unavailable")
    return {"status": "ready"}


@app.post("/jobs/ingest/mlb")
async def ingest_mlb(request: Request) -> dict[str, Any]:
    payload = await _signed_payload(request)
    settings = _settings()
    store = _store(settings)
    start_date = _payload_date(payload, "start_date", _today(settings))
    end_date = _payload_date(payload, "end_date", start_date + timedelta(days=1))
    result = ingest_mlb_schedule(store, start_date, end_date)
    store.insert_automation_run("local_worker", "ingest_mlb", "success", payload, result)
    return {"ok": True, **result}


@app.post("/jobs/backtest")
async def backtest(request: Request) -> dict[str, Any]:
    payload = await _signed_payload(request)
    settings = _settings()
    store = _store(settings)
    games = store.fetch_games(DEFAULT_SPLIT["train_start"], DEFAULT_SPLIT["holdout_end"])
    result = run_baseline_backtest(games)
    model_run_id = store.insert_model_run(
        {
            "model_name": result["model_name"],
            "model_version": result["model_version"],
            "target": result["target"],
            "train_start": DEFAULT_SPLIT["train_start"],
            "train_end": DEFAULT_SPLIT["train_end"],
            "validation_start": DEFAULT_SPLIT["validation_start"],
            "validation_end": DEFAULT_SPLIT["validation_end"],
            "holdout_start": DEFAULT_SPLIT["holdout_start"],
            "holdout_end": DEFAULT_SPLIT["holdout_end"],
            "metrics": result["metrics"],
            "artifact_uri": None,
        }
    )
    store.insert_automation_run("local_worker", "backtest", "success", payload, result)
    return {"ok": True, "model_run_id": model_run_id, "metrics": result["metrics"]}


@app.post("/jobs/score/daily")
async def score_daily(request: Request) -> dict[str, Any]:
    payload = await _signed_payload(request)
    settings = _settings()
    store = _store(settings)
    card_date = _payload_date(payload, "card_date", _today(settings))
    timestamp = datetime.now(ZoneInfo(settings.timezone))
    pregame_refresh: dict[str, Any] | None = None
    if payload.get("refresh_context", True):
        try:
            pregame_refresh = refresh_pregame_context(store, card_date).as_dict()
        except Exception as exc:
            pregame_refresh = {
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
            }
    canonical_games = store.fetch_games(card_date, card_date)
    provider_intake = collect_provider_intake(
        settings=settings,
        store=store,
        card_date=card_date,
        canonical_games=canonical_games,
        stage=str(payload.get("stage") or "morning"),
        as_of=timestamp,
    )
    supplemental_context = collect_supplemental_context(
        settings=settings,
        store=store,
        card_date=card_date,
        as_of=timestamp,
    )
    provider_intake["canonical_refresh"] = pregame_refresh or {}
    provider_intake["supplemental_context"] = supplemental_context
    odds_events = None
    odds_usage = None
    pricing_provider = "unavailable"
    primary_error = None
    snapshot_role = str(payload.get("stage") or "morning")
    if payload.get("use_odds", True) and settings.the_odds_api_key:
        try:
            odds_response = fetch_mlb_odds_with_quota(
                client=TheOddsAPIClient(settings.the_odds_api_key),
                store=store,
                policy=quota_policy_from_settings(settings),
                category=snapshot_role,
                markets=("h2h", "spreads", "totals"),
                requested_at=timestamp,
            )
            odds_events = odds_response.events
            odds_usage = odds_response.usage
            pricing_provider = "the_odds_api"
            raw_payload_id = store.save_raw_payload(
                provider="the_odds_api",
                endpoint="/v4/sports/baseball_mlb/odds",
                params={
                    "regions": "us",
                    "markets": "h2h,spreads,totals",
                    "odds_format": "american",
                    "snapshot_role": snapshot_role,
                },
                payload={"events": odds_events, "usage": odds_usage},
            )
            records = build_odds_snapshot_records(
                odds_events,
                provider="the_odds_api",
                raw_payload_id=raw_payload_id,
                canonical_games=canonical_games,
                snapshot_role=snapshot_role,
                fetched_at=timestamp,
            )
            store.insert_odds_snapshots(records)
            store.insert_source_health_run(
                source="the_odds_api",
                category="odds",
                status="success",
                metrics={
                    "summary": summarize_odds_snapshots(records),
                    "usage": odds_usage,
                },
            )
        except (OddsQuotaBlocked, TheOddsAPIRequestError) as exc:
            primary_error = f"{type(exc).__name__}: {exc}"
    if not odds_events:
        auxiliary_quotes = list(provider_intake.get("auxiliary_odds") or [])
        odds_events = sharpapi_quotes_to_odds_events(auxiliary_quotes) or None
        if odds_events:
            pricing_provider = "sharpapi"
    if not odds_events:
        odds_events = sportsgameodds_quotes_to_odds_events(
            list(provider_intake.get("auxiliary_odds") or [])
        ) or None
        if odds_events:
            pricing_provider = "sportsgameodds"
    provider_intake["pricing_provider"] = pricing_provider
    model_run_id, model_artifact = _resolve_trained_model(store)
    runline_model_run_id, runline_model_artifact = resolve_runline_model(store, enabled=True)
    games = store.fetch_games(None, card_date)
    weather_by_game = store.fetch_latest_weather(card_date)
    card = score_daily_card_with_odds(
        games,
        card_date,
        odds_events=odds_events,
        bankroll=settings.bankroll,
        model_artifact=model_artifact,
        runline_model_artifact=runline_model_artifact,
        weather_by_game=weather_by_game,
        as_of=timestamp,
    )
    polymarket_result = None
    if payload.get("use_polymarket", True) and settings.polymarket_enabled:
        polymarket_result = ingest_polymarket_mlb(
            settings=settings,
            store=store,
            card_date=card_date,
            write=True,
        )
        card = attach_polymarket_references_to_card(card, polymarket_result)
    card = apply_paper_gate_to_card(card, policy=_active_ev_policy(store))
    card = _apply_model_tightening(card, store, card_date)
    card = apply_provider_diagnostics_to_card(
        card,
        provider_intake,
        shadow_mode=settings.supplemental_provider_shadow_mode,
    )
    if pricing_provider != "the_odds_api":
        card = force_non_actionable_for_operational_failure(
            card,
            reason=f"unpromoted_pricing_provider:{pricing_provider}",
        )
    if (pregame_refresh or {}).get("status") == "failed":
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
    result = {
        "card": card,
        "odds_usage": odds_usage,
        "pricing_provider": pricing_provider,
        "primary_error": primary_error,
        "model": _model_echo(model_run_id, model_artifact),
        "runline_model": runline_model_echo(
            runline_model_run_id,
            runline_model_artifact,
        ),
        "paper_bets": {"inserted": paper_bets_inserted},
        "pregame_refresh": pregame_refresh,
        "provider_intake": provider_intake,
        "supplemental_context": supplemental_context,
        "polymarket": {
            "coverage": polymarket_result.get("coverage") if polymarket_result else None,
            "writes": polymarket_result.get("writes") if polymarket_result else False,
            "provider_errors": polymarket_result.get("provider_errors") if polymarket_result else [],
        },
    }
    if payload.get("send_telegram", True):
        if settings.telegram_bot_token and settings.telegram_chat_id:
            message = format_card_for_telegram(card)
            result["telegram"] = deliver_telegram_message(
                store=store,
                bot_token=settings.telegram_bot_token,
                chat_id=settings.telegram_chat_id,
                message_type="daily_card",
                text=message,
                notification_key=(
                    str(payload["notification_key"])
                    if payload.get("notification_key")
                    else None
                ),
            )
        else:
            result["telegram"] = {"status": "skipped_missing_config"}
    store.insert_automation_run("local_worker", "score_daily", "success", payload, result)
    return {"ok": True, "card_id": card_id, **result}


@app.get("/cards/latest")
async def latest_card(request: Request) -> dict[str, Any]:
    await _verify_request(request)
    card = _store(_settings()).latest_recommendation_card()
    if not card:
        return {"ok": True, "card": None}
    return {"ok": True, "card": card}


@app.post("/notifications/telegram/test")
async def telegram_test(request: Request) -> dict[str, Any]:
    payload = await _signed_payload(request)
    settings = _settings()
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        raise HTTPException(status_code=400, detail="Telegram env vars are not configured")

    card = payload.get("card") or _store(settings).latest_recommendation_card() or {
        "card_date": _today(settings).isoformat(),
        "status": "TEST",
        "summary": "Telegram test from MLB Betting Bot.",
        "recommendations": [],
    }
    text = format_card_for_telegram(card)
    response = send_telegram_message(settings.telegram_bot_token, settings.telegram_chat_id, text)
    message_id = str((response.get("result") or {}).get("message_id", ""))
    _store(settings).insert_telegram_message(
        settings.telegram_chat_id,
        "test",
        text,
        "sent",
        telegram_message_id=message_id,
    )
    return {"ok": True, "telegram_response": response}


async def _signed_payload(request: Request) -> dict[str, Any]:
    body = await _verify_request(request)
    if not body:
        return {}
    try:
        return json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON body") from exc


async def _verify_request(request: Request) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared_bytes = int(content_length)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header") from exc
        if declared_bytes < 0:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header")
        if declared_bytes > MAX_SIGNED_REQUEST_BYTES:
            raise HTTPException(status_code=413, detail="Request body is too large")
    body = await _read_limited_body(request)
    settings = _settings()
    try:
        secret = validate_worker_secret(settings.local_worker_secret)
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Worker authentication is unavailable",
        ) from exc
    timestamp = request.headers.get("X-Worker-Timestamp")
    nonce = request.headers.get("X-Worker-Nonce")
    signature = request.headers.get("X-Worker-Signature")
    if not verify_signature(
        secret,
        body,
        timestamp,
        signature,
        nonce=nonce,
        method=request.method,
        path=request.url.path,
    ):
        raise HTTPException(status_code=401, detail="Invalid request signature")
    if not _nonce_guard.consume(
        nonce,
        expires_at=int(str(timestamp)) + WORKER_SIGNATURE_TOLERANCE_SECONDS,
    ):
        raise HTTPException(status_code=401, detail="Invalid request signature")
    return body


async def _read_limited_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_SIGNED_REQUEST_BYTES:
            raise HTTPException(status_code=413, detail="Request body is too large")
        body.extend(chunk)
    return bytes(body)


def _settings() -> Settings:
    return app.state.settings


def _store(settings: Settings) -> PostgresStore:
    if not settings.database_url:
        raise HTTPException(status_code=500, detail="DATABASE_URL is not configured")
    return PostgresStore(settings.database_url)


def _today(settings: Settings) -> date:
    return datetime.now(ZoneInfo(settings.timezone)).date()


def _payload_date(payload: dict[str, Any], key: str, default: date) -> date:
    raw = payload.get(key)
    if not raw:
        return default
    return date.fromisoformat(str(raw))


def _resolve_trained_model(store: PostgresStore) -> tuple[str | None, Path | None]:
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
