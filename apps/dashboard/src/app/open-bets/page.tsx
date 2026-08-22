import { AppShell } from "../../components/command-center/app-shell";
import { CommandLink, Notice, PageHeader, SectionCard } from "../../components/command-center/ui";
import { getActualBets } from "../../lib/data";
import { BetTable } from "../bets/page";

export const dynamic = "force-dynamic";

export default async function OpenBetsPage() {
  const data = await getActualBets({ window: "all", status: "open" });
  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader
        title="Open Bets"
        description="Actual wagers awaiting settlement or closing-line entry."
        actions={<CommandLink href="/bets/new" variant="primary">New Bet</CommandLink>}
      />
      {data.connectionStatus === "error" ? <Notice tone="negative">Database error: {data.error}</Notice> : null}
      <SectionCard title={`${data.bets.length.toLocaleString("en-US")} Open Bets`} actions={<CommandLink href="/bets">Full Ledger</CommandLink>}>
        <BetTable bets={data.bets} />
      </SectionCard>
    </AppShell>
  );
}
