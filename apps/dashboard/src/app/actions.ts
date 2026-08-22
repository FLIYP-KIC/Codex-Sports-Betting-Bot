"use server";

import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { promisify } from "node:util";
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { getPool } from "../lib/data";

type DbGame = {
  mlb_game_pk: number;
  game_date: Date | string;
  start_time: Date | string | null;
  home_team_name: string;
  away_team_name: string;
  home_score: number | null;
  away_score: number | null;
  status: string;
};

type ActualBetRecord = {
  dedupe_key: string;
  source_type: string;
  source_card_id: string | null;
  game_date: string;
  mlb_game_pk: number;
  commence_time: string | null;
  home_team: string;
  away_team: string;
  market: string;
  selection: string;
  display_line: string;
  side: string | null;
  book: string | null;
  book_key: string | null;
  entry_odds: number;
  entry_line: number | null;
  model_probability: number | null;
  implied_probability: number | null;
  fair_line: number | null;
  play_to_odds: number | null;
  ev_pct: number | null;
  threshold_pct: number | null;
  stake: number;
  stake_units: number;
  notes: string | null;
  metadata: Record<string, unknown>;
};

type MlbApiGame = {
  mlb_game_pk: number;
  game_date: string;
  start_time: string | null;
  venue_name: string | null;
  status: string;
  home_team_id: number | null;
  away_team_id: number | null;
  home_team_name: string;
  away_team_name: string;
  home_score: number | null;
  away_score: number | null;
};

const DEFAULT_STAKE = 15;
const DEFAULT_STAKE_UNITS = 1;
const execFileAsync = promisify(execFile);

type PolymarketMetadata = {
  hasValues: boolean;
  market_slug: string | null;
  side_id: string | null;
  side_label: string | null;
  fill_price: number | null;
  contracts: number | null;
  fees: number | null;
  closing_price: number | null;
};

export async function generateDailyPicksAction(formData: FormData) {
  const cardDate = requiredString(formData, "date");
  if (!/^\d{4}-\d{2}-\d{2}$/.test(cardDate)) {
    throw new Error("date must use YYYY-MM-DD format.");
  }

  const repoRoot = getRepoRoot();
  const env = {
    ...process.env,
    PYTHONPATH: path.join(repoRoot, "src"),
  };
  const oddsFlag =
    process.env.DASHBOARD_ALLOW_ODDS_FETCH === "true" ? "--use-odds" : "--no-use-odds";
  await execFileAsync(
    "python3",
    [
      "-m",
      "mlb_betting_bot.cli",
      "run-daily",
      "--card-date",
      cardDate,
      "--ingest-start-date",
      cardDate,
      "--ingest-end-date",
      cardDate,
      "--no-send-telegram",
      oddsFlag,
      "--use-trained-model",
      "--use-polymarket",
    ],
    {
      cwd: repoRoot,
      env,
      maxBuffer: 1024 * 1024 * 8,
      timeout: 120000,
    }
  );

  revalidatePath("/");
  revalidatePath(`/cards/${cardDate}`);
  revalidatePath("/polymarket");
  redirect(`/cards/${cardDate}`);
}

export async function createActualBetAction(formData: FormData) {
  const db = getPoolOrThrow();
  const gamePk = requiredInt(formData, "mlb_game_pk");
  const gameResult = await db.query<DbGame>(
    `SELECT mlb_game_pk, game_date, start_time, home_team_name, away_team_name,
            home_score, away_score, status
     FROM games
     WHERE mlb_game_pk = $1
     LIMIT 1`,
    [gamePk]
  );
  const game = gameResult.rows[0];
  if (!game) {
    throw new Error(`No local MLB game found for gamePk ${gamePk}. Ingest the date first.`);
  }

  const market = requiredString(formData, "market").toLowerCase();
  if (isRunlineMarket(market)) {
    throw new Error("Full-game run lines are shadow-only and cannot be recorded as actual bets.");
  }
  const selection = requiredString(formData, "selection");
  const entryLine = optionalNumber(formData.get("entry_line"));
  const polymarket = polymarketMetadataFromForm(formData);
  const entryOdds =
    optionalInt(formData.get("entry_odds")) ??
    (polymarket.fill_price === null ? null : americanFromProbability(polymarket.fill_price));
  if (entryOdds === null) {
    throw new Error("entry_odds is required unless a Polymarket fill price is provided.");
  }
  const book = optionalString(formData.get("book")) ?? (polymarket.hasValues ? "Polymarket US" : null);
  const bookKey = optionalString(formData.get("book_key")) ?? (polymarket.hasValues ? "polymarket_us" : null);
  const stake = stakeFromForm(formData, polymarket);
  const record = {
    dedupe_key: actualBetDedupeKey({
      gameDate: dateOnly(game.game_date),
      mlbGamePk: gamePk,
      market,
      selection,
      entryLine,
      entryOdds,
      bookKey: bookKey ?? book ?? ""
    }),
    source_type: "manual",
    source_card_id: null,
    game_date: dateOnly(game.game_date),
    mlb_game_pk: gamePk,
    commence_time: dateString(game.start_time),
    home_team: game.home_team_name,
    away_team: game.away_team_name,
    market,
    selection,
    display_line: optionalString(formData.get("display_line")) ?? displayLine(market, selection, entryLine),
    side: sideFromSelection(market, selection, game.home_team_name, game.away_team_name),
    book,
    book_key: bookKey,
    entry_odds: entryOdds,
    entry_line: entryLine,
    model_probability: null,
    implied_probability: impliedProbability(entryOdds),
    fair_line: null,
    play_to_odds: null,
    ev_pct: null,
    threshold_pct: null,
    stake,
    stake_units: optionalNumber(formData.get("stake_units")) ?? DEFAULT_STAKE_UNITS,
    notes: optionalString(formData.get("notes")),
    metadata: buildActualBetMetadata({ entry_mode: "dashboard_manual" }, polymarket)
  } satisfies ActualBetRecord;

  const id = await insertActualBet(record);
  revalidatePath("/");
  revalidatePath("/bets");
  redirect(id ? `/bets/${id}` : "/bets");
}

export async function confirmCardRecommendationAction(formData: FormData) {
  const db = getPoolOrThrow();
  const cardId = requiredString(formData, "card_id");
  const recIndex = requiredInt(formData, "recommendation_index");
  const recommendationSource = optionalString(formData.get("recommendation_source")) ?? "recommendations";
  const cardResult = await db.query(
    "SELECT id, card_date, card FROM recommendation_cards WHERE id = $1 LIMIT 1",
    [cardId]
  );
  const row = cardResult.rows[0];
  if (!row) {
    throw new Error(`Recommendation card ${cardId} was not found.`);
  }
  const card = isRecord(row.card) ? row.card : {};
  const recommendations =
    recommendationSource === "evaluated_recommendations" && Array.isArray(card.evaluated_recommendations)
      ? card.evaluated_recommendations
      : Array.isArray(card.recommendations)
        ? card.recommendations
        : [];
  const recommendation = recommendations[recIndex];
  if (!isRecord(recommendation)) {
    throw new Error(`Recommendation ${recIndex} was not found in ${recommendationSource} on card ${cardId}.`);
  }
  const entryOdds = requiredNumberValue(recommendation.odds, "recommendation odds");
  const market = String(recommendation.market ?? "").toLowerCase();
  if (isRunlineMarket(market) || recommendation.shadow_mode === true) {
    throw new Error("Shadow recommendations cannot be confirmed as actual bets.");
  }
  const selection = String(recommendation.selection ?? recommendation.display_line ?? "");
  const entryLine = optionalNumber(recommendation.line);
  const gameDate = dateOnly(row.card_date);
  const sourceSelectionStatus = optionalString(recommendation.selection_status);
  const sourceAdjustedSelectionStatus = optionalString(recommendation.adjusted_selection_status);
  const sourceReviewFlags = Array.isArray(recommendation.review_flags)
    ? recommendation.review_flags.map(String)
    : [];
  const guardrailOverride = sourceAdjustedSelectionStatus !== null && sourceAdjustedSelectionStatus !== "tracked";
  const record = {
    dedupe_key: actualBetDedupeKey({
      gameDate,
      mlbGamePk: Number(recommendation.mlb_game_pk),
      market,
      selection,
      entryLine,
      entryOdds,
      bookKey: String(recommendation.book_key ?? recommendation.book ?? "")
    }),
    source_type: "card_confirmed",
    source_card_id: cardId,
    game_date: gameDate,
    mlb_game_pk: Number(recommendation.mlb_game_pk),
    commence_time: optionalString(recommendation.commence_time),
    home_team: String(recommendation.home_team ?? ""),
    away_team: String(recommendation.away_team ?? ""),
    market,
    selection,
    display_line: String(recommendation.display_line ?? selection),
    side: sideFromSelection(
      market,
      selection,
      String(recommendation.home_team ?? ""),
      String(recommendation.away_team ?? "")
    ),
    book: optionalString(recommendation.book),
    book_key: optionalString(recommendation.book_key),
    entry_odds: entryOdds,
    entry_line: entryLine,
    model_probability: optionalNumber(recommendation.model_probability),
    implied_probability: optionalNumber(recommendation.implied_probability) ?? impliedProbability(entryOdds),
    fair_line: optionalNumber(recommendation.fair_line),
    play_to_odds: optionalNumber(recommendation.play_to_odds),
    ev_pct: optionalNumber(recommendation.ev_pct),
    threshold_pct: optionalNumber(recommendation.threshold_pct),
    stake: optionalNumber(recommendation.stake) ?? DEFAULT_STAKE,
    stake_units: DEFAULT_STAKE_UNITS,
    notes: optionalString(formData.get("notes")),
    metadata: {
      entry_mode: "dashboard_card_confirmation",
      guardrail_override: guardrailOverride,
      source_selection_status: sourceSelectionStatus,
      source_adjusted_selection_status: sourceAdjustedSelectionStatus,
      source_review_flags: sourceReviewFlags,
      source_candidate_list: recommendationSource,
      recommendation
    }
  } satisfies ActualBetRecord;

  const id = await insertActualBet(record);
  revalidatePath("/");
  revalidatePath("/bets");
  revalidatePath(`/cards/${gameDate}`);
  revalidatePath(`/cards/${gameDate}/slate`);
  redirect(id ? `/bets/${id}` : "/bets");
}

export async function updateActualBetAction(id: string, formData: FormData) {
  const db = getPoolOrThrow();
  const currentResult = await db.query("SELECT * FROM actual_bets WHERE id = $1 LIMIT 1", [id]);
  const current = currentResult.rows[0];
  if (!current) {
    throw new Error(`Actual bet ${id} was not found.`);
  }

  const polymarket = polymarketMetadataFromForm(formData, current.metadata);
  const entryOdds =
    optionalInt(formData.get("entry_odds")) ??
    (polymarket.fill_price === null ? null : americanFromProbability(polymarket.fill_price));
  if (entryOdds === null) {
    throw new Error("entry_odds is required unless a Polymarket fill price is provided.");
  }
  const entryLine = optionalNumber(formData.get("entry_line"));
  const closingOdds =
    optionalInt(formData.get("closing_odds")) ??
    (polymarket.closing_price === null ? null : americanFromProbability(polymarket.closing_price));
  const closingLine = optionalNumber(formData.get("closing_line"));
  const market = String(current.market ?? "");
  const selection = String(current.selection ?? current.display_line ?? "");
  const clvImplied = closingOdds === null ? null : clvImpliedDeltaPct(entryOdds, closingOdds);
  const lineClv = directionalLineClv(market, selection, entryLine, closingLine);
  const stake = stakeFromForm(formData, polymarket);
  const stakeUnits = optionalNumber(formData.get("stake_units")) ?? DEFAULT_STAKE_UNITS;
  const resultOverride = optionalString(formData.get("result_override"));
  const homeScore = optionalNumber(formData.get("actual_home_score"));
  const awayScore = optionalNumber(formData.get("actual_away_score"));

  let status = String(current.status);
  let result: string | null = current.result;
  let profitUnits = Number(current.profit_units ?? 0);
  let profitAmount = Number(current.profit_amount ?? 0);
  let settledAt = current.settled_at;

  if (resultOverride && ["win", "loss", "push", "void", "open"].includes(resultOverride)) {
    if (resultOverride === "open") {
      status = "open";
      result = null;
      profitUnits = 0;
      profitAmount = 0;
      settledAt = null;
    } else {
      status = resultOverride === "void" ? "void" : "settled";
      result = resultOverride;
      profitAmount = profitAmountForBet(entryOdds, resultOverride, stake, polymarket);
      profitUnits = profitUnitsForBet(entryOdds, resultOverride, stakeUnits, stake, polymarket);
      settledAt = new Date();
    }
  }

  await db.query(
    `UPDATE actual_bets
     SET book = $2,
         book_key = $3,
         entry_odds = $4,
         entry_line = $5,
         stake = $6,
         stake_units = $7,
         closing_odds = $8,
         closing_line = $9,
         closing_book = $10,
         closed_at = $11,
         clv_implied_delta_pct = $12,
         line_clv = $13,
         notes = $14,
         status = $15,
         result = $16,
         actual_home_score = $17,
         actual_away_score = $18,
         actual_total_runs = $19,
         profit_units = $20,
         profit_amount = $21,
         metadata = $22::jsonb,
         settled_at = $23,
         updated_at = now()
     WHERE id = $1`,
    [
      id,
      optionalString(formData.get("book")),
      optionalString(formData.get("book_key")),
      entryOdds,
      entryLine,
      stake,
      stakeUnits,
      closingOdds,
      closingLine,
      optionalString(formData.get("closing_book")),
      optionalString(formData.get("closed_at")),
      clvImplied,
      lineClv,
      optionalString(formData.get("notes")),
      status,
      result,
      homeScore,
      awayScore,
      homeScore === null || awayScore === null ? null : homeScore + awayScore,
      profitUnits,
      profitAmount,
      JSON.stringify(buildActualBetMetadata(current.metadata, polymarket)),
      settledAt
    ]
  );
  await insertActualBetEvent(id, "updated", {
    entry_odds: entryOdds,
    entry_line: entryLine,
    closing_odds: closingOdds,
    closing_line: closingLine,
    polymarket: polymarket.hasValues,
    result_override: resultOverride
  });
  revalidatePath("/");
  revalidatePath("/bets");
  revalidatePath(`/bets/${id}`);
  redirect(`/bets/${id}`);
}

export async function settleActualBetsForDateAction(formData: FormData) {
  const db = getPoolOrThrow();
  const gameDate = requiredString(formData, "date");
  const games = await fetchMlbSchedule(gameDate);
  for (const game of games) {
    await db.query(
      `INSERT INTO games (
        mlb_game_pk, game_date, start_time, venue_name, status, home_team_id,
        away_team_id, home_team_name, away_team_name, home_score, away_score,
        metadata, updated_at
      )
      VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::jsonb, now())
      ON CONFLICT (mlb_game_pk) DO UPDATE SET
        game_date = EXCLUDED.game_date,
        start_time = EXCLUDED.start_time,
        venue_name = EXCLUDED.venue_name,
        status = EXCLUDED.status,
        home_team_id = EXCLUDED.home_team_id,
        away_team_id = EXCLUDED.away_team_id,
        home_team_name = EXCLUDED.home_team_name,
        away_team_name = EXCLUDED.away_team_name,
        home_score = EXCLUDED.home_score,
        away_score = EXCLUDED.away_score,
        metadata = EXCLUDED.metadata,
        updated_at = now()`,
      [
        game.mlb_game_pk,
        game.game_date,
        game.start_time,
        game.venue_name,
        game.status,
        game.home_team_id,
        game.away_team_id,
        game.home_team_name,
        game.away_team_name,
        game.home_score,
        game.away_score,
        JSON.stringify({ source: "dashboard_settle", fetched_at: new Date().toISOString() })
      ]
    );
  }

  const openBets = await db.query("SELECT * FROM actual_bets WHERE game_date = $1 AND status = 'open'", [
    gameDate
  ]);
  const gamesByPk = new Map(games.map((game) => [game.mlb_game_pk, game]));
  let settled = 0;
  for (const bet of openBets.rows) {
    const settlement = settleBet(bet, gamesByPk.get(Number(bet.mlb_game_pk)));
    if (!settlement) {
      continue;
    }
    const update = await db.query(
      `UPDATE actual_bets
       SET status = $2,
           result = $3,
           actual_home_score = $4,
           actual_away_score = $5,
           actual_total_runs = $6,
           profit_units = $7,
           profit_amount = $8,
           settled_at = now(),
           updated_at = now()
       WHERE id = $1 AND status = 'open'
       RETURNING id`,
      [
        bet.id,
        settlement.status,
        settlement.result,
        settlement.actual_home_score,
        settlement.actual_away_score,
        settlement.actual_total_runs,
        settlement.profit_units,
        settlement.profit_amount
      ]
    );
    if (update.rows[0]) {
      settled += 1;
      await insertActualBetEvent(String(bet.id), "settled", settlement);
    }
  }
  await db.query(
    `INSERT INTO automation_runs (source, task_id, status, request, result, finished_at)
     VALUES ('dashboard', 'settle_actual_bets', 'success', $1::jsonb, $2::jsonb, now())`,
    [
      JSON.stringify({ date: gameDate }),
      JSON.stringify({ games: games.length, open_bets: openBets.rows.length, settled })
    ]
  );
  revalidatePath("/");
  revalidatePath("/bets");
  redirect(`/bets?date=${gameDate}`);
}

export async function postCardToTelegramAction(formData: FormData) {
  const db = getPoolOrThrow();
  const cardId = optionalString(formData.get("card_id"));
  const returnTo = optionalString(formData.get("return_to"));
  const cardResult = cardId
    ? await db.query(
        "SELECT id, card_date, status, summary, card FROM recommendation_cards WHERE id = $1 LIMIT 1",
        [cardId]
      )
    : await db.query(
        "SELECT id, card_date, status, summary, card FROM recommendation_cards ORDER BY card_date DESC, as_of DESC LIMIT 1"
      );
  const row = cardResult.rows[0];
  if (!row) {
    throw new Error("No recommendation card is available to post.");
  }
  const cardDate = dateOnly(row.card_date);
  const targetPath = returnTo ?? `/cards/${cardDate}`;
  const card = isRecord(row.card)
    ? row.card
    : { card_date: cardDate, status: row.status, summary: row.summary, recommendations: [] };
  const requestPayload = { card_id: String(row.id), card_date: cardDate };

  const token = process.env.TELEGRAM_BOT_TOKEN;
  const chatId = process.env.TELEGRAM_CHAT_ID;
  if (!token || !chatId) {
    await db.query(
      `INSERT INTO automation_runs (source, task_id, status, request, result, error, finished_at)
       VALUES ('dashboard', 'post_daily_card', 'error', $1::jsonb, '{}'::jsonb, $2, now())`,
      [JSON.stringify(requestPayload), "Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID"]
    );
    revalidatePath("/");
    revalidatePath(targetPath);
    redirect(targetPath);
  }

  const text = formatCardForTelegram(card);
  try {
    const response = await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: chatId, text })
    });
    const payload = await response.json();
    if (!response.ok || !isRecord(payload) || payload.ok === false) {
      throw new Error(`Telegram send failed with HTTP ${response.status}`);
    }
    const result = isRecord(payload.result) ? payload.result : {};
    const messageId = result.message_id ? String(result.message_id) : null;
    await db.query(
      `INSERT INTO telegram_messages (
        chat_id, message_type, text, status, telegram_message_id, error
      )
      VALUES ($1, 'daily_card', $2, 'sent', $3, NULL)`,
      [chatId, text, messageId]
    );
    await db.query(
      `INSERT INTO automation_runs (source, task_id, status, request, result, finished_at)
       VALUES ('dashboard', 'post_daily_card', 'success', $1::jsonb, $2::jsonb, now())`,
      [JSON.stringify(requestPayload), JSON.stringify({ telegram_message_id: messageId })]
    );
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    await db.query(
      `INSERT INTO telegram_messages (
        chat_id, message_type, text, status, telegram_message_id, error
      )
      VALUES ($1, 'daily_card', $2, 'error', NULL, $3)`,
      [chatId, text, message]
    );
    await db.query(
      `INSERT INTO automation_runs (source, task_id, status, request, result, error, finished_at)
       VALUES ('dashboard', 'post_daily_card', 'error', $1::jsonb, '{}'::jsonb, $2, now())`,
      [JSON.stringify(requestPayload), message]
    );
  }

  revalidatePath("/");
  revalidatePath("/bets");
  revalidatePath(targetPath);
  redirect(targetPath);
}

async function insertActualBet(record: ActualBetRecord) {
  const db = getPoolOrThrow();
  const result = await db.query(
    `INSERT INTO actual_bets (
      dedupe_key, source_type, source_card_id, game_date, mlb_game_pk, commence_time,
      home_team, away_team, market, selection, display_line, side, book, book_key,
      entry_odds, entry_line, model_probability, implied_probability, fair_line,
      play_to_odds, ev_pct, threshold_pct, stake, stake_units, notes, metadata
    )
    VALUES (
      $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13,
      $14, $15, $16, $17, $18, $19, $20, $21, $22, $23, $24, $25,
      $26::jsonb
    )
    ON CONFLICT (dedupe_key) DO NOTHING
    RETURNING id`,
    [
      record.dedupe_key,
      record.source_type,
      record.source_card_id,
      record.game_date,
      record.mlb_game_pk,
      record.commence_time,
      record.home_team,
      record.away_team,
      record.market,
      record.selection,
      record.display_line,
      record.side,
      record.book,
      record.book_key,
      record.entry_odds,
      record.entry_line,
      record.model_probability,
      record.implied_probability,
      record.fair_line,
      record.play_to_odds,
      record.ev_pct,
      record.threshold_pct,
      record.stake,
      record.stake_units,
      record.notes,
      JSON.stringify(record.metadata)
    ]
  );
  const id = result.rows[0]?.id ? String(result.rows[0].id) : null;
  if (id) {
    await insertActualBetEvent(id, "created", {
      source_type: record.source_type,
      dedupe_key: record.dedupe_key
    });
  }
  return id;
}

async function insertActualBetEvent(id: string, eventType: string, payload: Record<string, unknown>) {
  const db = getPoolOrThrow();
  await db.query(
    "INSERT INTO actual_bet_events (actual_bet_id, event_type, payload) VALUES ($1, $2, $3::jsonb)",
    [id, eventType, JSON.stringify(payload)]
  );
}

async function fetchMlbSchedule(gameDate: string): Promise<MlbApiGame[]> {
  const url = `https://statsapi.mlb.com/api/v1/schedule?sportId=1&date=${encodeURIComponent(gameDate)}&hydrate=probablePitcher,team`;
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) {
    throw new Error(`MLB Stats API returned ${response.status} for ${gameDate}.`);
  }
  const payload = await response.json();
  const dates = Array.isArray(payload.dates) ? payload.dates : [];
  const games = dates.flatMap((dateRow: Record<string, unknown>) =>
    Array.isArray(dateRow.games) ? dateRow.games : []
  );
  return games.map((game: unknown) => parseMlbGame(game, gameDate)).filter(Boolean) as MlbApiGame[];
}

function parseMlbGame(value: unknown, fallbackDate: string): MlbApiGame | null {
  if (!isRecord(value)) {
    return null;
  }
  const teams = isRecord(value.teams) ? value.teams : {};
  const home = isRecord(teams.home) ? teams.home : {};
  const away = isRecord(teams.away) ? teams.away : {};
  const homeTeam = isRecord(home.team) ? home.team : {};
  const awayTeam = isRecord(away.team) ? away.team : {};
  const status = isRecord(value.status) ? value.status : {};
  const venue = isRecord(value.venue) ? value.venue : {};
  return {
    mlb_game_pk: Number(value.gamePk),
    game_date: optionalString(value.officialDate) ?? fallbackDate,
    start_time: optionalString(value.gameDate),
    venue_name: optionalString(venue.name),
    status: String(status.detailedState ?? status.abstractGameState ?? ""),
    home_team_id: optionalNumber(homeTeam.id),
    away_team_id: optionalNumber(awayTeam.id),
    home_team_name: String(homeTeam.name ?? ""),
    away_team_name: String(awayTeam.name ?? ""),
    home_score: optionalNumber(home.score),
    away_score: optionalNumber(away.score)
  };
}

function settleBet(bet: Record<string, unknown>, game: MlbApiGame | undefined) {
  if (!game) {
    return null;
  }
  const status = game.status.toLowerCase();
  if (isVoidStatus(status)) {
    return settlementPayload(bet, game, "void", "void");
  }
  if (!isFinalStatus(status) || game.home_score === null || game.away_score === null) {
    return null;
  }
  const market = String(bet.market ?? "").toLowerCase();
  let result = "void";
  if (market === "moneyline") {
    result = settleMoneyline(bet, game);
  } else if (market === "total") {
    result = settleTotal(bet, game.home_score + game.away_score);
  } else if (isRunlineMarket(market)) {
    result = settleRunline(bet, game);
  }
  return settlementPayload(bet, game, result === "void" ? "void" : "settled", result);
}

function settlementPayload(
  bet: Record<string, unknown>,
  game: MlbApiGame,
  status: string,
  result: string
) {
  const entryOdds = Number(bet.entry_odds);
  const stakeUnits = Number(bet.stake_units ?? DEFAULT_STAKE_UNITS);
  const stake = Number(bet.stake ?? DEFAULT_STAKE);
  const polymarket = polymarketMetadataFromRecord(bet.metadata);
  return {
    status,
    result,
    actual_home_score: game.home_score,
    actual_away_score: game.away_score,
    actual_total_runs:
      game.home_score === null || game.away_score === null ? null : game.home_score + game.away_score,
    profit_units: profitUnitsForBet(entryOdds, result, stakeUnits, stake, polymarket),
    profit_amount: profitAmountForBet(entryOdds, result, stake, polymarket)
  };
}

function settleMoneyline(bet: Record<string, unknown>, game: MlbApiGame) {
  const selection = normalizeTeam(String(bet.selection ?? bet.display_line ?? ""));
  if (selection === normalizeTeam(game.home_team_name)) {
    return Number(game.home_score) > Number(game.away_score) ? "win" : "loss";
  }
  if (selection === normalizeTeam(game.away_team_name)) {
    return Number(game.away_score) > Number(game.home_score) ? "win" : "loss";
  }
  return "void";
}

function settleTotal(bet: Record<string, unknown>, actualTotal: number) {
  const line = optionalNumber(bet.entry_line);
  if (line === null) {
    return "void";
  }
  const selection = String(bet.selection ?? bet.display_line ?? "").toLowerCase();
  if (selection.startsWith("over")) {
    if (actualTotal > line) return "win";
    if (actualTotal < line) return "loss";
    return "push";
  }
  if (selection.startsWith("under")) {
    if (actualTotal < line) return "win";
    if (actualTotal > line) return "loss";
    return "push";
  }
  return "void";
}

function settleRunline(bet: Record<string, unknown>, game: MlbApiGame) {
  const line = optionalNumber(bet.entry_line);
  if (line === null || Math.abs(line) !== 1.5) {
    return "void";
  }
  const selected = normalizeTeam(String(bet.selection ?? bet.display_line ?? ""));
  const rawSide = String(bet.side ?? "").toLowerCase();
  const side = rawSide === "home" || rawSide === "away"
    ? rawSide
    : selected === normalizeTeam(game.home_team_name)
      ? "home"
      : selected === normalizeTeam(game.away_team_name)
        ? "away"
        : null;
  if (side === null) {
    return "void";
  }
  const selectedScore = side === "home" ? Number(game.home_score) : Number(game.away_score);
  const opponentScore = side === "home" ? Number(game.away_score) : Number(game.home_score);
  const adjusted = selectedScore + line;
  if (adjusted > opponentScore) return "win";
  if (adjusted < opponentScore) return "loss";
  return "push";
}

function profitUnitsFor(americanOdds: number, result: string, stakeUnits: number) {
  if (result === "win") {
    return round(americanOdds > 0 ? (stakeUnits * americanOdds) / 100 : (stakeUnits * 100) / Math.abs(americanOdds), 4);
  }
  if (result === "loss") {
    return round(-stakeUnits, 4);
  }
  return 0;
}

function profitAmountFor(americanOdds: number, result: string, stake: number) {
  if (result === "win") {
    return round(americanOdds > 0 ? (stake * americanOdds) / 100 : (stake * 100) / Math.abs(americanOdds), 2);
  }
  if (result === "loss") {
    return round(-stake, 2);
  }
  return 0;
}

function profitUnitsForBet(
  americanOdds: number,
  result: string,
  stakeUnits: number,
  stake: number,
  polymarket: PolymarketMetadata
) {
  const amount = polymarketProfitAmount(polymarket, result);
  if (amount === null) {
    return profitUnitsFor(americanOdds, result, stakeUnits);
  }
  return stake > 0 ? round((amount / stake) * stakeUnits, 4) : 0;
}

function profitAmountForBet(
  americanOdds: number,
  result: string,
  stake: number,
  polymarket: PolymarketMetadata
) {
  return polymarketProfitAmount(polymarket, result) ?? profitAmountFor(americanOdds, result, stake);
}

function polymarketProfitAmount(polymarket: PolymarketMetadata, result: string) {
  if (polymarket.fill_price === null || polymarket.contracts === null) {
    return null;
  }
  if (result === "void") {
    return 0;
  }
  const settlement = result === "win" ? 1 : result === "loss" ? 0 : result === "push" ? 0.5 : null;
  if (settlement === null) {
    return null;
  }
  return round((settlement - polymarket.fill_price) * polymarket.contracts - (polymarket.fees ?? 0), 2);
}

function clvImpliedDeltaPct(entryOdds: number, closingOdds: number) {
  return round((impliedProbability(closingOdds) - impliedProbability(entryOdds)) * 100, 4);
}

function directionalLineClv(
  market: string,
  selection: string,
  entryLine: number | null,
  closingLine: number | null
) {
  if (entryLine === null || closingLine === null) {
    return null;
  }
  if (isRunlineMarket(market)) {
    return round(entryLine - closingLine, 4);
  }
  if (market !== "total") {
    return null;
  }
  const lowered = selection.toLowerCase();
  if (lowered.startsWith("over")) {
    return round(closingLine - entryLine, 4);
  }
  if (lowered.startsWith("under")) {
    return round(entryLine - closingLine, 4);
  }
  return null;
}

function impliedProbability(americanOdds: number) {
  if (americanOdds < 0) {
    const price = Math.abs(americanOdds);
    return price / (price + 100);
  }
  return 100 / (americanOdds + 100);
}

function americanFromProbability(probability: number) {
  const capped = Math.min(Math.max(probability, 0.0001), 0.9999);
  if (capped >= 0.5) {
    return Math.round((-100 * capped) / (1 - capped));
  }
  return Math.round((100 * (1 - capped)) / capped);
}

function actualBetDedupeKey(input: {
  gameDate: string;
  mlbGamePk: number;
  market: string;
  selection: string;
  entryLine: number | null;
  entryOdds: number;
  bookKey: string;
}) {
  return [
    input.gameDate,
    String(input.mlbGamePk),
    input.market,
    input.selection,
    input.entryLine === null ? "" : `${input.entryLine}`,
    String(input.entryOdds),
    input.bookKey
  ]
    .map((part) => part.trim().toLowerCase().replace(/\s+/g, " "))
    .join("|");
}

function polymarketMetadataFromForm(
  formData: FormData,
  fallback?: unknown
): PolymarketMetadata {
  const previous = polymarketMetadataFromRecord(fallback);
  const metadata = {
    market_slug: optionalString(formData.get("polymarket_market_slug")) ?? previous.market_slug,
    side_id: optionalString(formData.get("polymarket_side_id")) ?? previous.side_id,
    side_label: optionalString(formData.get("polymarket_side_label")) ?? previous.side_label,
    fill_price: optionalPrice(formData.get("polymarket_fill_price")) ?? previous.fill_price,
    contracts: optionalNumber(formData.get("polymarket_contracts")) ?? previous.contracts,
    fees: optionalNumber(formData.get("polymarket_fees")) ?? previous.fees,
    closing_price: optionalPrice(formData.get("polymarket_closing_price")) ?? previous.closing_price
  };
  return {
    ...metadata,
    hasValues: Object.values(metadata).some((value) => value !== null && value !== "")
  };
}

function polymarketMetadataFromRecord(value: unknown): PolymarketMetadata {
  const metadata = isRecord(value) ? value : {};
  const polymarket = isRecord(metadata.polymarket) ? metadata.polymarket : {};
  return {
    hasValues: Object.keys(polymarket).length > 0,
    market_slug: optionalString(polymarket.market_slug),
    side_id: optionalString(polymarket.side_id),
    side_label: optionalString(polymarket.side_label),
    fill_price: optionalPrice(polymarket.fill_price),
    contracts: optionalNumber(polymarket.contracts),
    fees: optionalNumber(polymarket.fees),
    closing_price: optionalPrice(polymarket.closing_price)
  };
}

function buildActualBetMetadata(
  base: unknown,
  polymarket: PolymarketMetadata
): Record<string, unknown> {
  const metadata = isRecord(base) ? { ...base } : {};
  if (polymarket.hasValues) {
    metadata.polymarket = {
      provider: "polymarket_us",
      market_slug: polymarket.market_slug,
      side_id: polymarket.side_id,
      side_label: polymarket.side_label,
      fill_price: polymarket.fill_price,
      contracts: polymarket.contracts,
      fees: polymarket.fees ?? 0,
      closing_price: polymarket.closing_price
    };
  }
  return metadata;
}

function stakeFromForm(formData: FormData, polymarket: PolymarketMetadata) {
  if (polymarket.fill_price !== null && polymarket.contracts !== null) {
    return round(polymarket.fill_price * polymarket.contracts + (polymarket.fees ?? 0), 2);
  }
  return optionalNumber(formData.get("stake")) ?? DEFAULT_STAKE;
}

function displayLine(market: string, selection: string, entryLine: number | null) {
  if (market === "moneyline") {
    return `${selection} ML`;
  }
  if (market === "total" && entryLine !== null) {
    return `${selection} ${formatLine(entryLine)} runs`;
  }
  if (isRunlineMarket(market) && entryLine !== null) {
    return `${selection} ${entryLine > 0 ? "+" : ""}${formatLine(entryLine)}`;
  }
  return selection;
}

function isRunlineMarket(market: string) {
  return ["runline", "run_line", "spread", "spreads"].includes(market.toLowerCase());
}

function formatLine(value: number) {
  return Number.isInteger(value) ? value.toFixed(0) : String(value);
}

function formatCardForTelegram(card: Record<string, unknown>) {
  const lines = [
    "MLB Betting Bot",
    `Date: ${String(card.card_date ?? "unknown")}`,
    `Status: ${String(card.status ?? "unknown")}`,
    String(card.summary ?? "")
  ];
  const runlineModel = isRecord(card.runline_model) ? card.runline_model : null;
  if (runlineModel) {
    const modelStatus = String(runlineModel.status ?? "unavailable");
    const projectedGames = typeof runlineModel.projected_games === "number" ? runlineModel.projected_games : 0;
    if (modelStatus !== "unavailable" || projectedGames > 0) {
      lines.push(`Run-line model: ${modelStatus} · ${projectedGames} projected · shadow`);
    }
  }
  const paperTracking = isRecord(card.paper_tracking) ? card.paper_tracking : null;
  if (paperTracking && typeof paperTracking.eligible_recommendations === "number") {
    const inserted = typeof paperTracking.inserted === "number" ? `${paperTracking.inserted} new tracked` : "preview/no writes";
    const unitText =
      typeof paperTracking.stake_units === "number" ? ` · ${paperTracking.stake_units.toString()}u each` : "";
    lines.push(`Paper tracking: ${paperTracking.eligible_recommendations} eligible · ${inserted}${unitText}`);
  }
  const runlineShadow = isRecord(card.runline_shadow) ? card.runline_shadow : null;
  if (runlineShadow && typeof runlineShadow.candidates === "number" && runlineShadow.candidates > 0) {
    lines.push(`Run line: SHADOW · ${runlineShadow.candidates} watchlist candidate(s) · 0u · no wager placement`);
  }
  const recommendations = Array.isArray(card.recommendations) ? card.recommendations : [];
  if (!recommendations.length) {
    lines.push("", "No recommended wagers. This is recommendation-only mode.");
    return lines.join("\n");
  }
  lines.push("", "Recommendations:");
  for (const item of recommendations.slice(0, 10)) {
    if (!isRecord(item)) {
      continue;
    }
    const matchup = formatTelegramMatchup(item);
    const line = String(item.display_line ?? item.selection ?? "Recommendation");
    const price = typeof item.odds === "number" ? formatAmericanOdds(item.odds) : "-";
    const ev = typeof item.ev_pct === "number" ? `${item.ev_pct.toFixed(2)}%` : "-";
    const book = String(item.book ?? "-");
    const playTo = typeof item.play_to_odds === "number" ? formatAmericanOdds(item.play_to_odds) : "-";
    const stake = typeof item.stake === "number" ? `$${item.stake.toFixed(2)}` : "paper";
    const status = String(item.adjusted_selection_status ?? item.selection_status ?? "candidate").toUpperCase();
    lines.push(
      matchup
        ? `- [${status}] ${matchup}: ${line} at ${price} (${book}) | EV ${ev} | play to ${playTo} | stake ${stake}`
        : `- [${status}] ${line} at ${price} (${book}) | EV ${ev} | play to ${playTo} | stake ${stake}`
    );
    const probability = formatTelegramProbabilityContext(item);
    if (probability) lines.push(`  ${probability}`);
    if (item.shadow_mode) lines.push("  Mode: SHADOW ONLY · zero stake · promotion required");
    const polymarket = isRecord(item.polymarket_reference) ? item.polymarket_reference : null;
    if (polymarket) {
      const pmPrice = typeof polymarket.price === "number" ? `${(polymarket.price * 100).toFixed(1)}c` : "-";
      const pmOdds = typeof polymarket.american_odds === "number" ? formatAmericanOdds(polymarket.american_odds) : "-";
      const pmEdge = typeof polymarket.edge_pct === "number" ? formatSignedPercent(polymarket.edge_pct) : "-";
      const pmRoi =
        typeof polymarket.roi_on_cost_pct === "number" ? formatSignedPercent(polymarket.roi_on_cost_pct) : "-";
      lines.push(`  Polymarket: ${pmPrice} (${pmOdds}) | edge ${pmEdge} | cost ROI ${pmRoi}`);
    }
  }
  return lines.join("\n");
}

function formatAmericanOdds(value: number) {
  return value > 0 ? `+${value}` : value.toString();
}

function formatTelegramProbabilityContext(item: Record<string, unknown>) {
  const values = [
    ["decision", item.decision_probability],
    ["base", item.base_model_probability],
    ["calibrated", item.calibrated_model_probability],
    ["LOO market", item.market_consensus_probability]
  ] as const;
  const parts: string[] = [];
  for (const [label, value] of values) {
    if (typeof value === "number") parts.push(`${label} ${(value * 100).toFixed(1)}%`);
  }
  return parts.length ? `Probability: ${parts.join(" · ")}` : null;
}

function formatSignedPercent(value: number) {
  const prefix = value > 0 ? "+" : "";
  return `${prefix}${value.toFixed(2)}%`;
}

function formatTelegramMatchup(recommendation: Record<string, unknown>) {
  const awayTeam = typeof recommendation.away_team === "string" ? recommendation.away_team.trim() : "";
  const homeTeam = typeof recommendation.home_team === "string" ? recommendation.home_team.trim() : "";
  if (awayTeam && homeTeam) {
    return `${awayTeam} at ${homeTeam}`;
  }
  return awayTeam || homeTeam;
}

function sideFromSelection(market: string, selection: string, homeTeam: string, awayTeam: string) {
  if (market === "total") {
    const lowered = selection.toLowerCase();
    if (lowered.startsWith("over")) return "over";
    if (lowered.startsWith("under")) return "under";
  }
  if (market === "moneyline") {
    const normalized = normalizeTeam(selection);
    if (normalized === normalizeTeam(homeTeam)) return "home";
    if (normalized === normalizeTeam(awayTeam)) return "away";
  }
  return null;
}

function isFinalStatus(status: string) {
  return status.includes("final") || status === "game over" || status === "completed early";
}

function isVoidStatus(status: string) {
  return status.includes("postponed") || status.includes("canceled") || status.includes("cancelled");
}

function normalizeTeam(value: string) {
  return value.toLowerCase().replace(/\bml\b/g, "").replace(/[^a-z0-9]/g, "");
}

function getPoolOrThrow() {
  const db = getPool();
  if (!db) {
    throw new Error("DATABASE_URL is required for dashboard actions.");
  }
  return db;
}

function requiredString(formData: FormData, key: string) {
  const value = optionalString(formData.get(key));
  if (!value) {
    throw new Error(`${key} is required.`);
  }
  return value;
}

function requiredInt(formData: FormData, key: string) {
  const value = optionalNumber(formData.get(key));
  if (value === null) {
    throw new Error(`${key} is required.`);
  }
  return Math.trunc(value);
}

function optionalInt(value: unknown): number | null {
  const parsed = optionalNumber(value);
  return parsed === null ? null : Math.trunc(parsed);
}

function requiredNumberValue(value: unknown, label: string) {
  const parsed = optionalNumber(value);
  if (parsed === null) {
    throw new Error(`${label} is required.`);
  }
  return Math.trunc(parsed);
}

function optionalNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function optionalPrice(value: unknown): number | null {
  const parsed = optionalNumber(value);
  if (parsed === null) {
    return null;
  }
  const normalized = parsed > 1 ? parsed / 100 : parsed;
  return Math.min(Math.max(normalized, 0), 1);
}

function optionalString(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  const trimmed = String(value).trim();
  return trimmed ? trimmed : null;
}

function dateString(value: unknown): string | null {
  if (!value) {
    return null;
  }
  if (value instanceof Date) {
    return value.toISOString();
  }
  return String(value);
}

function dateOnly(value: unknown): string {
  if (value instanceof Date) {
    return value.toISOString().slice(0, 10);
  }
  return String(value).slice(0, 10);
}

function round(value: number, digits: number) {
  const multiplier = 10 ** digits;
  return Math.round(value * multiplier) / multiplier;
}

function getRepoRoot() {
  const candidates = [
    process.cwd(),
    path.resolve(process.cwd(), "../.."),
    path.resolve(process.cwd(), "../../.."),
  ];
  const repoRoot = candidates.find((candidate) => existsSync(path.join(candidate, "pyproject.toml")));
  if (!repoRoot) {
    throw new Error("Unable to locate repo root for daily pick generation.");
  }
  return repoRoot;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
