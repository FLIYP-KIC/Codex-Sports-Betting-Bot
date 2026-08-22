from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class ProviderResponse:
    payload: Any
    headers: dict[str, str]
    status: int = 200


Transport = Callable[[Request, float], ProviderResponse]


class ProviderHTTPError(RuntimeError):
    def __init__(self, provider: str, status: int | None, message: str):
        self.provider = provider
        self.status = status
        super().__init__(f"{provider} request failed ({status or 'network'}): {message}")


def request_json(
    *,
    provider: str,
    base_url: str,
    path: str,
    params: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 20,
    retries: int = 2,
    transport: Transport | None = None,
) -> ProviderResponse:
    query = urlencode(
        [(key, item) for key, value in (params or {}).items() for item in _query_values(value)]
    )
    url = f"{base_url.rstrip('/')}/{path.lstrip('/')}"
    if query:
        url = f"{url}?{query}"
    request = Request(url, headers={"Accept": "application/json", **dict(headers or {})})
    sensitive_values = [
        str(value)
        for key, value in (headers or {}).items()
        if any(marker in key.lower() for marker in ("authorization", "key", "token"))
    ]
    resolved_transport = transport or _urllib_transport
    for attempt in range(retries + 1):
        try:
            return resolved_transport(request, timeout)
        except ProviderHTTPError as exc:
            if attempt >= retries or exc.status not in {408, 429, 500, 502, 503, 504}:
                message = str(exc).split(": ", 1)[-1]
                raise ProviderHTTPError(
                    provider,
                    exc.status,
                    _safe_message(message, sensitive_values),
                ) from exc
        except (TimeoutError, URLError) as exc:
            if attempt >= retries:
                raise ProviderHTTPError(
                    provider,
                    None,
                    _safe_message(exc, sensitive_values),
                ) from exc
        time.sleep(min(2**attempt, 4))
    raise AssertionError("retry loop must return or raise")


def _urllib_transport(request: Request, timeout: float) -> ProviderResponse:
    try:
        with urlopen(request, timeout=timeout) as response:
            return ProviderResponse(
                payload=json.loads(response.read().decode("utf-8")),
                headers={key.lower(): value for key, value in response.headers.items()},
                status=int(response.status),
            )
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        raise ProviderHTTPError(
            "provider",
            exc.code,
            _safe_message(body, request.headers.values()),
        ) from exc


def _query_values(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _safe_message(value: Any, secrets: Any = ()) -> str:
    text = str(value).replace("\n", " ").replace("\r", " ")
    for secret in secrets:
        if secret and len(str(secret)) >= 6:
            text = text.replace(str(secret), "[REDACTED]")
    for marker in ("api_key=", "key=", "token=", "subscription-key="):
        if marker in text.lower():
            return "provider rejected request; credential details redacted"
    return text[:300]
