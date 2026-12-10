"use client";

import { BudgetStrip } from "@/components/budget";
import { ChartCard } from "@/components/chart";
import { FilterBar, useFilters } from "@/components/filters";
import { Card, DemoBanner, ErrorNote, ModelChip, StatTile } from "@/components/ui";
import { ErrorRow, ModelRow, qs, Summary, Timeseries, useApi } from "@/lib/api";
import { modelColor, sortModels } from "@/lib/colors";
import { fmtBucket, fmtDateTime, fmtMs, fmtNum, fmtPct, fmtScore, fmtUSD, shortModel } from "@/lib/format";

export default function Overview() {
  const { range, project } = useFilters();
  const q = qs({ range, project });
  const summary = useApi<Summary>(`/api/summary${q}`);
  const ts = useApi<Timeseries>(`/api/timeseries${q}`);
  const models = useApi<ModelRow[]>(`/api/models${q}`);
  const errors = useApi<ErrorRow[]>(`/api/errors${q}`);

  const c = summary.data?.current;
  const p = summary.data?.previous;
  const step = ts.data?.step ?? 3600;
  const xf = (v: number) => fmtBucket(v, step);
  const modelKeys = sortModels(ts.data?.models ?? []);
  const points = (ts.data?.points ?? []).map((pt) => ({
    ...pt,
    ...Object.fromEntries(modelKeys.map((m) => [m, pt.cost_by_model[m] ?? 0])),
  }));

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Overview</h1>
          <p className="text-sm text-ink-2">Claude API traffic: spend, volume, latency, failures and quality.</p>
        </div>
        <FilterBar />
      </div>

      <ErrorNote error={summary.error} />
      <DemoBanner count={summary.data?.synthetic_count ?? 0} />
      <BudgetStrip />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
        <StatTile label="Cost" value={fmtUSD(c?.cost_usd)} current={c?.cost_usd} previous={p?.cost_usd} goodWhen="down" />
        <StatTile label="Requests" value={fmtNum(c?.requests)} current={c?.requests} previous={p?.requests} goodWhen="neutral" />
        <StatTile label="Error rate" value={fmtPct(c?.error_rate, 2)} current={c?.error_rate} previous={p?.error_rate} goodWhen="down" />
        <StatTile label="Latency p95" value={fmtMs(c?.latency_p95)} current={c?.latency_p95} previous={p?.latency_p95} goodWhen="down" hint="Successful calls only" />
        <StatTile label="Time to first token p50" value={fmtMs(c?.ttft_p50)} current={c?.ttft_p50} previous={p?.ttft_p50} goodWhen="down" hint="Streaming calls only" />
        <StatTile label="Cache hit rate" value={fmtPct(c?.cache_hit_rate)} current={c?.cache_hit_rate} previous={p?.cache_hit_rate} goodWhen="up" hint="Cache-read tokens / all input tokens" />
        <StatTile label="Eval score (1–5)" value={fmtScore(c?.eval_avg)} current={c?.eval_avg} previous={p?.eval_avg} goodWhen="up" />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCard
          title="Cost by model"
          subtitle="USD per interval"
          kind="stacked"
          data={points}
          xKey="ts"
          xFormat={xf}
          yFormat={fmtUSD}
          showTotal
          series={modelKeys.map((m) => ({ key: m, label: shortModel(m), color: modelColor(m) }))}
        />
        <ChartCard
          title="Requests"
          subtitle="LLM calls per interval"
          kind="stacked"
          data={points}
          xKey="ts"
          xFormat={xf}
          yFormat={(v) => fmtNum(v)}
          series={[{ key: "requests", label: "Requests", color: "var(--series-1)" }]}
        />
        <ChartCard
          title="Latency"
          subtitle="Successful calls, end to end and time to first token"
          kind="line"
          data={points}
          xKey="ts"
          xFormat={xf}
          yFormat={fmtMs}
          series={[
            { key: "latency_p95", label: "p95 latency", color: "var(--series-1)" },
            { key: "latency_p50", label: "p50 latency", color: "var(--series-2)" },
            { key: "ttft_p50", label: "p50 time to first token", color: "var(--series-3)" },
          ]}
        />
        <ChartCard
          title="Error rate"
          subtitle="Share of calls that raised an API error"
          kind="line"
          data={points}
          xKey="ts"
          xFormat={xf}
          yFormat={(v) => fmtPct(v, 1)}
          series={[{ key: "error_rate", label: "Error rate", color: "var(--series-1)" }]}
          empty="No errors in this range"
          curve="linear"
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Models" subtitle="Sorted by cost" className="lg:col-span-2">
          <div className="overflow-x-auto">
            <table className="tnum w-full text-sm">
              <thead className="text-left text-xs text-ink-2">
                <tr>
                  <th className="py-2 pr-3 font-medium">Model</th>
                  <th className="py-2 pr-3 text-right font-medium">Requests</th>
                  <th className="py-2 pr-3 text-right font-medium">Input tok</th>
                  <th className="py-2 pr-3 text-right font-medium">Output tok</th>
                  <th className="py-2 pr-3 text-right font-medium">Cache hit</th>
                  <th className="py-2 pr-3 text-right font-medium">p95</th>
                  <th className="py-2 pr-3 text-right font-medium">Errors</th>
                  <th className="py-2 text-right font-medium">Cost</th>
                </tr>
              </thead>
              <tbody>
                {models.data?.map((m) => (
                  <tr key={m.model} className="border-t border-line">
                    <td className="py-2 pr-3"><ModelChip model={m.model} /></td>
                    <td className="py-2 pr-3 text-right">{fmtNum(m.requests)}</td>
                    <td className="py-2 pr-3 text-right">{fmtNum(m.input_tokens + m.cache_read_tokens + m.cache_write_tokens)}</td>
                    <td className="py-2 pr-3 text-right">{fmtNum(m.output_tokens)}</td>
                    <td className="py-2 pr-3 text-right">{fmtPct(m.cache_hit_rate)}</td>
                    <td className="py-2 pr-3 text-right">{fmtMs(m.latency_p95)}</td>
                    <td className="py-2 pr-3 text-right">{fmtPct(m.error_rate, 2)}</td>
                    <td className="py-2 text-right font-semibold">{fmtUSD(m.cost_usd)}</td>
                  </tr>
                ))}
                {models.data?.length === 0 && (
                  <tr><td colSpan={8} className="py-6 text-center text-ink-2">No calls in this range</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </Card>
        <Card title="Errors by type">
          <ul className="space-y-3">
            {errors.data?.map((e) => (
              <li key={e.error_type} className="text-sm">
                <div className="flex justify-between">
                  <code className="font-semibold">{e.error_type}</code>
                  <span className="tnum">{e.count}</span>
                </div>
                <div className="truncate text-xs text-ink-2" title={e.sample}>{e.sample}</div>
                <div className="text-xs text-ink-2">last seen {fmtDateTime(e.last_seen)}</div>
              </li>
            ))}
            {errors.data?.length === 0 && <li className="text-sm text-ink-2">No errors in this range</li>}
          </ul>
        </Card>
      </div>
    </div>
  );
}
