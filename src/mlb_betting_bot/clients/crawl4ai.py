from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.request import Request

from mlb_betting_bot.clients.provider_http import open_without_redirects, read_limited_response


@dataclass(frozen=True)
class Crawl4AIClient:
    api_url: str = field(repr=False)
    api_token: str | None = field(default=None, repr=False)
    timeout: float = 60
    opener: Callable[..., Any] = field(default=open_without_redirects, repr=False)

    def crawl(self, url: str) -> dict[str, Any]:
        body = json.dumps({"urls": [url], "priority": 10}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        request = Request(
            f"{self.api_url.rstrip('/')}/crawl",
            data=body,
            headers=headers,
            method="POST",
        )
        with self.opener(request, timeout=self.timeout) as response:
            return json.loads(read_limited_response(response).decode("utf-8"))
