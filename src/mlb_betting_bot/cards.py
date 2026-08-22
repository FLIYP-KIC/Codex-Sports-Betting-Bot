from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from mlb_betting_bot.modeling import GamePrediction
from mlb_betting_bot.pricing import build_priced_recommendations


@dataclass(frozen=True)
class RecommendationCard:
    card_date: date
    as_of: datetime
    status: str
    summary: str
    predictions: list[dict[str, Any]]
    recommendations: list[dict[str, Any]]
    odds_summary: dict[str, Any] | None = None
    evaluated_recommendations: list[dict[str, Any]] | None = None
    selection_policy: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "card_date": self.card_date.isoformat(),
            "as_of": self.as_of.isoformat(),
            "status": self.status,
            "summary": self.summary,
            "predictions": self.predictions,
            "recommendations": self.recommendations,
            "evaluated_recommendations": self.evaluated_recommendations or [],
            "selection_policy": self.selection_policy,
            "odds_summary": self.odds_summary,
        }


def build_recommendation_card(
    card_date: date,
    predictions: list[GamePrediction],
    as_of: datetime | None = None,
    odds_events: list[dict[str, Any]] | None = None,
    bankroll: float = 1000.0,
) -> RecommendationCard:
    timestamp = as_of or datetime.now(timezone.utc)
    if odds_events is not None:
        priced_recs, odds_summary = build_priced_recommendations(
            predictions=predictions,
            odds_events=odds_events,
            bankroll=bankroll,
            as_of=timestamp,
        )
        evaluated_recs = list(odds_summary.pop("evaluated_recommendations", []))
        selection_policy = odds_summary.get("selection_policy")
        status = "PASS" if not priced_recs else "PRICED_EV"
        summary = (
            "PASS: odds were available, but no priced candidate cleared the EV threshold."
            if not priced_recs
            else (
                f"{len(priced_recs)} priced +EV candidate(s) found. "
                "Recommendation-only mode; no wager was placed."
            )
        )
        return RecommendationCard(
            card_date=card_date,
            as_of=timestamp,
            status=status,
            summary=summary,
            predictions=[prediction.as_dict() for prediction in predictions],
            recommendations=priced_recs,
            evaluated_recommendations=evaluated_recs,
            selection_policy=selection_policy,
            odds_summary=odds_summary,
        )

    recs: list[dict[str, Any]] = []
    for prediction in predictions:
        if prediction.moneyline_lean != "PASS":
            team = (
                prediction.home_team
                if prediction.moneyline_lean == "HOME"
                else prediction.away_team
            )
            probability = _confidence_from_probability(
                prediction.home_win_probability,
                prediction.moneyline_lean,
            )
            recs.append(
                {
                    "mlb_game_pk": prediction.mlb_game_pk,
                    "home_team": prediction.home_team,
                    "away_team": prediction.away_team,
                    "market": "moneyline",
                    "selection": f"{team} ML",
                    "display_line": f"{team} ML",
                    "side": prediction.moneyline_lean,
                    "model_probability": probability,
                    "confidence": probability,
                    "rationale": "Model lean only; no current book line or EV calculation attached.",
                }
            )
        if prediction.total_lean != "PASS":
            line = 9.5 if prediction.total_lean == "OVER" else 7.0
            selection = "Over" if prediction.total_lean == "OVER" else "Under"
            recs.append(
                {
                    "mlb_game_pk": prediction.mlb_game_pk,
                    "home_team": prediction.home_team,
                    "away_team": prediction.away_team,
                    "market": "total",
                    "selection": f"{selection} {line:g} runs",
                    "display_line": f"{selection} {line:g} runs",
                    "side": prediction.total_lean,
                    "line": line,
                    "expected_total_runs": prediction.expected_total_runs,
                    "rationale": "Run-environment lean only; no current book total attached.",
                }
            )

    status = "PASS" if not recs else "MODEL_LEANS"
    summary = (
        "PASS: no model leans cleared the v1 threshold."
        if not recs
        else f"{len(recs)} model lean(s); no wagers because current odds are not enabled."
    )
    return RecommendationCard(
        card_date=card_date,
        as_of=timestamp,
        status=status,
        summary=summary,
        predictions=[prediction.as_dict() for prediction in predictions],
        recommendations=recs,
        odds_summary=None,
    )


def _confidence_from_probability(probability: float, selection: str) -> float:
    if selection == "HOME":
        return round(probability, 4)
    return round(1 - probability, 4)
