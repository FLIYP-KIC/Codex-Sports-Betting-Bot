import Link from "next/link";
import { BarChart3, Download, Percent, ReceiptText, Target, TrendingUp, Wallet } from "lucide-react";
import { AppShell } from "../../components/command-center/app-shell";
import { BankrollChart, BreakdownBars, DrawdownChart, ResultsDonut, RoiChart, UnitsOverTimeChart } from "../../components/command-center/charts";
import { CommandLink, MetricCard, Notice, PageHeader, SectionCard, StatStrip, StatusBadge } from "../../components/command-center/ui";
import { getPerformanceData, normalizeWindow, WINDOW_OPTIONS } from "../../lib/data";
import { formatCurrency, formatOdds, formatPct, formatUnits } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function PerformancePage({
  searchParams
}: {
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = searchParams ? await searchParams : {};
  const windowKey = normalizeWindow(params.window ?? "30d");
  const data = await getPerformanceData(windowKey);
  const summary = data.summary;
  const endingBankroll = data.startingBankroll + summary.netAmount;

  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader
        title="Performance"
        description="Track actual results, market efficiency, and system edge over time."
        actions={
          <>
            <div className="cc-windowTabs compact" aria-label="Performance window">
              {WINDOW_OPTIONS.map((option) => (
                <Link className={option.key === windowKey ? "active" : ""} href={`/performance?window=${option.key}`} key={option.key}>
                  {option.label}
                </Link>
              ))}
            </div>
            <button className="cc-button secondary" type="button">
              <Download size={16} /> Export Report
            </button>
          </>
        }
      />

      {data.connectionStatus === "error" ? <Notice tone="negative">Database error: {data.error}</Notice> : null}
      {data.connectionStatus === "missing_env" ? <Notice>Set DATABASE_URL to connect performance charts.</Notice> : null}

      <div className="cc-metricGrid performance">
        <MetricCard label="Net Units" value={formatUnits(summary.netUnits, { suffix: true })} detail={`${formatUnits(summary.bestDayUnits, { suffix: true })} best day`} icon={TrendingUp} tone={summary.netUnits >= 0 ? "positive" : "negative"} />
        <MetricCard label="ROI" value={formatPct(summary.roiPct)} detail={`${formatPct(summary.hitRate * 100)} win rate`} icon={Percent} tone={summary.roiPct >= 0 ? "positive" : "negative"} />
        <MetricCard label="Win Rate" value={formatPct(summary.hitRate * 100, 1)} detail={`${summary.wins}-${summary.losses}-${summary.pushes}`} icon={Target} tone={summary.hitRate >= 0.5 ? "positive" : "warning"} />
        <MetricCard label="Avg Odds" value={formatOdds(Math.round(summary.avgOdds))} detail={`${summary.totalWagers} settled wagers`} icon={ReceiptText} />
        <MetricCard label="CLV" value={formatPct(summary.avgClvPct)} detail="Average implied delta" icon={BarChart3} tone={summary.avgClvPct >= 0 ? "positive" : "negative"} />
        <MetricCard label="Profit / Loss" value={formatCurrency(summary.netAmount, { signed: true })} detail={`${formatCurrency(summary.stakedAmount)} staked`} icon={Wallet} tone={summary.netAmount >= 0 ? "positive" : "negative"} />
      </div>

      <div className="cc-dashboardGrid">
        <SectionCard className="cc-span6" title="Units Over Time" description="Settled actual bets only">
          <UnitsOverTimeChart points={data.points} />
          <StatStrip
            items={[
              { label: "Peak Units", value: formatUnits(Math.max(0, ...data.points.map((point) => point.netUnits)), { suffix: true }), tone: "positive" },
              { label: "Worst Day", value: formatUnits(summary.worstDayUnits, { suffix: true }), tone: "negative" },
              { label: "Avg Units / Day", value: formatUnits(data.points.length ? summary.netUnits / data.points.length : 0, { suffix: true }) }
            ]}
          />
        </SectionCard>

        <SectionCard className="cc-span6" title="Bankroll Over Time" description="Actual settled P/L applied to starting bankroll">
          <BankrollChart points={data.points} />
          <StatStrip
            items={[
              { label: "Starting Bankroll", value: formatCurrency(data.startingBankroll) },
              { label: "Ending Bankroll", value: formatCurrency(endingBankroll), tone: endingBankroll >= data.startingBankroll ? "positive" : "negative" },
              { label: "Max Drawdown", value: formatCurrency(summary.maxDrawdownAmount), tone: "negative" }
            ]}
          />
        </SectionCard>

        <SectionCard className="cc-span4" title="Drawdown">
          <DrawdownChart points={data.points} />
          <StatStrip items={[{ label: "Max Drawdown", value: formatPct(summary.maxDrawdownPct), tone: "negative" }]} />
        </SectionCard>

        <SectionCard className="cc-span4" title="ROI Over Time">
          <RoiChart points={data.points} />
          <StatStrip items={[{ label: "Current ROI", value: formatPct(summary.roiPct), tone: summary.roiPct >= 0 ? "positive" : "negative" }]} />
        </SectionCard>

        <SectionCard className="cc-span4" title="Results Breakdown">
          <ResultsDonut rows={data.results} />
          <div className="cc-resultLegend">
            {data.results.map((row) => (
              <span key={row.result}><StatusBadge tone={row.result === "win" ? "positive" : row.result === "loss" ? "negative" : "warning"}>{row.result}</StatusBadge> {row.count}</span>
            ))}
          </div>
        </SectionCard>

        <SectionCard className="cc-span4" title="Performance by Sport">
          <BreakdownBars rows={data.bySport} />
        </SectionCard>

        <SectionCard className="cc-span4" title="Performance by Bet Type">
          <BreakdownBars rows={data.byMarket} />
        </SectionCard>

        <SectionCard className="cc-span4" title="Top Sportsbooks">
          <div className="cc-tableScroll compact">
            <table className="cc-table">
              <thead>
                <tr>
                  <th>Book</th>
                  <th>Wagers</th>
                  <th>Units</th>
                  <th>ROI</th>
                  <th>CLV</th>
                </tr>
              </thead>
              <tbody>
                {data.byBook.slice(0, 6).map((row) => (
                  <tr key={row.label}>
                    <td>{row.label}</td>
                    <td>{row.wagers}</td>
                    <td className={row.units >= 0 ? "cc-positive" : "cc-negative"}>{formatUnits(row.units, { suffix: true })}</td>
                    <td>{formatPct(row.roiPct)}</td>
                    <td>{formatPct(row.clvPct)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <CommandLink href="/ledger">Open Ledger</CommandLink>
        </SectionCard>
      </div>

      <p className="cc-footnote">Performance metrics are based on settled actual bets only. Paper recommendations are excluded.</p>
    </AppShell>
  );
}
