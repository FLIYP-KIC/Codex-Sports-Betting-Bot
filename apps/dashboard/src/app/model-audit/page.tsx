import { AlertTriangle, Brain, ClipboardList, Percent, ShieldCheck, TrendingUp } from "lucide-react";
import { AppShell } from "../../components/command-center/app-shell";
import { CommandLink, MetricCard, Notice, PageHeader, SectionCard, StatusBadge } from "../../components/command-center/ui";
import { getDashboardData } from "../../lib/data";
import { formatPct, formatTime, formatUnits } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function ModelAuditPage() {
  const data = await getDashboardData("all");
  const paper = data.paperBets.summary;
  const thresholds = data.evPolicy?.thresholds ?? {};
  const trackedThresholds = isRecord(thresholds.tracked_thresholds)
    ? thresholds.tracked_thresholds
    : {};
  const tightening = isRecord(data.latestCard?.card.tightening) ? data.latestCard.card.tightening : null;
  const adjustedCounts = isRecord(tightening?.adjusted_selection_counts) ? tightening.adjusted_selection_counts : {};
  const dedupe = isRecord(tightening?.dedupe) ? tightening.dedupe : {};
  const latestFlags = collectReviewFlags(data.latestCard?.card.recommendations ?? []);
  const runlineGate = data.runlinePromotion;
  const passedRunlineChecks = runlineGate.checks.filter((check) => check.passed).length;

  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader
        title="Model Audit"
        description="Paper recommendations and model diagnostics, separate from actual ROI."
        actions={<CommandLink href="/slate-performance">Slate Performance</CommandLink>}
      />
      {data.connectionStatus === "error" ? <Notice tone="negative">Database error: {data.error}</Notice> : null}
      {runlineGate.overallPassed ? (
        <Notice tone="info">
          Full-game run-line prospective evidence passes all measured gates. The model remains shadow-only until an explicit policy promotion.
        </Notice>
      ) : (
        <Notice>
          Full-game run-line promotion is blocked: {passedRunlineChecks} of {runlineGate.checks.length} evidence gates pass. Watchlist status, zero stakes, and no wager placement remain enforced.
        </Notice>
      )}

      <div className="cc-metricGrid performance">
        <MetricCard label="Paper Record" value={`${paper.wins}-${paper.losses}-${paper.pushes}`} detail={`${formatPct(paper.hitRate * 100)} hit rate`} icon={ClipboardList} />
        <MetricCard label="Paper ROI" value={formatPct(paper.roiPct)} detail={`${formatUnits(paper.stakedUnits, { suffix: true })} staked`} icon={Percent} tone={paper.roiPct >= 0 ? "positive" : "negative"} />
        <MetricCard label="Paper Units" value={formatUnits(paper.netUnits, { suffix: true })} detail={`${paper.open} open recommendations`} icon={TrendingUp} tone={paper.netUnits >= 0 ? "positive" : "negative"} />
        <MetricCard label="Model Runs" value={data.counts.modelRuns.toLocaleString("en-US")} detail="Latest artifacts in Postgres" icon={Brain} />
        <MetricCard label="EV Policy" value={data.evPolicy ? "Active" : "Default"} detail={data.evPolicy?.policy_version ?? "0.2.0-paper-gate"} icon={ShieldCheck} tone="info" />
        <MetricCard label="Guardrail Flags" value={latestFlags.total.toString()} detail="Latest card review signals" icon={AlertTriangle} tone={latestFlags.total ? "warning" : "positive"} />
      </div>

      <div className="cc-dashboardGrid">
        <SectionCard
          className="cc-span8"
          title="Full-Game Run-Line Prospective Gate"
          description="2026 shadow evidence only; every requirement must pass at the same evaluation."
          actions={(
            <StatusBadge tone={runlineGate.overallPassed ? "positive" : "negative"}>
              {runlineGate.overallPassed ? "evidence passed" : "promotion blocked"}
            </StatusBadge>
          )}
        >
          <div className="cc-list">
            {runlineGate.checks.map((check) => (
              <div className="cc-listRow static" key={check.key}>
                <span><StatusBadge tone={check.passed ? "positive" : "negative"}>{check.passed ? "pass" : "blocked"}</StatusBadge></span>
                <strong>{check.label}: {check.current} <small>{check.detail}</small></strong>
                <small>Requires {check.required}</small>
              </div>
            ))}
          </div>
        </SectionCard>

        <SectionCard className="cc-span4" title="Run-Line Policy Lock" description="What the gate can—and cannot—change">
          <div className="cc-list">
            <div className="cc-listRow static">
              <span><StatusBadge tone="paper">shadow</StatusBadge></span>
              <strong>Standard full-game ±1.5 only</strong>
              <small>All tracked run-line stakes stay at zero.</small>
            </div>
            <div className="cc-listRow static">
              <span><StatusBadge tone="info">exact</StatusBadge></span>
              <strong>{runlineGate.exactClosingCandidates} of {runlineGate.pricedCandidates} closes</strong>
              <small>Closing odds plus the same signed run line are required.</small>
            </div>
            <div className="cc-listRow static">
              <span><StatusBadge tone={runlineGate.calibrationStable ? "positive" : "warning"}>calibration</StatusBadge></span>
              <strong>{runlineGate.calibrationStable ? "Prospectively evidenced" : "Evidence not stored"}</strong>
              <small>{runlineGate.calibrationEvidenceSamples} timestamped prospective samples.</small>
            </div>
            <div className="cc-listRow static">
              <span><StatusBadge tone="warning">manual</StatusBadge></span>
              <strong>No automatic policy promotion</strong>
              <small>Last evaluated {formatTime(runlineGate.evaluatedAt)}.</small>
            </div>
          </div>
        </SectionCard>

        <SectionCard className="cc-span6" title="Latest Model Runs">
          <div className="cc-list">
            {data.modelRuns.map((run, index) => (
              <div className="cc-listRow static" key={`${String(run.model_name)}-${index}`}>
                <span><StatusBadge tone="info">{String(run.target ?? "target")}</StatusBadge></span>
                <strong>{String(run.model_name)} {String(run.model_version ?? "")}</strong>
                <small>{formatTime(run.created_at)}</small>
              </div>
            ))}
          </div>
        </SectionCard>

        <SectionCard className="cc-span6" title="Recent Paper Recommendations">
          <div className="cc-list">
            {data.paperBets.recent.map((row, index) => (
              <div className="cc-listRow static" key={index}>
                <span><StatusBadge tone="paper">{String(row.market)}</StatusBadge></span>
                <strong>{String(row.display_line)}</strong>
                <small>{String(row.away_team)} @ {String(row.home_team)} · {String(row.result ?? row.status)}</small>
              </div>
            ))}
          </div>
        </SectionCard>

        <SectionCard className="cc-span6" title="Active Paper Gate Policy">
          <div className="cc-list">
            {Object.entries(trackedThresholds).map(([market, threshold]) => (
              <div className="cc-listRow static" key={market}>
                <span><StatusBadge tone="candidate">{market}</StatusBadge></span>
                <strong>{formatPct(Number(threshold))} tracked threshold</strong>
                <small>Recommendations below this stay watchlist or do-not-bet.</small>
              </div>
            ))}
            {!Object.keys(trackedThresholds).length ? (
              <div className="cc-listRow static">
                <span><StatusBadge tone="paper">default</StatusBadge></span>
                <strong>Moneyline 30%, Total 40%</strong>
                <small>Run `mlb-bot calibrate-ev-policy` to persist a policy from backtests.</small>
              </div>
            ) : null}
          </div>
        </SectionCard>

        <SectionCard className="cc-span6" title="Model Tightening Guardrails">
          <div className="cc-list">
            <div className="cc-listRow static">
              <span><StatusBadge tone={tightening ? "positive" : "warning"}>{tightening ? "applied" : "missing"}</StatusBadge></span>
              <strong>{String(tightening?.version ?? "No tightening metadata on latest card")}</strong>
              <small>EV display {String(tightening?.display_ev_policy ?? "uncapped raw EV")} · high disagreement {formatPct(Number(tightening?.high_market_disagreement_pp ?? 10), 0)}</small>
            </div>
            <div className="cc-listRow static">
              <span><StatusBadge tone="warning">dedupe</StatusBadge></span>
              <strong>{Number(dedupe.dropped_correlated_alternates ?? 0)} correlated alternates dropped</strong>
              <small>{Number(dedupe.duplicate_correlation_groups ?? 0)} duplicate groups on latest card.</small>
            </div>
            {Object.entries(adjustedCounts).map(([status, count]) => (
              <div className="cc-listRow static" key={status}>
                <span><StatusBadge tone={status === "tracked" ? "positive" : status === "watchlist" ? "warning" : "negative"}>{status}</StatusBadge></span>
                <strong>{Number(count).toLocaleString("en-US")} recommendations</strong>
                <small>Adjusted status after EV, context, duplicate, and CLV guardrails.</small>
              </div>
            ))}
          </div>
        </SectionCard>
      </div>
    </AppShell>
  );
}

function collectReviewFlags(recommendations: Array<Record<string, unknown>>) {
  const counts = new Map<string, number>();
  for (const rec of recommendations) {
    const flags = Array.isArray(rec.review_flags) ? rec.review_flags.map(String) : [];
    for (const flag of flags) {
      counts.set(flag, (counts.get(flag) ?? 0) + 1);
    }
  }
  return {
    total: Array.from(counts.values()).reduce((sum, count) => sum + count, 0),
    counts
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
