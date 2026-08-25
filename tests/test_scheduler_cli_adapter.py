from __future__ import annotations

from datetime import date

from mlb_betting_bot import cli


def test_scheduler_adapter_threads_notification_key_to_daily_run(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(cli, "run_daily", lambda **kwargs: calls.append(kwargs))

    result = cli._CliSchedulerOperations().refresh_and_score(
        card_date=date(2026, 7, 12),
        stage="morning",
        notify=True,
        notification_key="2026-07-12:morning",
    )

    assert calls[0]["telegram_notification_key"] == "2026-07-12:morning"
    assert calls[0]["send_telegram"] is True
    assert calls[0]["refresh_context"] is True
    assert calls[0]["use_odds"] is True
    assert result["notification_key"] == "2026-07-12:morning"


def test_scheduler_adapter_uses_supplemental_feeds_for_intraday_refresh(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(cli, "run_daily", lambda **kwargs: calls.append(kwargs))

    result = cli._CliSchedulerOperations().refresh_and_score(
        card_date=date(2026, 7, 12),
        stage="t30",
        notify=False,
    )

    assert calls[0]["use_odds"] is False
    assert calls[0]["provider_stage"] == "t30"
    assert result["primary_odds_requested"] is False


def test_scheduler_adapter_preserves_closing_cohort(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(cli, "collect_closing_lines", lambda **kwargs: calls.append(kwargs))

    result = cli._CliSchedulerOperations().collect_closing_lines(
        card_date=date(2026, 7, 12),
        game_pks=(101, 202),
    )

    assert calls[0]["game_pks"] == [101, 202]
    assert result["game_pks"] == [101, 202]
