import asyncio
from types import SimpleNamespace

import pytest
import typer
from fastapi import HTTPException, Request

from mlb_betting_bot import cli, worker
from mlb_betting_bot.security import NonceReplayGuard, sign_request


WORKER_SECRET = "test-worker-secret-with-32-characters"


def _request(
    body: bytes = b"",
    headers: dict[str, str] | None = None,
    *,
    chunks: list[bytes] | None = None,
    method: str = "POST",
    path: str = "/jobs/ingest/mlb",
) -> Request:
    stream_chunks = chunks if chunks is not None else [body]
    delivered = 0

    async def receive() -> dict[str, object]:
        nonlocal delivered
        if delivered >= len(stream_chunks):
            return {"type": "http.disconnect"}
        chunk = stream_chunks[delivered]
        delivered += 1
        return {
            "type": "http.request",
            "body": chunk,
            "more_body": delivered < len(stream_chunks),
        }

    raw_headers = [
        (name.lower().encode("ascii"), value.encode("ascii"))
        for name, value in (headers or {}).items()
    ]
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": raw_headers,
        },
        receive,
    )


def test_worker_does_not_publish_api_schema() -> None:
    paths = {route.path for route in worker.app.routes}

    assert "/openapi.json" not in paths
    assert "/docs" not in paths
    assert "/redoc" not in paths


def test_worker_rejects_oversized_signed_request(monkeypatch) -> None:
    monkeypatch.setattr(
        worker,
        "_settings",
        lambda: SimpleNamespace(local_worker_secret=WORKER_SECRET),
    )
    request = _request(headers={"Content-Length": str(worker.MAX_SIGNED_REQUEST_BYTES + 1)})

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(worker._verify_request(request))

    assert exc_info.value.status_code == 413


def test_worker_rejects_oversized_stream_without_content_length(monkeypatch) -> None:
    monkeypatch.setattr(
        worker,
        "_settings",
        lambda: SimpleNamespace(local_worker_secret=WORKER_SECRET),
    )
    request = _request(
        chunks=[b"x" * worker.MAX_SIGNED_REQUEST_BYTES, b"y"],
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(worker._verify_request(request))

    assert exc_info.value.status_code == 413


def test_worker_verifies_signature_over_exact_streamed_bytes(monkeypatch) -> None:
    monkeypatch.setattr(
        worker,
        "_settings",
        lambda: SimpleNamespace(local_worker_secret=WORKER_SECRET),
    )
    chunks = [b'{"task":', b'"score"}']
    body = b"".join(chunks)
    monkeypatch.setattr(worker, "_nonce_guard", NonceReplayGuard())
    timestamp, nonce, signature = sign_request(
        WORKER_SECRET,
        body,
        method="POST",
        path="/jobs/ingest/mlb",
    )
    request = _request(
        chunks=chunks,
        headers={
            "X-Worker-Timestamp": timestamp,
            "X-Worker-Nonce": nonce,
            "X-Worker-Signature": signature,
        },
    )

    assert asyncio.run(worker._verify_request(request)) == body


def test_worker_rejects_signature_reused_on_another_route(monkeypatch) -> None:
    monkeypatch.setattr(
        worker,
        "_settings",
        lambda: SimpleNamespace(local_worker_secret=WORKER_SECRET),
    )
    monkeypatch.setattr(worker, "_nonce_guard", NonceReplayGuard())
    timestamp, nonce, signature = sign_request(
        WORKER_SECRET,
        b"",
        method="GET",
        path="/cards/latest",
    )
    request = _request(
        method="POST",
        path="/jobs/score/daily",
        headers={
            "X-Worker-Timestamp": timestamp,
            "X-Worker-Nonce": nonce,
            "X-Worker-Signature": signature,
        },
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(worker._verify_request(request))

    assert exc_info.value.status_code == 401


def test_worker_rejects_replayed_nonce(monkeypatch) -> None:
    monkeypatch.setattr(
        worker,
        "_settings",
        lambda: SimpleNamespace(local_worker_secret=WORKER_SECRET),
    )
    monkeypatch.setattr(worker, "_nonce_guard", NonceReplayGuard())
    body = b"{}"
    timestamp, nonce, signature = sign_request(
        WORKER_SECRET,
        body,
        method="POST",
        path="/jobs/ingest/mlb",
    )
    headers = {
        "X-Worker-Timestamp": timestamp,
        "X-Worker-Nonce": nonce,
        "X-Worker-Signature": signature,
    }

    assert asyncio.run(worker._verify_request(_request(body=body, headers=headers))) == body
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(worker._verify_request(_request(body=body, headers=headers)))

    assert exc_info.value.status_code == 401


def test_worker_rejects_unsigned_request_before_job_execution(monkeypatch) -> None:
    monkeypatch.setattr(
        worker,
        "_settings",
        lambda: SimpleNamespace(local_worker_secret=WORKER_SECRET),
    )

    request = _request(body=b"{}", headers={"Content-Length": "2"})

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(worker._verify_request(request))

    assert exc_info.value.status_code == 401


@pytest.mark.parametrize("secret", [None, "short-worker-secret"])
def test_worker_startup_rejects_missing_or_weak_secret(monkeypatch, secret) -> None:
    monkeypatch.setattr(
        worker,
        "_settings",
        lambda: SimpleNamespace(local_worker_secret=secret),
    )

    async def start_worker() -> None:
        async with worker._worker_lifespan(worker.app):
            pass

    with pytest.raises(ValueError, match="at least 32 characters"):
        asyncio.run(start_worker())


@pytest.mark.parametrize("secret", [None, "short-worker-secret"])
def test_worker_readiness_fails_closed_before_database_access(
    monkeypatch,
    secret,
) -> None:
    monkeypatch.setattr(
        worker,
        "_settings",
        lambda: SimpleNamespace(local_worker_secret=secret),
    )
    monkeypatch.setattr(
        worker,
        "_store",
        lambda _settings: pytest.fail("readiness must not access the database"),
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(worker.ready())

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Worker authentication is unavailable"


def test_cli_serve_rejects_weak_secret_before_uvicorn(monkeypatch) -> None:
    monkeypatch.setattr(
        cli,
        "load_settings",
        lambda: SimpleNamespace(local_worker_secret="short-worker-secret"),
    )
    monkeypatch.setattr(
        cli.uvicorn,
        "run",
        lambda *_args, **_kwargs: pytest.fail("uvicorn must not start"),
    )

    with pytest.raises(typer.BadParameter, match="at least 32 characters"):
        cli.serve(host="127.0.0.1", port=8000, reload=False)
