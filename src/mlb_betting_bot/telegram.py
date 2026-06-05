from __future__ import annotations

import json
from typing import Any
from urllib.request import Request, urlopen

from mlb_betting_bot.pricing import format_american_odds


def format_card_for_telegram(card: dict[str, Any]) -> str:
    lines = [
        "MLB Betting Bot",
        f"Date: {card.get('card_date', 'unknown')}",
        f"Status: {card.get('status', 'unknown')}",
        str(card.get("summary", "")),
    ]
    recommendations = card.get("recommendations") or []
    if recommendations:
        lines.append("")
        lines.append("Recommendations:")
        for rec in recommendations[:10]:
            line = rec.get("display_line") or rec.get("selection")
            price = format_american_odds(rec.get("odds")) if isinstance(rec.get("odds"), int) else "-"
            ev = _format_pct(rec.get("ev_pct"))
            book = rec.get("book") or "-"
            play_to = (
                format_american_odds(rec.get("play_to_odds"))
                if isinstance(rec.get("play_to_odds"), int)
                else "-"
            )
            lines.append(
                f"- {line} at {price} ({book}) | EV {ev} | play to {play_to}"
            )
    else:
        lines.append("")
        lines.append("No recommended wagers. This is recommendation-only mode.")
    return "\n".join(lines)


def send_telegram_message(bot_token: str, chat_id: str, text: str) -> dict[str, Any]:
    if not bot_token or not chat_id:
        raise ValueError("Telegram bot token and chat id are required")

    body = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    request = Request(
        f"https://api.telegram.org/bot{bot_token}/sendMessage",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _format_pct(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.2f}%"
    return "-"
