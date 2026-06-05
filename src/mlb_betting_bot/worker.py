from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request

from mlb_betting_bot.backtesting import DEFAULT_SPLIT, run_baseline_backtest
from mlb_betting_bot.config import Settings, load_settings
from mlb_betting_bot.ingestion import ingest_mlb_schedule
from mlb_betting_bot.mart_model import MART_TARGET
from mlb_betting_bot.odds import TheOddsAPIClient
from mlb_betting_bot.scoring import score_daily_card_with_odds
from mlb_betting_bot.security import verify_signature
from mlb_betting_bot.storage import PostgresStore
from mlb_betting_bot.telegram import format_card_for_telegram, send_telegram_message


app = FastAPI(title="MLB Betting Bot Local Worker")


def create_app(settings: Settings | None = None) -> FastAPI:
    app.state.settings = settings or load_settings()
    return app


create_app()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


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
    odds_events = None
    odds_usage = None
    if payload.get("use_odds", True) and settings.the_odds_api_key:
        odds_response = TheOddsAPIClient(settings.the_odds_api_key).fetch_mlb_odds_with_usage(
            markets=("h2h", "totals"),
        )
        odds_events = odds_response.events
        odds_usage = odds_response.usage
        store.save_raw_payload(
            provider="the_odds_api",
            endpoint="/v4/sports/baseball_mlb/odds",
            params={"regions": "us", "markets": "h2h,totals", "odds_format": "american"},
            payload={"events": odds_events, "usage": odds_usage},
        )
    model_run_id, model_artifact = _resolve_trained_model(store)
    games = store.fetch_games(None, card_date)
    card = score_daily_card_with_odds(
        games,
        card_date,
        odds_events=odds_events,
        bankroll=settings.bankroll,
        model_artifact=model_artifact,
    )
    card_id = store.insert_recommendation_card(card)
    store.insert_predictions(model_run_id, card["predictions"], datetime.fromisoformat(card["as_of"]))
    result = {
        "card": card,
        "odds_usage": odds_usage,
        "model": _model_echo(model_run_id, model_artifact),
    }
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
    body = await request.body()
    settings = _settings()
    if not settings.local_worker_secret:
        raise HTTPException(status_code=500, detail="LOCAL_WORKER_SECRET is not configured")
    timestamp = request.headers.get("X-Worker-Timestamp")
    signature = request.headers.get("X-Worker-Signature")
    if not verify_signature(settings.local_worker_secret, body, timestamp, signature):
        raise HTTPException(status_code=401, detail="Invalid request signature")
    return body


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
