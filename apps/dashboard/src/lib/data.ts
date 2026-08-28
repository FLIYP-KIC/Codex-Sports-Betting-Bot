import { loadEnvConfig } from "@next/env";
import { existsSync } from "fs";
import path from "path";
import { Pool } from "pg";

const cwd = process.cwd();
const repoRoot = [cwd, path.resolve(cwd, "../..")].find((candidate) =>
  existsSync(path.join(candidate, "pyproject.toml"))
) ?? path.resolve(cwd, "../..");
loadEnvConfig(repoRoot, true, undefined, true);

export const WINDOW_OPTIONS = [
  { key: "3d", label: "3 day", days: 3 },
  { key: "7d", label: "Week", days: 7 },
  { key: "30d", label: "Month", days: 30 },
  { key: "all", label: "All", days: null }
] as const;

export type WindowKey = (typeof WINDOW_OPTIONS)[number]["key"];

export type DashboardData = {
  connectionStatus: "connected" | "missing_env" | "error";
  error?: string;
  window: WindowKey;
  latestCard: CardRow | null;
  latestCardPosting: CardPostingRow | null;
  counts: {
    games: number;
    predictions: number;
    paperBets: number;
    actualBets: number;
    modelRuns: number;
    automationRuns: number;
    telegramMessages: number;
    scrapeRuns: number;
    polymarketMarkets: number;
    oddsSnapshots: number;
    weatherSnapshots: number;
    gameContextSnapshots: number;
    sourceHealthRuns: number;
    evPolicies: number;
  };
  evPolicy: EvPolicyRow | null;
  dataHealth: DataHealthRow[];
  providerQuota: ProviderQuotaRow[];
  actual: {
    summary: ActualSummary;
    today: ActualBetRow[];
    open: ActualBetRow[];
    recent: ActualBetRow[];
  };
  modelRuns: Array<Record<string, unknown>>;
  latestBacktestRun: Record<string, unknown> | null;
  paperBets: {
    summary: Record<string, number>;
    recent: Array<Record<string, unknown>>;
  };
  automationRuns: Array<Record<string, unknown>>;
  telegramMessages: Array<Record<string, unknown>>;
  polymarket: PolymarketCoverage;
  closingLineCoverage: ClosingLineCoverage;
  runlinePromotion: RunlinePromotionGate;
};

export type EvPolicyRow = {
  policy_version: string;
  thresholds: Record<string, unknown>;
  metrics: Record<string, unknown>;
  active: boolean;
  created_at: string;
};

export type DataHealthRow = {
  source: string;
  category: string;
  status: string;
  freshness_minutes: number | null;
  metrics: Record<string, unknown>;
  error: string | null;
  checked_at: string;
};

export type ProviderQuotaRow = {
  provider: string;
  quotaType: "credits" | "objects";
  billingPeriod: string;
  used: number;
  remaining: number;
  limit: number;
  reserve: number;
  lastCost: number | null;
  lastStatus: string;
  circuitState: "open" | "closed" | "not_applicable";
  circuitReason: string | null;
  lastRequestedAt: string | null;
};

export type PerformanceData = {
  connectionStatus: DashboardData["connectionStatus"];
  error?: string;
  window: WindowKey;
  startingBankroll: number;
  summary: ActualSummary & {
    avgOdds: number;
    avgClvPct: number;
    totalWagers: number;
    maxDrawdownAmount: number;
    maxDrawdownPct: number;
    bestDayUnits: number;
    worstDayUnits: number;
  };
  points: PerformancePoint[];
  bySport: PerformanceBreakdown[];
  byMarket: PerformanceBreakdown[];
  byBook: PerformanceBreakdown[];
  results: Array<{ result: string; count: number }>;
};

export type PerformancePoint = {
  date: string;
  dailyUnits: number;
  netUnits: number;
  bankroll: number;
  roiPct: number;
  drawdownPct: number;
  clvPct: number | null;
  wagers: number;
};

export type PerformanceBreakdown = {
  label: string;
  wagers: number;
  wins: number;
  losses: number;
  pushes: number;
  units: number;
  stakeUnits: number;
  roiPct: number;
  clvPct: number | null;
};

export type SlatePerformanceData = {
  connectionStatus: DashboardData["connectionStatus"];
  error?: string;
  window: WindowKey;
  summary: SlatePerformanceSummary;
  segments: {
    selectedState: SlatePerformanceSegment[];
    market: SlatePerformanceSegment[];
    selectionStatus: SlatePerformanceSegment[];
    evBucket: SlatePerformanceSegment[];
    disagreementBucket: SlatePerformanceSegment[];
    reviewFlag: SlatePerformanceSegment[];
  };
  recommendations: string[];
  recent: SlatePerformanceCandidate[];
};

export type SlatePerformanceSummary = SlatePerformanceMetrics & {
  totalEvaluated: number;
  selected: number;
  capSkipped: number;
};

export type SlatePerformanceSegment = SlatePerformanceMetrics & {
  segment: string;
};

export type SlatePerformanceMetrics = {
  candidates: number;
  settled: number;
  wins: number;
  losses: number;
  pushes: number;
  open: number;
  netUnits: number;
  roiPct: number;
  hitRate: number;
  maxDrawdownUnits: number;
};

export type SlatePerformanceCandidate = {
  cardDate: string;
  mlbGamePk: number;
  awayTeam: string;
  homeTeam: string;
  market: string;
  selection: string;
  displayLine: string;
  book: string | null;
  odds: number | null;
  line: number | null;
  evPct: number | null;
  marketDisagreementPp: number | null;
  selectionStatus: string;
  adjustedSelectionStatus: string;
  selectedState: "selected" | "cap_skipped" | "not_selected";
  reviewFlags: string[];
  result: string;
  profitUnits: number;
};

export type ActualSummary = {
  today: number;
  open: number;
  settled: number;
  wins: number;
  losses: number;
  pushes: number;
  voids: number;
  pendingClosingLines: number;
  netUnits: number;
  stakedUnits: number;
  roiPct: number;
  hitRate: number;
  netAmount: number;
  stakedAmount: number;
};

export type ActualBetRow = {
  id: string;
  game_date: string;
  mlb_game_pk: number;
  commence_time: string | null;
  away_team: string;
  home_team: string;
  market: string;
  selection: string;
  display_line: string;
  side: string | null;
  book: string | null;
  book_key: string | null;
  entry_odds: number;
  entry_line: number | null;
  stake: number;
  stake_units: number;
  closing_odds: number | null;
  closing_line: number | null;
  closing_book: string | null;
  closed_at: string | null;
  clv_implied_delta_pct: number | null;
  line_clv: number | null;
  status: string;
  result: string | null;
  actual_home_score: number | null;
  actual_away_score: number | null;
  actual_total_runs: number | null;
  profit_units: number;
  profit_amount: number;
  source_type: string;
  source_card_id: string | null;
  notes: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  settled_at: string | null;
};

export type CardRow = {
  id: string;
  card_date: string;
  as_of: string;
  status: string;
  summary: string;
  card: {
    card_date?: string;
    status?: string;
    summary?: string;
    recommendations?: Array<Record<string, unknown>>;
    evaluated_recommendations?: Array<Record<string, unknown>>;
    predictions?: Array<Record<string, unknown>>;
    selection_policy?: Record<string, unknown> | null;
    tightening?: Record<string, unknown>;
  };
  created_at?: string;
};

export type CardPostingRow = {
  id: number;
  status: string;
  telegram_message_id: string | null;
  error: string | null;
  sent_at: string;
  card_date: string | null;
};

export type PolymarketCoverage = {
  markets: number;
  sides: number;
  matched: number;
  review: number;
  unmatched: number;
  pricedSides: number;
  lastRefresh: string | null;
  links: PolymarketLinkRow[];
};

export type ClosingLineCoverage = {
  paperTotal: number;
  paperWithClosing: number;
  actualTotal: number;
  actualWithClosing: number;
};

export type RunlinePromotionCheck = {
  key: "slates" | "candidates" | "closing" | "identity" | "quota" | "calibration" | "clv";
  label: string;
  passed: boolean;
  current: string;
  required: string;
  detail: string;
};

export type RunlinePromotionGate = {
  evaluatedAt: string | null;
  mode: "shadow_watchlist";
  overallPassed: boolean;
  completedShadowSlates: number;
  pricedCandidates: number;
  exactClosingCandidates: number;
  exactClosingCoveragePct: number | null;
  identityMappingFailures: number;
  ambiguousMappingFailures: number;
  doubleheaderMappingFailures: number;
  quotaOverruns: number;
  calibrationStable: boolean;
  calibrationEvidenceSamples: number;
  calibrationEvidenceAt: string | null;
  calibrationEcePp: number | null;
  calibrationMaxClassGapPp: number | null;
  noVigClvSamples: number;
  meanSelectedTeamNoVigClvPp: number | null;
  checks: RunlinePromotionCheck[];
};

export type PolymarketLinkRow = {
  market_id: string;
  side_id: string;
  market_slug: string;
  game_date: string;
  mlb_game_pk: number | null;
  market_type: string;
  selection: string | null;
  side_label: string | null;
  line: number | null;
  match_status: string;
  confidence: number;
  match_reason: string | null;
  question: string;
  event_title: string;
  price: number | null;
  american_odds: number | null;
  fetched_at: string | null;
};

export type GameRow = {
  mlb_game_pk: number;
  game_date: string;
  start_time: string | null;
  away_team_name: string;
  home_team_name: string;
  status: string;
  away_score: number | null;
  home_score: number | null;
};

let pool: Pool | null = null;

export function getPool() {
  if (!process.env.DATABASE_URL) {
    return null;
  }
  if (!pool) {
    pool = new Pool({
      connectionString: process.env.DATABASE_URL,
      connectionTimeoutMillis: 3000,
      query_timeout: 5000,
      statement_timeout: 5000
    });
  }
  return pool;
}

export function normalizeWindow(value: string | string[] | undefined): WindowKey {
  const key = Array.isArray(value) ? value[0] : value;
  return WINDOW_OPTIONS.some((option) => option.key === key) ? (key as WindowKey) : "3d";
}

export async function getDashboardData(windowKey: WindowKey = "3d"): Promise<DashboardData> {
  const db = getPool();
  if (!db) {
    return emptyData("missing_env", windowKey);
  }

  try {
    const windowFilter = buildWindowFilter(windowKey);
    const actualSummarySql = `
      SELECT
        count(*) FILTER (WHERE game_date = (timezone('America/Puerto_Rico', now()))::date)::int AS today,
        count(*) FILTER (WHERE status = 'open')::int AS open,
        count(*) FILTER (WHERE status = 'settled')::int AS settled,
        count(*) FILTER (WHERE result = 'win')::int AS wins,
        count(*) FILTER (WHERE result = 'loss')::int AS losses,
        count(*) FILTER (WHERE result = 'push')::int AS pushes,
        count(*) FILTER (WHERE result = 'void')::int AS voids,
        count(*) FILTER (
          WHERE closing_odds IS NULL
             OR (
               lower(market) IN ('total', 'totals', 'runline', 'run_line', 'spread', 'spreads')
               AND closing_line IS NULL
             )
        )::int AS pending_closing_lines,
        COALESCE(sum(profit_units) FILTER (WHERE result IN ('win', 'loss', 'push')), 0)::float AS net_units,
        COALESCE(sum(stake_units) FILTER (WHERE result IN ('win', 'loss', 'push')), 0)::float AS staked_units,
        COALESCE(sum(profit_amount) FILTER (WHERE result IN ('win', 'loss', 'push')), 0)::float AS net_amount,
        COALESCE(sum(stake) FILTER (WHERE result IN ('win', 'loss', 'push')), 0)::float AS staked_amount
      FROM actual_bets
      ${windowFilter.whereSql}
    `;

    const [
      cardResult,
      latestCardPosting,
      countResult,
      actualSummary,
      todayActualBets,
      openActualBets,
      recentActualBets,
      modelRuns,
      latestBacktestRun,
      paperBetSummary,
      recentPaperBets,
      automationRuns,
      telegramMessages,
      polymarketCoverage,
      evPolicy,
      dataHealth,
      providerQuota,
      closingLineCoverage,
      runlinePromotion
    ] = await Promise.all([
      db.query(
        "SELECT id, card_date, as_of, status, summary, card, created_at FROM recommendation_cards ORDER BY card_date DESC, as_of DESC LIMIT 1"
      ),
      db.query(`
        WITH latest_card AS (
          SELECT card_date
          FROM recommendation_cards
          ORDER BY card_date DESC, as_of DESC
          LIMIT 1
        )
        SELECT tm.id, tm.status, tm.telegram_message_id, tm.error, tm.sent_at,
               latest_card.card_date
        FROM telegram_messages tm
        CROSS JOIN latest_card
        WHERE tm.message_type = 'daily_card'
          AND tm.text LIKE '%' || latest_card.card_date::text || '%'
        ORDER BY tm.sent_at DESC
        LIMIT 1
      `),
      db.query(`
        SELECT
          (SELECT count(*)::int FROM games) AS games,
          (SELECT count(*)::int FROM predictions) AS predictions,
          (SELECT count(*)::int FROM paper_bets) AS paper_bets,
          (SELECT count(*)::int FROM actual_bets) AS actual_bets,
          (SELECT count(*)::int FROM model_runs) AS model_runs,
          (SELECT count(*)::int FROM automation_runs) AS automation_runs,
          (SELECT count(*)::int FROM telegram_messages) AS telegram_messages,
          (SELECT count(*)::int FROM scrape_runs) AS scrape_runs,
          (SELECT count(*)::int FROM polymarket_markets) AS polymarket_markets,
          (SELECT count(*)::int FROM odds_snapshots) AS odds_snapshots,
          (SELECT count(*)::int FROM weather_snapshots) AS weather_snapshots,
          (SELECT count(*)::int FROM game_context_snapshots) AS game_context_snapshots,
          (SELECT count(*)::int FROM source_health_runs) AS source_health_runs,
          (SELECT count(*)::int FROM ev_policy_runs) AS ev_policies
      `),
      db.query(actualSummarySql, windowFilter.params),
      db.query(
        `${ACTUAL_BET_SELECT}
         WHERE game_date = (timezone('America/Puerto_Rico', now()))::date
         ORDER BY created_at DESC
         LIMIT 8`
      ),
      db.query(
        `${ACTUAL_BET_SELECT}
         WHERE status = 'open'
         ORDER BY game_date ASC, commence_time NULLS LAST, created_at DESC
         LIMIT 8`
      ),
      db.query(
        `${ACTUAL_BET_SELECT}
         ${windowFilter.whereSql}
         ORDER BY game_date DESC, created_at DESC
         LIMIT 10`,
        windowFilter.params
      ),
      db.query(
        "SELECT model_name, model_version, target, metrics, created_at FROM model_runs ORDER BY created_at DESC LIMIT 5"
      ),
      db.query(
        "SELECT name, config, metrics, status, finished_at FROM backtest_runs ORDER BY started_at DESC LIMIT 1"
      ),
      db.query(`
        SELECT
          count(*) FILTER (WHERE status = 'open')::int AS open,
          count(*) FILTER (WHERE status = 'settled')::int AS settled,
          count(*) FILTER (WHERE result = 'win')::int AS wins,
          count(*) FILTER (WHERE result = 'loss')::int AS losses,
          count(*) FILTER (WHERE result = 'push')::int AS pushes,
          count(*) FILTER (WHERE result = 'void')::int AS voids,
          COALESCE(sum(profit_units) FILTER (WHERE status = 'settled'), 0)::float AS net_units,
          COALESCE(sum(stake_units) FILTER (WHERE status = 'settled'), 0)::float AS staked_units
        FROM paper_bets
      `),
      db.query(`
        SELECT game_date, market, display_line, away_team, home_team, book, odds,
               status, result, profit_units, ev_pct, created_at, settled_at
        FROM paper_bets
        ORDER BY created_at DESC
        LIMIT 8
      `),
      db.query(
        "SELECT task_id, status, started_at, finished_at, error FROM automation_runs ORDER BY started_at DESC LIMIT 8"
      ),
      db.query(
        "SELECT message_type, status, sent_at, error FROM telegram_messages ORDER BY sent_at DESC LIMIT 8"
      ),
      db.query(POLYMARKET_COVERAGE_SQL),
      db.query(`
        SELECT policy_version, thresholds, metrics, active, created_at
        FROM ev_policy_runs
        WHERE active
        ORDER BY created_at DESC
        LIMIT 1
      `),
      db.query(`
        SELECT DISTINCT ON (source, category)
               source, category, status, freshness_minutes, metrics, error, checked_at
        FROM source_health_runs
        ORDER BY source, category, checked_at DESC
      `),
      db.query(`
        WITH latest_credit AS (
          SELECT DISTINCT ON (provider)
                 provider,
                 billing_period,
                 COALESCE(reported_used, 0)::float AS used,
                 COALESCE(reported_remaining, GREATEST(monthly_limit - COALESCE(reported_used, 0), 0))::float AS remaining,
                 monthly_limit::float AS quota_limit,
                 protected_reserve::float AS reserve,
                 reported_last::float AS last_cost,
                 status AS last_status,
                 requested_at AS last_requested_at
          FROM provider_credit_events
          WHERE billing_period = date_trunc('month', now())::date
          ORDER BY provider, requested_at DESC
        ),
        credit_rows AS (
          SELECT lc.provider,
                 'credits'::text AS quota_type,
                 lc.billing_period,
                 lc.used,
                 lc.remaining,
                 lc.quota_limit,
                 lc.reserve,
                 lc.last_cost,
                 lc.last_status,
                 COALESCE(pc.state, 'closed') AS circuit_state,
                 pc.reason_code AS circuit_reason,
                 lc.last_requested_at
          FROM latest_credit lc
          LEFT JOIN provider_credit_circuits pc
            ON pc.provider = lc.provider
           AND pc.billing_period = lc.billing_period
        ),
        object_rows AS (
          SELECT provider,
                 'objects'::text AS quota_type,
                 billing_period,
                 COALESCE(sum(CASE
                   WHEN status = 'success' THEN COALESCE(actual_objects, expected_objects)
                   WHEN status = 'planned' THEN expected_objects
                   ELSE 0
                 END), 0)::float AS used,
                 GREATEST(max(monthly_object_limit) - COALESCE(sum(CASE
                   WHEN status = 'success' THEN COALESCE(actual_objects, expected_objects)
                   WHEN status = 'planned' THEN expected_objects
                   ELSE 0
                 END), 0), 0)::float AS remaining,
                 max(monthly_object_limit)::float AS quota_limit,
                 0::float AS reserve,
                 (array_agg(COALESCE(actual_objects, expected_objects)::float ORDER BY requested_at DESC))[1] AS last_cost,
                 (array_agg(status ORDER BY requested_at DESC))[1] AS last_status,
                 'not_applicable'::text AS circuit_state,
                 NULL::text AS circuit_reason,
                 max(requested_at) AS last_requested_at
          FROM provider_object_usage
          WHERE billing_period = date_trunc('month', now())::date
          GROUP BY provider, billing_period
        )
        SELECT * FROM credit_rows
        UNION ALL
        SELECT * FROM object_rows
        ORDER BY provider
      `),
      db.query(`
        SELECT
          (SELECT count(*)::int FROM paper_bets) AS paper_total,
          (SELECT count(*)::int
             FROM paper_bets
            WHERE closing_odds IS NOT NULL
              AND (
                lower(market) NOT IN ('total', 'totals', 'runline', 'run_line', 'spread', 'spreads')
                OR closing_line IS NOT NULL
              )) AS paper_with_closing,
          (SELECT count(*)::int FROM actual_bets) AS actual_total,
          (SELECT count(*)::int
             FROM actual_bets
            WHERE closing_odds IS NOT NULL
              AND (
                lower(market) NOT IN ('total', 'totals', 'runline', 'run_line', 'spread', 'spreads')
                OR closing_line IS NOT NULL
              )) AS actual_with_closing
      `),
      db.query(RUNLINE_PROMOTION_SQL)
    ]);

    const counts = countResult.rows[0] ?? {};
    return {
      connectionStatus: "connected",
      window: windowKey,
      latestCard: cardResult.rows[0] ? toCardRow(cardResult.rows[0]) : null,
      latestCardPosting: latestCardPosting.rows[0] ? toCardPostingRow(latestCardPosting.rows[0]) : null,
      counts: {
        games: counts.games ?? 0,
        predictions: counts.predictions ?? 0,
        paperBets: counts.paper_bets ?? 0,
        actualBets: counts.actual_bets ?? 0,
        modelRuns: counts.model_runs ?? 0,
        automationRuns: counts.automation_runs ?? 0,
        telegramMessages: counts.telegram_messages ?? 0,
        scrapeRuns: counts.scrape_runs ?? 0,
        polymarketMarkets: counts.polymarket_markets ?? 0,
        oddsSnapshots: counts.odds_snapshots ?? 0,
        weatherSnapshots: counts.weather_snapshots ?? 0,
        gameContextSnapshots: counts.game_context_snapshots ?? 0,
        sourceHealthRuns: counts.source_health_runs ?? 0,
        evPolicies: counts.ev_policies ?? 0
      },
      evPolicy: evPolicy.rows[0] ? toEvPolicyRow(evPolicy.rows[0]) : null,
      dataHealth: dataHealth.rows.map(toDataHealthRow),
      providerQuota: providerQuota.rows.map(toProviderQuotaRow),
      actual: {
        summary: buildActualSummary(actualSummary.rows[0] ?? {}),
        today: todayActualBets.rows.map(toActualBetRow),
        open: openActualBets.rows.map(toActualBetRow),
        recent: recentActualBets.rows.map(toActualBetRow)
      },
      modelRuns: modelRuns.rows,
      latestBacktestRun: latestBacktestRun.rows[0] ?? null,
      paperBets: buildPaperBetData(paperBetSummary.rows[0] ?? {}, recentPaperBets.rows),
      automationRuns: automationRuns.rows,
      telegramMessages: telegramMessages.rows,
      polymarket: buildPolymarketCoverage(polymarketCoverage.rows),
      closingLineCoverage: toClosingLineCoverage(closingLineCoverage.rows[0] ?? {}),
      runlinePromotion: toRunlinePromotionGate(runlinePromotion.rows[0] ?? {})
    };
  } catch (error) {
    return emptyData("error", windowKey, formatDatabaseError(error));
  }
}

export async function getActualBets(filters: {
  window?: WindowKey;
  status?: string;
  market?: string;
  source?: string;
  gameDate?: string;
} = {}): Promise<{ connectionStatus: DashboardData["connectionStatus"]; error?: string; bets: ActualBetRow[] }> {
  const db = getPool();
  if (!db) {
    return { connectionStatus: "missing_env", bets: [] };
  }
  const params: unknown[] = [];
  const clauses: string[] = [];
  if (filters.window && filters.window !== "all") {
    const option = WINDOW_OPTIONS.find((item) => item.key === filters.window);
    if (option?.days) {
      params.push(option.days - 1);
      clauses.push(`game_date >= ((timezone('America/Puerto_Rico', now()))::date - $${params.length}::int)`);
    }
  }
  if (filters.status && filters.status !== "all") {
    params.push(filters.status);
    clauses.push(`status = $${params.length}`);
  }
  if (filters.market && filters.market !== "all") {
    params.push(filters.market);
    clauses.push(`market = $${params.length}`);
  }
  if (filters.source && filters.source !== "all") {
    params.push(filters.source);
    clauses.push(`source_type = $${params.length}`);
  }
  if (filters.gameDate) {
    params.push(filters.gameDate);
    clauses.push(`game_date = $${params.length}`);
  }
  const whereSql = clauses.length ? `WHERE ${clauses.join(" AND ")}` : "";
  try {
    const result = await db.query(
      `${ACTUAL_BET_SELECT}
       ${whereSql}
       ORDER BY game_date DESC, commence_time NULLS LAST, created_at DESC
       LIMIT 250`,
      params
    );
    return { connectionStatus: "connected", bets: result.rows.map(toActualBetRow) };
  } catch (error) {
    return { connectionStatus: "error", error: formatDatabaseError(error), bets: [] };
  }
}

export async function getPerformanceData(windowKey: WindowKey = "30d"): Promise<PerformanceData> {
  const db = getPool();
  const startingBankroll = startingBankrollFromEnv();
  if (!db) {
    return emptyPerformanceData("missing_env", windowKey, startingBankroll);
  }
  try {
    const windowFilter = buildWindowFilter(windowKey);
    const result = await db.query(
      `${ACTUAL_BET_SELECT}
       ${windowFilter.whereSql}
       ORDER BY game_date ASC, settled_at ASC NULLS LAST, created_at ASC
       LIMIT 2000`,
      windowFilter.params
    );
    return buildPerformanceData(
      windowKey,
      startingBankroll,
      result.rows.map(toActualBetRow)
    );
  } catch (error) {
    return emptyPerformanceData("error", windowKey, startingBankroll, formatDatabaseError(error));
  }
}

export async function getSlatePerformanceData(windowKey: WindowKey = "30d"): Promise<SlatePerformanceData> {
  const db = getPool();
  if (!db) {
    return emptySlatePerformanceData("missing_env", windowKey);
  }
  try {
    const cardWindow = buildDateWindowFilter(windowKey, "card_date");
    const gameWindow = buildDateWindowFilter(windowKey, "game_date");
    const [cards, games] = await Promise.all([
      db.query(
        `SELECT id, card_date, as_of, status, summary, card, created_at
         FROM recommendation_cards
         ${cardWindow.whereSql}
         ORDER BY card_date ASC, as_of ASC
         LIMIT 500`,
        cardWindow.params
      ),
      db.query(
        `SELECT mlb_game_pk, game_date, start_time, away_team_name, home_team_name,
                status, away_score, home_score
         FROM games
         ${gameWindow.whereSql}
         ORDER BY game_date ASC, mlb_game_pk ASC
         LIMIT 5000`,
        gameWindow.params
      )
    ]);
    return buildSlatePerformanceData(
      windowKey,
      cards.rows.map(toCardRow),
      games.rows.map(toGameRow)
    );
  } catch (error) {
    return emptySlatePerformanceData("error", windowKey, formatDatabaseError(error));
  }
}

export async function getActualBet(id: string): Promise<ActualBetRow | null> {
  const db = getPool();
  if (!db) {
    return null;
  }
  const result = await db.query(`${ACTUAL_BET_SELECT} WHERE id = $1 LIMIT 1`, [id]);
  return result.rows[0] ? toActualBetRow(result.rows[0]) : null;
}

export async function getActualBetEvents(id: string): Promise<Array<Record<string, unknown>>> {
  const db = getPool();
  if (!db) {
    return [];
  }
  const result = await db.query(
    "SELECT event_type, payload, created_at FROM actual_bet_events WHERE actual_bet_id = $1 ORDER BY created_at DESC LIMIT 20",
    [id]
  );
  return result.rows;
}

export async function getLatestCardForDate(cardDate: string): Promise<CardRow | null> {
  const db = getPool();
  if (!db) {
    return null;
  }
  const result = await db.query(
    "SELECT id, card_date, as_of, status, summary, card, created_at FROM recommendation_cards WHERE card_date = $1 ORDER BY as_of DESC LIMIT 1",
    [cardDate]
  );
  return result.rows[0] ? toCardRow(result.rows[0]) : null;
}

export async function getCardPostingForDate(cardDate: string): Promise<CardPostingRow | null> {
  const db = getPool();
  if (!db) {
    return null;
  }
  const result = await db.query(
    `SELECT id, status, telegram_message_id, error, sent_at, $1::date AS card_date
     FROM telegram_messages
     WHERE message_type = 'daily_card'
       AND text LIKE '%' || $1::text || '%'
     ORDER BY sent_at DESC
     LIMIT 1`,
    [cardDate]
  );
  return result.rows[0] ? toCardPostingRow(result.rows[0]) : null;
}

export async function getPolymarketCoverageForDate(cardDate: string): Promise<PolymarketCoverage> {
  const db = getPool();
  if (!db) {
    return emptyPolymarketCoverage();
  }
  const result = await db.query(POLYMARKET_COVERAGE_FOR_DATE_SQL, [cardDate]);
  return buildPolymarketCoverage(result.rows);
}

export async function getPolymarketReviewQueue(): Promise<{
  connectionStatus: DashboardData["connectionStatus"];
  error?: string;
  rows: PolymarketLinkRow[];
}> {
  const db = getPool();
  if (!db) {
    return { connectionStatus: "missing_env", rows: [] };
  }
  try {
    const result = await db.query(`
      ${POLYMARKET_LINK_SELECT}
      WHERE pgl.match_status IN ('review', 'unmatched')
      ORDER BY pgl.game_date DESC, pgl.match_status, pm.event_title, pgl.market_type
      LIMIT 250
    `);
    return { connectionStatus: "connected", rows: result.rows.map(toPolymarketLinkRow) };
  } catch (error) {
    return { connectionStatus: "error", error: formatDatabaseError(error), rows: [] };
  }
}

export async function getGamesForBetEntry(): Promise<GameRow[]> {
  const db = getPool();
  if (!db) {
    return [];
  }
  const result = await db.query(`
    SELECT mlb_game_pk, game_date, start_time, away_team_name, home_team_name,
           status, away_score, home_score
    FROM games
    WHERE game_date >= ((timezone('America/Puerto_Rico', now()))::date - 14)
      AND game_date <= ((timezone('America/Puerto_Rico', now()))::date + 14)
    ORDER BY
      CASE WHEN game_date >= (timezone('America/Puerto_Rico', now()))::date THEN 0 ELSE 1 END,
      game_date ASC,
      start_time NULLS LAST,
      mlb_game_pk
    LIMIT 120
  `);
  return result.rows.map(toGameRow);
}

export async function getGamesForDate(gameDate: string): Promise<GameRow[]> {
  const db = getPool();
  if (!db) {
    return [];
  }
  const result = await db.query(
    `SELECT mlb_game_pk, game_date, start_time, away_team_name, home_team_name,
            status, away_score, home_score
     FROM games
     WHERE game_date = $1
     ORDER BY start_time NULLS LAST, mlb_game_pk`,
    [gameDate]
  );
  return result.rows.map(toGameRow);
}

const ACTUAL_BET_SELECT = `
  SELECT id, game_date, mlb_game_pk, commence_time, away_team, home_team,
         market, selection, display_line, side, book, book_key, entry_odds,
         entry_line, stake, stake_units, closing_odds, closing_line, closing_book,
         closed_at, clv_implied_delta_pct, line_clv, status, result,
         actual_home_score, actual_away_score, actual_total_runs, profit_units,
         profit_amount, source_type, source_card_id, notes, metadata, created_at,
         updated_at, settled_at
  FROM actual_bets
`;

const POLYMARKET_LINK_SELECT = `
  SELECT pgl.market_id, pgl.side_id, pgl.market_slug, pgl.game_date,
         pgl.mlb_game_pk, pgl.market_type, pgl.selection, pgl.side_label,
         pgl.line, pgl.match_status, pgl.confidence, pgl.match_reason,
         pm.question, pm.event_title, latest.price, latest.american_odds,
         latest.fetched_at
  FROM polymarket_game_links pgl
  JOIN polymarket_markets pm ON pm.market_id = pgl.market_id
  LEFT JOIN LATERAL (
    SELECT price, american_odds, fetched_at
    FROM polymarket_price_snapshots
    WHERE side_id = pgl.side_id
    ORDER BY fetched_at DESC
    LIMIT 1
  ) latest ON true
`;

const POLYMARKET_COVERAGE_SQL = `
  WITH latest_card AS (
    SELECT card_date
    FROM recommendation_cards
    ORDER BY card_date DESC, as_of DESC
    LIMIT 1
  )
  ${POLYMARKET_LINK_SELECT}
  WHERE pgl.game_date = COALESCE(
    (SELECT card_date FROM latest_card),
    (timezone('America/Puerto_Rico', now()))::date
  )
  ORDER BY pgl.match_status, pm.event_title, pgl.market_type
  LIMIT 250
`;

const POLYMARKET_COVERAGE_FOR_DATE_SQL = `
  ${POLYMARKET_LINK_SELECT}
  WHERE pgl.game_date = $1
  ORDER BY pgl.match_status, pm.event_title, pgl.market_type
  LIMIT 250
`;

const RUNLINE_PROMOTION_SQL = `
  WITH latest_cards AS (
    SELECT DISTINCT ON (card_date) card_date, card
    FROM recommendation_cards
    WHERE card_date >= DATE '2026-01-01'
      AND card_date < DATE '2027-01-01'
      AND card_date <= (timezone('America/Puerto_Rico', now()))::date
    ORDER BY card_date, as_of DESC
  ),
  shadow_card_dates AS (
    SELECT card_date
    FROM latest_cards
    WHERE lower(coalesce(card #>> '{runline_model,status}', '')) = 'active'
      AND lower(coalesce(card #>> '{runline_model,model_enabled}', 'false')) = 'true'
  ),
  completed_game_dates AS (
    SELECT game_date
    FROM games
    WHERE game_date >= DATE '2026-01-01'
      AND game_date < DATE '2027-01-01'
    GROUP BY game_date
    HAVING count(*) > 0
       AND bool_and(
         lower(status) LIKE '%final%'
         OR lower(status) LIKE '%game over%'
         OR lower(status) LIKE '%completed early%'
         OR lower(status) LIKE '%postpon%'
         OR lower(status) LIKE '%cancel%'
       )
  ),
  completed_shadow_slates AS (
    SELECT count(*)::int AS completed_shadow_slates
    FROM shadow_card_dates cards
    JOIN completed_game_dates games ON games.game_date = cards.card_date
  ),
  runline_candidates AS (
    SELECT
      bets.*,
      CASE
        WHEN jsonb_typeof(recommendation->'selected_book_no_vig_probability') = 'number'
          THEN (recommendation->>'selected_book_no_vig_probability')::double precision
        ELSE NULL
      END AS entry_no_vig_probability
    FROM paper_bets bets
    WHERE game_date >= DATE '2026-01-01'
      AND game_date < DATE '2027-01-01'
      AND lower(market) IN ('runline', 'run_line', 'spread', 'spreads')
      AND line IS NOT NULL
      AND abs(abs(line) - 1.5) < 0.000000001
      AND lower(coalesce(recommendation->>'shadow_mode', 'false')) = 'true'
  ),
  candidate_summary AS (
    SELECT
      count(*)::int AS priced_candidates,
      count(*) FILTER (
        WHERE closing_odds IS NOT NULL
          AND closing_line IS NOT NULL
          AND abs(closing_line - line) < 0.000000001
      )::int AS exact_closing_candidates
    FROM runline_candidates
  ),
  doubleheader_matchups AS (
    SELECT
      game_date,
      regexp_replace(lower(home_team_name), '[^a-z0-9]', '', 'g') AS home_key,
      regexp_replace(lower(away_team_name), '[^a-z0-9]', '', 'g') AS away_key
    FROM games
    WHERE game_date >= DATE '2026-01-01'
      AND game_date < DATE '2027-01-01'
    GROUP BY game_date, home_key, away_key
    HAVING count(DISTINCT mlb_game_pk) > 1
  ),
  latest_odds_events AS (
    SELECT DISTINCT ON (snapshots.provider, snapshots.provider_event_id, snapshots.game_date)
      snapshots.provider,
      snapshots.provider_event_id,
      snapshots.game_date,
      snapshots.home_team,
      snapshots.away_team,
      lower(coalesce(snapshots.mapping_status, 'unmapped')) AS mapping_status
    FROM odds_snapshots snapshots
    JOIN shadow_card_dates cards ON cards.card_date = snapshots.game_date
    WHERE lower(snapshots.market) IN ('runline', 'run_line', 'spread', 'spreads')
    ORDER BY snapshots.provider, snapshots.provider_event_id, snapshots.game_date,
             coalesce(snapshots.provider_snapshot_at, snapshots.fetched_at) DESC,
             snapshots.id DESC
  ),
  latest_provider_events AS (
    SELECT DISTINCT ON (observations.provider, observations.provider_game_id, observations.game_date)
      observations.provider,
      observations.provider_game_id AS provider_event_id,
      observations.game_date,
      observations.home_team_name AS home_team,
      observations.away_team_name AS away_team,
      lower(coalesce(observations.mapping_status, 'unmatched')) AS mapping_status
    FROM provider_game_observations observations
    JOIN shadow_card_dates cards ON cards.card_date = observations.game_date
    ORDER BY observations.provider, observations.provider_game_id, observations.game_date,
             observations.fetched_at DESC,
             observations.id DESC
  ),
  observed_provider_events AS (
    SELECT * FROM latest_odds_events
    UNION ALL
    SELECT * FROM latest_provider_events
  ),
  identity_failure_events AS (
    SELECT
      events.provider,
      events.provider_event_id,
      events.game_date,
      bool_or(events.mapping_status = 'ambiguous') AS ambiguous,
      bool_or(
        events.mapping_status <> 'matched'
        AND doubleheaders.game_date IS NOT NULL
      ) AS doubleheader_failure
    FROM observed_provider_events events
    LEFT JOIN doubleheader_matchups doubleheaders
      ON doubleheaders.game_date = events.game_date
     AND doubleheaders.home_key = regexp_replace(lower(coalesce(events.home_team, '')), '[^a-z0-9]', '', 'g')
     AND doubleheaders.away_key = regexp_replace(lower(coalesce(events.away_team, '')), '[^a-z0-9]', '', 'g')
    WHERE events.mapping_status = 'ambiguous'
       OR (events.mapping_status <> 'matched' AND doubleheaders.game_date IS NOT NULL)
    GROUP BY events.provider, events.provider_event_id, events.game_date
  ),
  identity_summary AS (
    SELECT
      count(*)::int AS identity_mapping_failures,
      count(*) FILTER (WHERE ambiguous)::int AS ambiguous_mapping_failures,
      count(*) FILTER (WHERE doubleheader_failure)::int AS doubleheader_mapping_failures
    FROM identity_failure_events
  ),
  provider_day_usage AS (
    SELECT
      usage.provider,
      usage.usage_date,
      sum(usage.requests_used)::int AS total_used,
      sum(usage.requests_used) FILTER (WHERE lower(usage.category) <> 'recovery')::int AS non_recovery_used,
      max(usage.requests_limit)::int AS requests_limit,
      max(usage.recovery_reserve)::int AS recovery_reserve
    FROM provider_request_usage usage
    JOIN shadow_card_dates cards ON cards.card_date = usage.usage_date
    GROUP BY usage.provider, usage.usage_date
  ),
  quota_summary AS (
    SELECT count(*) FILTER (
      WHERE total_used > requests_limit
         OR coalesce(non_recovery_used, 0) > greatest(0, requests_limit - recovery_reserve)
    )::int AS quota_overruns
    FROM provider_day_usage
  ),
  closing_pair_candidates AS (
    SELECT
      candidates.id,
      candidates.entry_no_vig_probability,
      CASE
        WHEN selected.odds < 0 THEN abs(selected.odds)::double precision / (abs(selected.odds) + 100.0)
        ELSE 100.0 / (selected.odds + 100.0)
      END AS selected_implied_probability,
      CASE
        WHEN counterpart.odds < 0 THEN abs(counterpart.odds)::double precision / (abs(counterpart.odds) + 100.0)
        ELSE 100.0 / (counterpart.odds + 100.0)
      END AS counterpart_implied_probability,
      row_number() OVER (
        PARTITION BY candidates.id
        ORDER BY selected.fetched_at DESC, selected.id DESC, counterpart.id DESC
      ) AS evidence_rank
    FROM runline_candidates candidates
    JOIN odds_snapshots selected
      ON selected.mlb_game_pk = candidates.mlb_game_pk
     AND lower(selected.market) IN ('runline', 'run_line', 'spread', 'spreads')
     AND lower(coalesce(selected.mapping_status, '')) = 'matched'
     AND lower(coalesce(selected.snapshot_role, '')) IN ('closing', 't_minus_5')
     AND selected.line IS NOT NULL
     AND abs(selected.line - candidates.line) < 0.000000001
     AND selected.odds = candidates.closing_odds
     AND regexp_replace(lower(selected.selection), '[^a-z0-9]', '', 'g') =
         regexp_replace(lower(candidates.selection), '[^a-z0-9]', '', 'g')
     AND candidates.closed_at IS NOT NULL
     AND abs(extract(epoch FROM (selected.fetched_at - candidates.closed_at))) <= 5
     AND candidates.closing_book IS NOT NULL
     AND (
       regexp_replace(lower(coalesce(selected.book, '')), '[^a-z0-9]', '', 'g') =
         regexp_replace(lower(candidates.closing_book), '[^a-z0-9]', '', 'g')
       OR regexp_replace(lower(coalesce(selected.book_key, '')), '[^a-z0-9]', '', 'g') =
         regexp_replace(lower(candidates.closing_book), '[^a-z0-9]', '', 'g')
     )
    JOIN odds_snapshots counterpart
      ON counterpart.provider = selected.provider
     AND counterpart.provider_event_id = selected.provider_event_id
     AND counterpart.mlb_game_pk = selected.mlb_game_pk
     AND coalesce(counterpart.book_key, counterpart.book, '') = coalesce(selected.book_key, selected.book, '')
     AND lower(counterpart.market) = lower(selected.market)
     AND lower(coalesce(counterpart.mapping_status, '')) = 'matched'
     AND lower(coalesce(counterpart.snapshot_role, '')) = lower(coalesce(selected.snapshot_role, ''))
     AND counterpart.fetched_at = selected.fetched_at
     AND counterpart.line IS NOT NULL
     AND abs(counterpart.line + selected.line) < 0.000000001
     AND regexp_replace(lower(counterpart.selection), '[^a-z0-9]', '', 'g') <>
         regexp_replace(lower(selected.selection), '[^a-z0-9]', '', 'g')
    WHERE candidates.closing_odds IS NOT NULL
      AND candidates.closing_line IS NOT NULL
      AND abs(candidates.closing_line - candidates.line) < 0.000000001
      AND candidates.entry_no_vig_probability > 0
      AND candidates.entry_no_vig_probability < 1
      AND selected.odds <> 0
      AND counterpart.odds <> 0
  ),
  no_vig_clv_summary AS (
    SELECT
      count(*)::int AS no_vig_clv_samples,
      avg(
        (
          selected_implied_probability /
          (selected_implied_probability + counterpart_implied_probability)
          - entry_no_vig_probability
        ) * 100.0
      )::float AS mean_selected_team_no_vig_clv_pp
    FROM closing_pair_candidates
    WHERE evidence_rank = 1
  ),
  ranked_runline_prediction_sets AS (
    SELECT
      predictions.mlb_game_pk,
      predictions.model_run_id,
      predictions.as_of,
      max(games.home_score)::int AS home_score,
      max(games.away_score)::int AS away_score,
      max(predictions.probability) FILTER (
        WHERE predictions.selection = 'AWAY_2_PLUS'
      ) AS away_2_plus_probability,
      max(predictions.probability) FILTER (
        WHERE predictions.selection = 'ONE_RUN_GAME'
      ) AS one_run_probability,
      max(predictions.probability) FILTER (
        WHERE predictions.selection = 'HOME_2_PLUS'
      ) AS home_2_plus_probability,
      row_number() OVER (
        PARTITION BY predictions.mlb_game_pk
        ORDER BY predictions.as_of DESC, max(predictions.id) DESC
      ) AS prediction_set_rank
    FROM predictions
    JOIN model_runs ON model_runs.id = predictions.model_run_id
    JOIN games ON games.mlb_game_pk = predictions.mlb_game_pk
    WHERE model_runs.target = 'full_game_runline_standard_1_5'
      AND lower(predictions.market) = 'runline'
      AND predictions.selection IN ('AWAY_2_PLUS', 'ONE_RUN_GAME', 'HOME_2_PLUS')
      AND predictions.probability IS NOT NULL
      AND predictions.probability >= 0
      AND predictions.probability <= 1
      AND games.game_date >= DATE '2026-01-01'
      AND games.game_date < DATE '2027-01-01'
      AND games.home_score IS NOT NULL
      AND games.away_score IS NOT NULL
      AND games.home_score <> games.away_score
      AND (
        games.start_time IS NULL
        OR predictions.as_of < games.start_time
      )
    GROUP BY predictions.mlb_game_pk, predictions.model_run_id, predictions.as_of
    HAVING count(*) = 3
       AND count(DISTINCT predictions.selection) = 3
       AND abs(sum(predictions.probability) - 1.0) < 0.000001
  ),
  prospective_prediction_games AS (
    SELECT
      mlb_game_pk,
      home_score,
      away_score,
      as_of AS evidence_at,
      away_2_plus_probability,
      one_run_probability,
      home_2_plus_probability
    FROM ranked_runline_prediction_sets
    WHERE prediction_set_rank = 1
  ),
  prospective_calibration_long AS (
    SELECT
      mlb_game_pk,
      'AWAY_2_PLUS'::text AS class_name,
      away_2_plus_probability AS probability,
      (away_score - home_score >= 2)::int AS outcome
    FROM prospective_prediction_games
    UNION ALL
    SELECT
      mlb_game_pk,
      'ONE_RUN_GAME'::text,
      one_run_probability,
      (abs(home_score - away_score) = 1)::int
    FROM prospective_prediction_games
    UNION ALL
    SELECT
      mlb_game_pk,
      'HOME_2_PLUS'::text,
      home_2_plus_probability,
      (home_score - away_score >= 2)::int
    FROM prospective_prediction_games
  ),
  prospective_class_calibration_by_class AS (
    SELECT class_name, abs(avg(probability) - avg(outcome)) AS class_gap
    FROM prospective_calibration_long
    GROUP BY class_name
  ),
  prospective_class_calibration AS (
    SELECT max(class_gap) AS max_class_gap
    FROM prospective_class_calibration_by_class
  ),
  prospective_confidence_rows AS (
    SELECT
      mlb_game_pk,
      greatest(
        away_2_plus_probability,
        one_run_probability,
        home_2_plus_probability
      ) AS confidence,
      CASE
        WHEN away_2_plus_probability = greatest(
          away_2_plus_probability,
          one_run_probability,
          home_2_plus_probability
        ) THEN (away_score - home_score >= 2)::int
        WHEN one_run_probability = greatest(
          away_2_plus_probability,
          one_run_probability,
          home_2_plus_probability
        ) THEN (abs(home_score - away_score) = 1)::int
        ELSE (home_score - away_score >= 2)::int
      END AS correct
    FROM prospective_prediction_games
  ),
  prospective_confidence_bins AS (
    SELECT
      floor(least(confidence, 0.999999) * 10)::int AS confidence_bin,
      count(*)::int AS samples,
      avg(confidence) AS mean_confidence,
      avg(correct) AS mean_accuracy
    FROM prospective_confidence_rows
    GROUP BY confidence_bin
  ),
  prospective_ece AS (
    SELECT
      CASE
        WHEN sum(samples) > 0
          THEN sum(samples * abs(mean_accuracy - mean_confidence)) / sum(samples)
        ELSE NULL
      END AS ece
    FROM prospective_confidence_bins
  ),
  prospective_calibration_summary AS (
    SELECT
      count(*)::int AS evidence_samples,
      max(evidence_at) AS evidence_at,
      ece.ece,
      class_calibration.max_class_gap,
      (
        count(*) >= 100
        AND ece.ece <= 0.05
        AND class_calibration.max_class_gap <= 0.05
      ) AS stable
    FROM prospective_prediction_games
    CROSS JOIN prospective_ece ece
    CROSS JOIN prospective_class_calibration class_calibration
    GROUP BY ece.ece, class_calibration.max_class_gap
  )
  SELECT
    now() AS evaluated_at,
    coalesce(slates.completed_shadow_slates, 0)::int AS completed_shadow_slates,
    coalesce(candidates.priced_candidates, 0)::int AS priced_candidates,
    coalesce(candidates.exact_closing_candidates, 0)::int AS exact_closing_candidates,
    coalesce(identity.identity_mapping_failures, 0)::int AS identity_mapping_failures,
    coalesce(identity.ambiguous_mapping_failures, 0)::int AS ambiguous_mapping_failures,
    coalesce(identity.doubleheader_mapping_failures, 0)::int AS doubleheader_mapping_failures,
    coalesce(quota.quota_overruns, 0)::int AS quota_overruns,
    coalesce(clv.no_vig_clv_samples, 0)::int AS no_vig_clv_samples,
    clv.mean_selected_team_no_vig_clv_pp,
    coalesce(calibration.stable, false) AS calibration_stable,
    coalesce(calibration.evidence_samples, 0)::int AS calibration_evidence_samples,
    calibration.evidence_at AS calibration_evidence_at,
    calibration.ece AS calibration_ece,
    calibration.max_class_gap AS calibration_max_class_gap
  FROM completed_shadow_slates slates
  CROSS JOIN candidate_summary candidates
  CROSS JOIN identity_summary identity
  CROSS JOIN quota_summary quota
  CROSS JOIN no_vig_clv_summary clv
  LEFT JOIN prospective_calibration_summary calibration ON true
`;

function buildWindowFilter(windowKey: WindowKey) {
  return buildDateWindowFilter(windowKey, "game_date");
}

function buildDateWindowFilter(windowKey: WindowKey, columnName: "game_date" | "card_date") {
  const option = WINDOW_OPTIONS.find((item) => item.key === windowKey);
  if (!option?.days) {
    return { whereSql: "", params: [] as unknown[] };
  }
  return {
    whereSql: `WHERE ${columnName} >= ((timezone('America/Puerto_Rico', now()))::date - $1::int)`,
    params: [option.days - 1] as unknown[]
  };
}

function emptyData(
  connectionStatus: "missing_env" | "error",
  windowKey: WindowKey,
  error?: string
): DashboardData {
  return {
    connectionStatus,
    error,
    window: windowKey,
    latestCard: null,
    latestCardPosting: null,
    counts: {
      games: 0,
      predictions: 0,
      paperBets: 0,
      actualBets: 0,
      modelRuns: 0,
      automationRuns: 0,
        telegramMessages: 0,
        scrapeRuns: 0,
        polymarketMarkets: 0,
        oddsSnapshots: 0,
        weatherSnapshots: 0,
        gameContextSnapshots: 0,
        sourceHealthRuns: 0,
        evPolicies: 0
    },
    evPolicy: null,
    dataHealth: [],
    providerQuota: [],
    actual: {
      summary: emptyActualSummary(),
      today: [],
      open: [],
      recent: []
    },
    modelRuns: [],
    latestBacktestRun: null,
    paperBets: {
      summary: emptyPaperBetSummary(),
      recent: []
    },
    automationRuns: [],
    telegramMessages: [],
    polymarket: emptyPolymarketCoverage(),
    closingLineCoverage: emptyClosingLineCoverage(),
    runlinePromotion: emptyRunlinePromotionGate()
  };
}

function buildActualSummary(summary: Record<string, unknown>): ActualSummary {
  const stakedUnits = numberOrZero(summary.staked_units);
  const netUnits = numberOrZero(summary.net_units);
  const wins = numberOrZero(summary.wins);
  const losses = numberOrZero(summary.losses);
  return {
    today: numberOrZero(summary.today),
    open: numberOrZero(summary.open),
    settled: numberOrZero(summary.settled),
    wins,
    losses,
    pushes: numberOrZero(summary.pushes),
    voids: numberOrZero(summary.voids),
    pendingClosingLines: numberOrZero(summary.pending_closing_lines),
    netUnits,
    stakedUnits,
    roiPct: stakedUnits ? (netUnits / stakedUnits) * 100 : 0,
    hitRate: wins + losses ? wins / (wins + losses) : 0,
    netAmount: numberOrZero(summary.net_amount),
    stakedAmount: numberOrZero(summary.staked_amount)
  };
}

function buildPerformanceData(
  windowKey: WindowKey,
  startingBankroll: number,
  rows: ActualBetRow[]
): PerformanceData {
  const settled = rows.filter((row) =>
    row.status === "settled" && ["win", "loss", "push"].includes(row.result ?? "")
  );
  const wins = settled.filter((row) => row.result === "win").length;
  const losses = settled.filter((row) => row.result === "loss").length;
  const pushes = settled.filter((row) => row.result === "push").length;
  const netUnits = sum(settled.map((row) => row.profit_units));
  const stakedUnits = sum(settled.map((row) => row.stake_units));
  const netAmount = sum(settled.map((row) => row.profit_amount));
  const stakedAmount = sum(settled.map((row) => row.stake));
  const avgOdds = average(settled.map((row) => row.entry_odds));
  const avgClvPct = average(settled.map((row) => row.clv_implied_delta_pct).filter(isNumber));
  const byDate = new Map<string, ActualBetRow[]>();
  for (const row of settled) {
    const key = row.game_date.slice(0, 10);
    byDate.set(key, [...(byDate.get(key) ?? []), row]);
  }

  let cumulativeUnits = 0;
  let cumulativeAmount = 0;
  let cumulativeStakeUnits = 0;
  let peakBankroll = startingBankroll;
  let maxDrawdownAmount = 0;
  let maxDrawdownPct = 0;
  const points = Array.from(byDate.entries()).map(([date, bets]) => {
    const dailyUnits = sum(bets.map((row) => row.profit_units));
    const dailyAmount = sum(bets.map((row) => row.profit_amount));
    cumulativeUnits += dailyUnits;
    cumulativeAmount += dailyAmount;
    cumulativeStakeUnits += sum(bets.map((row) => row.stake_units));
    const bankroll = startingBankroll + cumulativeAmount;
    peakBankroll = Math.max(peakBankroll, bankroll);
    const drawdownAmount = Math.max(0, peakBankroll - bankroll);
    const drawdownPct = peakBankroll ? (drawdownAmount / peakBankroll) * 100 : 0;
    maxDrawdownAmount = Math.max(maxDrawdownAmount, drawdownAmount);
    maxDrawdownPct = Math.max(maxDrawdownPct, drawdownPct);
    return {
      date,
      dailyUnits,
      netUnits: cumulativeUnits,
      bankroll,
      roiPct: cumulativeStakeUnits ? (cumulativeUnits / cumulativeStakeUnits) * 100 : 0,
      drawdownPct,
      clvPct: nullableAverage(bets.map((row) => row.clv_implied_delta_pct).filter(isNumber)),
      wagers: bets.length
    };
  });

  return {
    connectionStatus: "connected",
    window: windowKey,
    startingBankroll,
    summary: {
      today: rows.filter((row) => row.game_date.slice(0, 10) === todayPuertoRico()).length,
      open: rows.filter((row) => row.status === "open").length,
      settled: settled.length,
      wins,
      losses,
      pushes,
      voids: rows.filter((row) => row.result === "void").length,
      pendingClosingLines: rows.filter((row) =>
        row.closing_odds === null || (marketRequiresClosingLine(row.market) && row.closing_line === null)
      ).length,
      netUnits,
      stakedUnits,
      roiPct: stakedUnits ? (netUnits / stakedUnits) * 100 : 0,
      hitRate: wins + losses ? wins / (wins + losses) : 0,
      netAmount,
      stakedAmount,
      avgOdds,
      avgClvPct,
      totalWagers: settled.length,
      maxDrawdownAmount,
      maxDrawdownPct,
      bestDayUnits: points.length ? Math.max(...points.map((point) => point.dailyUnits)) : 0,
      worstDayUnits: points.length ? Math.min(...points.map((point) => point.dailyUnits)) : 0
    },
    points,
    bySport: [buildBreakdown("MLB", settled)],
    byMarket: buildBreakdowns(settled, (row) => row.market || "unknown"),
    byBook: buildBreakdowns(settled, (row) => row.book || "Unassigned"),
    results: ["win", "loss", "push"].map((result) => ({
      result,
      count: settled.filter((row) => row.result === result).length
    }))
  };
}

function emptyPerformanceData(
  connectionStatus: "missing_env" | "error",
  windowKey: WindowKey,
  startingBankroll: number,
  error?: string
): PerformanceData {
  return {
    connectionStatus,
    error,
    window: windowKey,
    startingBankroll,
    summary: {
      ...emptyActualSummary(),
      avgOdds: 0,
      avgClvPct: 0,
      totalWagers: 0,
      maxDrawdownAmount: 0,
      maxDrawdownPct: 0,
      bestDayUnits: 0,
      worstDayUnits: 0
    },
    points: [],
    bySport: [],
    byMarket: [],
    byBook: [],
    results: []
  };
}

function buildSlatePerformanceData(
  windowKey: WindowKey,
  cards: CardRow[],
  games: GameRow[]
): SlatePerformanceData {
  const rows = evaluateSlateCandidates(cards, games);
  const segments = {
    selectedState: segmentSlateRows(rows, (row) => row.selectedState),
    market: segmentSlateRows(rows, (row) => row.market || "unknown"),
    selectionStatus: segmentSlateRows(rows, (row) => row.adjustedSelectionStatus || "unknown"),
    evBucket: segmentSlateRows(rows, (row) => slateEvBucket(row.evPct)),
    disagreementBucket: segmentSlateRows(rows, (row) => slateDisagreementBucket(row.marketDisagreementPp)),
    reviewFlag: segmentSlateReviewFlags(rows)
  };
  return {
    connectionStatus: "connected",
    window: windowKey,
    summary: buildSlateSummary(rows),
    segments,
    recommendations: buildSlateRecommendations(segments),
    recent: rows.slice(-50).reverse()
  };
}

function emptySlatePerformanceData(
  connectionStatus: "missing_env" | "error",
  windowKey: WindowKey,
  error?: string
): SlatePerformanceData {
  return {
    connectionStatus,
    error,
    window: windowKey,
    summary: {
      totalEvaluated: 0,
      selected: 0,
      capSkipped: 0,
      ...slateMetrics([])
    },
    segments: {
      selectedState: [],
      market: [],
      selectionStatus: [],
      evBucket: [],
      disagreementBucket: [],
      reviewFlag: []
    },
    recommendations: [],
    recent: []
  };
}

function evaluateSlateCandidates(cards: CardRow[], games: GameRow[]): SlatePerformanceCandidate[] {
  const gamesByPk = new Map(games.map((game) => [game.mlb_game_pk, game]));
  const rows: SlatePerformanceCandidate[] = [];
  for (const card of [...cards].sort((a, b) => a.card_date.localeCompare(b.card_date))) {
    const selected = Array.isArray(card.card.recommendations) ? card.card.recommendations : [];
    const evaluated = Array.isArray(card.card.evaluated_recommendations) && card.card.evaluated_recommendations.length
      ? card.card.evaluated_recommendations
      : selected;
    const selectedKeys = new Set(selected.map(slateCandidateKey));
    for (const candidate of evaluated) {
      const gamePk = Number(candidate.mlb_game_pk ?? 0);
      const game = gamesByPk.get(gamePk) ?? null;
      const result = settleSlateCandidate(candidate, game);
      const odds = nullableNumber(candidate.odds);
      rows.push({
        cardDate: card.card_date.slice(0, 10),
        mlbGamePk: gamePk,
        awayTeam: String(candidate.away_team ?? ""),
        homeTeam: String(candidate.home_team ?? ""),
        market: String(candidate.market ?? "").toLowerCase(),
        selection: String(candidate.selection ?? ""),
        displayLine: String(candidate.display_line ?? candidate.selection ?? ""),
        book: nullableString(candidate.book),
        odds,
        line: nullableNumber(candidate.line),
        evPct: nullableNumber(candidate.ev_pct ?? candidate.display_ev_pct),
        marketDisagreementPp: nullableNumber(candidate.market_disagreement_pp),
        selectionStatus: String(candidate.selection_status ?? "unknown"),
        adjustedSelectionStatus: String(candidate.adjusted_selection_status ?? candidate.selection_status ?? "unknown"),
        selectedState: slateSelectedState(candidate, selectedKeys),
        reviewFlags: Array.isArray(candidate.review_flags) ? candidate.review_flags.map(String).sort() : [],
        result,
        profitUnits: odds === null ? 0 : slateProfitUnits(odds, result)
      });
    }
  }
  return rows;
}

function settleSlateCandidate(candidate: Record<string, unknown>, game: GameRow | null) {
  if (!game) {
    return "open";
  }
  const status = game.status.toLowerCase();
  if (status.includes("postponed") || status.includes("canceled") || status.includes("cancelled")) {
    return "void";
  }
  if (!isFinalGameStatus(status) || game.home_score === null || game.away_score === null) {
    return "open";
  }
  const market = String(candidate.market ?? "").toLowerCase();
  if (market === "moneyline") {
    return settleSlateMoneyline(candidate, game);
  }
  if (market === "total") {
    return settleSlateTotal(candidate, game.home_score + game.away_score);
  }
  if (["runline", "run_line", "spread", "spreads"].includes(market)) {
    return settleSlateRunline(candidate, game);
  }
  return "void";
}

function settleSlateMoneyline(candidate: Record<string, unknown>, game: GameRow) {
  const selection = normalizeTeam(String(candidate.selection ?? candidate.display_line ?? ""));
  const home = normalizeTeam(game.home_team_name || String(candidate.home_team ?? ""));
  const away = normalizeTeam(game.away_team_name || String(candidate.away_team ?? ""));
  if (selection === home) {
    return Number(game.home_score) > Number(game.away_score) ? "win" : "loss";
  }
  if (selection === away) {
    return Number(game.away_score) > Number(game.home_score) ? "win" : "loss";
  }
  return "void";
}

function settleSlateTotal(candidate: Record<string, unknown>, actualTotal: number) {
  const line = nullableNumber(candidate.line);
  if (line === null) {
    return "void";
  }
  const selection = String(candidate.selection ?? candidate.display_line ?? "").toLowerCase();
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

function settleSlateRunline(candidate: Record<string, unknown>, game: GameRow) {
  const line = nullableNumber(candidate.line);
  if (line === null || Math.abs(line) !== 1.5) {
    return "void";
  }
  const selected = normalizeTeam(String(candidate.selection ?? candidate.display_line ?? ""));
  const rawSide = String(candidate.side ?? "").toLowerCase();
  const home = normalizeTeam(game.home_team_name || String(candidate.home_team ?? ""));
  const away = normalizeTeam(game.away_team_name || String(candidate.away_team ?? ""));
  const side = rawSide === "home" || rawSide === "away"
    ? rawSide
    : selected === home
      ? "home"
      : selected === away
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

function slateSelectedState(
  candidate: Record<string, unknown>,
  selectedKeys: Set<string>
): SlatePerformanceCandidate["selectedState"] {
  if (selectedKeys.has(slateCandidateKey(candidate)) || candidate.card_selection_status === "selected") {
    return "selected";
  }
  if (candidate.selection_cap_reason) {
    return "cap_skipped";
  }
  return "not_selected";
}

function buildSlateSummary(rows: SlatePerformanceCandidate[]): SlatePerformanceSummary {
  return {
    totalEvaluated: rows.length,
    selected: rows.filter((row) => row.selectedState === "selected").length,
    capSkipped: rows.filter((row) => row.selectedState === "cap_skipped").length,
    ...slateMetrics(rows)
  };
}

function segmentSlateRows(
  rows: SlatePerformanceCandidate[],
  keyFn: (row: SlatePerformanceCandidate) => string
): SlatePerformanceSegment[] {
  const groups = new Map<string, SlatePerformanceCandidate[]>();
  for (const row of rows) {
    const key = keyFn(row);
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }
  return Array.from(groups.entries())
    .map(([segment, group]) => ({ segment, ...slateMetrics(group) }))
    .sort((a, b) => b.candidates - a.candidates || a.segment.localeCompare(b.segment));
}

function segmentSlateReviewFlags(rows: SlatePerformanceCandidate[]): SlatePerformanceSegment[] {
  const groups = new Map<string, SlatePerformanceCandidate[]>();
  for (const row of rows) {
    const flags = row.reviewFlags.length ? row.reviewFlags : ["none"];
    for (const flag of flags) {
      groups.set(flag, [...(groups.get(flag) ?? []), row]);
    }
  }
  return Array.from(groups.entries())
    .map(([segment, group]) => ({ segment, ...slateMetrics(group) }))
    .sort((a, b) => b.candidates - a.candidates || a.segment.localeCompare(b.segment));
}

function slateMetrics(rows: SlatePerformanceCandidate[]): SlatePerformanceMetrics {
  const settled = rows.filter((row) => ["win", "loss", "push"].includes(row.result));
  const wins = settled.filter((row) => row.result === "win").length;
  const losses = settled.filter((row) => row.result === "loss").length;
  const pushes = settled.filter((row) => row.result === "push").length;
  const netUnits = sum(settled.map((row) => row.profitUnits));
  return {
    candidates: rows.length,
    settled: settled.length,
    wins,
    losses,
    pushes,
    open: rows.filter((row) => row.result === "open").length,
    netUnits,
    roiPct: settled.length ? (netUnits / settled.length) * 100 : 0,
    hitRate: wins + losses ? wins / (wins + losses) : 0,
    maxDrawdownUnits: slateMaxDrawdown(settled)
  };
}

function slateMaxDrawdown(rows: SlatePerformanceCandidate[]) {
  let running = 0;
  let peak = 0;
  let drawdown = 0;
  for (const row of [...rows].sort((a, b) => `${a.cardDate}-${a.mlbGamePk}`.localeCompare(`${b.cardDate}-${b.mlbGamePk}`))) {
    running += row.profitUnits;
    peak = Math.max(peak, running);
    drawdown = Math.max(drawdown, peak - running);
  }
  return drawdown;
}

function buildSlateRecommendations(
  segments: SlatePerformanceData["segments"]
) {
  const notes: string[] = [];
  const byState = new Map(segments.selectedState.map((row) => [row.segment, row]));
  const selected = byState.get("selected");
  const capSkipped = byState.get("cap_skipped");
  if (selected && capSkipped && capSkipped.settled >= 5) {
    notes.push(
      capSkipped.roiPct > selected.roiPct
        ? "Cap-skipped candidates have outperformed selected candidates; review exposure cap expansion."
        : "Cap-skipped candidates have not outperformed selected candidates; keep the default exposure cap."
    );
  }
  const byMarket = new Map(segments.market.map((row) => [row.segment, row]));
  const moneyline = byMarket.get("moneyline");
  const total = byMarket.get("total");
  if (moneyline && total && moneyline.settled >= 5 && total.settled >= 5) {
    notes.push(
      `${moneyline.roiPct > total.roiPct ? "Moneyline" : "Totals"} has the stronger evaluated-candidate ROI in this window.`
    );
  }
  if (!notes.length) {
    notes.push("Collect more settled evaluated candidates before changing bet volume.");
  }
  return notes;
}

function slateCandidateKey(candidate: Record<string, unknown>) {
  return [
    String(candidate.mlb_game_pk ?? ""),
    String(candidate.market ?? "").toLowerCase(),
    String(candidate.selection ?? candidate.display_line ?? ""),
    String(candidate.line ?? "")
  ].join("|");
}

function slateProfitUnits(americanOdds: number, result: string) {
  if (result === "win") {
    return americanOdds > 0 ? americanOdds / 100 : 100 / Math.abs(americanOdds);
  }
  if (result === "loss") {
    return -1;
  }
  return 0;
}

function slateEvBucket(value: number | null) {
  if (value === null) return "unknown";
  if (value < 5) return "<5";
  if (value < 10) return "5-10";
  if (value < 20) return "10-20";
  if (value < 30) return "20-30";
  if (value < 40) return "30-40";
  return "40+";
}

function slateDisagreementBucket(value: number | null) {
  if (value === null) return "unknown";
  if (value < 5) return "<5";
  if (value < 10) return "5-10";
  if (value < 15) return "10-15";
  return "15+";
}

function isFinalGameStatus(status: string) {
  return status.includes("final") || status === "game over" || status === "completed early";
}

function normalizeTeam(value: string) {
  return value.toLowerCase().replace(/\bml\b/g, "").replace(/[^a-z0-9]/g, "");
}

function buildBreakdowns(rows: ActualBetRow[], keyFn: (row: ActualBetRow) => string) {
  const groups = new Map<string, ActualBetRow[]>();
  for (const row of rows) {
    const key = keyFn(row);
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }
  return Array.from(groups.entries())
    .map(([label, group]) => buildBreakdown(label, group))
    .sort((a, b) => Math.abs(b.units) - Math.abs(a.units));
}

function buildBreakdown(label: string, rows: ActualBetRow[]): PerformanceBreakdown {
  const wins = rows.filter((row) => row.result === "win").length;
  const losses = rows.filter((row) => row.result === "loss").length;
  const pushes = rows.filter((row) => row.result === "push").length;
  const units = sum(rows.map((row) => row.profit_units));
  const stakeUnits = sum(rows.map((row) => row.stake_units));
  return {
    label,
    wagers: rows.length,
    wins,
    losses,
    pushes,
    units,
    stakeUnits,
    roiPct: stakeUnits ? (units / stakeUnits) * 100 : 0,
    clvPct: nullableAverage(rows.map((row) => row.clv_implied_delta_pct).filter(isNumber))
  };
}

function emptyActualSummary(): ActualSummary {
  return {
    today: 0,
    open: 0,
    settled: 0,
    wins: 0,
    losses: 0,
    pushes: 0,
    voids: 0,
    pendingClosingLines: 0,
    netUnits: 0,
    stakedUnits: 0,
    roiPct: 0,
    hitRate: 0,
    netAmount: 0,
    stakedAmount: 0
  };
}

function buildPaperBetData(summary: Record<string, unknown>, recent: Array<Record<string, unknown>>) {
  const stakedUnits = numberOrZero(summary.staked_units);
  const netUnits = numberOrZero(summary.net_units);
  const wins = numberOrZero(summary.wins);
  const losses = numberOrZero(summary.losses);
  return {
    summary: {
      open: numberOrZero(summary.open),
      settled: numberOrZero(summary.settled),
      wins,
      losses,
      pushes: numberOrZero(summary.pushes),
      voids: numberOrZero(summary.voids),
      netUnits,
      stakedUnits,
      roiPct: stakedUnits ? (netUnits / stakedUnits) * 100 : 0,
      hitRate: wins + losses ? wins / (wins + losses) : 0
    },
    recent
  };
}

function emptyPaperBetSummary() {
  return {
    open: 0,
    settled: 0,
    wins: 0,
    losses: 0,
    pushes: 0,
    voids: 0,
    netUnits: 0,
    stakedUnits: 0,
    roiPct: 0,
    hitRate: 0
  };
}

function buildPolymarketCoverage(rows: Array<Record<string, unknown>>): PolymarketCoverage {
  const links = rows.map(toPolymarketLinkRow);
  return {
    markets: new Set(links.map((row) => row.market_id)).size,
    sides: links.length,
    matched: links.filter((row) => row.match_status === "matched").length,
    review: links.filter((row) => row.match_status === "review").length,
    unmatched: links.filter((row) => row.match_status === "unmatched").length,
    pricedSides: links.filter((row) => row.price !== null).length,
    lastRefresh: latestTimestamp(links.map((row) => row.fetched_at)),
    links
  };
}

function emptyPolymarketCoverage(): PolymarketCoverage {
  return {
    markets: 0,
    sides: 0,
    matched: 0,
    review: 0,
    unmatched: 0,
    pricedSides: 0,
    lastRefresh: null,
    links: []
  };
}

function toClosingLineCoverage(row: Record<string, unknown>): ClosingLineCoverage {
  return {
    paperTotal: numberOrZero(row.paper_total),
    paperWithClosing: numberOrZero(row.paper_with_closing),
    actualTotal: numberOrZero(row.actual_total),
    actualWithClosing: numberOrZero(row.actual_with_closing)
  };
}

function emptyClosingLineCoverage(): ClosingLineCoverage {
  return {
    paperTotal: 0,
    paperWithClosing: 0,
    actualTotal: 0,
    actualWithClosing: 0
  };
}

function toRunlinePromotionGate(row: Record<string, unknown>): RunlinePromotionGate {
  const completedShadowSlates = numberOrZero(row.completed_shadow_slates);
  const pricedCandidates = numberOrZero(row.priced_candidates);
  const exactClosingCandidates = numberOrZero(row.exact_closing_candidates);
  const identityMappingFailures = numberOrZero(row.identity_mapping_failures);
  const ambiguousMappingFailures = numberOrZero(row.ambiguous_mapping_failures);
  const doubleheaderMappingFailures = numberOrZero(row.doubleheader_mapping_failures);
  const quotaOverruns = numberOrZero(row.quota_overruns);
  const calibrationEvidenceSamples = numberOrZero(row.calibration_evidence_samples);
  const calibrationEvidenceAt = nullableDateString(row.calibration_evidence_at);
  const calibrationStable = row.calibration_stable === true;
  const calibrationEce = nullableNumber(row.calibration_ece);
  const calibrationMaxClassGap = nullableNumber(row.calibration_max_class_gap);
  const calibrationEcePp = calibrationEce === null ? null : calibrationEce * 100;
  const calibrationMaxClassGapPp = calibrationMaxClassGap === null
    ? null
    : calibrationMaxClassGap * 100;
  const noVigClvSamples = numberOrZero(row.no_vig_clv_samples);
  const meanSelectedTeamNoVigClvPp = nullableNumber(row.mean_selected_team_no_vig_clv_pp);
  const exactClosingCoveragePct = pricedCandidates
    ? (exactClosingCandidates / pricedCandidates) * 100
    : null;

  const checks: RunlinePromotionCheck[] = [
    {
      key: "slates",
      label: "Completed shadow slates",
      passed: completedShadowSlates >= 30,
      current: completedShadowSlates.toLocaleString("en-US"),
      required: ">= 30",
      detail: "Latest run-line-enabled card per date, counted only after every canonical game is terminal."
    },
    {
      key: "candidates",
      label: "Priced standard run lines",
      passed: pricedCandidates >= 100,
      current: pricedCandidates.toLocaleString("en-US"),
      required: ">= 100",
      detail: "Zero-stake 2026 shadow paper rows with an exact standard ±1.5 entry line."
    },
    {
      key: "closing",
      label: "Exact closing-line coverage",
      passed: exactClosingCoveragePct !== null && exactClosingCoveragePct >= 90,
      current: exactClosingCoveragePct === null ? "No sample" : `${exactClosingCoveragePct.toFixed(1)}%`,
      required: ">= 90%",
      detail: `${exactClosingCandidates.toLocaleString("en-US")} of ${pricedCandidates.toLocaleString("en-US")} candidates have closing odds and the same signed line.`
    },
    {
      key: "identity",
      label: "Identity mapping failures",
      passed: identityMappingFailures === 0,
      current: identityMappingFailures.toLocaleString("en-US"),
      required: "0",
      detail: `${ambiguousMappingFailures.toLocaleString("en-US")} ambiguous; ${doubleheaderMappingFailures.toLocaleString("en-US")} unresolved doubleheader event(s).`
    },
    {
      key: "quota",
      label: "Provider quota overruns",
      passed: quotaOverruns === 0,
      current: quotaOverruns.toLocaleString("en-US"),
      required: "0",
      detail: "Provider-days exceeding the hard request limit or consuming the non-recovery reserve."
    },
    {
      key: "calibration",
      label: "Prospective calibration stable",
      passed: calibrationStable,
      current: calibrationStable ? "Evidenced" : "Not evidenced",
      required: "Stable",
      detail: calibrationEvidenceAt
        ? `${calibrationEvidenceSamples.toLocaleString("en-US")} latest-pregame samples as of ${calibrationEvidenceAt}; confidence ECE ${calibrationEcePp?.toFixed(2) ?? "—"} pp; max class gap ${calibrationMaxClassGapPp?.toFixed(2) ?? "—"} pp.`
        : "Requires at least 100 completed, finite pregame probability triplets with confidence ECE and every class gap at or below 5 pp."
    },
    {
      key: "clv",
      label: "Mean selected-team no-vig CLV",
      passed: meanSelectedTeamNoVigClvPp !== null && meanSelectedTeamNoVigClvPp > 0,
      current: meanSelectedTeamNoVigClvPp === null ? "No sample" : `${meanSelectedTeamNoVigClvPp >= 0 ? "+" : ""}${meanSelectedTeamNoVigClvPp.toFixed(2)} pp`,
      required: "> 0 pp",
      detail: `${noVigClvSamples.toLocaleString("en-US")} exact paired closing-market sample(s).`
    }
  ];

  return {
    evaluatedAt: nullableDateString(row.evaluated_at),
    mode: "shadow_watchlist",
    overallPassed: checks.every((check) => check.passed),
    completedShadowSlates,
    pricedCandidates,
    exactClosingCandidates,
    exactClosingCoveragePct,
    identityMappingFailures,
    ambiguousMappingFailures,
    doubleheaderMappingFailures,
    quotaOverruns,
    calibrationStable,
    calibrationEvidenceSamples,
    calibrationEvidenceAt,
    calibrationEcePp,
    calibrationMaxClassGapPp,
    noVigClvSamples,
    meanSelectedTeamNoVigClvPp,
    checks
  };
}

function emptyRunlinePromotionGate(): RunlinePromotionGate {
  return toRunlinePromotionGate({});
}

function toActualBetRow(row: Record<string, unknown>): ActualBetRow {
  return {
    id: String(row.id),
    game_date: dateString(row.game_date),
    mlb_game_pk: Number(row.mlb_game_pk),
    commence_time: nullableDateString(row.commence_time),
    away_team: String(row.away_team ?? ""),
    home_team: String(row.home_team ?? ""),
    market: String(row.market ?? ""),
    selection: String(row.selection ?? ""),
    display_line: String(row.display_line ?? ""),
    side: nullableString(row.side),
    book: nullableString(row.book),
    book_key: nullableString(row.book_key),
    entry_odds: Number(row.entry_odds),
    entry_line: nullableNumber(row.entry_line),
    stake: Number(row.stake ?? 0),
    stake_units: Number(row.stake_units ?? 0),
    closing_odds: nullableNumber(row.closing_odds),
    closing_line: nullableNumber(row.closing_line),
    closing_book: nullableString(row.closing_book),
    closed_at: nullableDateString(row.closed_at),
    clv_implied_delta_pct: nullableNumber(row.clv_implied_delta_pct),
    line_clv: nullableNumber(row.line_clv),
    status: String(row.status ?? ""),
    result: nullableString(row.result),
    actual_home_score: nullableNumber(row.actual_home_score),
    actual_away_score: nullableNumber(row.actual_away_score),
    actual_total_runs: nullableNumber(row.actual_total_runs),
    profit_units: Number(row.profit_units ?? 0),
    profit_amount: Number(row.profit_amount ?? 0),
    source_type: String(row.source_type ?? ""),
    source_card_id: nullableString(row.source_card_id),
    notes: nullableString(row.notes),
    metadata: isRecord(row.metadata) ? row.metadata : {},
    created_at: dateString(row.created_at),
    updated_at: dateString(row.updated_at),
    settled_at: nullableDateString(row.settled_at)
  };
}

function toCardRow(row: Record<string, unknown>): CardRow {
  return {
    id: String(row.id),
    card_date: dateString(row.card_date),
    as_of: dateString(row.as_of),
    status: String(row.status ?? ""),
    summary: String(row.summary ?? ""),
    card: isRecord(row.card) ? row.card : {},
    created_at: nullableDateString(row.created_at) ?? undefined
  };
}

function toCardPostingRow(row: Record<string, unknown>): CardPostingRow {
  return {
    id: Number(row.id),
    status: String(row.status ?? ""),
    telegram_message_id: nullableString(row.telegram_message_id),
    error: nullableString(row.error),
    sent_at: dateString(row.sent_at),
    card_date: nullableDateString(row.card_date)?.slice(0, 10) ?? null
  };
}

function toGameRow(row: Record<string, unknown>): GameRow {
  return {
    mlb_game_pk: Number(row.mlb_game_pk),
    game_date: dateString(row.game_date),
    start_time: nullableDateString(row.start_time),
    away_team_name: String(row.away_team_name ?? ""),
    home_team_name: String(row.home_team_name ?? ""),
    status: String(row.status ?? ""),
    away_score: nullableNumber(row.away_score),
    home_score: nullableNumber(row.home_score)
  };
}

function toPolymarketLinkRow(row: Record<string, unknown>): PolymarketLinkRow {
  return {
    market_id: String(row.market_id ?? ""),
    side_id: String(row.side_id ?? ""),
    market_slug: String(row.market_slug ?? ""),
    game_date: dateString(row.game_date),
    mlb_game_pk: nullableNumber(row.mlb_game_pk),
    market_type: String(row.market_type ?? ""),
    selection: nullableString(row.selection),
    side_label: nullableString(row.side_label),
    line: nullableNumber(row.line),
    match_status: String(row.match_status ?? ""),
    confidence: Number(row.confidence ?? 0),
    match_reason: nullableString(row.match_reason),
    question: String(row.question ?? ""),
    event_title: String(row.event_title ?? ""),
    price: nullableNumber(row.price),
    american_odds: nullableNumber(row.american_odds),
    fetched_at: nullableDateString(row.fetched_at)
  };
}

function toEvPolicyRow(row: Record<string, unknown>): EvPolicyRow {
  return {
    policy_version: String(row.policy_version ?? ""),
    thresholds: isRecord(row.thresholds) ? row.thresholds : {},
    metrics: isRecord(row.metrics) ? row.metrics : {},
    active: Boolean(row.active),
    created_at: dateString(row.created_at)
  };
}

function toDataHealthRow(row: Record<string, unknown>): DataHealthRow {
  return {
    source: String(row.source ?? ""),
    category: String(row.category ?? ""),
    status: String(row.status ?? ""),
    freshness_minutes: nullableNumber(row.freshness_minutes),
    metrics: isRecord(row.metrics) ? row.metrics : {},
    error: nullableString(row.error),
    checked_at: dateString(row.checked_at)
  };
}

function toProviderQuotaRow(row: Record<string, unknown>): ProviderQuotaRow {
  const quotaType = row.quota_type === "objects" ? "objects" : "credits";
  const circuitState = row.circuit_state === "open" || row.circuit_state === "closed"
    ? row.circuit_state
    : "not_applicable";
  return {
    provider: String(row.provider ?? ""),
    quotaType,
    billingPeriod: dateString(row.billing_period),
    used: numberOrZero(row.used),
    remaining: numberOrZero(row.remaining),
    limit: numberOrZero(row.quota_limit),
    reserve: numberOrZero(row.reserve),
    lastCost: nullableNumber(row.last_cost),
    lastStatus: String(row.last_status ?? "unknown"),
    circuitState,
    circuitReason: nullableString(row.circuit_reason),
    lastRequestedAt: nullableDateString(row.last_requested_at)
  };
}

function latestTimestamp(values: Array<string | null>) {
  const sorted = values
    .filter((value): value is string => Boolean(value))
    .sort((a, b) => new Date(b).getTime() - new Date(a).getTime());
  return sorted[0] ?? null;
}

function numberOrZero(value: unknown) {
  return typeof value === "number" ? value : 0;
}

function marketRequiresClosingLine(market: string) {
  return ["total", "totals", "runline", "run_line", "spread", "spreads"].includes(
    market.toLowerCase()
  );
}

function startingBankrollFromEnv() {
  const parsed = Number(process.env.MLB_BOT_BANKROLL ?? 1000);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 1000;
}

function todayPuertoRico() {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Puerto_Rico",
    year: "numeric",
    month: "2-digit",
    day: "2-digit"
  }).format(new Date());
}

function sum(values: number[]) {
  return values.reduce((total, value) => total + value, 0);
}

function average(values: number[]) {
  return values.length ? sum(values) / values.length : 0;
}

function nullableAverage(values: number[]) {
  return values.length ? average(values) : null;
}

function isNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function nullableNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function nullableString(value: unknown): string | null {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  return String(value);
}

function dateString(value: unknown): string {
  if (value instanceof Date) {
    return value.toISOString();
  }
  return value ? String(value) : "";
}

function nullableDateString(value: unknown): string | null {
  if (!value) {
    return null;
  }
  return dateString(value);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function formatDatabaseError(error: unknown) {
  const message = error instanceof Error ? error.message : String(error);
  const code = typeof error === "object" && error !== null && "code" in error ? String(error.code) : "";
  const nestedMessages =
    typeof error === "object" &&
    error !== null &&
    "errors" in error &&
    Array.isArray(error.errors)
      ? error.errors.map((nested) => nested instanceof Error ? nested.message : String(nested)).join(" ")
      : "";
  const fullMessage = `${code} ${message} ${nestedMessages}`;

  if (fullMessage.includes("ECONNREFUSED") || fullMessage.includes("connect ECONNREFUSED")) {
    return "Local Postgres is not running. Start Docker Desktop, then run `docker compose --env-file .env -f infra/docker-compose.yml up -d postgres` and `mlb-bot migrate`.";
  }
  if (fullMessage.includes('relation "recommendation_cards" does not exist')) {
    return "Local Postgres is running, but migrations have not been applied. Run `mlb-bot migrate`.";
  }
  if (fullMessage.includes('relation "paper_bets" does not exist')) {
    return "Local Postgres is running, but the paper-bet migration has not been applied. Run `mlb-bot migrate`.";
  }
  if (fullMessage.includes('relation "actual_bets" does not exist')) {
    return "Local Postgres is running, but the actual-bet migration has not been applied. Run `mlb-bot migrate`.";
  }
  if (fullMessage.includes('relation "polymarket_markets" does not exist')) {
    return "Local Postgres is running, but the Polymarket migration has not been applied. Run `mlb-bot migrate`.";
  }
  if (
    fullMessage.includes('relation "ev_policy_runs" does not exist') ||
    fullMessage.includes('relation "odds_snapshots" does not exist') ||
    fullMessage.includes('relation "source_health_runs" does not exist')
  ) {
    return "Local Postgres is running, but the data freshness/calibration migration has not been applied. Run `mlb-bot migrate`.";
  }
  return message || nestedMessages || "Unable to connect to local Postgres.";
}
