"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Button, Card, ErrorNote, ModelChip, StatusBadge } from "@/components/ui";
import { api, Span, TraceDetail, useApi } from "@/lib/api";
import { CRITERION_COLOR, criterionLabel, modelColor } from "@/lib/colors";
import { fmtDateTime, fmtMs, fmtNum, fmtUSD } from "@/lib/format";

type Node = Span & { depth: number };

function orderTree(spans: Span[]): Node[] {
  const ids = new Set(spans.map((s) => s.id));
  const children = new Map<string | null, Span[]>();
  for (const s of spans) {
    const key = s.parent_id && ids.has(s.parent_id) ? s.parent_id : null;
    children.set(key, [...(children.get(key) ?? []), s]);
  }
  const out: Node[] = [];
  const walk = (parent: string | null, depth: number) => {
    for (const s of (children.get(parent) ?? []).sort((a, b) => a.started_at - b.started_at)) {
      out.push({ ...s, depth });
      walk(s.id, depth + 1);
    }
  };
  walk(null, 0);
  return out;
}

function renderContent(content: unknown): string {
  if (content === null || content === undefined) return "";
  if (typeof content === "string") return content;
  if (Array.isArray(content))
    return content
      .map((b: any) =>
        b?.type === "text" ? b.text
        : b?.type === "tool_use" ? `[tool call ${b.name}] ${JSON.stringify(b.input)}`
        : b?.type === "tool_result" ? `[tool result] ${renderContent(b.content)}`
        : b?.type === "thinking" ? `[thinking] ${b.thinking ?? ""}`
        : JSON.stringify(b),
      )
      .join("\n");
  return JSON.stringify(content, null, 2);
}

function Waterfall({ nodes, t0, total, selected, onSelect }: {
  nodes: Node[]; t0: number; total: number; selected: string | null; onSelect: (id: string) => void;
}) {
  return (
    <div className="text-sm">
      <div className="mb-1 flex text-xs text-ink-2">
        <div className="w-72 shrink-0">Span</div>
        <div className="flex flex-1 justify-between"><span>0</span><span>{fmtMs(total)}</span></div>
        <div className="w-20 shrink-0 text-right">Duration</div>
      </div>
      {nodes.map((n) => {
        const left = ((n.started_at - t0) * 1000 / total) * 100;
        const width = Math.max((n.latency_ms / total) * 100, 0.4);
        const color = n.kind === "llm" ? modelColor(n.model) : "var(--neutral-mark)";
        return (
          <button
            key={n.id}
            onClick={() => onSelect(n.id)}
            className={`flex w-full items-center rounded py-1 text-left ${selected === n.id ? "bg-hover ring-1 ring-[var(--axis)]" : "hover:bg-hover"}`}
          >
            <div className="flex w-72 shrink-0 items-center gap-1.5 truncate" style={{ paddingLeft: n.depth * 14 + 4 }}>
              <span className="rounded bg-hover px-1 text-[10px] uppercase text-ink-2">{n.kind}</span>
              <span className="truncate">{n.name}</span>
              {n.status === "error" && <span className="text-xs font-semibold text-bad-text">✕ error</span>}
              {n.status === "refusal" && <span className="text-xs font-semibold">! refusal</span>}
            </div>
            <div className="relative h-4 flex-1">
              <div
                className="absolute top-0.5 h-3 rounded-sm"
                style={{
                  left: `${left}%`,
                  width: `${width}%`,
                  background: color,
                  outline: n.status === "error" ? "2px solid var(--critical)" : undefined,
                }}
              />
              {n.ttft_ms != null && (
                <div
                  title={`first token at ${fmtMs(n.ttft_ms)}`}
                  className="absolute top-0 h-4 w-0.5 bg-ink"
                  style={{ left: `${left + (n.ttft_ms / total) * 100}%` }}
                />
              )}
            </div>
            <div className="tnum w-20 shrink-0 text-right text-ink-2">{fmtMs(n.latency_ms)}</div>
          </button>
        );
      })}
      <p className="mt-2 text-xs text-ink-2">Bar color = model; gray = non-LLM step. The thin dark tick marks the first streamed token.</p>
    </div>
  );
}

function Field({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div>
      <div className="text-xs text-ink-2">{label}</div>
      <div className="tnum text-sm">{value ?? "–"}</div>
    </div>
  );
}

function Block({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-ink-2">{title}</div>
      <div className="max-h-80 overflow-auto rounded-lg border border-line bg-page p-3">{children}</div>
    </div>
  );
}

function SpanDetail({ span, onChanged }: { span: Span; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => setMsg(null), [span.id]);

  const runEval = async () => {
    setBusy(true);
    setMsg(null);
    try {
      await api(`/api/spans/${span.id}/eval`, { method: "POST" });
      onChanged();
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  };
  const sendFeedback = async (score: 1 | -1) => {
    await api(`/api/spans/${span.id}/feedback`, { method: "POST", body: JSON.stringify({ score }) });
    onChanged();
  };

  const req = span.request ?? {};
  const up = span.feedback.filter((f) => f.score === 1).length;
  const down = span.feedback.length - up;
  const evalAvg = span.evals.length ? span.evals.reduce((a, e) => a + e.score, 0) / span.evals.length : null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-3">
          <h2 className="text-base font-semibold">{span.name}</h2>
          <StatusBadge status={span.status} />
        </div>
        {span.kind === "llm" && (
          <div className="flex items-center gap-2">
            <Button onClick={() => sendFeedback(1)} aria-label="Good response">👍 {up}</Button>
            <Button onClick={() => sendFeedback(-1)} aria-label="Bad response">👎 {down}</Button>
          </div>
        )}
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {span.kind === "llm" && <Field label="Model" value={<ModelChip model={span.model} />} />}
        <Field label="Latency" value={fmtMs(span.latency_ms)} />
        {span.kind === "llm" && <Field label="Time to first token" value={span.streaming ? fmtMs(span.ttft_ms) : "not streamed"} />}
        {span.kind === "llm" && <Field label="Cost" value={fmtUSD(span.cost_usd)} />}
        {span.kind === "llm" && <Field label="Input tokens" value={fmtNum(span.input_tokens)} />}
        {span.kind === "llm" && <Field label="Cache read / write" value={`${fmtNum(span.cache_read_tokens)} / ${fmtNum(span.cache_write_tokens)}`} />}
        {span.kind === "llm" && <Field label="Output tokens" value={fmtNum(span.output_tokens)} />}
        {span.kind === "llm" && <Field label="Stop reason" value={span.stop_reason} />}
        {span.prompt_version && <Field label="Prompt version" value={span.prompt_version} />}
        {span.request_id && <Field label="Request ID" value={<code className="text-xs">{span.request_id}</code>} />}
        {req.tools && <Field label="Tools" value={req.tools.join(", ")} />}
      </div>

      {span.status === "error" && (
        <div className="rounded-lg border border-line p-3 text-sm">
          <div className="font-semibold text-bad-text">✕ {span.error_type}{span.http_status ? ` (HTTP ${span.http_status})` : ""}</div>
          <div className="mt-1 text-ink-2">{span.error_message}</div>
        </div>
      )}

      {req.system != null && (
        <Block title="System prompt"><pre className="content">{renderContent(req.system)}</pre></Block>
      )}
      {req.messages && (
        <Block title="Messages">
          <div className="space-y-3">
            {req.messages.map((m, i) => (
              <div key={i}>
                <div className="text-xs font-semibold text-ink-2">{m.role}</div>
                <pre className="content">{renderContent(m.content)}</pre>
              </div>
            ))}
          </div>
        </Block>
      )}
      {(span.output || span.response != null) && (
        <Block title="Response"><pre className="content">{span.output || renderContent(span.response)}</pre></Block>
      )}
      {span.kind !== "llm" && span.metadata && Object.keys(span.metadata).length > 0 && (
        <Block title="Metadata"><pre className="content">{JSON.stringify(span.metadata, null, 2)}</pre></Block>
      )}

      {span.kind === "llm" && span.status === "ok" && (
        <div>
          <div className="mb-2 flex items-center justify-between">
            <div className="text-xs font-semibold uppercase tracking-wide text-ink-2">
              Quality eval {evalAvg !== null && <span className="ml-1 normal-case text-ink">avg {evalAvg.toFixed(2)} / 5</span>}
            </div>
            <Button variant="primary" onClick={runEval} disabled={busy}>
              {busy ? "Judging…" : span.evals.length ? "Re-run eval" : "Run eval"}
            </Button>
          </div>
          {msg && <p className="mb-2 text-sm text-bad-text">{msg}</p>}
          {span.evals.length === 0 ? (
            <p className="text-sm text-ink-2">Not evaluated yet. Claude scores relevance, correctness, helpfulness and instruction following from 1 to 5.</p>
          ) : (
            <ul className="space-y-2">
              {span.evals.map((e) => (
                <li key={e.id} className="text-sm">
                  <div className="flex items-center gap-2">
                    <span aria-hidden className="h-2.5 w-2.5 rounded-sm" style={{ background: CRITERION_COLOR[e.criterion] }} />
                    <span className="w-40 font-medium">{criterionLabel(e.criterion)}</span>
                    <div className="h-2 w-32 rounded-full bg-hover" aria-hidden>
                      <div className="h-2 rounded-full" style={{ width: `${(e.score / 5) * 100}%`, background: CRITERION_COLOR[e.criterion] }} />
                    </div>
                    <span className="tnum font-semibold">{e.score}/5</span>
                  </div>
                  <p className="ml-[18px] text-xs text-ink-2">{e.reasoning}</p>
                </li>
              ))}
              <li className="text-xs text-ink-2">Judge: {span.evals[0].judge_model}</li>
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export default function TracePage() {
  const { id } = useParams<{ id: string }>();
  const { data, error, reload } = useApi<TraceDetail>(`/api/traces/${id}`);
  const [selected, setSelected] = useState<string | null>(null);

  const nodes = useMemo(() => (data ? orderTree(data.spans) : []), [data]);
  const t0 = nodes.length ? Math.min(...nodes.map((n) => n.started_at)) : 0;
  const end = nodes.length ? Math.max(...nodes.map((n) => n.started_at + n.latency_ms / 1000)) : 0;
  const total = Math.max((end - t0) * 1000, 1);

  useEffect(() => {
    if (!selected && nodes.length) setSelected((nodes.find((n) => n.kind === "llm") ?? nodes[0]).id);
  }, [nodes, selected]);

  const span = nodes.find((n) => n.id === selected);
  const llm = nodes.filter((n) => n.kind === "llm");

  return (
    <div className="space-y-5">
      <Link href="/traces" className="text-sm text-ink-2 hover:underline">← All traces</Link>
      <ErrorNote error={error} />
      {data && (
        <>
          <div>
            <h1 className="text-xl font-semibold">{data.trace.name}</h1>
            <p className="text-sm text-ink-2">
              {data.trace.project} · {fmtDateTime(data.trace.started_at)}
              {data.trace.user_id && <> · user {data.trace.user_id}</>} · <code className="text-xs">{data.trace.id}</code>
              {data.trace.metadata?.synthetic ? <> · <strong>synthetic demo data</strong></> : null}
            </p>
          </div>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <Card><Field label="Duration" value={fmtMs(total)} /></Card>
            <Card><Field label="LLM calls" value={llm.length} /></Card>
            <Card><Field label="Tokens in / out" value={`${fmtNum(llm.reduce((a, s) => a + s.input_tokens + s.cache_read_tokens + s.cache_write_tokens, 0))} / ${fmtNum(llm.reduce((a, s) => a + s.output_tokens, 0))}`} /></Card>
            <Card><Field label="Cost" value={fmtUSD(llm.reduce((a, s) => a + (s.cost_usd ?? 0), 0))} /></Card>
            <Card><Field label="Errors" value={nodes.filter((n) => n.status === "error").length} /></Card>
          </div>
          <Card title="Timeline">
            <Waterfall nodes={nodes} t0={t0} total={total} selected={selected} onSelect={setSelected} />
          </Card>
          {span && (
            <Card>
              <SpanDetail span={span} onChanged={reload} />
            </Card>
          )}
        </>
      )}
    </div>
  );
}
