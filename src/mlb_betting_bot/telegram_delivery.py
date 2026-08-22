from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mlb_betting_bot.telegram import send_telegram_message


TelegramSender = Callable[[str, str, str], dict[str, Any]]


def deliver_telegram_message(
    *,
    store,
    bot_token: str,
    chat_id: str,
    message_type: str,
    text: str,
    notification_key: str | None = None,
    sender: TelegramSender = send_telegram_message,
) -> dict[str, Any]:
    """Deliver manually, or claim an at-most-once scheduled notification first.

    A scheduled pending/error row is never reclaimed automatically. Telegram has
    no idempotency token, so retrying an uncertain send would risk a duplicate.
    """
    notification_id: int | None = None
    if notification_key:
        notification_id = store.claim_telegram_notification(
            chat_id=chat_id,
            message_type=message_type,
            text=text,
            notification_key=notification_key,
        )
        if notification_id is None:
            return {
                "status": "skipped_duplicate",
                "notification_key": notification_key,
            }

    try:
        response = sender(bot_token, chat_id, text)
        message_id = str((response.get("result") or {}).get("message_id", ""))
        if notification_id is not None:
            store.finish_telegram_notification(
                notification_id,
                status="sent",
                telegram_message_id=message_id,
            )
        else:
            store.insert_telegram_message(
                chat_id,
                message_type,
                text,
                "sent",
                telegram_message_id=message_id,
            )
        result = {
            "status": "sent",
            "message_id": message_id,
        }
        if notification_key:
            result["notification_key"] = notification_key
        return result
    except Exception as exc:
        if notification_id is not None:
            store.finish_telegram_notification(
                notification_id,
                status="error",
                error=_safe_delivery_error(exc, bot_token),
            )
        raise


def _safe_delivery_error(error: BaseException, bot_token: str) -> str:
    message = str(error).replace("\n", " ").replace("\r", " ")
    if bot_token:
        message = message.replace(bot_token, "[REDACTED]")
    return f"{type(error).__name__}: {message[:300]}"
