from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class Crawl4AIClient:
    api_url: str
    api_token: str | None = None
    timeout: float = 60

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
        with urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))
