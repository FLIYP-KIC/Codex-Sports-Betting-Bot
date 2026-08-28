import { Activity, Bot, CheckCircle2, Gauge, Radio, XCircle } from "lucide-react";
import { AppShell } from "../../components/command-center/app-shell";
import { MetricCard, Notice, PageHeader, SectionCard, StatusBadge } from "../../components/command-center/ui";
import { getDashboardData } from "../../lib/data";
import { formatTime } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function AutomationPage() {
  const data = await getDashboardData("3d");
  const failed = data.automationRuns.filter((run) => String(run.status) === "error").length;
  const succeeded = data.automationRuns.filter((run) => String(run.status) === "success").length;
  const quotaAlerts = data.providerQuota.filter((row) => row.circuitState === "open" || row.remaining <= row.reserve).length;
  const providerAlerts = data.dataHealth.filter((row) => row.status !== "success").length + quotaAlerts;
  const primaryQuota = data.providerQuota.find((row) => row.provider === "the_odds_api");

  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader title="Automation" description="Run history, Telegram posting, and job status." />
      {data.connectionStatus === "error" ? <Notice tone="negative">Database error: {data.error}</Notice> : null}

      <div className="cc-metricGrid performance">
        <MetricCard label="Automation Runs" value={data.counts.automationRuns.toLocaleString("en-US")} detail="Total logged" icon={Bot} />
        <MetricCard label="Successful Recent" value={succeeded.toString()} detail="Latest visible runs" icon={CheckCircle2} tone="positive" />
        <MetricCard label="Failed Recent" value={failed.toString()} detail="Needs review" icon={XCircle} tone={failed ? "negative" : "positive"} />
        <MetricCard label="Telegram Messages" value={data.counts.telegramMessages.toLocaleString("en-US")} detail="Daily card posts" icon={Radio} tone="info" />
        <MetricCard
          label="Primary Odds Credits"
          value={primaryQuota ? primaryQuota.remaining.toLocaleString("en-US") : "—"}
          detail={primaryQuota ? `${primaryQuota.used.toLocaleString("en-US")} of ${primaryQuota.limit.toLocaleString("en-US")} used` : "No ledger record this period"}
          icon={Gauge}
          tone={primaryQuota && (primaryQuota.circuitState === "open" || primaryQuota.remaining <= primaryQuota.reserve) ? "negative" : "info"}
        />
        <MetricCard label="Provider Alerts" value={providerAlerts.toString()} detail="Quota, freshness, and intake" icon={Activity} tone={providerAlerts ? "warning" : "positive"} />
      </div>

      <div className="cc-dashboardGrid">
        <SectionCard className="cc-span6" title="Automation Runs">
          <div className="cc-list">
            {data.automationRuns.map((run, index) => (
              <div className="cc-listRow static" key={`${String(run.task_id)}-${index}`}>
                <span><StatusBadge tone={String(run.status) === "success" ? "positive" : "negative"}>{String(run.status)}</StatusBadge></span>
                <strong>{String(run.task_id)}</strong>
                <small>{formatTime(run.started_at)} · {String(run.error ?? "no error")}</small>
              </div>
            ))}
          </div>
        </SectionCard>

        <SectionCard className="cc-span6" title="Telegram Messages">
          <div className="cc-list">
            {data.telegramMessages.map((message, index) => (
              <div className="cc-listRow static" key={index}>
                <span><StatusBadge tone={String(message.status) === "sent" ? "positive" : "negative"}>{String(message.status)}</StatusBadge></span>
                <strong>{String(message.message_type)}</strong>
                <small>{formatTime(message.sent_at)} · {String(message.error ?? "delivered")}</small>
              </div>
            ))}
          </div>
        </SectionCard>

        <SectionCard className="cc-span12" title="Provider Health" description="Authentication, freshness, request usage, reconciliation, and crawler status">
          <div className="cc-list">
            {data.dataHealth.map((row) => {
              const requestsRemaining = row.metrics.requests_remaining;
              const quota = typeof row.metrics.quota === "object" && row.metrics.quota !== null
                ? row.metrics.quota as Record<string, unknown>
                : null;
              const remaining = requestsRemaining ?? quota?.requests_remaining;
              const used = row.metrics.requests_used ?? quota?.requests_used;
              const rows = row.metrics.observations ?? row.metrics.rows;
              const matched = row.metrics.matched;
              const freshness = row.freshness_minutes !== null
                ? `${Math.round(row.freshness_minutes)}m fresh`
                : "freshness n/a";
              return (
                <div className="cc-listRow static" key={`${row.source}-${row.category}`}>
                  <span><StatusBadge tone={row.status === "success" ? "positive" : "warning"}>{row.status}</StatusBadge></span>
                  <strong>{row.source}<small>{row.category}</small></strong>
                  <small>
                    {rows !== undefined ? `${String(rows)} rows · ` : ""}
                    {matched !== undefined ? `${String(matched)} reconciled · ` : ""}
                    {used !== undefined ? `${String(used)} used · ` : ""}
                    {remaining !== undefined ? `${String(remaining)} requests left · ` : ""}
                    {freshness} · {formatTime(row.checked_at)} · {row.error ?? "healthy"}
                  </small>
                </div>
              );
            })}
          </div>
        </SectionCard>

        <SectionCard className="cc-span12" title="Provider Quotas and Circuits" description="Local accounting only; loading this page never calls a provider">
          <div className="cc-list">
            {data.providerQuota.length ? data.providerQuota.map((row) => {
              const hasAlert = row.circuitState === "open" || row.remaining <= row.reserve || row.lastStatus === "error";
              const unit = row.quotaType === "credits" ? "credits" : "objects";
              return (
                <div className="cc-listRow static" key={`${row.provider}-${row.quotaType}`}>
                  <span><StatusBadge tone={hasAlert ? "negative" : "positive"}>{hasAlert ? "blocked" : "available"}</StatusBadge></span>
                  <strong>{row.provider}<small>{row.quotaType}</small></strong>
                  <small>
                    {row.used.toLocaleString("en-US")} / {row.limit.toLocaleString("en-US")} {unit} used · {row.remaining.toLocaleString("en-US")} left
                    {row.reserve ? ` · ${row.reserve.toLocaleString("en-US")} reserved` : ""}
                    {row.lastCost !== null ? ` · last pull ${row.lastCost.toLocaleString("en-US")}` : ""}
                    {row.circuitState !== "not_applicable" ? ` · circuit ${row.circuitState}` : ""}
                    {row.circuitReason ? ` (${row.circuitReason})` : ""}
                    {row.lastRequestedAt ? ` · ${formatTime(row.lastRequestedAt)}` : ""}
                  </small>
                </div>
              );
            }) : (
              <div className="cc-listRow static">
                <span><StatusBadge tone="warning">no data</StatusBadge></span>
                <strong>Provider ledgers</strong>
                <small>No metered request has been recorded for the current billing period.</small>
              </div>
            )}
          </div>
        </SectionCard>
      </div>
    </AppShell>
  );
}
