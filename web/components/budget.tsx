"use client";

import Link from "next/link";
import { Budget, BudgetLevel, useApi } from "@/lib/api";
import { fmtUSD } from "@/lib/format";

// Status colors are reserved for state and always ship with an icon + label.
export const LEVEL: Record<BudgetLevel, { color: string; icon: string; label: string; ink: string }> = {
  ok: { color: "var(--good)", icon: "✓", label: "On track", ink: "#fff" },
  trending_over: { color: "var(--serious)", icon: "↗", label: "Forecast over limit", ink: "#0b0b0b" },
  warning: { color: "var(--warning)", icon: "!", label: "Threshold reached", ink: "#0b0b0b" },
  over: { color: "var(--critical)", icon: "✕", label: "Over limit", ink: "#fff" },
};

export function LevelBadge({ level }: { level: BudgetLevel }) {
  const l = LEVEL[level];
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium">
      <span
        aria-hidden
        className="inline-flex h-4 w-4 items-center justify-center rounded-full text-[10px] font-bold"
        style={{ background: l.color, color: l.ink }}
      >
        {l.icon}
      </span>
      {l.label}
    </span>
  );
}

/** Spend bar: fill = spend so far, ticks = alert thresholds, hollow marker = end-of-period forecast. */
export function BudgetBar({ budget }: { budget: Budget }) {
  const { status: st, limit_usd: limit } = budget;
  const forecastPct = st.forecast_usd !== null ? (st.forecast_usd / limit) * 100 : null;
  const scale = Math.min(200, Math.max(100, st.percent_used, forecastPct ?? 0, ...budget.thresholds)) * 1.04;
  const x = (pct: number) => `${(Math.min(pct, 200) / scale) * 100}%`;

  return (
    <div className="pt-1 pb-5">
      <div className="relative h-3 rounded-full bg-hover">
        <div className="absolute inset-y-0 left-0 rounded-full" style={{ width: x(st.percent_used), background: LEVEL[st.level].color }} />
        {budget.thresholds.map((t) => (
          <div key={t} className="absolute -top-1 -bottom-1 w-px bg-ink-2" style={{ left: x(t) }}>
            <span className="tnum absolute top-5 -translate-x-1/2 text-[10px] text-ink-2">{t}%</span>
          </div>
        ))}
        {forecastPct !== null && (
          <div
            title={`Forecast: ${fmtUSD(st.forecast_usd)} by end of period`}
            className="absolute top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-ink bg-surface"
            style={{ left: x(forecastPct) }}
          />
        )}
      </div>
    </div>
  );
}

/** Overview strip: budgets that need attention. Renders nothing when all are fine. */
export function BudgetStrip() {
  const { data } = useApi<Budget[]>("/api/budgets");
  const hot = (data ?? []).filter((b) => b.enabled && b.status.level !== "ok");
  if (!hot.length) return null;
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-lg border border-line bg-surface px-4 py-2.5 text-sm">
      <span className="font-semibold">Budgets</span>
      {hot.map((b) => (
        <Link key={b.id} href="/budgets" className="flex items-center gap-2 hover:underline">
          <LevelBadge level={b.status.level} />
          <span>
            {b.name}: <span className="tnum">{fmtUSD(b.status.spend_usd)}</span> of{" "}
            <span className="tnum">{fmtUSD(b.limit_usd)}</span>
            <span className="text-ink-2"> ({b.status.percent_used.toFixed(0)}%)</span>
          </span>
        </Link>
      ))}
    </div>
  );
}
