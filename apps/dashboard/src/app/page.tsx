import Link from "next/link";
import {
  Bot,
  Calendar,
  CheckCircle2,
  ClipboardList,
  Clock3,
  Gauge,
  Globe2,
  Radio,
  Shield,
  TrendingUp,
  Wallet,
  Zap
} from "lucide-react";
import {
  generateDailyPicksAction,
  postCardToTelegramAction,
  settleActualBetsForDateAction
} from "./actions";
import { AppShell } from "../components/command-center/app-shell";
import { UnitsOverTimeChart } from "../components/command-center/charts";
import {
  CommandLink,
  EmptyState,
  MetricCard,
  Notice,
  PageHeader,
  SectionCard,
  StatStrip,
  StatusBadge
} from "../components/command-center/ui";
import { getDashboardData, getPerformanceData, normalizeWindow, WINDOW_OPTIONS } from "../lib/data";
import {
  formatCurrency,
  formatOdds,
  formatPct,
  formatProbability,
  formatShortDate,
  formatTime,
  formatUnits,
  todayPuertoRico
} from "../lib/format";

export const dynamic = "force-dynamic";

export default async function DashboardPage({
  searchParams
}: {
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = searchParams ? await searchParams : {};
  const windowKey = normalizeWindow(params.window);
  const [data, performance, allPerformance] = await Promise.all([
    getDashboardData(windowKey),
    getPerformanceData(windowKey),
    windowKey === "all" ? getPerformanceData("all") : getPerformanceData("all")
  ]);
  const today = todayPuertoRico();
  const latestCardDate = data.latestCard?.card_date.slice(0, 10) ?? today;
  const actual = data.actual.summary;
  const allActual = allPerformance.summary;
  const currentBankroll = allPerformance.startingBankroll + allActual.netAmount;
  const openExposure = data.actual.open.reduce((total, bet) => total + bet.stake, 0);
  const openToWin = data.actual.open.reduce((total, bet) => total + winProfit(bet.stake, bet.entry_odds), 0);
  const recommendations = data.latestCard?.card.recommendations ?? [];
  const failedRuns = data.automationRuns.filter((run) => String(run.status) === "error").length;
  const cardPosted = data.latestCardPosting?.status === "sent";
  const unhealthySources = data.dataHealth.filter((row) => row.status !== "success").length;

  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader
        title="Dashboard"
        description="Bankroll, exposure, today’s card, and model status."
        actions={
          <>
            <form className="cc-inlineForm" action={generateDailyPicksAction}>
              <label>
                <Calendar size={16} />
                <input aria-label="Generate picks date" name="date" type="date" defaultValue={today} />
              </label>
              <button className="cc-button primary" type="submit">
                <Zap size={16} /> Generate Picks
              </button>
            </form>
            <form className="cc-inlineForm" action={settleActualBetsForDateAction}>
              <input type="hidden" name="date" value={latestCardDate} />
              <button className="cc-button secondary" type="submit">
                <ClipboardList size={16} /> Settle Bets
              </button>
            </form>
            <StatusBadge tone={data.connectionStatus === "connected" ? "positive" : "warning"}>
              {data.connectionStatus === "connected" ? "Connected" : "Needs setup"}
            </StatusBadge>
          </>
        }
      />

      {data.connectionStatus === "error" ? <Notice tone="negative">Database error: {data.error}</Notice> : null}
      {data.connectionStatus === "missing_env" ? (
        <Notice>Set DATABASE_URL to connect the dashboard to local Postgres.</Notice>
      ) : null}

      <div className="cc-metricGrid">
        <MetricCard label="Bankroll" value={formatCurrency(currentBankroll)} detail={`Starting: ${formatCurrency(allPerformance.startingBankroll)}`} icon={Wallet} />
        <MetricCard label="Net Units" value={formatUnits(actual.netUnits, { suffix: true })} detail={`${formatUnits(actual.netUnits, { suffix: true })} (${WINDOW_OPTIONS.find((item) => item.key === windowKey)?.label})`} icon={TrendingUp} tone={actual.netUnits >= 0 ? "positive" : "negative"} />
        <MetricCard label="ROI" value={formatPct(actual.roiPct)} detail={`${formatPct(actual.hitRate * 100)} hit rate`} icon={Gauge} tone={actual.roiPct >= 0 ? "positive" : "negative"} />
        <MetricCard label="Open Exposure" value={formatCurrency(openExposure)} detail={`${formatPct(currentBankroll ? (openExposure / currentBankroll) * 100 : 0)} of bankroll`} icon={Shield} tone={openExposure ? "warning" : "neutral"} />
        <MetricCard label="Today’s Bets" value={actual.today.toLocaleString("en-US")} detail={`${data.actual.today.length} visible today`} icon={ClipboardList} tone="info" />
        <MetricCard label="Pending Close" value={actual.pendingClosingLines.toLocaleString("en-US")} detail={openToWin ? `Est. ${formatCurrency(openToWin)} to win` : "No pending closes"} icon={Clock3} tone={actual.pendingClosingLines ? "warning" : "positive"} />
        <MetricCard label="Data Health" value={unhealthySources ? "Review" : "Fresh"} detail={data.evPolicy ? `Policy ${data.evPolicy.policy_version}` : "Default paper gate"} icon={Bot} tone={unhealthySources ? "warning" : "positive"} />
      </div>

      <div className="cc-windowTabs" aria-label="Performance window">
        {WINDOW_OPTIONS.map((option) => (
          <Link className={option.key === windowKey ? "active" : ""} href={`/?window=${option.key}`} key={option.key}>
            {option.label}
          </Link>
        ))}
      </div>

      <div className="cc-dashboardGrid">
        <SectionCard
          className="cc-span8"
          title="Units Over Time"
          description="Actual settled performance"
          actions={<CommandLink href="/performance">Open Performance</CommandLink>}
        >
          <UnitsOverTimeChart points={performance.points} />
          <StatStrip
            items={[
              { label: "Peak Units", value: formatUnits(Math.max(0, ...performance.points.map((point) => point.netUnits)), { suffix: true }), tone: "positive" },
              { label: "Max Drawdown", value: formatCurrency(performance.summary.maxDrawdownAmount, { signed: true }), tone: "negative" },
              { label: "Last Settled", value: performance.points.at(-1)?.date ?? "-" },
              { label: "Avg CLV", value: formatPct(performance.summary.avgClvPct), tone: performance.summary.avgClvPct >= 0 ? "positive" : "negative" }
            ]}
          />
        </SectionCard>

        <SectionCard className="cc-span4" title="Today’s Action Queue">
          <div className="cc-actionQueue">
            <ActionQueueItem
              icon={ClipboardList}
              tone="candidate"
              title={`${recommendations.length} candidate bets ready for review`}
              detail="EV opportunities detected"
              badge={recommendations.length}
              href={`/cards/${latestCardDate}`}
              action="Review Card"
            />
            <ActionQueueItem
              icon={Clock3}
              tone="warning"
              title={`${actual.open} open bets pending settlement`}
              detail={openToWin ? `Est. ${formatCurrency(openToWin)} to win` : "No current exposure"}
              badge={actual.open}
              href={`/bets?status=open`}
              action="Settle Bets"
            />
            <ActionQueueItem
              icon={Radio}
              tone={cardPosted ? "positive" : "warning"}
              title={`Telegram card ${cardPosted ? "posted" : "needs posting"}`}
              detail={data.latestCardPosting ? formatTime(data.latestCardPosting.sent_at) : "No post logged"}
              badge={cardPosted ? "posted" : "open"}
              href={`/cards/${latestCardDate}`}
              action="View Card"
            />
            <ActionQueueItem
              icon={CheckCircle2}
              tone={failedRuns ? "negative" : "positive"}
              title={`${failedRuns} failed automation runs`}
              detail={failedRuns ? "Review run history" : "All systems running smoothly"}
              badge={failedRuns}
              href="/automation"
              action="View Runs"
            />
            <ActionQueueItem
              icon={Globe2}
              tone="info"
              title={`${data.polymarket.matched} market lines matched`}
              detail={`${data.polymarket.review} need review`}
              badge={data.polymarket.review}
              href="/market-review"
              action="Market Review"
            />
            <ActionQueueItem
              icon={Gauge}
              tone={unhealthySources ? "warning" : "positive"}
              title={`${data.dataHealth.length} source health checks`}
              detail={unhealthySources ? `${unhealthySources} stale or missing` : "Freshness gates clear"}
              badge={unhealthySources}
              href="/automation"
              action="Data Health"
            />
          </div>
        </SectionCard>

        <SectionCard className="cc-span6" title="Open Bets" description="Actual wagers awaiting settlement" actions={<CommandLink href="/open-bets">View All</CommandLink>}>
          <div className="cc-tableScroll">
            <table className="cc-table">
              <thead>
                <tr>
                  <th>Market</th>
                  <th>Event</th>
                  <th>Selection</th>
                  <th>Book</th>
                  <th>Odds</th>
                  <th>Stake</th>
                </tr>
              </thead>
              <tbody>
                {data.actual.open.slice(0, 5).map((bet) => (
                  <tr key={bet.id}>
                    <td><StatusBadge tone={bet.market === "total" ? "candidate" : "info"}>{bet.market}</StatusBadge></td>
                    <td>{bet.away_team} @ {bet.home_team}<small>{formatShortDate(bet.game_date)}</small></td>
                    <td><Link href={`/bets/${bet.id}`}>{bet.display_line}</Link></td>
                    <td>{bet.book ?? "-"}</td>
                    <td>{formatOdds(bet.entry_odds)}</td>
                    <td>{formatUnits(bet.stake_units, { suffix: true })}<small>{formatCurrency(bet.stake)}</small></td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!data.actual.open.length ? <EmptyState>No open actual bets.</EmptyState> : null}
          </div>
          <div className="cc-cardFooter">
            <span>Total Exposure <strong>{formatCurrency(openExposure)}</strong></span>
            <span>Total To Win <strong>{formatCurrency(openToWin)}</strong></span>
          </div>
        </SectionCard>

        <SectionCard className="cc-span6" title="Latest Card" actions={<CommandLink href={`/cards/${latestCardDate}`}>View Full Card</CommandLink>}>
          <div className="cc-cardSummary">
            <div>
              <StatusBadge tone={cardPosted ? "positive" : "warning"}>{cardPosted ? "Posted" : data.latestCard?.status ?? "Draft"}</StatusBadge>
              <p>{data.latestCard ? `Generated ${formatTime(data.latestCard.as_of)}` : "No card generated yet."}</p>
            </div>
            <strong>{recommendations.length}</strong>
            <span>Candidates</span>
          </div>
          <div className="cc-list">
            {recommendations.slice(0, 3).map((rec, index) => (
              <Link className="cc-listRow" href={`/cards/${latestCardDate}`} key={`${String(rec.mlb_game_pk)}-${index}`}>
                <span><StatusBadge tone={String(rec.market) === "total" ? "candidate" : "info"}>{String(rec.market ?? "market")}</StatusBadge></span>
                <strong>{String(rec.display_line ?? rec.selection ?? "Recommendation")}</strong>
                <small>{String(rec.away_team ?? "Away")} @ {String(rec.home_team ?? "Home")} · {String(rec.adjusted_selection_status ?? rec.selection_status ?? "watchlist")}</small>
                <b>EV {formatPct(numberValue(rec.display_ev_pct ?? rec.ev_pct))}</b>
              </Link>
            ))}
            {!recommendations.length ? <EmptyState>No recommendations on the latest card.</EmptyState> : null}
          </div>
          <div className="cc-cardFooter">
            <span>Display EV Summary <strong>{formatPct(sumNumbers(recommendations.map((rec) => numberValue(rec.display_ev_pct ?? rec.ev_pct))))}</strong></span>
          </div>
        </SectionCard>

        <SectionCard className="cc-span4" title="Model Audit Snapshot" description="Paper model performance">
          <StatStrip
            items={[
              { label: "Paper Record", value: `${formatInteger(data.paperBets.summary.wins)}-${formatInteger(data.paperBets.summary.losses)}-${formatInteger(data.paperBets.summary.pushes)}` },
              { label: "Paper ROI", value: formatPct(data.paperBets.summary.roiPct), tone: data.paperBets.summary.roiPct >= 0 ? "positive" : "negative" },
              { label: "Paper Units", value: formatUnits(data.paperBets.summary.netUnits, { suffix: true }), tone: data.paperBets.summary.netUnits >= 0 ? "positive" : "negative" },
              { label: "Open Paper", value: formatInteger(data.paperBets.summary.open) }
            ]}
          />
          <CommandLink href="/model-audit">Open Model Audit</CommandLink>
        </SectionCard>

        <SectionCard className="cc-span4" title="Market Review Snapshot" description="Line shopping and market efficiency">
          <StatStrip
            items={[
              { label: "Matched Lines", value: formatInteger(data.polymarket.matched) },
              { label: "Unmatched", value: formatInteger(data.polymarket.unmatched) },
              { label: "Review Queue", value: formatInteger(data.polymarket.review), tone: data.polymarket.review ? "warning" : "positive" },
              { label: "Priced Sides", value: formatInteger(data.polymarket.pricedSides) }
            ]}
          />
          <CommandLink href="/market-review">Open Market Review</CommandLink>
        </SectionCard>

        <SectionCard className="cc-span4" title="Automation Health" description="System runs and job status">
          <div className="cc-list compact">
            {data.automationRuns.slice(0, 4).map((run, index) => (
              <div className="cc-listRow static" key={`${String(run.task_id)}-${index}`}>
                <span><StatusBadge tone={String(run.status) === "success" ? "positive" : "negative"}>{String(run.status)}</StatusBadge></span>
                <strong>{String(run.task_id)}</strong>
                <small>{formatTime(run.started_at)}</small>
              </div>
            ))}
            {!data.automationRuns.length ? <EmptyState>No automation runs logged.</EmptyState> : null}
          </div>
          <CommandLink href="/automation">View All Runs</CommandLink>
        </SectionCard>
      </div>
    </AppShell>
  );
}

function ActionQueueItem({
  icon: Icon,
  tone,
  title,
  detail,
  badge,
  href,
  action
}: {
  icon: typeof ClipboardList;
  tone: "positive" | "negative" | "warning" | "info" | "candidate";
  title: string;
  detail: string;
  badge: string | number;
  href: string;
  action: string;
}) {
  return (
    <Link className="cc-actionItem" href={href}>
      <span className={`cc-actionIcon ${tone}`}><Icon size={18} /></span>
      <span>
        <strong>{title}</strong>
        <small>{detail}</small>
      </span>
      <StatusBadge tone={tone}>{badge}</StatusBadge>
      <b>{action}</b>
    </Link>
  );
}

function winProfit(stake: number, odds: number) {
  return odds > 0 ? stake * (odds / 100) : stake * (100 / Math.abs(odds));
}

function numberValue(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  return null;
}

function sumNumbers(values: Array<number | null>) {
  return values.reduce<number>((total, value) => total + (value ?? 0), 0);
}

function formatInteger(value: unknown) {
  return typeof value === "number" ? value.toLocaleString("en-US") : "0";
}
