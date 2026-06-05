from mlb_betting_bot.supabase_log import build_log_record


def test_build_log_record_shape() -> None:
    record = build_log_record("daily_card", {"status": "PASS"})

    assert record["source"] == "codex_mlb_betting_bot"
    assert record["event_type"] == "daily_card"
    assert record["payload"] == {"status": "PASS"}
    assert "created_at" in record

