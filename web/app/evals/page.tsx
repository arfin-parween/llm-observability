"use client";

import Link from "next/link";
import { useState } from "react";
import { ChartCard } from "@/components/chart";
import { FilterBar, useFilters } from "@/components/filters";
import { Button, Card, DemoBanner, ErrorNote, ModelChip, StatTile } from "@/components/ui";
import { api, EvalSummary, qs, useApi } from "@/lib/api";
import { CRITERION_COLOR, criterionLabel } from "@/lib/colors";
import { fmtBucket, fmtDateTime, fmtNum, fmtPct, fmtScore } from "@/lib/format";

export default function Evals() {
  const { range, project } = useFilters();
  const { data, error, reload } = useApi<EvalSummary>(`/api/evals/summary${qs({ range, project })}`);
  const [running, setRunning] = useState<string | null>(null);

  const criteria = data?.criteria ?? [];
  const criteriaSeries = criteria.map((c) => ({ key: c, label: criterionLabel(c), color: CRITERION_COLOR[c] ?? "var(--neutral-mark)" }));
  const overall = data
    ? (() => {
        const vals = Object.values(data.by_criterion).filter((v): v is number => v !== null);
        return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
      })()
    : null;
  const fbTotal = (data?.feedback.up ?? 0) + (data?.feedback.down ?? 0);

  const runBatch = async () => {
    setRunning("Queuing…");
    try {
      const r = await api<{ queued: number; judge_model: string }>("/api/evals/run", {
        method: "POST",
        body: JSON.stringify({ limit: 20, project: project || null }),
      });
      setRunning(`${r.queued} responses queued for ${r.judge_model}. Refresh in a minute to see scores.`);
      setTimeout(reload, 15000);
    } catch (e: any) {
      setRunning(`Failed: ${e.message}`);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Quality evals</h1>
          <p className="text-sm text-ink-2">
            LLM-as-judge scores (1–5) from {data?.judge_model ?? "Claude"}, plus thumbs up/down feedback from users.
          </p>
        </div>
        <FilterBar>
          <Button variant="primary" onClick={runBatch}>Evaluate latest 20</Button>
        </FilterBar>
      </div>
      {running && <p className="text-sm text-ink-2">{running}</p>}
      <ErrorNote error={error} />
      <DemoBanner count={data?.synthetic_count ?? 0} />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile label="Average score" value={fmtScore(overall)} goodWhen="neutral" />
        <StatTile label="Responses evaluated" value={fmtNum(data?.evaluated)} goodWhen="neutral" />
        <StatTile label="Not yet evaluated" value={fmtNum(data?.unevaluated)} goodWhen="neutral" />
        <StatTile
          label="Positive user feedback"
          value={fbTotal ? fmtPct((data?.feedback.up ?? 0) / fbTotal, 0) : "–"}
          goodWhen="neutral"
          hint={`${data?.feedback.up ?? 0} up, ${data?.feedback.down ?? 0} down`}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCard
          title="Score by prompt version"
          subtitle="Average per criterion; compare versions before rolling one out"
          kind="grouped"
          data={(data?.by_prompt_version ?? []) as any}
          xKey="prompt_version"
          yFormat={(v) => v.toFixed(1)}
          yDomain={[0, 5]}
          series={criteriaSeries}
        />
        <ChartCard
          title="Average score over time"
          subtitle="Mean of all criteria, per day"
          kind="line"
          data={data?.daily ?? []}
          xKey="ts"
          xFormat={(v) => fmtBucket(v, 86400)}
          yFormat={(v) => v.toFixed(2)}
          yDomain={[1, 5]}
          series={[{ key: "overall", label: "Average score", color: "var(--series-1)" }]}
        />
        <ChartCard
          title="Score distribution"
          subtitle="Responses by average score, rounded"
          kind="stacked"
          data={data?.distribution ?? []}
          xKey="score"
          yFormat={(v) => fmtNum(v)}
          series={[{ key: "count", label: "Responses", color: "var(--series-1)" }]}
        />
        <Card title="By criterion">
          <ul className="space-y-3 pt-1">
            {criteria.map((c) => {
              const v = data?.by_criterion[c] ?? null;
              return (
                <li key={c} className="flex items-center gap-3 text-sm">
                  <span className="w-44">{criterionLabel(c)}</span>
                  <div className="h-2.5 flex-1 rounded-full bg-hover" aria-hidden>
                    <div className="h-2.5 rounded-full" style={{ width: `${((v ?? 0) / 5) * 100}%`, background: CRITERION_COLOR[c] }} />
                  </div>
                  <span className="tnum w-12 text-right font-semibold">{fmtScore(v)}</span>
                </li>
              );
            })}
          </ul>
        </Card>
      </div>

      <Card title="Recent evaluations" subtitle="Lowest scores are the first place to look for prompt or retrieval problems">
        <div className="overflow-x-auto">
          <table className="tnum w-full text-sm">
            <thead className="text-left text-xs text-ink-2">
              <tr>
                <th className="py-2 pr-3 font-medium">Time</th>
                <th className="py-2 pr-3 font-medium">Call</th>
                <th className="py-2 pr-3 font-medium">Model</th>
                <th className="py-2 pr-3 font-medium">Prompt</th>
                {criteria.map((c) => (
                  <th key={c} className="py-2 pr-3 text-right font-medium">{criterionLabel(c)}</th>
                ))}
                <th className="py-2 text-right font-medium">Average</th>
              </tr>
            </thead>
            <tbody>
              {data?.recent.map((r) => (
                <tr key={r.span_id} className="border-t border-line hover:bg-hover">
                  <td className="whitespace-nowrap py-2 pr-3 text-ink-2">{fmtDateTime(r.started_at)}</td>
                  <td className="py-2 pr-3"><Link className="hover:underline" href={`/traces/${r.trace_id}`}>{r.name}</Link></td>
                  <td className="py-2 pr-3"><ModelChip model={r.model} /></td>
                  <td className="py-2 pr-3 text-ink-2">{r.prompt_version ?? "–"}</td>
                  {criteria.map((c) => (
                    <td key={c} className="py-2 pr-3 text-right">{r.scores[c] ?? "–"}</td>
                  ))}
                  <td className={`py-2 text-right font-semibold ${r.overall < 3 ? "text-bad-text" : ""}`}>{r.overall.toFixed(2)}</td>
                </tr>
              ))}
              {data?.recent.length === 0 && (
                <tr><td colSpan={5 + criteria.length} className="py-8 text-center text-ink-2">No evaluations in this range yet. Click “Evaluate latest 20”.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
