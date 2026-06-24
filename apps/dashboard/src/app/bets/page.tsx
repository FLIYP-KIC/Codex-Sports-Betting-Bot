import Link from "next/link";
import { Plus, ReceiptText } from "lucide-react";
import { settleActualBetsForDateAction } from "../actions";
import { AppShell } from "../../components/command-center/app-shell";
import { CommandLink, EmptyState, Notice, PageHeader, SectionCard, StatusBadge } from "../../components/command-center/ui";
import { getActualBets, normalizeWindow, WINDOW_OPTIONS } from "../../lib/data";
import { formatCurrency, formatLine, formatOdds, formatPct, formatShortDate, formatUnits, titleCase, todayPuertoRico } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function BetsPage({
  searchParams
}: {
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = searchParams ? await searchParams : {};
  const windowKey = normalizeWindow(params.window);
  const status = scalar(params.status) ?? "all";
  const market = scalar(params.market) ?? "all";
  const source = scalar(params.source) ?? "all";
  const gameDate = scalar(params.date);
  const data = await getActualBets({ window: windowKey, status, market, source, gameDate });
  const settleDate = gameDate ?? latestDate(data.bets) ?? todayPuertoRico();

  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader
        title="Ledger"
        description="Actual bets only. Paper recommendations are excluded from bankroll and ROI."
        actions={
          <>
            <CommandLink href="/bets/new" variant="primary"><Plus size={16} /> New Bet</CommandLink>
            <form className="cc-inlineForm" action={settleActualBetsForDateAction}>
              <input aria-label="Settle date" name="date" type="date" defaultValue={settleDate} />
              <button className="cc-button secondary" type="submit"><ReceiptText size={16} /> Settle Date</button>
            </form>
          </>
        }
      />

      {data.connectionStatus === "error" ? <Notice tone="negative">Database error: {data.error ?? "Unable to connect."}</Notice> : null}
      {data.connectionStatus === "missing_env" ? <Notice>Set DATABASE_URL to connect the ledger.</Notice> : null}

      <div className="cc-filterRow">
        <div className="cc-windowTabs compact" aria-label="Window filter">
          {WINDOW_OPTIONS.map((option) => (
            <Link className={option.key === windowKey ? "active" : ""} href={filterHref({ window: option.key, status, market, source, date: gameDate })} key={option.key}>
              {option.label}
            </Link>
          ))}
        </div>
        <div className="cc-windowTabs compact" aria-label="Status filter">
          {["all", "open", "settled", "void"].map((item) => (
            <Link className={item === status ? "active" : ""} href={filterHref({ window: windowKey, status: item, market, source, date: gameDate })} key={item}>
              {titleCase(item)}
            </Link>
          ))}
        </div>
        <div className="cc-windowTabs compact" aria-label="Market filter">
          {["all", "moneyline", "total"].map((item) => (
            <Link className={item === market ? "active" : ""} href={filterHref({ window: windowKey, status, market: item, source, date: gameDate })} key={item}>
              {item === "moneyline" ? "ML" : titleCase(item)}
            </Link>
          ))}
        </div>
      </div>

      <SectionCard title={`${data.bets.length.toLocaleString("en-US")} Actual Bets`} actions={<CommandLink href="/open-bets">Open Bets</CommandLink>}>
        <BetTable bets={data.bets} />
      </SectionCard>
    </AppShell>
  );
}

export function BetTable({ bets }: { bets: Awaited<ReturnType<typeof getActualBets>>["bets"] }) {
  return (
    <div className="cc-tableScroll">
      <table className="cc-table">
        <thead>
          <tr>
            <th>Date</th>
            <th>Game</th>
            <th>Bet</th>
            <th>Entry</th>
            <th>Stake</th>
            <th>Close</th>
            <th>Result</th>
            <th>P/L</th>
          </tr>
        </thead>
        <tbody>
          {bets.map((bet) => (
            <tr key={bet.id}>
              <td>{formatShortDate(bet.game_date)}</td>
              <td>
                <Link href={`/bets/${bet.id}`}>{bet.away_team} @ {bet.home_team}</Link>
                <small>{bet.book ?? "No book"}</small>
              </td>
              <td>
                <strong>{bet.display_line}</strong>
                <small>{bet.market} · {bet.source_type}</small>
              </td>
              <td>
                {formatOdds(bet.entry_odds)}
                {bet.entry_line !== null ? <small>Line {formatLine(bet.entry_line)}</small> : null}
              </td>
              <td>
                {formatUnits(bet.stake_units, { suffix: true })}
                <small>{formatCurrency(bet.stake)}</small>
              </td>
              <td>
                {bet.closing_odds === null ? (
                  <span className="cc-muted">Pending</span>
                ) : (
                  <>
                    {formatOdds(bet.closing_odds)}
                    <small>CLV {formatPct(bet.clv_implied_delta_pct)}</small>
                  </>
                )}
              </td>
              <td><StatusBadge tone={resultTone(bet.result ?? bet.status)}>{bet.result ?? bet.status}</StatusBadge></td>
              <td>
                <strong className={bet.profit_units >= 0 ? "cc-positive" : "cc-negative"}>{formatUnits(bet.profit_units, { suffix: true })}</strong>
                <small>{formatCurrency(bet.profit_amount, { signed: true })}</small>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {!bets.length ? <EmptyState>No actual bets match these filters.</EmptyState> : null}
    </div>
  );
}

function filterHref(input: {
  window: string;
  status: string;
  market: string;
  source: string;
  date?: string;
}) {
  const params = new URLSearchParams();
  params.set("window", input.window);
  if (input.status !== "all") params.set("status", input.status);
  if (input.market !== "all") params.set("market", input.market);
  if (input.source !== "all") params.set("source", input.source);
  if (input.date) params.set("date", input.date);
  return `/bets?${params.toString()}`;
}

function scalar(value: string | string[] | undefined) {
  return Array.isArray(value) ? value[0] : value;
}

function latestDate(rows: Array<{ game_date: string }>) {
  return rows[0]?.game_date.slice(0, 10);
}

function resultTone(value: string): "positive" | "negative" | "warning" | "neutral" {
  if (value === "win") return "positive";
  if (value === "loss") return "negative";
  if (value === "push" || value === "open") return "warning";
  return "neutral";
}
