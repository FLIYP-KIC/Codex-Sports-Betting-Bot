from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.request import Request

from mlb_betting_bot.clients.provider_http import open_without_redirects, read_limited_response


@dataclass(frozen=True)
class FirecrawlClient:
    api_url: str = field(repr=False)
    api_version: str = "v2"
    api_key: str | None = field(default=None, repr=False)
    cache_max_age_ms: int = 3_600_000
    opener: Callable[..., Any] = field(default=open_without_redirects, repr=False)

    def scrape(self, url: str, only_main_content: bool = True) -> dict[str, Any]:
        endpoint = f"{self.api_url.rstrip('/')}/{self.api_version.strip('/')}/scrape"
        body = json.dumps(
            {
                "url": url,
                "formats": ["markdown"],
                "onlyMainContent": only_main_content,
                "maxAge": self.cache_max_age_ms,
                "storeInCache": True,
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = Request(endpoint, data=body, headers=headers, method="POST")
        with self.opener(request, timeout=60) as response:
            return json.loads(read_limited_response(response).decode("utf-8"))
