"use client";

import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Card, Empty } from "./ui";

export type Series = { key: string; label: string; color: string };
type Row = Record<string, any>;

type Props = {
  title: string;
  subtitle?: string;
  kind: "stacked" | "grouped" | "line";
  data: Row[];
  series: Series[];
  xKey: string;
  xFormat?: (v: any) => string;
  yFormat?: (v: number) => string;
  yDomain?: [number | "auto", number | "auto"];
  height?: number;
  showTotal?: boolean;
  empty?: string;
  curve?: "monotone" | "linear";
};

const axisTick = { fill: "var(--ink-2)", fontSize: 11 };

function Legend({ series }: { series: Series[] }) {
  if (series.length < 2) return null;
  return (
    <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
      {series.map((s) => (
        <li key={s.key} className="flex items-center gap-1.5">
          <span aria-hidden className="h-2.5 w-2.5 rounded-sm" style={{ background: s.color }} />
          {s.label}
        </li>
      ))}
    </ul>
  );
}

function Tip({ active, payload, label, series, xFormat, yFormat, showTotal }: any) {
  if (!active || !payload?.length) return null;
  const rows = series
    .map((s: Series) => ({ ...s, value: payload.find((p: any) => p.dataKey === s.key)?.value }))
    .filter((r: any) => r.value !== undefined && r.value !== null);
  const total = rows.reduce((a: number, r: any) => a + (Number(r.value) || 0), 0);
  return (
    <div className="min-w-40 rounded-lg border border-line bg-surface px-3 py-2 text-xs shadow-lg">
      <div className="mb-1 font-semibold">{xFormat ? xFormat(label) : label}</div>
      {rows.map((r: any) => (
        <div key={r.key} className="flex items-center justify-between gap-4 py-0.5">
          <span className="flex items-center gap-1.5 text-ink-2">
            <span aria-hidden className="h-2 w-2 rounded-sm" style={{ background: r.color }} />
            {r.label}
          </span>
          <span className="tnum">{yFormat ? yFormat(r.value) : r.value}</span>
        </div>
      ))}
      {showTotal && rows.length > 1 && (
        <div className="mt-1 flex justify-between border-t border-line pt-1 font-semibold">
          <span>Total</span>
          <span className="tnum">{yFormat ? yFormat(total) : total}</span>
        </div>
      )}
    </div>
  );
}

export function ChartCard(props: Props) {
  const { title, subtitle, kind, data, series, xKey, xFormat, yFormat, yDomain, height = 220, showTotal, empty, curve = "monotone" } = props;
  const [asTable, setAsTable] = useState(false);
  const hasData = data.some((d) => series.some((s) => d[s.key] !== null && d[s.key] !== undefined && d[s.key] !== 0));

  const toggle = (
    <button
      onClick={() => setAsTable((t) => !t)}
      className="rounded px-2 py-0.5 text-xs text-ink-2 hover:bg-hover"
      aria-pressed={asTable}
    >
      {asTable ? "Chart" : "Table"}
    </button>
  );

  const common = {
    data,
    margin: { top: 8, right: 8, bottom: 0, left: 0 },
  };
  const axes = (
    <>
      <CartesianGrid vertical={false} stroke="var(--grid)" />
      <XAxis
        dataKey={xKey}
        tickFormatter={xFormat}
        tick={axisTick}
        axisLine={{ stroke: "var(--axis)" }}
        tickLine={false}
        minTickGap={24}
      />
      <YAxis
        tickFormatter={yFormat}
        tick={axisTick}
        axisLine={false}
        tickLine={false}
        width={56}
        domain={yDomain ?? [0, "auto"]}
        allowDecimals
      />
    </>
  );
  const tip = (cursor: object) => (
    <Tooltip
      cursor={cursor}
      content={<Tip series={series} xFormat={xFormat} yFormat={yFormat} showTotal={showTotal} />}
      isAnimationActive={false}
    />
  );

  return (
    <Card title={title} subtitle={subtitle} actions={toggle}>
      {!hasData ? (
        <div style={{ height }}>
          <Empty>{empty ?? "No data in this range"}</Empty>
        </div>
      ) : asTable ? (
        <div className="overflow-auto" style={{ maxHeight: height + 24 }}>
          <table className="tnum w-full text-xs">
            <thead className="sticky top-0 bg-surface text-left text-ink-2">
              <tr>
                <th className="py-1 pr-3 font-medium">{xKey === "ts" ? "Time" : "Category"}</th>
                {series.map((s) => (
                  <th key={s.key} className="py-1 pr-3 text-right font-medium">
                    {s.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.map((d, i) => (
                <tr key={i} className="border-t border-line">
                  <td className="py-1 pr-3">{xFormat ? xFormat(d[xKey]) : d[xKey]}</td>
                  {series.map((s) => (
                    <td key={s.key} className="py-1 pr-3 text-right">
                      {d[s.key] === null || d[s.key] === undefined ? "â€“" : yFormat ? yFormat(Number(d[s.key])) : d[s.key]}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <>
          <Legend series={series} />
          <ResponsiveContainer width="100%" height={height}>
            {kind === "line" ? (
              <LineChart {...common}>
                {axes}
                {tip({ stroke: "var(--axis)", strokeWidth: 1 })}
                {series.map((s) => (
                  <Line
                    key={s.key}
                    dataKey={s.key}
                    name={s.label}
                    type={curve}
                    stroke={s.color}
                    strokeWidth={2}
                    dot={false}
                    activeDot={{ r: 4, stroke: "var(--surface)", strokeWidth: 2 }}
                    connectNulls
                    isAnimationActive={false}
                  />
                ))}
              </LineChart>
            ) : (
              <BarChart {...common} barCategoryGap={kind === "grouped" ? "20%" : "15%"} barGap={2}>
                {axes}
                {tip({ fill: "var(--hover)" })}
                {series.map((s, i) => (
                  <Bar
                    key={s.key}
                    dataKey={s.key}
                    name={s.label}
                    stackId={kind === "stacked" ? "a" : undefined}
                    fill={s.color}
                    stroke="var(--surface)"
                    strokeWidth={kind === "stacked" ? 1 : 0}
                    radius={kind === "grouped" || i === series.length - 1 ? [4, 4, 0, 0] : 0}
                    maxBarSize={kind === "grouped" ? 18 : 28}
                    isAnimationActive={false}
                  />
                ))}
              </BarChart>
            )}
          </ResponsiveContainer>
        </>
      )}
    </Card>
  );
}
