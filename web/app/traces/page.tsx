"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { FilterBar, useFilters } from "@/components/filters";
import { Button, Card, DemoBanner, ErrorNote, ModelChip, StatusBadge } from "@/components/ui";
import { ModelRow, qs, Summary, TraceRow, useApi } from "@/lib/api";
import { fmtDateTime, fmtMs, fmtNum, fmtScore, fmtUSD } from "@/lib/format";

const PAGE = 50;

export default function Traces() {
  const { range, project } = useFilters();
  const [status, setStatus] = useState("");
  const [model, setModel] = useState("");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);

  useEffect(() => {
    const t = setTimeout(() => setQ(search), 300);
    return () => clearTimeout(t);
  }, [search]);
  useEffect(() => setPage(0), [range, project, status, model, q]);

  const traces = useApi<{ total: number; items: TraceRow[] }>(
    `/api/traces${qs({ range, project, status, model, q, limit: PAGE, offset: page * PAGE })}`,
  );
  const models = useApi<ModelRow[]>(`/api/models${qs({ range, project })}`);
  const summary = useApi<Summary>(`/api/summary${qs({ range, project })}`);
  const total = traces.data?.total ?? 0;

  const select = "rounded-md border border-line bg-surface px-2.5 py-1.5 text-sm";

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Traces</h1>
          <p className="text-sm text-ink-2">Each trace is one request through your app: every LLM call and step inside it.</p>
        </div>
        <FilterBar />
      </div>

      <ErrorNote error={traces.error} />
      <DemoBanner count={summary.data?.synthetic_count ?? 0} />

      <Card>
        <div className="mb-3 flex flex-wrap gap-2">
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search name, user or output…"
            className={`${select} w-72`}
          />
          <select value={status} onChange={(e) => setStatus(e.target.value)} className={select} aria-label="Status">
            <option value="">Any status</option>
            <option value="ok">OK</option>
            <option value="error">Has error</option>
            <option value="refusal">Has refusal</option>
          </select>
          <select value={model} onChange={(e) => setModel(e.target.value)} className={select} aria-label="Model">
            <option value="">Any model</option>
            {models.data?.map((m) => (
              <option key={m.model} value={m.model}>{m.model}</option>
            ))}
          </select>
          <span className="ml-auto self-center text-sm text-ink-2">{fmtNum(total)} traces</span>
        </div>

        <div className="overflow-x-auto">
          <table className="tnum w-full text-sm">
            <thead className="text-left text-xs text-ink-2">
              <tr>
                <th className="py-2 pr-3 font-medium">Time</th>
                <th className="py-2 pr-3 font-medium">Trace</th>
                <th className="py-2 pr-3 font-medium">User</th>
                <th className="py-2 pr-3 font-medium">Models</th>
                <th className="py-2 pr-3 text-right font-medium">LLM calls</th>
                <th className="py-2 pr-3 text-right font-medium">Duration</th>
                <th className="py-2 pr-3 text-right font-medium">Tokens in / out</th>
                <th className="py-2 pr-3 text-right font-medium">Cost</th>
                <th className="py-2 pr-3 text-right font-medium">Eval</th>
                <th className="py-2 font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {traces.data?.items.map((t) => (
                <tr key={t.id} className="border-t border-line hover:bg-hover">
                  <td className="whitespace-nowrap py-2 pr-3 text-ink-2">{fmtDateTime(t.started_at)}</td>
                  <td className="py-2 pr-3">
                    <Link href={`/traces/${t.id}`} className="font-medium hover:underline">{t.name}</Link>
                    <div className="text-xs text-ink-2">{t.project}</div>
                  </td>
                  <td className="py-2 pr-3 text-ink-2">{t.user_id ?? "–"}</td>
                  <td className="py-2 pr-3">
                    <div className="flex flex-col gap-0.5">{t.models.map((m) => <ModelChip key={m} model={m} />)}</div>
                  </td>
                  <td className="py-2 pr-3 text-right">{t.llm_calls}</td>
                  <td className="py-2 pr-3 text-right">{fmtMs(t.duration_ms)}</td>
                  <td className="py-2 pr-3 text-right">{fmtNum(t.input_tokens)} / {fmtNum(t.output_tokens)}</td>
                  <td className="py-2 pr-3 text-right">{fmtUSD(t.cost_usd)}</td>
                  <td className="py-2 pr-3 text-right">{fmtScore(t.eval_avg)}</td>
                  <td className="py-2"><StatusBadge status={t.status} /></td>
                </tr>
              ))}
              {traces.data?.items.length === 0 && (
                <tr><td colSpan={10} className="py-10 text-center text-ink-2">No traces match these filters</td></tr>
              )}
            </tbody>
          </table>
        </div>

        <div className="mt-3 flex items-center justify-end gap-2 text-sm">
          <span className="text-ink-2">
            {total ? `${page * PAGE + 1}–${Math.min(total, (page + 1) * PAGE)} of ${fmtNum(total)}` : ""}
          </span>
          <Button disabled={page === 0} onClick={() => setPage((p) => p - 1)}>Previous</Button>
          <Button disabled={(page + 1) * PAGE >= total} onClick={() => setPage((p) => p + 1)}>Next</Button>
        </div>
      </Card>
    </div>
  );
}
