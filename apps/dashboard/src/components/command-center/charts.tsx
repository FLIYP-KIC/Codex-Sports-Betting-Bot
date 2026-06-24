"use client";

import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis
} from "recharts";
import type { PerformanceBreakdown, PerformancePoint } from "../../lib/data";

const axis = "rgba(232, 238, 245, 0.58)";
const grid = "rgba(255,255,255,0.08)";
const lime = "#c6ff2e";
const blue = "#60a5fa";
const red = "#ff4d4f";
const amber = "#fbbf24";
const purple = "#a78bfa";

export function UnitsOverTimeChart({ points }: { points: PerformancePoint[] }) {
  if (!points.length) return <div className="cc-chartEmpty">No settled actual bets for this window.</div>;
  return (
    <ResponsiveContainer width="100%" height={300}>
      <LineChart data={points} margin={{ top: 10, right: 18, bottom: 0, left: -16 }}>
        <CartesianGrid stroke={grid} strokeDasharray="3 3" />
        <XAxis dataKey="date" stroke={axis} tick={{ fontSize: 11 }} tickLine={false} />
        <YAxis yAxisId="units" stroke={axis} tick={{ fontSize: 11 }} tickLine={false} />
        <YAxis yAxisId="bankroll" orientation="right" hide domain={["dataMin - 20", "dataMax + 20"]} />
        <Tooltip content={<ChartTooltip />} />
        <Area yAxisId="units" type="monotone" dataKey="netUnits" stroke="none" fill="rgba(198,255,46,0.12)" />
        <Line yAxisId="units" type="monotone" dataKey="netUnits" name="Net Units" stroke={lime} strokeWidth={3} dot={false} />
        <Line yAxisId="bankroll" type="monotone" dataKey="bankroll" name="Bankroll" stroke={blue} strokeWidth={2} strokeDasharray="6 6" dot={false} />
      </LineChart>
    </ResponsiveContainer>
  );
}

export function BankrollChart({ points }: { points: PerformancePoint[] }) {
  if (!points.length) return <div className="cc-chartEmpty">No bankroll history yet.</div>;
  return (
    <ResponsiveContainer width="100%" height={280}>
      <AreaChart data={points} margin={{ top: 10, right: 16, bottom: 0, left: -10 }}>
        <defs>
          <linearGradient id="bankrollFill" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" stopColor={lime} stopOpacity={0.32} />
            <stop offset="100%" stopColor={lime} stopOpacity={0.02} />
          </linearGradient>
        </defs>
        <CartesianGrid stroke={grid} strokeDasharray="3 3" />
        <XAxis dataKey="date" stroke={axis} tick={{ fontSize: 11 }} tickLine={false} />
        <YAxis stroke={axis} tick={{ fontSize: 11 }} tickFormatter={(value) => `$${value}`} tickLine={false} />
        <Tooltip content={<ChartTooltip />} />
        <Area type="monotone" dataKey="bankroll" name="Bankroll" stroke={lime} strokeWidth={3} fill="url(#bankrollFill)" />
      </AreaChart>
    </ResponsiveContainer>
  );
}

export function DrawdownChart({ points }: { points: PerformancePoint[] }) {
  if (!points.length) return <div className="cc-chartEmpty">No drawdown data yet.</div>;
  return (
    <ResponsiveContainer width="100%" height={220}>
      <AreaChart data={points} margin={{ top: 10, right: 16, bottom: 0, left: -16 }}>
        <CartesianGrid stroke={grid} strokeDasharray="3 3" />
        <XAxis dataKey="date" stroke={axis} tick={{ fontSize: 11 }} tickLine={false} />
        <YAxis stroke={axis} tick={{ fontSize: 11 }} tickFormatter={(value) => `-${value}%`} tickLine={false} />
        <Tooltip content={<ChartTooltip />} />
        <Area type="monotone" dataKey="drawdownPct" name="Drawdown %" stroke={red} strokeWidth={2} fill="rgba(255,77,79,0.2)" />
      </AreaChart>
    </ResponsiveContainer>
  );
}

export function RoiChart({ points }: { points: PerformancePoint[] }) {
  if (!points.length) return <div className="cc-chartEmpty">No ROI data yet.</div>;
  return (
    <ResponsiveContainer width="100%" height={220}>
      <LineChart data={points} margin={{ top: 10, right: 16, bottom: 0, left: -16 }}>
        <CartesianGrid stroke={grid} strokeDasharray="3 3" />
        <XAxis dataKey="date" stroke={axis} tick={{ fontSize: 11 }} tickLine={false} />
        <YAxis stroke={axis} tick={{ fontSize: 11 }} tickFormatter={(value) => `${value}%`} tickLine={false} />
        <Tooltip content={<ChartTooltip />} />
        <Line type="monotone" dataKey="roiPct" name="ROI %" stroke={purple} strokeWidth={2.5} dot={false} />
      </LineChart>
    </ResponsiveContainer>
  );
}

export function BreakdownBars({ rows }: { rows: PerformanceBreakdown[] }) {
  const data = rows.slice(0, 6).map((row) => ({ ...row, name: row.label }));
  if (!data.length) return <div className="cc-chartEmpty">No breakdown data yet.</div>;
  return (
    <ResponsiveContainer width="100%" height={220}>
      <BarChart data={data} margin={{ top: 10, right: 16, bottom: 0, left: -16 }}>
        <CartesianGrid stroke={grid} strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="name" stroke={axis} tick={{ fontSize: 11 }} tickLine={false} />
        <YAxis stroke={axis} tick={{ fontSize: 11 }} tickLine={false} />
        <Tooltip content={<ChartTooltip />} />
        <Bar dataKey="units" name="Units" radius={[6, 6, 0, 0]}>
          {data.map((row) => (
            <Cell fill={row.units >= 0 ? lime : red} key={row.label} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

export function ResultsDonut({ rows }: { rows: Array<{ result: string; count: number }> }) {
  const data = rows.filter((row) => row.count > 0);
  if (!data.length) return <div className="cc-chartEmpty">No result data yet.</div>;
  const colors: Record<string, string> = { win: lime, loss: red, push: amber };
  return (
    <ResponsiveContainer width="100%" height={220}>
      <PieChart>
        <Tooltip content={<ChartTooltip />} />
        <Pie data={data} dataKey="count" nameKey="result" innerRadius={58} outerRadius={84} paddingAngle={3}>
          {data.map((row) => (
            <Cell fill={colors[row.result] ?? blue} key={row.result} />
          ))}
        </Pie>
      </PieChart>
    </ResponsiveContainer>
  );
}

function ChartTooltip({ active, payload, label }: { active?: boolean; payload?: Array<Record<string, unknown>>; label?: string }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="cc-chartTooltip">
      <strong>{label}</strong>
      {payload.map((item) => (
        <span key={String(item.name)}>
          {String(item.name)}: {formatChartValue(item.value)}
        </span>
      ))}
    </div>
  );
}

function formatChartValue(value: unknown) {
  if (typeof value !== "number") return String(value ?? "-");
  return Math.abs(value) >= 100 ? value.toFixed(0) : value.toFixed(2);
}
