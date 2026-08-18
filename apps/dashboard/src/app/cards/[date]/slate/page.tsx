import Link from "next/link";
import { notFound } from "next/navigation";
import { Check, ClipboardList, Gauge } from "lucide-react";
import { confirmCardRecommendationAction } from "../../../actions";
import { AppShell } from "../../../../components/command-center/app-shell";
import { CommandLink, EmptyState, MetricCard, Notice, PageHeader, SectionCard, StatusBadge } from "../../../../components/command-center/ui";
import { getActualBets, getLatestCardForDate } from "../../../../lib/data";
import { formatOdds, formatPct, formatProbability, formatTime } from "../../../../lib/format";

export const dynamic = "force-dynamic";

export default async function CardSlatePage({
  params
}: {
  params: Promise<{ date: string }>;
}) {
  const { date } = await params;
  const [cardRow, actuals] = await Promise.all([
    getLatestCardForDate(date),
    getActualBets({ window: "all", gameDate: date })
  ]);
  if (!cardRow) {
    notFound();
  }
  const card = cardRow.card;
  const selected = card.recommendations ?? [];
  const evaluated = card.evaluated_recommendations?.length ? card.evaluated_recommendations : selected;
  const predictions = card.predictions ?? [];
  const hasFullSlate = Boolean(card.evaluated_recommendations?.length);
  const selectionPolicy = isRecord(card.selection_policy) ? card.selection_policy : {};
  const selectedKeys = new Set(selected.map(candidateKey));
  const evaluatedByGame = groupByGame(evaluated);

  return (
    <AppShell>
      <PageHeader
        title="Evaluated Slate"
        description={`Card date ${date} · generated ${formatTime(cardRow.as_of)}`}
        actions={
          <>
            <CommandLink href={`/cards/${date}`}>Back To Card</CommandLink>
            <CommandLink href="/slate-performance">Slate Performance</CommandLink>
            <CommandLink href="/model-audit">Model Audit</CommandLink>
          </>
        }
      />

      {!hasFullSlate ? (
        <Notice>Older cards only stored selected recommendations. Generate a new card to see the full evaluated slate.</Notice>
      ) : null}

      <div className="cc-cardTopline">
        <MetricCard label="Selected" value={selected.length.toLocaleString("en-US")} detail="Top-card candidates after caps" icon={ClipboardList} tone="positive" />
        <MetricCard label="Evaluated" value={evaluated.length.toLocaleString("en-US")} detail="Deduped +EV candidates before caps" icon={Gauge} tone="info" />
        <MetricCard label="Skipped By Cap" value={String(selectionPolicy.skipped_by_exposure_cap ?? Math.max(0, evaluated.length - selected.length))} detail={String(selectionPolicy.cap_reason ?? "Exposure policy")} icon={Gauge} tone={evaluated.length > selected.length ? "warning" : "positive"} />
        <MetricCard label="Daily Cap" value={formatPct(numberValue(selectionPolicy.daily_exposure_pct) !== null ? Number(selectionPolicy.daily_exposure_pct) * 100 : null)} detail={`${formatCurrencyLike(selectionPolicy.daily_exposure_cap)} exposure cap`} icon={Gauge} tone="info" />
      </div>

      <SectionCard title="Game-By-Game Evaluation" description="Every model-predicted game with the top evaluated pick, if one cleared raw EV filters.">
        <div className="cc-tableScroll">
          <table className="cc-table">
            <thead>
              <tr>
                <th>Game</th>
                <th>Model</th>
                <th>Top Evaluated Pick</th>
                <th>Odds</th>
                <th>EV</th>
                <th>Status</th>
                <th>Guardrails</th>
              </tr>
            </thead>
            <tbody>
              {predictions.map((prediction, index) => {
                const gamePk = Number(prediction.mlb_game_pk);
                const candidates = evaluatedByGame.get(gamePk) ?? [];
                const top = candidates[0] ?? null;
                const selectedPick = top ? selectedKeys.has(candidateKey(top)) : false;
                const runline = isRecord(prediction.runline_projection) ? prediction.runline_projection : null;
                return (
                  <tr key={`${gamePk}-${index}`}>
                    <td>
                      {String(prediction.away_team ?? "Away")} @ {String(prediction.home_team ?? "Home")}
                      <small>{prediction.as_of ? formatTime(String(prediction.as_of)) : date}</small>
                    </td>
                    <td>
                      Home {formatProbability(numberValue(prediction.home_win_probability))}
                      <small>Total {numberValue(prediction.expected_total_runs)?.toFixed(2) ?? "-"}</small>
                      {runline ? <small>RL H−1.5 {formatProbability(numberValue(runline.home_2_plus_probability))} · 1 run {formatProbability(numberValue(runline.one_run_probability))} · A−1.5 {formatProbability(numberValue(runline.away_2_plus_probability))}</small> : null}
                    </td>
                    <td>
                      {top ? (
                        <>
                          <Link href={`/cards/${date}`}>{String(top.display_line ?? top.selection ?? "Candidate")}</Link>
                          <small>{String(top.market ?? "market")} · {candidates.length > 1 ? `${candidates.length - 1} alternates` : "best line"}</small>
                        </>
                      ) : (
                        <span>No +EV candidate</span>
                      )}
                    </td>
                    <td>
                      {top ? formatOdds(numberValue(top.odds)) : "-"}
                      {top ? <small>{String(top.book ?? "Best book")}</small> : null}
                    </td>
                    <td>{top ? formatPct(numberValue(top.display_ev_pct ?? top.ev_pct)) : "-"}</td>
                    <td>
                      {top ? (
                        <StatusBadge tone={selectedPick ? "positive" : "warning"}>
                          {selectedPick ? "selected" : String(top.selection_cap_reason ?? "not selected")}
                        </StatusBadge>
                      ) : (
                        <StatusBadge tone="neutral">pass</StatusBadge>
                      )}
                    </td>
                    <td>{top ? reviewFlags(top).slice(0, 3).join(", ") || "clear" : "-"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!predictions.length ? <EmptyState>No predictions were stored on this card.</EmptyState> : null}
        </div>
      </SectionCard>

      <SectionCard title="All Evaluated Candidates" description="Deduped candidate list before daily exposure caps.">
        <div className="cc-tableScroll">
          <table className="cc-table">
            <thead>
              <tr>
                <th>Pick</th>
                <th>Book</th>
                <th>Odds</th>
                <th>EV</th>
                <th>Selected</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {evaluated.map((candidate, index) => {
                const wasSelected = selectedKeys.has(candidateKey(candidate));
                const logged = isLogged(candidate, actuals.bets);
                const isRunlineShadow = String(candidate.market) === "runline" && Boolean(candidate.shadow_mode);
                return (
                  <tr key={`${candidateKey(candidate)}-${index}`}>
                    <td>
                      {String(candidate.display_line ?? candidate.selection ?? "Candidate")}
                      <small>{String(candidate.away_team ?? "Away")} @ {String(candidate.home_team ?? "Home")}</small>
                    </td>
                    <td>{String(candidate.book ?? "-")}</td>
                    <td>{formatOdds(numberValue(candidate.odds))}</td>
                    <td>{formatPct(numberValue(candidate.display_ev_pct ?? candidate.ev_pct))}</td>
                    <td>
                      <StatusBadge tone={isRunlineShadow ? "warning" : wasSelected ? "positive" : "warning"}>
                        {isRunlineShadow ? "shadow" : wasSelected ? "selected" : String(candidate.selection_cap_reason ?? "not selected")}
                      </StatusBadge>
                    </td>
                    <td>
                      <form action={confirmCardRecommendationAction}>
                        <input type="hidden" name="card_id" value={cardRow.id} />
                        <input type="hidden" name="recommendation_source" value="evaluated_recommendations" />
                        <input type="hidden" name="recommendation_index" value={index} />
                        <button className="cc-button primary" type="submit" disabled={logged || !candidate.odds || isRunlineShadow}>
                          <Check size={16} /> {isRunlineShadow ? "Shadow Only" : logged ? "In Ledger" : "Confirm Bet"}
                        </button>
                      </form>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!evaluated.length ? <EmptyState>No evaluated candidates were stored on this card.</EmptyState> : null}
        </div>
      </SectionCard>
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

function groupByGame(candidates: Array<Record<string, unknown>>) {
  const grouped = new Map<number, Array<Record<string, unknown>>>();
  for (const candidate of candidates) {
    const gamePk = Number(candidate.mlb_game_pk);
    const group = grouped.get(gamePk) ?? [];
    group.push(candidate);
    grouped.set(gamePk, group);
  }
  for (const group of grouped.values()) {
    group.sort((a, b) => (numberValue(b.ev_pct) ?? -Infinity) - (numberValue(a.ev_pct) ?? -Infinity));
  }
  return grouped;
}

function candidateKey(candidate: Record<string, unknown>) {
  return [
    String(candidate.mlb_game_pk ?? ""),
    String(candidate.market ?? ""),
    String(candidate.selection ?? candidate.display_line ?? ""),
    String(candidate.line ?? "")
  ].join("|");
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

function formatCurrencyLike(value: unknown) {
  const number = numberValue(value);
  return number === null ? "-" : `$${number.toFixed(2)}`;
}
