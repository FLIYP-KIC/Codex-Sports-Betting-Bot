from __future__ import annotations

import pytest

from mlb_betting_bot.telegram_delivery import deliver_telegram_message


class FakeStore:
    def __init__(self):
        self.keys: set[str] = set()
        self.claims: list[dict] = []
        self.finishes: list[dict] = []
        self.manual: list[tuple] = []

    def claim_telegram_notification(self, **kwargs):
        key = kwargs["notification_key"]
        if key in self.keys:
            return None
        self.keys.add(key)
        self.claims.append(kwargs)
        return len(self.claims)

    def finish_telegram_notification(self, notification_id, **kwargs):
        self.finishes.append({"notification_id": notification_id, **kwargs})

    def insert_telegram_message(self, *args, **kwargs):
        self.manual.append((*args, kwargs))
        return len(self.manual)


def test_scheduled_delivery_claims_once_then_skips_duplicate() -> None:
    store = FakeStore()
    sends: list[tuple[str, str, str]] = []

    def sender(token, chat_id, text):
        sends.append((token, chat_id, text))
        return {"result": {"message_id": 42}}

    first = deliver_telegram_message(
        store=store,
        bot_token="token",
        chat_id="chat",
        message_type="daily_card",
        text="card",
        notification_key="2026-07-12:morning",
        sender=sender,
    )
    second = deliver_telegram_message(
        store=store,
        bot_token="token",
        chat_id="chat",
        message_type="daily_card",
        text="card changed after a retry",
        notification_key="2026-07-12:morning",
        sender=sender,
    )

    assert first == {
        "status": "sent",
        "message_id": "42",
        "notification_key": "2026-07-12:morning",
    }
    assert second["status"] == "skipped_duplicate"
    assert len(sends) == 1
    assert store.finishes == [
        {
            "notification_id": 1,
            "status": "sent",
            "telegram_message_id": "42",
        }
    ]


def test_scheduled_delivery_error_is_not_automatically_retried() -> None:
    store = FakeStore()
    sends = 0

    def sender(token, chat_id, text):
        nonlocal sends
        sends += 1
        raise RuntimeError("uncertain Telegram response")

    with pytest.raises(RuntimeError, match="uncertain Telegram"):
        deliver_telegram_message(
            store=store,
            bot_token="token",
            chat_id="chat",
            message_type="daily_card",
            text="card",
            notification_key="2026-07-12:morning",
            sender=sender,
        )

    duplicate = deliver_telegram_message(
        store=store,
        bot_token="token",
        chat_id="chat",
        message_type="daily_card",
        text="card",
        notification_key="2026-07-12:morning",
        sender=sender,
    )
    assert duplicate["status"] == "skipped_duplicate"
    assert sends == 1
    assert store.finishes[0]["status"] == "error"
    assert "uncertain Telegram response" in store.finishes[0]["error"]


def test_scheduled_delivery_never_persists_bot_token_from_error() -> None:
    store = FakeStore()
    token = "sensitive-telegram-bot-token"

    def sender(bot_token, chat_id, text):
        raise RuntimeError(f"failed URL https://api.telegram.org/bot{bot_token}/sendMessage")

    with pytest.raises(RuntimeError):
        deliver_telegram_message(
            store=store,
            bot_token=token,
            chat_id="chat",
            message_type="daily_card",
            text="card",
            notification_key="2026-07-12:redaction",
            sender=sender,
        )

    assert token not in store.finishes[0]["error"]
    assert "[REDACTED]" in store.finishes[0]["error"]


def test_manual_delivery_keeps_existing_non_deduplicated_behavior() -> None:
    store = FakeStore()
    calls = 0

    def sender(token, chat_id, text):
        nonlocal calls
        calls += 1
        return {"result": {"message_id": calls}}

    for _ in range(2):
        deliver_telegram_message(
            store=store,
            bot_token="token",
            chat_id="chat",
            message_type="daily_card",
            text="manual card",
            sender=sender,
        )

    assert calls == 2
    assert len(store.manual) == 2
    assert not store.claims
