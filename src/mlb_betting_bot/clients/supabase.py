from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class SupabaseClient:
    url: str
    key: str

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
        with urlopen(request, timeout=30) as response:
            payload = response.read().decode("utf-8")
        return json.loads(payload) if payload else []
