import { loadEnvConfig } from "@next/env";
import { Pool } from "pg";

loadEnvConfig(`${process.cwd()}/../..`);

export type DashboardData = {
  connectionStatus: "connected" | "missing_env" | "error";
  error?: string;
  latestCard: {
    card_date: string;
    status: string;
    summary: string;
    recommendations: Array<Record<string, unknown>>;
    predictions: Array<Record<string, unknown>>;
  } | null;
  counts: {
    games: number;
    predictions: number;
    modelRuns: number;
    automationRuns: number;
    telegramMessages: number;
    scrapeRuns: number;
  };
  modelRuns: Array<Record<string, unknown>>;
  latestBacktestRun: Record<string, unknown> | null;
  automationRuns: Array<Record<string, unknown>>;
  telegramMessages: Array<Record<string, unknown>>;
};

let pool: Pool | null = null;

function getPool() {
  if (!process.env.DATABASE_URL) {
    return null;
  }
  if (!pool) {
    pool = new Pool({
      connectionString: process.env.DATABASE_URL,
      connectionTimeoutMillis: 3000
    });
  }
  return pool;
}

export async function getDashboardData(): Promise<DashboardData> {
  const db = getPool();
  if (!db) {
    return emptyData("missing_env");
  }

  try {
    const [
      cardResult,
      countResult,
      modelRuns,
      latestBacktestRun,
      automationRuns,
      telegramMessages
    ] = await Promise.all([
      db.query(
        "SELECT card FROM recommendation_cards ORDER BY card_date DESC, as_of DESC LIMIT 1"
      ),
      db.query(`
        SELECT
          (SELECT count(*)::int FROM games) AS games,
          (SELECT count(*)::int FROM predictions) AS predictions,
          (SELECT count(*)::int FROM model_runs) AS model_runs,
          (SELECT count(*)::int FROM automation_runs) AS automation_runs,
          (SELECT count(*)::int FROM telegram_messages) AS telegram_messages,
          (SELECT count(*)::int FROM scrape_runs) AS scrape_runs
      `),
      db.query(
        "SELECT model_name, model_version, target, metrics, created_at FROM model_runs ORDER BY created_at DESC LIMIT 5"
      ),
      db.query(
        "SELECT name, config, metrics, status, finished_at FROM backtest_runs ORDER BY started_at DESC LIMIT 1"
      ),
      db.query(
        "SELECT task_id, status, started_at, finished_at, error FROM automation_runs ORDER BY started_at DESC LIMIT 8"
      ),
      db.query(
        "SELECT message_type, status, sent_at, error FROM telegram_messages ORDER BY sent_at DESC LIMIT 8"
      )
    ]);

    const counts = countResult.rows[0] ?? {};
    return {
      connectionStatus: "connected",
      latestCard: cardResult.rows[0]?.card ?? null,
      counts: {
        games: counts.games ?? 0,
        predictions: counts.predictions ?? 0,
        modelRuns: counts.model_runs ?? 0,
        automationRuns: counts.automation_runs ?? 0,
        telegramMessages: counts.telegram_messages ?? 0,
        scrapeRuns: counts.scrape_runs ?? 0
      },
      modelRuns: modelRuns.rows,
      latestBacktestRun: latestBacktestRun.rows[0] ?? null,
      automationRuns: automationRuns.rows,
      telegramMessages: telegramMessages.rows
    };
  } catch (error) {
    return emptyData("error", formatDatabaseError(error));
  }
}

function emptyData(connectionStatus: "missing_env" | "error", error?: string): DashboardData {
  return {
    connectionStatus,
    error,
    latestCard: null,
    counts: {
      games: 0,
      predictions: 0,
      modelRuns: 0,
      automationRuns: 0,
      telegramMessages: 0,
      scrapeRuns: 0
    },
    modelRuns: [],
    latestBacktestRun: null,
    automationRuns: [],
    telegramMessages: []
  };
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
  return message || nestedMessages || "Unable to connect to local Postgres.";
}
