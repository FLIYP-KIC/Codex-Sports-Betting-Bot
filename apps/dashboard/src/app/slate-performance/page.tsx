import Link from "next/link";
import { BarChart3, Gauge, Percent, ShieldAlert, Target, TrendingUp } from "lucide-react";
import { AppShell } from "../../components/command-center/app-shell";
import { CommandLink, EmptyState, MetricCard, Notice, PageHeader, SectionCard, StatusBadge } from "../../components/command-center/ui";
import { getSlatePerformanceData, normalizeWindow, type SlatePerformanceSegment, WINDOW_OPTIONS } from "../../lib/data";
import { formatOdds, formatPct, formatUnits, titleCase } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function SlatePerformancePage({
  searchParams
}: {
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = searchParams ? await searchParams : {};
  const windowKey = normalizeWindow(params.window ?? "30d");
  const data = await getSlatePerformanceData(windowKey);
  const selected = data.segments.selectedState.find((row) => row.segment === "selected");
  const capSkipped = data.segments.selectedState.find((row) => row.segment === "cap_skipped");

  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader
        title="Slate Performance"
        description="Hypothetical performance for every evaluated +EV candidate, including picks skipped by exposure caps."
        actions={
          <>
            <div className="cc-windowTabs compact" aria-label="Slate performance window">
              {WINDOW_OPTIONS.map((option) => (
                <Link className={option.key === windowKey ? "active" : ""} href={`/slate-performance?window=${option.key}`} key={option.key}>
                  {option.label}
                </Link>
              ))}
            </div>
            <CommandLink href="/model-audit">Model Audit</CommandLink>
          </>
        }
      />

      {data.connectionStatus === "error" ? <Notice tone="negative">Database error: {data.error}</Notice> : null}
      {data.connectionStatus === "missing_env" ? <Notice>Set DATABASE_URL to grade stored evaluated slates.</Notice> : null}

      <div className="cc-metricGrid performance">
        <MetricCard label="Evaluated" value={data.summary.totalEvaluated.toLocaleString("en-US")} detail={`${data.summary.settled} settled · ${data.summary.open} open`} icon={Target} tone="info" />
        <MetricCard label="Slate ROI" value={formatPct(data.summary.roiPct)} detail={formatUnits(data.summary.netUnits, { suffix: true })} icon={Percent} tone={data.summary.roiPct >= 0 ? "positive" : "negative"} />
        <MetricCard label="Hit Rate" value={formatPct(data.summary.hitRate * 100, 1)} detail={`${data.summary.wins}-${data.summary.losses}-${data.summary.pushes}`} icon={TrendingUp} tone={data.summary.hitRate >= 0.5 ? "positive" : "warning"} />
        <MetricCard label="Selected" value={String(data.summary.selected)} detail={selected ? `${formatPct(selected.roiPct)} selected ROI` : "No selected candidates"} icon={BarChart3} tone="positive" />
        <MetricCard label="Cap Skipped" value={String(data.summary.capSkipped)} detail={capSkipped ? `${formatPct(capSkipped.roiPct)} skipped ROI` : "No cap-skipped candidates"} icon={Gauge} tone={data.summary.capSkipped ? "warning" : "neutral"} />
        <MetricCard label="Drawdown" value={formatUnits(-data.summary.maxDrawdownUnits, { suffix: true })} detail="Worst simulated pullback" icon={ShieldAlert} tone={data.summary.maxDrawdownUnits > 0 ? "warning" : "positive"} />
      </div>

      <div className="cc-dashboardGrid">
        <SectionCard className="cc-span6" title="Decision Guidance" description="The report does not change bet volume automatically. It tells us where expansion deserves review.">
          <div className="cc-list">
            {data.recommendations.map((recommendation) => (
              <div className="cc-listRow static" key={recommendation}>
                <span><StatusBadge tone="info">signal</StatusBadge></span>
                <div>
                  <strong>{recommendation}</strong>
                  <small>Use this as decision support before changing the default cap.</small>
                </div>
              </div>
            ))}
          </div>
        </SectionCard>

        <SectionCard className="cc-span6" title="Selected vs Cap-Skipped">
          <SegmentTable rows={data.segments.selectedState} label="Bucket" />
        </SectionCard>

        <SectionCard className="cc-span6" title="Market Split">
          <SegmentTable rows={data.segments.market} label="Market" />
        </SectionCard>

        <SectionCard className="cc-span6" title="EV Buckets">
          <SegmentTable rows={data.segments.evBucket} label="EV Bucket" />
        </SectionCard>

        <SectionCard className="cc-span6" title="Market Disagreement">
          <SegmentTable rows={data.segments.disagreementBucket} label="Gap Bucket" />
        </SectionCard>

        <SectionCard className="cc-span6" title="Guardrail Flags">
          <SegmentTable rows={data.segments.reviewFlag} label="Flag" />
        </SectionCard>

        <SectionCard className="cc-span12" title="Recent Evaluated Candidates" description="Latest evaluated slate rows settled against final scores when available.">
          <div className="cc-tableScroll">
            <table className="cc-table">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Game</th>
                  <th>Pick</th>
                  <th>Odds</th>
                  <th>EV</th>
                  <th>Status</th>
                  <th>Result</th>
                  <th>Units</th>
                </tr>
              </thead>
              <tbody>
                {data.recent.map((row, index) => (
                  <tr key={`${row.cardDate}-${row.mlbGamePk}-${row.market}-${row.displayLine}-${index}`}>
                    <td>{row.cardDate}</td>
                    <td>
                      {row.awayTeam} @ {row.homeTeam}
                      <small>{row.market}</small>
                    </td>
                    <td>
                      {row.displayLine || row.selection}
                      <small>{row.book ?? "Best available"} · {row.reviewFlags.length ? row.reviewFlags.slice(0, 2).join(", ") : "clear"}</small>
                    </td>
                    <td>{formatOdds(row.odds)}</td>
                    <td>{formatPct(row.evPct)}</td>
                    <td><StatusBadge tone={stateTone(row.selectedState)}>{titleCase(row.selectedState)}</StatusBadge></td>
                    <td><StatusBadge tone={resultTone(row.result)}>{titleCase(row.result)}</StatusBadge></td>
                    <td>{formatUnits(row.profitUnits, { suffix: true })}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!data.recent.length ? <EmptyState>No evaluated slate candidates found for this window.</EmptyState> : null}
          </div>
        </SectionCard>
      </div>
    </AppShell>
  );
}

function SegmentTable({ rows, label }: { rows: SlatePerformanceSegment[]; label: string }) {
  return (
    <div className="cc-tableScroll">
      <table className="cc-table">
        <thead>
          <tr>
            <th>{label}</th>
            <th>Candidates</th>
            <th>Settled</th>
            <th>Record</th>
            <th>ROI</th>
            <th>Units</th>
            <th>Drawdown</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.segment}>
              <td><StatusBadge tone={row.roiPct >= 0 ? "positive" : "negative"}>{titleCase(row.segment)}</StatusBadge></td>
              <td>{row.candidates}</td>
              <td>{row.settled}</td>
              <td>{row.wins}-{row.losses}-{row.pushes}</td>
              <td>{formatPct(row.roiPct)}</td>
              <td>{formatUnits(row.netUnits, { suffix: true })}</td>
              <td>{formatUnits(-row.maxDrawdownUnits, { suffix: true })}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length ? <EmptyState>No segment rows available.</EmptyState> : null}
    </div>
  );
}

function stateTone(state: string): "neutral" | "positive" | "warning" {
  if (state === "selected") return "positive";
  if (state === "cap_skipped") return "warning";
  return "neutral";
}

function resultTone(result: string): "neutral" | "positive" | "negative" | "warning" {
  if (result === "win") return "positive";
  if (result === "loss") return "negative";
  if (result === "open") return "warning";
  return "neutral";
}
