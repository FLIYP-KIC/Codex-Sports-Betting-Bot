import Link from "next/link";
import { notFound } from "next/navigation";
import { Check, ChevronDown, ClipboardList, Radio, Save, Send, X } from "lucide-react";
import { confirmCardRecommendationAction, postCardToTelegramAction } from "../../actions";
import { AppShell } from "../../../components/command-center/app-shell";
import { CommandLink, EmptyState, MetricCard, Notice, PageHeader, SectionCard, StatStrip, StatusBadge } from "../../../components/command-center/ui";
import {
  getActualBets,
  getCardPostingForDate,
  getLatestCardForDate,
  getPolymarketCoverageForDate
} from "../../../lib/data";
import { formatCurrency, formatOdds, formatPct, formatPrice, formatProbability, formatTime } from "../../../lib/format";

export const dynamic = "force-dynamic";

export default async function CardDatePage({
  params
}: {
  params: Promise<{ date: string }>;
}) {
  const { date } = await params;
  let cardRow;
  try {
    cardRow = await getLatestCardForDate(date);
  } catch (error) {
    return (
      <AppShell connectionStatus="error">
        <PageHeader title="Today’s Card" description={`Card date ${date}`} />
        <Notice tone="negative">Database error: {formatError(error)}</Notice>
      </AppShell>
    );
  }
  if (!cardRow) {
    notFound();
  }
  const [actuals, posting, polymarket] = await Promise.all([
    getActualBets({ window: "all", gameDate: date }),
    getCardPostingForDate(date),
    getPolymarketCoverageForDate(date)
  ]);
  const recommendations = cardRow.card.recommendations ?? [];
  const evaluatedRecommendations = cardRow.card.evaluated_recommendations ?? recommendations;
  const posted = posting?.status === "sent";
  const totalEv = recommendations.reduce((total, rec) => total + (numberValue(rec.display_ev_pct ?? rec.ev_pct) ?? 0), 0);
  const totalStake = recommendations.reduce((total, rec) => total + (numberValue(rec.stake) ?? 0), 0);
  const trackedCount = recommendations.filter((rec) => adjustedStatus(rec) === "tracked").length;
  const watchlistCount = recommendations.filter((rec) => adjustedStatus(rec) === "watchlist").length;
  const guardrailFlags = recommendations.reduce((total, rec) => total + reviewFlags(rec).length, 0);
  const cardMetadata: unknown = cardRow.card;
  const runlineModel = isRecord(cardMetadata) && isRecord(cardMetadata.runline_model)
    ? cardMetadata.runline_model
    : null;

  return (
    <AppShell>
      <PageHeader
        title="Today’s Card"
        description={`Generated: ${formatTime(cardRow.as_of)} · ${recommendations.length} candidates found`}
        actions={
          <>
            <CommandLink href={`/?date=${date}`}>Dashboard</CommandLink>
            <CommandLink href={`/cards/${date}/slate`}>
              {recommendations.length} selected · {evaluatedRecommendations.length} evaluated
            </CommandLink>
            <form action={postCardToTelegramAction}>
              <input type="hidden" name="card_id" value={cardRow.id} />
              <input type="hidden" name="return_to" value={`/cards/${date}`} />
              <button className="cc-button secondary" type="submit">
                <Send size={16} /> {posted ? "Repost to Telegram" : "Post to Telegram"}
              </button>
            </form>
          </>
        }
      />

      {actuals.connectionStatus === "error" ? <Notice tone="negative">Database error: {actuals.error}</Notice> : null}

      <div className="cc-cardTopline">
        <MetricCard label="Card Status" value={String(cardRow.status).toUpperCase()} detail={posted ? "Posted to Telegram" : "Not posted to Telegram"} icon={ClipboardList} tone={posted ? "positive" : "warning"} />
        <MetricCard label="Raw EV" value={formatPct(totalEv)} detail="Uncapped model EV across candidates" icon={Check} tone={totalEv >= 0 ? "positive" : "negative"} />
        <MetricCard label="Recommended Stake" value={formatCurrency(totalStake)} detail="Sum of candidate stakes" icon={Save} tone="info" />
        <MetricCard label="Market Coverage" value={`${polymarket.matched}/${polymarket.sides}`} detail={`${polymarket.review} need review`} icon={Radio} tone={polymarket.review ? "warning" : "positive"} />
        <MetricCard label="Guardrails" value={`${trackedCount} bet-ready`} detail={`${watchlistCount} watchlist · ${guardrailFlags} flags`} icon={Check} tone={trackedCount ? "positive" : watchlistCount ? "warning" : "neutral"} />
      </div>

      <div className="cc-cardLayout">
        <div className="cc-cardMain">
          <div className="cc-filterRow">
            <StatusBadge tone="candidate">Candidates {recommendations.length}</StatusBadge>
            <StatusBadge tone="info">Evaluated {evaluatedRecommendations.length}</StatusBadge>
            <StatusBadge tone="positive">Actual Bets {actuals.bets.length}</StatusBadge>
            <StatusBadge tone={posted ? "positive" : "warning"}>{posted ? "Posted" : "Draft"}</StatusBadge>
            <span className="cc-filterSpacer" />
            <StatusBadge tone={trackedCount ? "positive" : "warning"}>Tracked {trackedCount}</StatusBadge>
            <StatusBadge tone={watchlistCount ? "warning" : "neutral"}>Watchlist {watchlistCount}</StatusBadge>
            <StatusBadge tone={runlineModel?.status === "active" ? "warning" : "neutral"}>
              RL model {String(runlineModel?.status ?? "unavailable")} · {String(runlineModel?.projected_games ?? 0)} projected
            </StatusBadge>
            <StatusBadge tone="info">Polymarket {polymarket.pricedSides} priced</StatusBadge>
          </div>

          <div className="cc-recommendationList">
            {recommendations.map((rec, index) => {
              const logged = isLogged(rec, actuals.bets);
              const pm = isRecord(rec.polymarket_reference) ? rec.polymarket_reference : null;
              const selectionStatus = adjustedStatus(rec);
              const baseStatus = String(rec.selection_status ?? "watchlist");
              const statusTone = selectionStatus === "tracked" ? "positive" : selectionStatus === "watchlist" ? "warning" : "negative";
              const calibration = isRecord(rec.calibration) ? rec.calibration : null;
              const flags = reviewFlags(rec);
              const isRunlineShadow = String(rec.market) === "runline" && Boolean(rec.shadow_mode);
              return (
                <article className={`cc-recCard ${logged ? "logged" : ""}`} key={`${String(rec.mlb_game_pk)}-${index}`}>
                  <div className="cc-recAccent" />
                  <div className="cc-recEvent">
                    <span>
                      <b>MLB</b>
                      <StatusBadge tone={isRunlineShadow ? "warning" : String(rec.market) === "total" ? "candidate" : "info"}>
                        {String(rec.market ?? "market")}
                      </StatusBadge>
                      <StatusBadge tone={statusTone}>{selectionStatus}</StatusBadge>
                      {baseStatus !== selectionStatus ? <StatusBadge tone="warning">downgraded</StatusBadge> : null}
                    </span>
                    <h2>{String(rec.away_team ?? "Away")} @ {String(rec.home_team ?? "Home")}</h2>
                    <p>{String(rec.commence_time ? formatTime(rec.commence_time) : date)}</p>
                    <div className="cc-riskFlags">
                      <span>Decision {formatProbability(numberValue(rec.decision_probability ?? rec.model_probability))}</span>
                      {numberValue(rec.base_model_probability) !== null ? <span>Base {formatProbability(numberValue(rec.base_model_probability))}</span> : null}
                      {numberValue(rec.calibrated_model_probability) !== null ? <span>Calibrated {formatProbability(numberValue(rec.calibrated_model_probability))}</span> : null}
                      {numberValue(rec.market_consensus_probability) !== null ? <span>LOO market {formatProbability(numberValue(rec.market_consensus_probability))}</span> : null}
                      <span>Market gap {formatPct(numberValue(rec.market_disagreement_pp), 1)}</span>
                      <span>Context {formatPct((numberValue(rec.context_confidence) ?? 0) * 100, 0)}</span>
                      <span>CLV {String(rec.clv_status ?? "no_data").replaceAll("_", " ")}</span>
                      <span>Play to {formatOdds(numberValue(rec.play_to_odds))}</span>
                      {pm ? <span>Polymarket {formatPrice(numberValue(pm.price))}</span> : null}
                      {calibration ? <span>Gate {formatPct(numberValue(calibration.tracked_threshold_pct))}</span> : null}
                      {flags.slice(0, 4).map((flag) => <span key={flag}>{flag.replaceAll("_", " ")}</span>)}
                    </div>
                  </div>

                  <div className="cc-recPick">
                    <h3>{String(rec.display_line ?? rec.selection ?? "Recommendation")}</h3>
                    <p>{marketDescription(String(rec.market ?? ""))}</p>
                  </div>

                  <div className="cc-recMetrics">
                    <div>
                      <span>Best Odds</span>
                      <strong>{formatOdds(numberValue(rec.odds))}</strong>
                      <small>{String(rec.book ?? "Best book")}</small>
                    </div>
                    <div>
                      <span>Fair Line</span>
                      <strong>{formatOdds(numberValue(rec.fair_line))}</strong>
                    </div>
                    <div>
                      <span>Display EV</span>
                      <strong className="cc-positive">{formatPct(numberValue(rec.display_ev_pct ?? rec.ev_pct))}</strong>
                      <small>Raw {formatPct(numberValue(rec.raw_ev_pct ?? rec.ev_pct))}</small>
                    </div>
                    <div>
                      <span>Disagreement</span>
                      <strong>{formatPct(numberValue(rec.market_disagreement_pp), 1)}</strong>
                      <small>Model vs market</small>
                    </div>
                    <div>
                      <span>Suggested Stake</span>
                      <strong>{formatCurrency(numberValue(rec.stake) ?? 15)}</strong>
                    </div>
                  </div>

                  <div className="cc-recActions">
                    <form action={confirmCardRecommendationAction}>
                      <input type="hidden" name="card_id" value={cardRow.id} />
                      <input type="hidden" name="recommendation_index" value={index} />
                      <button className="cc-button primary" type="submit" disabled={logged || !rec.odds || isRunlineShadow}>
                        <Check size={16} /> {isRunlineShadow ? "Shadow Only" : logged ? "In Ledger" : "Confirm Bet"}
                      </button>
                    </form>
                    <button className="cc-button secondary" type="button">
                      <X size={16} /> Reject
                    </button>
                    <button className="cc-iconButton" type="button" aria-label="More actions">
                      <ChevronDown size={16} />
                    </button>
                    <Link href={`/bets/new`} className="cc-analysisLink">Manual Entry</Link>
                  </div>
                </article>
              );
            })}
            {!recommendations.length ? <EmptyState>No recommendations on this card.</EmptyState> : null}
          </div>
        </div>

        <aside className="cc-cardAside">
          <SectionCard title="Card Notes">
            <p className="cc-panelText">{cardRow.summary || "No model summary was stored with this card."}</p>
            <CommandLink href="/model-audit">Open Model Audit</CommandLink>
          </SectionCard>

          <SectionCard title="Risk Summary">
            <StatStrip
              items={[
                { label: "Total Stakes", value: formatCurrency(totalStake) },
                { label: "Candidate Count", value: recommendations.length.toString() },
                { label: "Tracked", value: trackedCount.toString(), tone: trackedCount ? "positive" : "neutral" },
                { label: "Watchlist", value: watchlistCount.toString(), tone: watchlistCount ? "warning" : "neutral" },
                { label: "Duplicate Markets", value: duplicateMarketCount(recommendations).toString(), tone: duplicateMarketCount(recommendations) ? "warning" : "positive" },
                { label: "Guardrail Flags", value: guardrailFlags.toString(), tone: guardrailFlags ? "warning" : "positive" }
              ]}
            />
          </SectionCard>

          <SectionCard title="Telegram Status">
            <div className="cc-telegramStatus">
              <StatusBadge tone={posted ? "positive" : "warning"}>{posted ? "Posted" : "Not Posted"}</StatusBadge>
              <p>{posting ? `${formatTime(posting.sent_at)} · ${posting.telegram_message_id ?? posting.error ?? "logged"}` : "Card has not been posted to Telegram yet."}</p>
            </div>
            <form action={postCardToTelegramAction}>
              <input type="hidden" name="card_id" value={cardRow.id} />
              <input type="hidden" name="return_to" value={`/cards/${date}`} />
              <button className="cc-button secondary full" type="submit">Preview / Post Telegram Card</button>
            </form>
          </SectionCard>

          <SectionCard title="Actuals For Date">
            <div className="cc-list compact">
              {actuals.bets.slice(0, 5).map((bet) => (
                <Link className="cc-listRow" href={`/bets/${bet.id}`} key={bet.id}>
                  <strong>{bet.display_line}</strong>
                  <small>{bet.result ?? bet.status} · {formatOdds(bet.entry_odds)}</small>
                </Link>
              ))}
              {!actuals.bets.length ? <EmptyState>No actual bets logged for this card date.</EmptyState> : null}
            </div>
          </SectionCard>
        </aside>
      </div>
    </AppShell>
  );
}

function isLogged(rec: Record<string, unknown>, bets: Array<Record<string, unknown>>) {
  return bets.some((bet) => {
    return (
      Number(bet.mlb_game_pk) === Number(rec.mlb_game_pk) &&
      String(bet.market) === String(rec.market) &&
      String(bet.display_line) === String(rec.display_line ?? rec.selection)
    );
  });
}

function duplicateMarketCount(recommendations: Array<Record<string, unknown>>) {
  const seen = new Set<string>();
  let duplicates = 0;
  for (const rec of recommendations) {
    const market = String(rec.market ?? "");
    const side = String(rec.selection ?? rec.display_line ?? "").toLowerCase().startsWith("under") ? "under" : String(rec.selection ?? rec.display_line ?? "").toLowerCase().startsWith("over") ? "over" : "side";
    const marketFamily = market === "moneyline" || market === "runline" ? "side_family" : market;
    const key = `${String(rec.mlb_game_pk)}:${marketFamily}:${side}`;
    if (seen.has(key)) duplicates += 1;
    seen.add(key);
  }
  return duplicates;
}

function marketDescription(market: string) {
  if (market === "total") return "Full Game Total";
  if (market === "runline") return "Full Game Run Line · Shadow";
  return "Moneyline";
}

function adjustedStatus(rec: Record<string, unknown>) {
  return String(rec.adjusted_selection_status ?? rec.selection_status ?? "watchlist");
}

function reviewFlags(rec: Record<string, unknown>) {
  return Array.isArray(rec.review_flags) ? rec.review_flags.map(String) : [];
}

function numberValue(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function formatError(error: unknown) {
  const message = error instanceof Error ? error.message : "";
  return message.trim() || "Local Postgres is not running. Start Docker Desktop, then run `docker compose --env-file .env -f infra/docker-compose.yml up -d postgres` and `mlb-bot migrate`.";
}
