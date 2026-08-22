from __future__ import annotations

from datetime import datetime, timezone

from mlb_betting_bot.actual_bets import (
    LOSS_RESULT,
    PUSH_RESULT,
    VOID_RESULT,
    WIN_RESULT,
    build_actual_bet_records_from_card,
    build_june_5_2026_actual_backfill_records,
    calculate_clv_fields,
    clv_implied_delta_pct,
    directional_line_clv,
    profit_amount,
    profit_units,
    select_latest_priced_cards,
    settle_actual_bet,
    summarize_actual_bets,
)
from mlb_betting_bot.storage import PostgresStore


def test_settle_actual_bets_resolves_moneyline_and_total_outcomes() -> None:
    final_game = _game(status="Final", home_score=5, away_score=3)

    moneyline = settle_actual_bet(_bet("moneyline", "Home Club", odds=120), final_game)
    over = settle_actual_bet(_bet("total", "Over 7.5", odds=-110, line=7.5), final_game)
    under_loss = settle_actual_bet(_bet("total", "Under 7.5", odds=-110, line=7.5), final_game)

    assert moneyline is not None
    assert moneyline["result"] == WIN_RESULT
    assert moneyline["profit_units"] == 1.2
    assert moneyline["profit_amount"] == 18.0
    assert over is not None
    assert over["result"] == WIN_RESULT
    assert over["profit_units"] == 0.9091
    assert over["profit_amount"] == 13.64
    assert under_loss is not None
    assert under_loss["result"] == LOSS_RESULT
    assert under_loss["profit_units"] == -1.0
    assert under_loss["profit_amount"] == -15.0


def test_settle_actual_bets_handles_push_void_and_unfinished_games() -> None:
    push = settle_actual_bet(
        _bet("total", "Under 8", odds=-105, line=8),
        _game(status="Final", home_score=5, away_score=3),
    )
    void = settle_actual_bet(
        _bet("moneyline", "Home Club", odds=-130),
        _game(status="Postponed", home_score=None, away_score=None),
    )
    open_result = settle_actual_bet(
        _bet("moneyline", "Home Club", odds=-130),
        _game(status="In Progress", home_score=2, away_score=1),
    )

    assert push is not None
    assert push["result"] == PUSH_RESULT
    assert push["profit_units"] == 0.0
    assert void is not None
    assert void["result"] == VOID_RESULT
    assert void["status"] == "void"
    assert open_result is None


def test_actual_bet_clv_and_profit_math() -> None:
    assert profit_units(164, WIN_RESULT, stake_units=1) == 1.64
    assert profit_amount(-104, WIN_RESULT, stake=15) == 14.42
    assert profit_units(-105, LOSS_RESULT, stake_units=1) == -1.0
    assert clv_implied_delta_pct(110, -105) == 3.6005
    assert directional_line_clv(
        market="total",
        selection="Under 12 runs",
        entry_line=12,
        closing_line=11.5,
    ) == 0.5
    assert calculate_clv_fields(
        {
            "market": "total",
            "selection": "Over 7.5",
            "entry_odds": 100,
            "closing_odds": -110,
            "entry_line": 7.5,
            "closing_line": 8,
        }
    ) == {"clv_implied_delta_pct": 2.381, "line_clv": 0.5}


def test_summarize_actual_bets_calculates_record_roi_and_money() -> None:
    summary = summarize_actual_bets(
        [
            {
                "status": "settled",
                "result": WIN_RESULT,
                "profit_units": 1.64,
                "stake_units": 1,
                "profit_amount": 24.60,
                "stake": 15,
                "closing_odds": None,
            },
            {
                "status": "settled",
                "result": LOSS_RESULT,
                "profit_units": -1,
                "stake_units": 1,
                "profit_amount": -15,
                "stake": 15,
                "closing_odds": -110,
            },
            {
                "status": "settled",
                "result": PUSH_RESULT,
                "profit_units": 0,
                "stake_units": 1,
                "profit_amount": 0,
                "stake": 15,
                "closing_odds": 100,
            },
            {"status": "open", "result": None, "profit_units": 0, "stake_units": 1, "stake": 15},
        ]
    )

    assert summary["open"] == 1
    assert summary["settled"] == 3
    assert summary["wins"] == 1
    assert summary["losses"] == 1
    assert summary["pushes"] == 1
    assert summary["net_units"] == 0.64
    assert summary["net_amount"] == 9.6
    assert summary["roi_pct"] == 21.3333
    assert summary["pending_closing_lines"] == 2


def test_actual_bet_insert_is_idempotent_for_rerun_cards() -> None:
    first_records = build_actual_bet_records_from_card(
        source_card_id="card-a",
        model_run_id="model-a",
        card=_card(),
    )
    rerun_records = build_actual_bet_records_from_card(
        source_card_id="card-b",
        model_run_id="model-a",
        card=_card(),
    )
    store = FakeActualBetStore()

    assert first_records[0]["dedupe_key"] == rerun_records[0]["dedupe_key"]
    assert store.insert_actual_bets(first_records) == 1
    assert store.insert_actual_bets(rerun_records) == 0


def test_select_latest_priced_cards_uses_latest_card_only() -> None:
    old_card = {"id": "old", "card_date": "2026-06-04", "as_of": "2026-06-04T10:00:00Z", "card": _card()}
    new_card_payload = _card()
    new_card_payload["recommendations"][0]["odds"] = 130
    new_card = {
        "id": "new",
        "card_date": "2026-06-04",
        "as_of": "2026-06-04T22:00:00Z",
        "card": new_card_payload,
    }

    selected = select_latest_priced_cards([old_card, new_card], latest_card_only=True)

    assert [row["id"] for row in selected] == ["new"]


def test_june_5_backfill_uses_user_stated_actuals() -> None:
    records = build_june_5_2026_actual_backfill_records(
        [
            _game_for_backfill(823455, "Chicago White Sox", "Philadelphia Phillies"),
            _game_for_backfill(824350, "Milwaukee Brewers", "Colorado Rockies"),
            _game_for_backfill(824186, "Athletics", "Houston Astros"),
        ]
    )

    assert len(records) == 3
    assert {record["display_line"] for record in records} == {
        "Chicago White Sox ML",
        "Under 12 runs",
        "Houston Astros ML",
    }
    assert all(record["source_type"] == "manual_backfill" for record in records)


class FakeActualBetStore(PostgresStore):
    def __init__(self) -> None:
        self.database_url = "postgresql://example"
        self.connection = FakeConnection()

    def _connect(self):
        return self.connection


class FakeConnection:
    def __init__(self) -> None:
        self.seen: set[str] = set()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, sql, params):
        if "actual_bet_events" in sql:
            return FakeCursor((1,))
        key = params["dedupe_key"]
        if key in self.seen:
            return FakeCursor(None)
        self.seen.add(key)
        return FakeCursor(("actual-bet-id",))


class FakeCursor:
    rowcount = 1

    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


def _card() -> dict:
    return {
        "card_date": "2026-06-05",
        "recommendations": [
            {
                "mlb_game_pk": 123,
                "commence_time": "2026-06-06T02:05:00Z",
                "home_team": "Home Club",
                "away_team": "Away Club",
                "market": "moneyline",
                "selection": "Home Club",
                "display_line": "Home Club ML",
                "book": "DraftKings",
                "book_key": "draftkings",
                "odds": 120,
                "line": None,
                "model_probability": 0.55,
                "implied_probability": 0.4545,
                "fair_line": -122,
                "play_to_odds": 110,
                "ev_pct": 21.0,
                "threshold_pct": 1.5,
                "passes_threshold": True,
                "stake": 15.0,
            }
        ],
    }


def _bet(market: str, selection: str, *, odds: int, line: float | None = None) -> dict:
    return {
        "id": "actual-bet-id",
        "mlb_game_pk": 123,
        "market": market,
        "selection": selection,
        "display_line": selection,
        "home_team": "Home Club",
        "away_team": "Away Club",
        "entry_odds": odds,
        "entry_line": line,
        "stake_units": 1.0,
        "stake": 15.0,
    }


def _game(status: str, home_score: int | None, away_score: int | None) -> dict:
    return {
        "mlb_game_pk": 123,
        "status": status,
        "home_team_name": "Home Club",
        "away_team_name": "Away Club",
        "home_score": home_score,
        "away_score": away_score,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def _game_for_backfill(game_pk: int, away_team: str, home_team: str) -> dict:
    return {
        "mlb_game_pk": game_pk,
        "game_date": "2026-06-05",
        "start_time": "2026-06-05T23:05:00Z",
        "away_team_name": away_team,
        "home_team_name": home_team,
        "status": "Final",
    }
