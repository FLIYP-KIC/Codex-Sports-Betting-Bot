import { Bot, CheckCircle2, Radio, XCircle } from "lucide-react";
import { AppShell } from "../../components/command-center/app-shell";
import { MetricCard, Notice, PageHeader, SectionCard, StatusBadge } from "../../components/command-center/ui";
import { getDashboardData } from "../../lib/data";
import { formatTime } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function AutomationPage() {
  const data = await getDashboardData("3d");
  const failed = data.automationRuns.filter((run) => String(run.status) === "error").length;
  const succeeded = data.automationRuns.filter((run) => String(run.status) === "success").length;

  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader title="Automation" description="Run history, Telegram posting, and job status." />
      {data.connectionStatus === "error" ? <Notice tone="negative">Database error: {data.error}</Notice> : null}

      <div className="cc-metricGrid performance">
        <MetricCard label="Automation Runs" value={data.counts.automationRuns.toLocaleString("en-US")} detail="Total logged" icon={Bot} />
        <MetricCard label="Successful Recent" value={succeeded.toString()} detail="Latest visible runs" icon={CheckCircle2} tone="positive" />
        <MetricCard label="Failed Recent" value={failed.toString()} detail="Needs review" icon={XCircle} tone={failed ? "negative" : "positive"} />
        <MetricCard label="Telegram Messages" value={data.counts.telegramMessages.toLocaleString("en-US")} detail="Daily card posts" icon={Radio} tone="info" />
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
      </div>
    </AppShell>
  );
}
