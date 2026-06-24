import { redirect } from "next/navigation";
import { generateDailyPicksAction } from "../actions";
import { AppShell } from "../../components/command-center/app-shell";
import { Notice, PageHeader } from "../../components/command-center/ui";
import { getDashboardData } from "../../lib/data";
import { todayPuertoRico } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function TodayCardPage() {
  const data = await getDashboardData("3d");
  const today = todayPuertoRico();
  const cardDate = data.latestCard?.card_date.slice(0, 10);
  if (cardDate) {
    redirect(`/cards/${cardDate}`);
  }

  return (
    <AppShell connectionStatus={data.connectionStatus}>
      <PageHeader
        title="Today’s Card"
        description="No recommendation card has been generated yet."
        actions={
          <form className="cc-inlineForm" action={generateDailyPicksAction}>
            <input aria-label="Generate picks date" name="date" type="date" defaultValue={today} />
            <button className="cc-button primary" type="submit">Generate Picks</button>
          </form>
        }
      />
      <Notice>Generate today’s picks to create the first card.</Notice>
    </AppShell>
  );
}
