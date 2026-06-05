from mlb_betting_bot.telegram import format_card_for_telegram


def test_format_card_for_telegram_includes_line_price_ev_and_play_to() -> None:
    text = format_card_for_telegram(
        {
            "card_date": "2026-06-04",
            "status": "PRICED_EV",
            "summary": "1 priced +EV candidate found.",
            "recommendations": [
                {
                    "display_line": "Boston Red Sox ML",
                    "odds": -105,
                    "book": "DraftKings",
                    "ev_pct": 4.25,
                    "play_to_odds": -125,
                }
            ],
        }
    )

    assert "Boston Red Sox ML at -105 (DraftKings)" in text
    assert "EV 4.25%" in text
    assert "play to -125" in text
