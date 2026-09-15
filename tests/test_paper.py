from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone

from mlb_betting_bot.paper import (
    LOSS_RESULT,
    PUSH_RESULT,
    VOID_RESULT,
    WIN_RESULT,
    attach_paper_tracking,
    build_paper_bet_records,
    settle_paper_bet,
    summarize_paper_bets,
)
from mlb_betting_bot.storage import PostgresStore


def test_settle_paper_bets_resolves_moneyline_and_total_outcomes() -> None:
    final_game = _game(status="Final", home_score=5, away_score=3)

    moneyline = settle_paper_bet(_bet("moneyline", "Home Club", odds=120), final_game)
    over = settle_paper_bet(_bet("total", "Over 7.5", odds=-110, line=7.5), final_game)
    under_loss = settle_paper_bet(_bet("total", "Under 7.5", odds=-110, line=7.5), final_game)

    assert moneyline is not None
    assert moneyline["result"] == WIN_RESULT
    assert moneyline["profit_units"] == 1.2
    assert over is not None
    assert over["result"] == WIN_RESULT
    assert over["profit_units"] == 0.9091
    assert under_loss is not None
    assert under_loss["result"] == LOSS_RESULT
    assert under_loss["profit_units"] == -1.0


def test_settle_paper_bets_handles_push_void_and_unfinished_games() -> None:
    push = settle_paper_bet(
        _bet("total", "Under 8", odds=-105, line=8),
        _game(status="Final", home_score=5, away_score=3),
    )
    void = settle_paper_bet(
        _bet("moneyline", "Home Club", odds=-130),
        _game(status="Postponed", home_score=None, away_score=None),
    )
    open_result = settle_paper_bet(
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


def test_settle_paper_bet_resolves_standard_runline_for_selected_team() -> None:
    final_game = _game(status="Final", home_score=5, away_score=3)

    home_favorite = settle_paper_bet(
        {
            **_bet("runline", "Home Club", odds=145, line=-1.5),
            "side": "home",
            "stake_units": 1.0,
        },
        final_game,
    )
    away_underdog = settle_paper_bet(
        {
            **_bet("runline", "Away Club", odds=-165, line=1.5),
            "side": "away",
            "stake_units": 1.0,
        },
        final_game,
    )

    assert home_favorite is not None
    assert home_favorite["result"] == WIN_RESULT
    assert home_favorite["profit_units"] == 1.45
    assert away_underdog is not None
    assert away_underdog["result"] == LOSS_RESULT
    assert away_underdog["profit_units"] == -1.0


def test_summarize_paper_bets_calculates_record_and_roi() -> None:
    summary = summarize_paper_bets(
        [
            {"status": "settled", "result": WIN_RESULT, "profit_units": 1.2, "stake_units": 1},
            {"status": "settled", "result": LOSS_RESULT, "profit_units": -1, "stake_units": 1},
            {"status": "settled", "result": PUSH_RESULT, "profit_units": 0, "stake_units": 1},
            {"status": "void", "result": VOID_RESULT, "profit_units": 0, "stake_units": 1},
            {"status": "open", "result": None, "profit_units": 0, "stake_units": 1},
        ]
    )

    assert summary["open"] == 1
    assert summary["settled"] == 3
    assert summary["wins"] == 1
    assert summary["losses"] == 1
    assert summary["pushes"] == 1
    assert summary["voids"] == 1
    assert summary["net_units"] == 0.2
    assert summary["roi_pct"] == 6.6667
    assert summary["hit_rate"] == 0.5


def test_paper_bet_insert_is_idempotent_for_rerun_cards() -> None:
    first_records = build_paper_bet_records(
        recommendation_card_id="card-a",
        model_run_id="model-a",
        card=_card(),
    )
    rerun_records = build_paper_bet_records(
        recommendation_card_id="card-b",
        model_run_id="model-a",
        card=_card(),
    )
    store = FakePaperBetStore()

    assert first_records[0]["dedupe_key"] == rerun_records[0]["dedupe_key"]
    assert store.insert_paper_bets(first_records) == 1
    assert store.insert_paper_bets(rerun_records) == 0


def test_paper_bet_records_use_card_date_not_utc_commence_date() -> None:
    records = build_paper_bet_records(
        recommendation_card_id="card-a",
        model_run_id="model-a",
        card=_card(),
    )

    assert records[0]["game_date"] == "2026-06-05"


def test_paper_bet_records_exclude_prices_outside_tracked_band() -> None:
    card = deepcopy(_card())
    card["recommendations"][0].update(
        {
            "market": "runline",
            "shadow_mode": True,
            "odds": 126,
            "selection_status": "do-not-bet",
            "calibration": {"reasons": ["odds_outside_tracked_band"]},
        }
    )

    records = build_paper_bet_records(
        recommendation_card_id="card-a",
        model_run_id="model-a",
        runline_model_run_id="runline-model-a",
        card=card,
    )

    assert records == []


def test_paper_bet_identity_ignores_transient_price_and_book() -> None:
    later_card = deepcopy(_card())
    later_card["recommendations"][0]["odds"] = 130
    later_card["recommendations"][0]["book"] = "FanDuel"
    later_card["recommendations"][0]["book_key"] = "fanduel"

    first = build_paper_bet_records(
        recommendation_card_id="card-a", model_run_id="model-a", card=_card()
    )[0]
    later = build_paper_bet_records(
        recommendation_card_id="card-b", model_run_id="model-a", card=later_card
    )[0]

    assert first["dedupe_key"] == later["dedupe_key"]


def test_attach_paper_tracking_adds_card_metadata() -> None:
    card = attach_paper_tracking(_card(), inserted=1)

    assert card["paper_tracking"] == {
        "mode": "paper",
        "eligible_recommendations": 1,
        "inserted": 1,
        "stake_units": 1.0,
    }


def test_runline_shadow_is_tracked_as_zero_stake_paper_bet() -> None:
    card = deepcopy(_card())
    card["recommendations"] = [
        {
            **card["recommendations"][0],
            "market": "runline",
            "selection": "Home Club",
            "display_line": "Home Club -1.5",
            "side": "home",
            "line": -1.5,
            "selection_status": "tracked",
            "shadow_mode": True,
            "stake": 0.0,
            "stake_units": 0.0,
            "selected_book_no_vig_probability": 0.48,
        }
    ]

    tracked = attach_paper_tracking(card)

    records = build_paper_bet_records(
        recommendation_card_id="card-a",
        model_run_id="model-a",
        runline_model_run_id="runline-model-a",
        card=card,
    )
    assert len(records) == 1
    assert records[0]["model_run_id"] == "runline-model-a"
    assert records[0]["stake"] == 0.0
    assert records[0]["stake_units"] == 0.0
    assert records[0]["implied_probability"] == 0.48
    assert tracked["paper_tracking"]["eligible_recommendations"] == 1
    assert tracked["paper_tracking"]["runline_shadow_recommendations"] == 1
    assert tracked["paper_tracking"]["runline_shadow_stake_units"] == 0


class FakePaperBetStore(PostgresStore):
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
        key = params["dedupe_key"]
        if key in self.seen:
            return FakeCursor(None)
        self.seen.add(key)
        return FakeCursor(("paper-bet-id",))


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
        "id": "paper-bet-id",
        "mlb_game_pk": 123,
        "market": market,
        "selection": selection,
        "display_line": selection,
        "home_team": "Home Club",
        "away_team": "Away Club",
        "odds": odds,
        "line": line,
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
