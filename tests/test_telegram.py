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
                    "model_probability": 0.55,
                    "raw_model_probability": 0.61,
                    "market_consensus_probability": 0.535,
                    "adjusted_selection_status": "tracked",
                    "tightening_rationale": "Clears price and context guardrails.",
                }
            ],
        }
    )

    assert "Paper tracking: 1 eligible · 1 new tracked · 1u each" in text
    assert "Boston Red Sox at New York Yankees: Boston Red Sox ML at -105 (DraftKings)" in text
    assert "EV 4.25%" in text
    assert "play to -125" in text
    assert "stake $15.00" in text
    assert "[TRACKED]" in text
    assert "Probability: hybrid 55.0% · model 61.0% · market 53.5%" in text
    assert "Why: Clears price and context guardrails." in text


def test_format_card_for_telegram_labels_runline_shadow_and_probabilities() -> None:
    text = format_card_for_telegram(
        {
            "card_date": "2026-08-18",
            "status": "WATCHLIST",
            "summary": "1 run-line shadow candidate.",
            "runline_model": {"status": "active", "projected_games": 12},
            "runline_shadow": {"candidates": 1, "actionable_candidates": 0},
            "recommendations": [
                {
                    "market": "runline",
                    "display_line": "New York Yankees -1.5",
                    "home_team": "New York Yankees",
                    "away_team": "Boston Red Sox",
                    "odds": 145,
                    "book": "DraftKings",
                    "ev_pct": 10.25,
                    "play_to_odds": 125,
                    "stake": 0.0,
                    "decision_probability": 0.45,
                    "base_model_probability": 0.44,
                    "calibrated_model_probability": 0.45,
                    "market_consensus_probability": 0.42,
                    "adjusted_selection_status": "watchlist",
                    "shadow_mode": True,
                }
            ],
        }
    )

    assert "Run line: SHADOW · 1 watchlist candidate(s) · 0u · no wager placement" in text
    assert "Run-line model: active · 12 projected · shadow" in text
    assert "Probability: decision 45.0% · base 44.0% · calibrated 45.0% · LOO market 42.0%" in text
    assert "Mode: SHADOW ONLY · zero stake · promotion required" in text
