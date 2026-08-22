from __future__ import annotations

import json
from typing import Any
from urllib.request import Request, urlopen

from mlb_betting_bot.pricing import format_american_odds


def format_card_for_telegram(card: dict[str, Any]) -> str:
    lines = [
        "MLB Betting Bot",
        f"Date: {card.get('card_date', 'unknown')}",
        f"Status: {card.get('status', 'unknown')}",
        str(card.get("summary", "")),
    ]
    paper_tracking = card.get("paper_tracking") or {}
    if isinstance(paper_tracking, dict) and paper_tracking.get("eligible_recommendations"):
        eligible = paper_tracking.get("eligible_recommendations")
        inserted = paper_tracking.get("inserted")
        stake_units = paper_tracking.get("stake_units")
        suffix = (
            f"{inserted} new tracked"
            if isinstance(inserted, int)
            else "preview/no writes"
        )
        unit_text = f" · {stake_units:g}u each" if isinstance(stake_units, (int, float)) else ""
        lines.append(f"Paper tracking: {eligible} eligible · {suffix}{unit_text}")

    recommendations = card.get("recommendations") or []
    if recommendations:
        lines.append("")
        lines.append("Recommendations:")
        for rec in recommendations[:10]:
            matchup = _format_matchup(rec)
            line = rec.get("display_line") or rec.get("selection")
            price = format_american_odds(rec.get("odds")) if isinstance(rec.get("odds"), int) else "-"
            ev = _format_pct(rec.get("ev_pct"))
            book = rec.get("book") or "-"
            play_to = (
                format_american_odds(rec.get("play_to_odds"))
                if isinstance(rec.get("play_to_odds"), int)
                else "-"
            )
            stake = _format_stake(rec.get("stake"))
            status = str(
                rec.get("adjusted_selection_status")
                or rec.get("selection_status")
                or "candidate"
            ).upper()
            lines.append(
                f"- [{status}] {matchup}: {line} at {price} ({book}) | EV {ev} | play to {play_to} | stake {stake}"
                if matchup
                else f"- [{status}] {line} at {price} ({book}) | EV {ev} | play to {play_to} | stake {stake}"
            )
            probability_context = _format_probability_context(rec)
            if probability_context:
                lines.append(f"  {probability_context}")
            rationale = rec.get("tightening_rationale") or rec.get("rationale")
            if rationale:
                lines.append(f"  Why: {rationale}")
            polymarket = rec.get("polymarket_reference")
            if isinstance(polymarket, dict):
                pm_price = _format_price(polymarket.get("price"))
                pm_odds = (
                    format_american_odds(polymarket.get("american_odds"))
                    if isinstance(polymarket.get("american_odds"), int)
                    else "-"
                )
                pm_edge = _format_signed_pct(polymarket.get("edge_pct"))
                pm_roi = _format_signed_pct(polymarket.get("roi_on_cost_pct"))
                lines.append(
                    f"  Polymarket: {pm_price} ({pm_odds}) | edge {pm_edge} | cost ROI {pm_roi}"
                )
    else:
        lines.append("")
        lines.append("No recommended wagers. This is recommendation-only mode.")
    return "\n".join(lines)


def send_telegram_message(bot_token: str, chat_id: str, text: str) -> dict[str, Any]:
    if not bot_token or not chat_id:
        raise ValueError("Telegram bot token and chat id are required")

    body = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    request = Request(
        f"https://api.telegram.org/bot{bot_token}/sendMessage",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _format_pct(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.2f}%"
    return "-"


def _format_stake(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"${value:.2f}"
    return "paper"


def _format_price(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value * 100:.1f}c"
    return "-"


def _format_signed_pct(value: Any) -> str:
    if isinstance(value, (int, float)):
        prefix = "+" if value > 0 else ""
        return f"{prefix}{value:.2f}%"
    return "-"


def _format_probability_context(recommendation: dict[str, Any]) -> str | None:
    hybrid = recommendation.get("model_probability")
    raw = recommendation.get("raw_model_probability")
    market = recommendation.get("market_consensus_probability")
    if not all(isinstance(value, (int, float)) for value in (hybrid, raw, market)):
        return None
    return (
        f"Probability: hybrid {hybrid * 100:.1f}% · "
        f"model {raw * 100:.1f}% · market {market * 100:.1f}%"
    )


def _format_matchup(recommendation: dict[str, Any]) -> str:
    away_team = str(recommendation.get("away_team") or "").strip()
    home_team = str(recommendation.get("home_team") or "").strip()
    if away_team and home_team:
        return f"{away_team} at {home_team}"
    return away_team or home_team
