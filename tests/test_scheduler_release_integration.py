from __future__ import annotations

import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from mlb_betting_bot.config import load_settings
from mlb_betting_bot.storage import PostgresStore


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
    reason="set RUN_POSTGRES_INTEGRATION=1 for the bounded Postgres release smoke",
)


def _store() -> PostgresStore:
    database_url = load_settings().database_url
    assert database_url
    return PostgresStore(database_url)


def _claim(store: PostgresStore, run_key: str, *, lease_seconds: int = 3600):
    return store.claim_scheduled_run(
        source="release_test",
        task_id="scheduler_release_test",
        run_key=run_key,
        scheduled_for=datetime.now(timezone.utc),
        request={"release_test": True},
        lease_seconds=lease_seconds,
        max_attempts=3,
    )


def test_claim_retry_lease_and_max_attempt_semantics() -> None:
    store = _store()
    retry_key = f"release-test:retry:{uuid4()}"
    stale_key = f"release-test:stale:{uuid4()}"
    try:
        first = _claim(store, retry_key)
        assert first and first["attempt"] == 1
        assert _claim(store, retry_key) is None
        store.finish_scheduled_run(
            first["id"], status="error", error="retry", retry_delay_seconds=3600
        )
        assert _claim(store, retry_key) is None

        with store._connect() as conn:
            conn.execute(
                "UPDATE automation_runs SET next_retry_at = now() - interval '1 second' WHERE run_key = %s",
                (retry_key,),
            )
        second = _claim(store, retry_key)
        assert second and second["attempt"] == 2
        store.finish_scheduled_run(second["id"], status="error", retry_delay_seconds=0)
        third = _claim(store, retry_key)
        assert third and third["attempt"] == 3
        store.finish_scheduled_run(third["id"], status="error", retry_delay_seconds=0)
        assert _claim(store, retry_key) is None

        stale_first = _claim(store, stale_key, lease_seconds=60)
        assert stale_first
        with store._connect() as conn:
            conn.execute(
                "UPDATE automation_runs SET heartbeat_at = now() - interval '2 minutes' WHERE run_key = %s",
                (stale_key,),
            )
        stale_second = _claim(store, stale_key, lease_seconds=60)
        assert stale_second and stale_second["attempt"] == 2
        store.finish_scheduled_run(stale_second["id"], status="success")
        assert _claim(store, stale_key, lease_seconds=60) is None
    finally:
        with store._connect() as conn:
            conn.execute(
                "DELETE FROM automation_runs WHERE run_key IN (%s, %s)",
                (retry_key, stale_key),
            )


def test_scheduled_notification_claim_is_at_most_once_for_all_terminal_states() -> None:
    store = _store()
    sent_key = f"release-test:telegram:sent:{uuid4()}"
    error_key = f"release-test:telegram:error:{uuid4()}"
    try:
        sent_id = store.claim_telegram_notification(
            chat_id="release-test",
            message_type="daily_card",
            text="sent",
            notification_key=sent_key,
        )
        assert sent_id
        store.finish_telegram_notification(sent_id, status="sent", telegram_message_id="1")
        assert store.claim_telegram_notification(
            chat_id="release-test",
            message_type="daily_card",
            text="duplicate",
            notification_key=sent_key,
        ) is None

        error_id = store.claim_telegram_notification(
            chat_id="release-test",
            message_type="daily_card",
            text="error",
            notification_key=error_key,
        )
        assert error_id
        store.finish_telegram_notification(error_id, status="error", error="uncertain")
        assert store.claim_telegram_notification(
            chat_id="release-test",
            message_type="daily_card",
            text="duplicate",
            notification_key=error_key,
        ) is None
    finally:
        with store._connect() as conn:
            conn.execute(
                "DELETE FROM telegram_messages WHERE notification_key IN (%s, %s)",
                (sent_key, error_key),
            )
