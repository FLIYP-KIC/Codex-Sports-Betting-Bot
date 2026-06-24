import Link from "next/link";
import { Clock3, Database, Globe2, ShieldAlert } from "lucide-react";
import { AppShell } from "../../components/command-center/app-shell";
import { CommandLink, EmptyState, MetricCard, Notice, PageHeader, SectionCard, StatusBadge } from "../../components/command-center/ui";
import { getDashboardData, getPolymarketReviewQueue } from "../../lib/data";
import { formatOdds, formatPct, formatPrice, formatTime } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function MarketReviewPage() {
  const [dashboard, queue] = await Promise.all([
    getDashboardData("3d"),
    getPolymarketReviewQueue()
  ]);
  const stale = dashboard.dataHealth.filter((row) => row.status !== "success").length;
  const closing = dashboard.closingLineCoverage;
  const closingTotal = closing.paperTotal + closing.actualTotal;
  const closingWithLines = closing.paperWithClosing + closing.actualWithClosing;
  const closingCoveragePct = closingTotal ? (closingWithLines / closingTotal) * 100 : 0;
  const tightening = isRecord(dashboard.latestCard?.card.tightening) ? dashboard.latestCard.card.tightening : null;
  const dedupe = isRecord(tightening?.dedupe) ? tightening.dedupe : {};

  return (
    <AppShell connectionStatus={dashboard.connectionStatus}>
      <PageHeader
        title="Market Review"
        description="Odds freshness, Polymarket matching, and source health."
        actions={<CommandLink href="/polymarket" variant="secondary">Open Polymarket Queue</CommandLink>}
      />
      {dashboard.connectionStatus === "error" ? <Notice tone="negative">Database error: {dashboard.error}</Notice> : null}

      <div className="cc-metricGrid performance">
        <MetricCard label="Odds Snapshots" value={dashboard.counts.oddsSnapshots.toLocaleString("en-US")} detail="Self-collected book lines" icon={Database} />
        <MetricCard label="Polymarket Matched" value={dashboard.polymarket.matched.toLocaleString("en-US")} detail={`${dashboard.polymarket.review} need review`} icon={Globe2} tone={dashboard.polymarket.review ? "warning" : "positive"} />
        <MetricCard label="Source Health" value={stale ? "Review" : "Fresh"} detail={`${dashboard.dataHealth.length} checks visible`} icon={ShieldAlert} tone={stale ? "warning" : "positive"} />
        <MetricCard label="Last Poly Refresh" value={dashboard.polymarket.lastRefresh ? formatTime(dashboard.polymarket.lastRefresh) : "-"} detail={`${dashboard.polymarket.pricedSides} priced sides`} icon={Clock3} tone="info" />
        <MetricCard label="Closing Coverage" value={formatPct(closingCoveragePct, 0)} detail={`${closingWithLines}/${closingTotal} bets with close`} icon={Database} tone={closingCoveragePct >= 75 ? "positive" : closingCoveragePct ? "warning" : "neutral"} />
      </div>

      <div className="cc-dashboardGrid">
        <SectionCard className="cc-span6" title="Source Health">
          <div className="cc-list">
            {dashboard.dataHealth.map((row, index) => (
              <div className="cc-listRow static" key={`${row.source}-${index}`}>
                <span><StatusBadge tone={row.status === "success" ? "positive" : row.status === "stale" ? "warning" : "negative"}>{row.status}</StatusBadge></span>
                <strong>{row.source}</strong>
                <small>{row.category} · {row.freshness_minutes === null ? "no snapshot" : `${Math.round(row.freshness_minutes)} min old`} · {formatTime(row.checked_at)}</small>
              </div>
            ))}
            {!dashboard.dataHealth.length ? <EmptyState>No source health checks yet. Run `mlb-bot audit-source-health`.</EmptyState> : null}
          </div>
        </SectionCard>

        <SectionCard className="cc-span6" title="Polymarket Review Queue">
          {queue.rows.length ? (
            <div className="cc-tableScroll">
              <table className="cc-table">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Market</th>
                    <th>Selection</th>
                    <th>Status</th>
                    <th>Price</th>
                  </tr>
                </thead>
                <tbody>
                  {queue.rows.slice(0, 12).map((row) => (
                    <tr key={`${row.market_id}-${row.side_id}-${row.game_date}`}>
                      <td>{row.game_date.slice(0, 10)}</td>
                      <td>
                        <strong>{row.event_title}</strong>
                        <small>{row.question}</small>
                      </td>
                      <td>
                        {row.selection ?? "-"}
                        <small>{row.market_type}{row.line === null ? "" : ` · ${row.line}`}</small>
                      </td>
                      <td><StatusBadge tone={row.match_status === "matched" ? "positive" : row.match_status === "review" ? "warning" : "neutral"}>{row.match_status}</StatusBadge></td>
                      <td>{formatPrice(row.price)}<small>{formatOdds(row.american_odds)} · {formatPct(row.confidence * 100, 1)}</small></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <EmptyState>No Polymarket rows need review.</EmptyState>}
          <div className="cc-cardFooter">
            <span>Manual fills stay in <Link href="/bets/new">New Bet</Link>.</span>
          </div>
        </SectionCard>

        <SectionCard className="cc-span6" title="Duplicate And CLV Controls">
          <div className="cc-list">
            <div className="cc-listRow static">
              <span><StatusBadge tone={Number(dedupe.dropped_correlated_alternates ?? 0) ? "warning" : "positive"}>alternates</StatusBadge></span>
              <strong>{Number(dedupe.dropped_correlated_alternates ?? 0)} correlated markets dropped</strong>
              <small>{Number(dedupe.input_recommendations ?? 0)} raw candidates to {Number(dedupe.output_recommendations ?? 0)} after grouping.</small>
            </div>
            <div className="cc-listRow static">
              <span><StatusBadge tone={closing.paperWithClosing === closing.paperTotal && closing.paperTotal ? "positive" : "warning"}>paper</StatusBadge></span>
              <strong>{closing.paperWithClosing}/{closing.paperTotal} paper bets have closing lines</strong>
              <small>Paper CLV is the model-audit proving ground.</small>
            </div>
            <div className="cc-listRow static">
              <span><StatusBadge tone={closing.actualWithClosing === closing.actualTotal && closing.actualTotal ? "positive" : "warning"}>actual</StatusBadge></span>
              <strong>{closing.actualWithClosing}/{closing.actualTotal} actual bets have closing lines</strong>
              <small>Actual ROI stays separate, but CLV explains entry quality.</small>
            </div>
          </div>
        </SectionCard>
      </div>
    </AppShell>
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
