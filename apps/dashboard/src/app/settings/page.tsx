import { Database, Radio, Settings } from "lucide-react";
import { AppShell } from "../../components/command-center/app-shell";
import { MetricCard, Notice, PageHeader, SectionCard, StatusBadge } from "../../components/command-center/ui";
import { getDashboardData } from "../../lib/data";

export const dynamic = "force-dynamic";

export default async function SettingsPage() {
  const data = await getDashboardData("3d");
  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader title="Settings" description="Read-only local configuration and system status." />
      {data.connectionStatus === "error" ? <Notice tone="negative">Database error: {data.error}</Notice> : null}

      <div className="cc-metricGrid performance">
        <MetricCard label="Database" value={data.connectionStatus === "connected" ? "Connected" : "Review"} detail="Local Postgres" icon={Database} tone={data.connectionStatus === "connected" ? "positive" : "warning"} />
        <MetricCard label="Telegram" value={data.counts.telegramMessages ? "Configured" : "No posts"} detail={`${data.counts.telegramMessages} messages logged`} icon={Radio} tone="info" />
        <MetricCard label="Version" value="0.2.0" detail="SharpEdge dashboard build" icon={Settings} />
      </div>

      <SectionCard title="Data Tables">
        <div className="cc-settingsGrid">
          {Object.entries(data.counts).map(([label, value]) => (
            <div className="cc-settingRow" key={label}>
              <span>{label.replace(/[A-Z]/g, (match) => ` ${match}`).trim()}</span>
              <StatusBadge tone="neutral">{value.toLocaleString("en-US")}</StatusBadge>
            </div>
          ))}
        </div>
      </SectionCard>
    </AppShell>
  );
}
