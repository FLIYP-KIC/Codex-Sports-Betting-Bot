from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def build_log_record(
    event_type: str,
    payload: dict[str, Any],
    source: str = "codex_mlb_betting_bot",
) -> dict[str, Any]:
    return {
        "source": source,
        "event_type": event_type,
        "payload": payload,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

