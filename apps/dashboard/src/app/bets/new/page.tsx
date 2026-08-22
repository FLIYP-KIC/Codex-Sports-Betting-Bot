import Link from "next/link";
import { createActualBetAction } from "../../actions";
import { AppShell } from "../../../components/command-center/app-shell";
import { PageHeader, SectionCard } from "../../../components/command-center/ui";
import { getGamesForBetEntry } from "../../../lib/data";

export const dynamic = "force-dynamic";

export default async function NewBetPage() {
  const games = await getGamesForBetEntry();

  return (
    <AppShell>
      <PageHeader
        title="New Bet"
        description="Manual entry for the bet you actually placed."
        actions={<Link className="cc-button secondary" href="/bets">Back to Ledger</Link>}
      />

      <SectionCard className="cc-formCard">
        <form className="formGrid" action={createActualBetAction}>
          <label className="field wide">
            Game
            <select name="mlb_game_pk" required>
              <option value="">Select a game</option>
              {games.map((game) => (
                <option value={game.mlb_game_pk} key={game.mlb_game_pk}>
                  {game.game_date.slice(0, 10)} · {game.away_team_name} at {game.home_team_name}
                </option>
              ))}
            </select>
          </label>

          <label className="field">
            Market
            <select name="market" required defaultValue="moneyline">
              <option value="moneyline">Moneyline</option>
              <option value="total">Total</option>
            </select>
          </label>

          <label className="field">
            Selection
            <input name="selection" placeholder="Houston Astros or Under" required />
          </label>

          <label className="field">
            Display
            <input name="display_line" placeholder="Houston Astros ML or Under 12 runs" />
          </label>

          <label className="field">
            Entry odds
            <input name="entry_odds" type="number" placeholder="-104" />
          </label>

          <label className="field">
            Entry line
            <input name="entry_line" type="number" step="0.5" placeholder="12" />
          </label>

          <label className="field">
            Stake units
            <input name="stake_units" type="number" step="0.01" defaultValue="1" required />
          </label>

          <label className="field">
            Stake dollars
            <input name="stake" type="number" step="0.01" defaultValue="15" required />
          </label>

          <label className="field">
            Book
            <input name="book" placeholder="Polymarket US or BetUS" />
          </label>

          <label className="field">
            Book key
            <input name="book_key" placeholder="polymarket_us or betus" />
          </label>

          <label className="field">
            PM fill price
            <input name="polymarket_fill_price" type="number" step="0.001" min="0" max="1" placeholder="0.47" />
          </label>

          <label className="field">
            PM contracts
            <input name="polymarket_contracts" type="number" step="0.01" placeholder="31.91" />
          </label>

          <label className="field">
            PM fees
            <input name="polymarket_fees" type="number" step="0.01" placeholder="0" />
          </label>

          <label className="field">
            PM side
            <input name="polymarket_side_label" placeholder="yes, over, under, team" />
          </label>

          <label className="field">
            PM market slug
            <input name="polymarket_market_slug" placeholder="mlb-..." />
          </label>

          <label className="field">
            PM side id
            <input name="polymarket_side_id" placeholder="side id" />
          </label>

          <label className="field wide">
            Notes
            <textarea name="notes" rows={4} placeholder="Ticket context, timing, or why we took it." />
          </label>

          <div className="formActions wide">
            <Link className="buttonLink secondary" href="/bets">Cancel</Link>
            <button type="submit">Save Actual Bet</button>
          </div>
        </form>
      </SectionCard>
    </AppShell>
  );
}
