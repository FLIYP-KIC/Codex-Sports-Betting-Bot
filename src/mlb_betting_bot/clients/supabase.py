from __future__ import annotations

import json
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request

from mlb_betting_bot.clients.provider_http import open_without_redirects, read_limited_response


class SupabaseRequestError(RuntimeError):
    """A Supabase request error that is safe to persist or display."""


@dataclass(frozen=True)
class SupabaseClient:
    url: str = field(repr=False)
    key: str = field(repr=False)
    opener: Callable[..., Any] = field(default=open_without_redirects, repr=False)

    def insert(self, table: str, record: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.url or not self.key:
            raise ValueError("Supabase URL and key are required")
        endpoint = f"{self.url.rstrip('/')}/rest/v1/{quote(table)}"
        body = json.dumps(record, default=str).encode("utf-8")
        request = Request(
            endpoint,
            data=body,
            headers={
                "apikey": self.key,
                "Authorization": f"Bearer {self.key}",
                "Content-Type": "application/json",
                "Prefer": "return=minimal",
            },
            method="POST",
        )
        try:
            with self.opener(request, timeout=30) as response:
                payload = read_limited_response(response).decode("utf-8")
        except HTTPError as error:
            raise SupabaseRequestError(
                f"Supabase request failed with HTTP status {error.code}"
            ) from None
        except (URLError, HTTPException, TimeoutError, OSError):
            raise SupabaseRequestError("Supabase network request failed") from None
        return json.loads(payload) if payload else []
