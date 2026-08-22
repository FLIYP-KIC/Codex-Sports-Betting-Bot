import Link from "next/link";
import { notFound } from "next/navigation";
import { updateActualBetAction } from "../../actions";
import { AppShell } from "../../../components/command-center/app-shell";
import { MetricCard, PageHeader, SectionCard } from "../../../components/command-center/ui";
import { getActualBet, getActualBetEvents } from "../../../lib/data";
import { formatCurrency, formatOdds, formatPct, formatPrice, formatShortDate, formatTime, formatUnits } from "../../../lib/format";

export const dynamic = "force-dynamic";

export default async function BetDetailPage({
  params
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const bet = await getActualBet(id);
  if (!bet) {
    notFound();
  }
  const events = await getActualBetEvents(id);
  const updateAction = updateActualBetAction.bind(null, bet.id);
  const polymarket = polymarketMetadata(bet.metadata);

  return (
    <AppShell>
      <PageHeader
        title={bet.display_line}
        description={`${formatShortDate(bet.game_date)} · ${bet.away_team} at ${bet.home_team}`}
        actions={
          <>
            <Link className="cc-button secondary" href="/bets">Ledger</Link>
            {bet.source_card_id ? <Link className="cc-button secondary" href={`/cards/${bet.game_date.slice(0, 10)}`}>Source Card</Link> : null}
          </>
        }
      />

      <section className="metricGrid detailMetrics" aria-label="Bet detail metrics">
        <MetricCard label="Status" value={(bet.result ?? bet.status).toUpperCase()} />
        <MetricCard label="Entry" value={formatOdds(bet.entry_odds)} />
        <MetricCard label="PM Price" value={formatPrice(polymarket.fill_price)} />
        <MetricCard label="Stake" value={formatUnits(bet.stake_units, { suffix: true })} />
        <MetricCard label="Profit" value={formatUnits(bet.profit_units, { suffix: true })} tone={bet.profit_units >= 0 ? "positive" : "negative"} />
        <MetricCard label="Money" value={formatCurrency(bet.profit_amount, { signed: true })} tone={bet.profit_amount >= 0 ? "positive" : "negative"} />
        <MetricCard label="CLV" value={formatPct(bet.clv_implied_delta_pct)} />
        <MetricCard label="Line CLV" value={bet.line_clv === null ? "-" : formatUnits(bet.line_clv)} />
      </section>

      <section className="workspace">
        <SectionCard title="Edit Bet" description="Entry, close, notes, and manual settlement override">
          <form className="formGrid" action={updateAction}>
            <label className="field">
              Entry odds
              <input name="entry_odds" type="number" defaultValue={bet.entry_odds} required />
            </label>
            <label className="field">
              Entry line
              <input name="entry_line" type="number" step="0.5" defaultValue={bet.entry_line ?? ""} />
            </label>
            <label className="field">
              Stake units
              <input name="stake_units" type="number" step="0.01" defaultValue={bet.stake_units} required />
            </label>
            <label className="field">
              Stake dollars
              <input name="stake" type="number" step="0.01" defaultValue={bet.stake} required />
            </label>
            <label className="field">
              Book
              <input name="book" defaultValue={bet.book ?? ""} />
            </label>
            <label className="field">
              Book key
              <input name="book_key" defaultValue={bet.book_key ?? ""} />
            </label>
            <label className="field">
              Closing odds
              <input name="closing_odds" type="number" defaultValue={bet.closing_odds ?? ""} />
            </label>
            <label className="field">
              Closing line
              <input name="closing_line" type="number" step="0.5" defaultValue={bet.closing_line ?? ""} />
            </label>
            <label className="field">
              Closing book
              <input name="closing_book" defaultValue={bet.closing_book ?? ""} />
            </label>
            <label className="field">
              PM fill price
              <input name="polymarket_fill_price" type="number" step="0.001" min="0" max="1" defaultValue={polymarket.fill_price ?? ""} />
            </label>
            <label className="field">
              PM contracts
              <input name="polymarket_contracts" type="number" step="0.01" defaultValue={polymarket.contracts ?? ""} />
            </label>
            <label className="field">
              PM fees
              <input name="polymarket_fees" type="number" step="0.01" defaultValue={polymarket.fees ?? ""} />
            </label>
            <label className="field">
              PM closing price
              <input name="polymarket_closing_price" type="number" step="0.001" min="0" max="1" defaultValue={polymarket.closing_price ?? ""} />
            </label>
            <label className="field">
              PM side
              <input name="polymarket_side_label" defaultValue={polymarket.side_label ?? ""} />
            </label>
            <label className="field">
              PM side id
              <input name="polymarket_side_id" defaultValue={polymarket.side_id ?? ""} />
            </label>
            <label className="field wide">
              PM market slug
              <input name="polymarket_market_slug" defaultValue={polymarket.market_slug ?? ""} />
            </label>
            <label className="field">
              Closed at
              <input name="closed_at" type="datetime-local" defaultValue={localDateTimeValue(bet.closed_at)} />
            </label>
            <label className="field">
              Result override
              <select name="result_override" defaultValue="">
                <option value="">No override</option>
                <option value="open">Open</option>
                <option value="win">Win</option>
                <option value="loss">Loss</option>
                <option value="push">Push</option>
                <option value="void">Void</option>
              </select>
            </label>
            <label className="field">
              Away score
              <input name="actual_away_score" type="number" defaultValue={bet.actual_away_score ?? ""} />
            </label>
            <label className="field">
              Home score
              <input name="actual_home_score" type="number" defaultValue={bet.actual_home_score ?? ""} />
            </label>
            <label className="field wide">
              Notes
              <textarea name="notes" rows={5} defaultValue={bet.notes ?? ""} />
            </label>
            <div className="formActions wide">
              <Link className="buttonLink secondary" href="/bets">Back</Link>
              <button type="submit">Save Changes</button>
            </div>
          </form>
        </SectionCard>

        <SectionCard title="Audit Trail" description={bet.source_type}>
          <div className="activityList">
            {events.length ? (
              events.map((event, index) => (
                <div className="activityRow" key={index}>
                  <div>
                    <strong>{String(event.event_type)}</strong>
                    <span>{formatTime(event.created_at)}</span>
                  </div>
                  <small>{formatEventPayload(event.payload)}</small>
                </div>
              ))
            ) : (
              <div className="emptyState">No audit events yet.</div>
            )}
          </div>
        </SectionCard>
      </section>
    </AppShell>
  );
}

function polymarketMetadata(value: unknown) {
  const metadata = isRecord(value) && isRecord(value.polymarket) ? value.polymarket : {};
  return {
    market_slug: stringValue(metadata.market_slug),
    side_id: stringValue(metadata.side_id),
    side_label: stringValue(metadata.side_label),
    fill_price: numberValue(metadata.fill_price),
    contracts: numberValue(metadata.contracts),
    fees: numberValue(metadata.fees),
    closing_price: numberValue(metadata.closing_price)
  };
}

function numberValue(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function stringValue(value: unknown): string | null {
  if (value === null || value === undefined || value === "") return null;
  return String(value);
}

function localDateTimeValue(value: string | null) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toISOString().slice(0, 16);
}

function formatEventPayload(value: unknown) {
  if (!value || typeof value !== "object") {
    return "";
  }
  const keys = Object.keys(value).slice(0, 3);
  return keys.map((key) => `${key}: ${String((value as Record<string, unknown>)[key])}`).join(" · ");
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
