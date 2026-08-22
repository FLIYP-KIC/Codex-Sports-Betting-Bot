from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class FirecrawlClient:
    api_url: str
    api_version: str = "v2"
    api_key: str | None = None
    cache_max_age_ms: int = 3_600_000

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
        with urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
