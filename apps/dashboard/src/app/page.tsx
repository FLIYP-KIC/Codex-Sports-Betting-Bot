import { getDashboardData } from "../lib/data";

export const dynamic = "force-dynamic";

const formatter = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "America/Puerto_Rico"
});

export default async function DashboardPage() {
  const data = await getDashboardData();
  const latestRecommendations = data.latestCard?.recommendations ?? [];
  const latestModel = data.modelRuns[0];
  const latestBacktest = data.latestBacktestRun ?? undefined;

  return (
    <main className="shell">
      <header className="topbar">
        <div>
          <p className="kicker">Recommendation-only mode</p>
          <h1>MLB Betting Bot</h1>
        </div>
        <StatusPill status={data.connectionStatus} />
      </header>

      <section className="metricGrid" aria-label="System totals">
        <Metric label="Games" value={data.counts.games} />
        <Metric label="Predictions" value={data.counts.predictions} />
        <Metric label="Model runs" value={data.counts.modelRuns} />
        <Metric label="Automations" value={data.counts.automationRuns} />
        <Metric label="Telegram" value={data.counts.telegramMessages} />
        <Metric label="Scrapes" value={data.counts.scrapeRuns} />
      </section>

      {data.connectionStatus === "error" ? (
        <div className="notice">Database error: {data.error ?? "Unable to connect to local Postgres."}</div>
      ) : null}
      {data.connectionStatus === "missing_env" ? (
        <div className="notice">Set DATABASE_URL to connect the dashboard to local Postgres.</div>
      ) : null}

      <section className="workspace">
        <div className="panel primaryPanel">
          <div className="panelHeader">
            <div>
              <h2>Latest Card</h2>
              <p>{data.latestCard?.card_date ?? "No card generated yet"}</p>
            </div>
            <span className="cardStatus">{data.latestCard?.status ?? "EMPTY"}</span>
          </div>
          <p className="summary">
            {data.latestCard?.summary ?? "Run the daily scoring job to create the first card."}
          </p>
          <div className="leanList">
            {latestRecommendations.length ? (
              latestRecommendations.slice(0, 6).map((rec, index) => (
                <div className="leanRow" key={`${rec.mlb_game_pk}-${rec.market}-${index}`}>
                  <div className="leanMain">
                    <span>{String(rec.market ?? "market")}</span>
                    <strong>{String(rec.display_line ?? rec.selection ?? "PASS")}</strong>
                    <small>{String(rec.away_team ?? "Away")} at {String(rec.home_team ?? "Home")}</small>
                  </div>
                  <div className="leanMeta">
                    <span>{String(rec.book ?? "No book")}</span>
                    <strong>{formatOdds(rec.odds)}</strong>
                    <small>EV {formatPct(rec.ev_pct)} · Model {formatProbability(rec.model_probability)}</small>
                    <small>Fair {formatOdds(rec.fair_line)} · Play to {formatOdds(rec.play_to_odds)}</small>
                  </div>
                </div>
              ))
            ) : (
              <div className="emptyState">No current model leans. PASS is a valid result.</div>
            )}
          </div>
        </div>

        <div className="panel">
          <div className="panelHeader compact">
            <h2>Model Diagnostics</h2>
            <p>Backtest accuracy and calibration</p>
          </div>
          <div className="diagnosticGrid">
            <Diagnostic label="Validation correct" value={formatWindowRate(latestModel, "validation", "moneyline_accuracy")} />
            <Diagnostic label="Holdout correct" value={formatWindowRate(latestModel, "holdout", "moneyline_accuracy")} />
            <Diagnostic label="Holdout Brier" value={formatWindowNumber(latestModel, "holdout", "brier_score", 4)} />
          </div>
          <div className="panelHeader compact subHeader">
            <h2>Closing-Line Backtest</h2>
            <p>{latestBacktest ? String(latestBacktest.name) : "No priced backtest yet"}</p>
          </div>
          <div className="diagnosticGrid">
            <Diagnostic label="ROI" value={formatBacktestRate(latestBacktest, ["windows", "all", "roi_pct"], 2, true)} />
            <Diagnostic label="Hit rate" value={formatBacktestRate(latestBacktest, ["windows", "all", "hit_rate"], 2)} />
            <Diagnostic label="Bets" value={formatBacktestCount(latestBacktest, ["windows", "all", "bets"])} />
          </div>
          <div className="diagnosticGrid twoCol">
            <Diagnostic label="ML ROI" value={formatBacktestRate(latestBacktest, ["by_market", "moneyline", "roi_pct"], 2, true)} />
            <Diagnostic label="Totals ROI" value={formatBacktestRate(latestBacktest, ["by_market", "total", "roi_pct"], 2, true)} />
          </div>
          <div className="diagnosticGrid twoCol">
            <Diagnostic label="EV >= 40 ROI" value={formatThresholdRate(latestBacktest, 40)} />
            <Diagnostic label="EV >= 50 ROI" value={formatThresholdRate(latestBacktest, 50)} />
          </div>
          <div className="modelRunList">
            {data.modelRuns.length ? (
              data.modelRuns.map((run, index) => (
                <div className="modelRunRow" key={index}>
                  <div className="modelRunTitle">
                    <strong>{String(run.model_name)} {String(run.model_version)}</strong>
                    <span>Created {formatTime(run.created_at)}</span>
                  </div>
                  <div className="modelRunMetrics">
                    <span>
                      <small>Validation</small>
                      <strong>{formatWindowRate(run, "validation", "moneyline_accuracy")}</strong>
                    </span>
                    <span>
                      <small>Holdout</small>
                      <strong>{formatWindowRate(run, "holdout", "moneyline_accuracy")}</strong>
                    </span>
                    <span>
                      <small>Brier</small>
                      <strong>{formatWindowNumber(run, "holdout", "brier_score", 4)}</strong>
                    </span>
                  </div>
                </div>
              ))
            ) : (
              <div className="emptyState">No model runs yet.</div>
            )}
          </div>
        </div>
      </section>

      <section className="workspace lower">
        <ActivityPanel title="Automation Runs" rows={data.automationRuns} timeKey="started_at" />
        <ActivityPanel title="Telegram Messages" rows={data.telegramMessages} timeKey="sent_at" />
      </section>
    </main>
  );
}

function Metric({ label, value }: { label: string; value: number }) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value.toLocaleString("en-US")}</strong>
    </div>
  );
}

function Diagnostic({ label, value }: { label: string; value: string }) {
  return (
    <div className="diagnostic">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function StatusPill({ status }: { status: string }) {
  return <span className={`statusPill ${status}`}>{status.replace("_", " ")}</span>;
}

function ActivityPanel({
  title,
  rows,
  timeKey
}: {
  title: string;
  rows: Array<Record<string, unknown>>;
  timeKey: string;
}) {
  return (
    <div className="panel">
      <div className="panelHeader compact">
        <h2>{title}</h2>
        <p>Latest events</p>
      </div>
      <div className="activityList">
        {rows.length ? (
          rows.map((row, index) => (
            <div className="activityRow" key={index}>
              <div>
                <strong>{String(row.task_id ?? row.message_type ?? "event")}</strong>
                <span>{formatTime(row[timeKey])}</span>
              </div>
              <small>{String(row.status ?? "unknown")}</small>
            </div>
          ))
        ) : (
          <div className="emptyState">No events yet.</div>
        )}
      </div>
    </div>
  );
}

function formatTime(value: unknown) {
  if (!value) {
    return "-";
  }
  const date = value instanceof Date ? value : new Date(String(value));
  if (Number.isNaN(date.getTime())) {
    return "-";
  }
  return formatter.format(date);
}

function formatOdds(value: unknown) {
  if (typeof value !== "number") {
    return "-";
  }
  return value > 0 ? `+${value}` : value.toString();
}

function formatPct(value: unknown) {
  if (typeof value !== "number") {
    return "-";
  }
  const prefix = value > 0 ? "+" : "";
  return `${prefix}${value.toFixed(2)}%`;
}

function formatCurrency(value: unknown) {
  if (typeof value !== "number") {
    return "-";
  }
  return `$${value.toFixed(2)}`;
}

function formatProbability(value: unknown) {
  if (typeof value !== "number") {
    return "-";
  }
  return `${(value * 100).toFixed(1)}%`;
}

function formatWindowRate(
  run: Record<string, unknown> | undefined,
  windowName: string,
  metricName: string
) {
  const value = getWindowMetric(run, windowName, metricName);
  return typeof value === "number" ? `${(value * 100).toFixed(2)}%` : "-";
}

function formatWindowNumber(
  run: Record<string, unknown> | undefined,
  windowName: string,
  metricName: string,
  digits: number
) {
  const value = getWindowMetric(run, windowName, metricName);
  return typeof value === "number" ? value.toFixed(digits) : "-";
}

function formatBacktestRate(
  run: Record<string, unknown> | undefined,
  path: string[],
  digits: number,
  alreadyPct = false
) {
  const value = getNestedMetric(run?.metrics, path);
  if (typeof value !== "number") {
    return "-";
  }
  const pct = alreadyPct ? value : value * 100;
  const prefix = pct > 0 ? "+" : "";
  return `${prefix}${pct.toFixed(digits)}%`;
}

function formatBacktestCount(run: Record<string, unknown> | undefined, path: string[]) {
  const value = getNestedMetric(run?.metrics, path);
  return typeof value === "number" ? value.toLocaleString("en-US") : "-";
}

function formatThresholdRate(run: Record<string, unknown> | undefined, threshold: number) {
  const rows = getNestedMetric(run?.metrics, ["ev_threshold_sensitivity"]);
  if (!Array.isArray(rows)) {
    return "-";
  }
  const match = rows.find((row) => {
    if (!isRecord(row)) {
      return false;
    }
    return Number(row.threshold_pct) === threshold;
  });
  const value = getNestedMetric(match, ["all", "roi_pct"]);
  if (typeof value !== "number") {
    return "-";
  }
  const prefix = value > 0 ? "+" : "";
  return `${prefix}${value.toFixed(2)}%`;
}

function getNestedMetric(value: unknown, path: string[]) {
  let current = value;
  for (const key of path) {
    if (!isRecord(current)) {
      return null;
    }
    current = current[key];
  }
  return current;
}

function getWindowMetric(
  run: Record<string, unknown> | undefined,
  windowName: string,
  metricName: string
) {
  if (!run || !isRecord(run.metrics)) {
    return null;
  }
  const windows = run.metrics.windows;
  if (!isRecord(windows)) {
    return null;
  }
  const windowMetrics = windows[windowName];
  if (!isRecord(windowMetrics)) {
    return null;
  }
  const value = windowMetrics[metricName];
  return typeof value === "number" ? value : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
