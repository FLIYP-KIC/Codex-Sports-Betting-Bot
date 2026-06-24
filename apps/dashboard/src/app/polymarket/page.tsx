import Link from "next/link";
import { Globe2, Plus } from "lucide-react";
import { AppShell } from "../../components/command-center/app-shell";
import { CommandLink, EmptyState, Notice, PageHeader, SectionCard, StatusBadge } from "../../components/command-center/ui";
import { getPolymarketReviewQueue } from "../../lib/data";
import { formatOdds, formatPct, formatPrice } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function PolymarketReviewPage() {
  const data = await getPolymarketReviewQueue();

  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader
        title="Market Review"
        description="Unmatched and low-confidence MLB Polymarket links."
        actions={<CommandLink href="/bets/new" variant="primary"><Plus size={16} /> Log Bet</CommandLink>}
      />

      {data.connectionStatus === "error" ? (
        <Notice tone="negative">Database error: {data.error ?? "Unable to load Polymarket rows."}</Notice>
      ) : null}
      {data.connectionStatus === "missing_env" ? (
        <Notice>Set DATABASE_URL to connect the dashboard to local Postgres.</Notice>
      ) : null}

      <SectionCard
        title="Review Queue"
        description={`${data.rows.length.toLocaleString("en-US")} market side(s)`}
        actions={<StatusBadge tone={data.rows.length ? "warning" : "positive"}>{data.rows.length ? "Needs Review" : "Clear"}</StatusBadge>}
      >
        <div className="cc-tableScroll">
          <table className="cc-table">
            <thead>
              <tr>
                <th>Date</th>
                <th>Market</th>
                <th>Selection</th>
                <th>Status</th>
                <th>Price</th>
                <th>Match</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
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
                  <td>
                    {formatPrice(row.price)}
                    <small>{formatOdds(row.american_odds)}</small>
                  </td>
                  <td>
                    {formatPct(row.confidence * 100, 1)}
                    <small>{row.match_reason ?? "No reason logged"}</small>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!data.rows.length ? <EmptyState><Globe2 size={18} /> No Polymarket rows need review.</EmptyState> : null}
        </div>
        <div className="cc-cardFooter">
          <span>Manual Polymarket fills can be logged from <Link href="/bets/new">New Bet</Link>.</span>
        </div>
      </SectionCard>
    </AppShell>
  );
}
