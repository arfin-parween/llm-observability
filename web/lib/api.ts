"use client";

import { useCallback, useEffect, useState } from "react";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    if (!path) return;
    let live = true;
    setLoading(true);
    api<T>(path)
      .then((d) => live && (setData(d), setError(null)))
      .catch((e) => live && setError(String(e.message ?? e)))
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
  }, [path, tick]);

  return { data, error, loading, reload };
}

export function qs(params: Record<string, string | number | null | undefined>) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

// ---------------------------------------------------------------- types

export type Agg = {
  requests: number;
  errors: number;
  error_rate: number | null;
  cost_usd: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cache_hit_rate: number | null;
  latency_p50: number | null;
  latency_p95: number | null;
  ttft_p50: number | null;
  ttft_p95: number | null;
  eval_avg?: number | null;
};

export type Summary = { range: string; current: Agg; previous: Agg; synthetic_count: number };

export type Point = {
  ts: number;
  requests: number;
  errors: number;
  error_rate: number | null;
  cost_usd: number;
  cost_by_model: Record<string, number>;
  input_tokens: number;
  output_tokens: number;
  latency_p50: number | null;
  latency_p95: number | null;
  ttft_p50: number | null;
};

export type Timeseries = { step: number; models: string[]; points: Point[] };
export type ModelRow = Agg & { model: string };
export type ErrorRow = { error_type: string; count: number; last_seen: number; sample: string };

export type TraceRow = {
  id: string;
  name: string;
  project: string;
  user_id: string | null;
  started_at: number;
  duration_ms: number;
  span_count: number;
  llm_calls: number;
  cost_usd: number;
  input_tokens: number;
  output_tokens: number;
  models: string[];
  eval_avg: number | null;
  status: "ok" | "error" | "refusal";
};

export type EvalRow = { id: number; span_id: string; criterion: string; score: number; reasoning: string; judge_model: string; created_at: number };
export type FeedbackRow = { id: number; span_id: string; score: 1 | -1; comment: string | null; created_at: number };

export type Span = {
  id: string;
  trace_id: string;
  parent_id: string | null;
  name: string;
  kind: string;
  project: string;
  model: string | null;
  started_at: number;
  latency_ms: number;
  ttft_ms: number | null;
  streaming: boolean;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  speed: string | null;
  cost_usd: number | null;
  stop_reason: string | null;
  status: string;
  error_type: string | null;
  error_message: string | null;
  http_status: number | null;
  request_id: string | null;
  prompt_version: string | null;
  user_id: string | null;
  metadata: Record<string, unknown> | null;
  request: { params?: Record<string, unknown>; system?: unknown; messages?: { role: string; content: unknown }[]; tools?: string[] } | null;
  response: unknown;
  output: string | null;
  synthetic: number;
  evals: EvalRow[];
  feedback: FeedbackRow[];
};

export type TraceDetail = {
  trace: { id: string; name: string; project: string; user_id: string | null; started_at: number; ended_at: number; tags: string[]; metadata: Record<string, unknown> };
  spans: Span[];
};

export type BudgetLevel = "ok" | "trending_over" | "warning" | "over";

export type Budget = {
  id: number;
  name: string;
  project: string | null;
  period: "daily" | "monthly";
  limit_usd: number;
  thresholds: number[];
  webhook_url: string | null; // masked
  has_webhook: boolean;
  enabled: boolean;
  created_at: number;
  status: {
    period_start: number;
    period_end: number;
    spend_usd: number;
    percent_used: number;
    forecast_usd: number | null;
    level: BudgetLevel;
  };
  last_alert: Alert | null;
};

export type Alert = {
  id: number;
  budget_id: number;
  budget_name?: string;
  project?: string | null;
  period?: string;
  period_start: number;
  threshold: number;
  spend_usd: number;
  limit_usd: number;
  message: string;
  fired_at: number;
  delivery: "sent" | "failed" | "no webhook" | "pending";
  delivery_error: string | null;
};

export type EvalSummary = {
  criteria: string[];
  evaluated: number;
  unevaluated: number;
  judge_model: string;
  by_criterion: Record<string, number | null>;
  by_prompt_version: ({ prompt_version: string; count: number } & Record<string, number | string | null>)[];
  distribution: { score: string; count: number }[];
  daily: { ts: number; overall: number | null; count: number }[];
  feedback: { up: number; down: number };
  recent: {
    span_id: string;
    trace_id: string;
    name: string;
    model: string;
    prompt_version: string | null;
    started_at: number;
    judge_model: string;
    overall: number;
    scores: Record<string, number>;
    synthetic: number;
  }[];
  synthetic_count: number;
};
