from __future__ import annotations

from datetime import date

from mlb_betting_bot.cli import build_nightly_learning_report, evaluate_adaptation_rules


def test_build_nightly_learning_report_summarizes_ledgers_and_clv() -> None:
    report = build_nightly_learning_report(
        FakeStore(),
        target_date=date(2026, 6, 15),
        lookback_days=7,
        clv_days=30,
    )

    assert report["report_date"] == "2026-06-15"
    assert report["paper"]["day"]["settled"] == 2
    assert report["actual"]["day"]["settled"] == 1
    assert report["policy"]["policy_version"] == "test-policy"
    assert report["model"]["model_name"] == "mart-logistic-ridge"
    assert report["backtest"]["name"] == "historical_odds_closing_line"
    assert report["clv"]["trends"][0]["key"] == "moneyline:moneyline"
    assert any("Paper bets for 2026-06-15 settled" in note for note in report["learning_notes"])


def test_evaluate_adaptation_rules_recommends_recalibration_but_not_retraining_without_new_data() -> None:
    report = build_nightly_learning_report(
        FakeStore(),
        target_date=date(2026, 6, 15),
        lookback_days=7,
        clv_days=30,
    )

    actions = evaluate_adaptation_rules(
        report=report,
        mart_snapshot={"table": "mart_mlb_game_backtest", "date_max": "2025-09-28", "rows": 22764},
        backtest_input_snapshot={"table": "stg_mlb_historical_odds", "date_max": "2021-11-02", "rows": 183642},
        min_settled_paper_for_recalibration=3,
        min_settled_actual_for_recalibration=2,
        policy_cooldown_days=0,
        retrain_cooldown_days=14,
        negative_paper_roi_pct=50.0,
        negative_actual_roi_pct=-3.0,
        min_negative_clv_samples=8,
        negative_clv_threshold_pct=0.0,
        force_recalibrate=False,
        force_retrain=False,
    )

    assert actions["recalibrate_policy"]["should_run"] is True
    assert "negative_paper_roi_signal" in actions["recalibrate_policy"]["reasons"]
    assert actions["retrain_model"]["should_run"] is False


class FakeStore:
    def fetch_paper_bets(self, game_date=None, *, start_date=None, end_date=None, status=None, limit=None):
        bets = [
            _paper_bet(date(2026, 6, 15), "moneyline", "win", 1.2, 18.0),
            _paper_bet(date(2026, 6, 15), "total", "loss", -1.0, 12.0),
            _paper_bet(date(2026, 6, 14), "moneyline", "win", 1.1, 14.0),
        ]
        return _filter_bets(bets, game_date=game_date, start_date=start_date, end_date=end_date, status=status)

    def fetch_actual_bets(self, game_date=None, *, start_date=None, end_date=None, status=None, limit=None):
        bets = [
            _actual_bet(date(2026, 6, 15), "moneyline", "win", 1.3, 32.5),
            _actual_bet(date(2026, 6, 14), "total", "loss", -1.0, -25.0),
        ]
        return _filter_bets(bets, game_date=game_date, start_date=start_date, end_date=end_date, status=status)

    def active_ev_policy_run(self):
        return {
            "id": "policy-1",
            "policy_version": "test-policy",
            "config": {"min_sample": 100, "max_odds_age_minutes": 120, "source": "postgres"},
            "thresholds": {
                "tracked_thresholds": {"moneyline": 30.0, "total": 40.0},
                "watchlist_thresholds": {"moneyline": 1.5, "total": 1.5},
            },
            "created_at": "2026-06-15T00:00:00+00:00",
        }

    def latest_model_run(self, target=None):
        return {
            "id": "model-1",
            "model_name": "mart-logistic-ridge",
            "model_version": "0.2.0",
            "target": target,
            "artifact_uri": "data/artifacts/models/mart-logistic-ridge/test",
            "metrics": {"dataset": {"date_max": "2025-09-28"}},
            "created_at": "2026-06-15T01:00:00+00:00",
        }

    def latest_backtest_run(self, name=None):
        return {
            "id": "backtest-1",
            "name": name,
            "created_at": "2026-06-15T02:00:00+00:00",
            "metrics": {
                "windows": {
                    "all": {
                        "bets": 1000,
                        "roi_pct": 2.3,
                        "hit_rate": 0.52,
                        "net_units": 23.0,
                    }
                }
            },
        }

    def fetch_clv_trends(self, *, days=45):
        return {
            "moneyline:moneyline": {
                "market": "moneyline",
                "side": "moneyline",
                "samples": 12,
                "avg_clv_implied_delta_pct": 1.8,
                "positive_clv_count": 9,
            },
            "total:under": {
                "market": "total",
                "side": "under",
                "samples": 10,
                "avg_clv_implied_delta_pct": -0.7,
                "positive_clv_count": 3,
            },
        }


def _paper_bet(game_date: date, market: str, result: str, profit_units: float, ev_pct: float) -> dict:
    return {
        "game_date": game_date,
        "market": market,
        "status": "settled",
        "result": result,
        "profit_units": profit_units,
        "stake_units": 1.0,
        "ev_pct": ev_pct,
        "closing_odds": -105,
    }


def _actual_bet(game_date: date, market: str, result: str, profit_units: float, profit_amount: float) -> dict:
    return {
        "game_date": game_date,
        "market": market,
        "status": "settled",
        "result": result,
        "profit_units": profit_units,
        "profit_amount": profit_amount,
        "stake_units": 1.0,
        "stake": 25.0,
        "closing_odds": -110,
    }


def _filter_bets(bets, *, game_date=None, start_date=None, end_date=None, status=None):
    rows = []
    for bet in bets:
        day = bet["game_date"]
        if game_date and day != game_date:
            continue
        if start_date and day < start_date:
            continue
        if end_date and day > end_date:
            continue
        if status and bet.get("status") != status:
            continue
        rows.append(bet)
    return rows
