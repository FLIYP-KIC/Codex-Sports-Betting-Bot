from mlb_betting_bot.action_strategy import build_action_cap_diagnostics


def test_action_cap_diagnostics_compares_multiple_cap_levels() -> None:
    card_rows = [
        {
            "card_date": "2026-06-04",
            "card": {
                "selection_policy": {"bankroll": 1000, "base_unit": 15, "game_exposure_cap": 60},
                "recommendations": [_candidate(1), _candidate(2), _candidate(3)],
                "evaluated_recommendations": [
                    _candidate(1),
                    _candidate(2),
                    _candidate(3),
                    _candidate(4),
                    _candidate(5),
                ],
            },
        }
    ]
    paper_bets = [
        {
            "game_date": "2026-06-04",
            "mlb_game_pk": 1,
            "market": "moneyline",
            "display_line": "Home 1 ML",
            "status": "settled",
            "result": "win",
            "stake_units": 1,
            "profit_units": 1.1,
            "clv_implied_delta_pct": 0.2,
        },
        {
            "game_date": "2026-06-04",
            "mlb_game_pk": 2,
            "market": "moneyline",
            "display_line": "Home 2 ML",
            "status": "settled",
            "result": "loss",
            "stake_units": 1,
            "profit_units": -1,
            "clv_implied_delta_pct": -0.1,
        },
    ]

    result = build_action_cap_diagnostics(
        card_rows,
        paper_bets,
        cap_levels=(0.05, 0.08),
    )

    assert result["cards_with_evaluated_recommendations"] == 1
    assert result["cap_scenarios"][0]["selected_candidates"] == 3
    assert result["cap_scenarios"][0]["estimated_extra_bets"] == 0
    assert result["cap_scenarios"][1]["selected_candidates"] == 5
    assert result["cap_scenarios"][1]["estimated_extra_bets"] == 2
    assert result["cap_scenarios"][1]["market_split"] == {"moneyline": 5}
    assert result["cap_scenarios"][1]["observed"]["settled_matches"] == 2
    assert result["cap_scenarios"][1]["observed"]["net_units"] == 0.1


def _candidate(game_pk: int) -> dict:
    return {
        "card_date": "2026-06-04",
        "mlb_game_pk": game_pk,
        "market": "moneyline",
        "selection": f"Home {game_pk}",
        "display_line": f"Home {game_pk} ML",
        "ev_pct": 25 - game_pk,
        "stake": 15,
    }
