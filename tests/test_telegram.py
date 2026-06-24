from mlb_betting_bot.telegram import format_card_for_telegram


def test_format_card_for_telegram_includes_line_price_ev_and_play_to() -> None:
    text = format_card_for_telegram(
        {
            "card_date": "2026-06-04",
            "status": "PRICED_EV",
            "summary": "1 priced +EV candidate found.",
            "paper_tracking": {
                "eligible_recommendations": 1,
                "inserted": 1,
                "stake_units": 1.0,
            },
            "recommendations": [
                {
                    "display_line": "Boston Red Sox ML",
                    "home_team": "New York Yankees",
                    "away_team": "Boston Red Sox",
                    "odds": -105,
                    "book": "DraftKings",
                    "ev_pct": 4.25,
                    "play_to_odds": -125,
                    "stake": 15.0,
                }
            ],
        }
    )

    assert "Paper tracking: 1 eligible · 1 new tracked · 1u each" in text
    assert "Boston Red Sox at New York Yankees: Boston Red Sox ML at -105 (DraftKings)" in text
    assert "EV 4.25%" in text
    assert "play to -125" in text
    assert "stake $15.00" in text
