"use client";

import { useState } from "react";
import { BudgetBar, LevelBadge } from "@/components/budget";
import { Button, Card, ErrorNote } from "@/components/ui";
import { Alert, api, Budget, useApi } from "@/lib/api";
import { fmtDateTime, fmtUSD } from "@/lib/format";

type Form = {
  name: string;
  project: string;
  period: "daily" | "monthly";
  limit_usd: string;
  thresholds: string;
  webhook_url: string;
  clearWebhook: boolean;
};

const EMPTY: Form = { name: "", project: "", period: "daily", limit_usd: "", thresholds: "50, 80, 100", webhook_url: "", clearWebhook: false };

function BudgetForm({ initial, editing, projects, onDone, onCancel }: {
  initial: Form;
  editing: Budget | null;
  projects: string[];
  onDone: () => void;
  onCancel: () => void;
}) {
  const [f, setF] = useState<Form>(initial);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof Form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF({ ...f, [k]: e.target.type === "checkbox" ? (e.target as HTMLInputElement).checked : e.target.value });

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const thresholds = f.thresholds.split(/[,\s]+/).filter(Boolean).map(Number);
    if (thresholds.some((t) => !Number.isFinite(t) || t <= 0)) return setErr("Thresholds must be positive numbers, e.g. 50, 80, 100");
    const body: Record<string, unknown> = {
      name: f.name.trim(),
      project: f.project || null,
      period: f.period,
      limit_usd: Number(f.limit_usd),
      thresholds,
    };
    // Webhook: blank while editing keeps the stored one; "Remove" clears it.
    if (f.clearWebhook) body.webhook_url = "";
    else if (f.webhook_url.trim() || !editing) body.webhook_url = f.webhook_url.trim() || null;

    setBusy(true);
    setErr(null);
    try {
      await api(editing ? `/api/budgets/${editing.id}` : "/api/budgets", {
        method: editing ? "PATCH" : "POST",
        body: JSON.stringify(body),
      });
      onDone();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  const input = "w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-sm";
  return (
    <form onSubmit={submit} className="grid gap-3 md:grid-cols-6">
      <label className="text-xs text-ink-2 md:col-span-2">
        Name
        <input required value={f.name} onChange={set("name")} placeholder="Support bot daily" className={input} />
      </label>
      <label className="text-xs text-ink-2">
        Project
        <select value={f.project} onChange={set("project")} className={input}>
          <option value="">All projects</option>
          {[...new Set([...projects, ...(f.project ? [f.project] : [])])].map((p) => (
            <option key={p} value={p}>{p}</option>
          ))}
        </select>
      </label>
      <label className="text-xs text-ink-2">
        Period (UTC)
        <select value={f.period} onChange={set("period")} className={input}>
          <option value="daily">Daily</option>
          <option value="monthly">Monthly</option>
        </select>
      </label>
      <label className="text-xs text-ink-2">
        Limit (USD)
        <input required type="number" min="0.01" step="0.01" value={f.limit_usd} onChange={set("limit_usd")} placeholder="50" className={input} />
      </label>
      <label className="text-xs text-ink-2">
        Alert at (% of limit)
        <input value={f.thresholds} onChange={set("thresholds")} className={input} />
      </label>
      <label className="text-xs text-ink-2 md:col-span-4">
        Webhook URL (Slack, Discord or any endpoint that accepts JSON)
        <input
          type="url"
          value={f.webhook_url}
          onChange={set("webhook_url")}
          disabled={f.clearWebhook}
          placeholder={editing?.has_webhook ? "Leave blank to keep the current webhook" : "https://hooks.slack.com/services/…"}
          className={input}
        />
      </label>
      <div className="flex items-end gap-3 md:col-span-2">
        {editing?.has_webhook && (
          <label className="flex items-center gap-1.5 pb-2 text-xs text-ink-2">
            <input type="checkbox" checked={f.clearWebhook} onChange={set("clearWebhook")} /> Remove webhook
          </label>
        )}
        <div className="ml-auto flex gap-2">
          <Button type="button" onClick={onCancel}>Cancel</Button>
          <Button type="submit" variant="primary" disabled={busy}>{editing ? "Save" : "Create budget"}</Button>
        </div>
      </div>
      {err && <p className="text-sm text-bad-text md:col-span-6">{err}</p>}
    </form>
  );
}

function BudgetCard({ b, onEdit, onChanged }: { b: Budget; onEdit: () => void; onChanged: () => void }) {
  const [note, setNote] = useState<string | null>(null);
  const st = b.status;
  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setNote(null);
    try {
      await fn();
      if (ok) setNote(ok);
      onChanged();
    } catch (e: any) {
      setNote(`Failed: ${e.message}`);
    }
  };
  const periodEnd = b.period === "daily" ? "end of day" : "end of month";

  return (
    <Card className={b.enabled ? "" : "opacity-60"}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-3">
            <h2 className="font-semibold">{b.name}</h2>
            {b.enabled ? <LevelBadge level={st.level} /> : <span className="text-xs text-ink-2">Paused</span>}
          </div>
          <p className="text-xs text-ink-2">
            {b.project ?? "All projects"} · {b.period === "daily" ? "Daily" : "Monthly"} (UTC) · alerts at {b.thresholds.join("%, ")}%
            {" · "}
            {b.has_webhook ? <>webhook <code>{b.webhook_url}</code></> : "no webhook (alerts are recorded here only)"}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {b.has_webhook && <Button onClick={() => run(() => api(`/api/budgets/${b.id}/test`, { method: "POST" }), "Test alert sent.")}>Send test</Button>}
          <Button onClick={() => run(() => api(`/api/budgets/${b.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !b.enabled }) }))}>
            {b.enabled ? "Pause" : "Resume"}
          </Button>
          <Button onClick={onEdit}>Edit</Button>
          <Button
            onClick={() => confirm(`Delete budget "${b.name}" and its alert history?`) && run(() => api(`/api/budgets/${b.id}`, { method: "DELETE" }))}
          >
            Delete
          </Button>
        </div>
      </div>

      <div className="mt-4 flex flex-wrap items-baseline gap-x-6 gap-y-1">
        <div>
          <span className="tnum text-2xl font-semibold">{fmtUSD(st.spend_usd)}</span>
          <span className="text-sm text-ink-2"> of {fmtUSD(b.limit_usd)} · {st.percent_used.toFixed(0)}% used</span>
        </div>
        <div className="text-sm text-ink-2">
          {st.forecast_usd !== null ? (
            <>Forecast <span className="tnum font-medium text-ink">{fmtUSD(st.forecast_usd)}</span> by {periodEnd}</>
          ) : (
            "Forecast appears once 5% of the period has passed"
          )}
        </div>
      </div>
      <div className="mt-2">
        <BudgetBar budget={b} />
      </div>
      <div className="flex flex-wrap justify-between gap-2 text-xs text-ink-2">
        <span>
          {b.last_alert
            ? `Last alert: ${b.last_alert.threshold}% at ${fmtDateTime(b.last_alert.fired_at)} (${b.last_alert.delivery})`
            : "No alerts yet"}
        </span>
        <span>Bar: filled = spent so far · ticks = alert thresholds · ○ = forecast</span>
      </div>
      {note && <p className="mt-2 text-sm">{note}</p>}
    </Card>
  );
}

const DELIVERY: Record<string, { icon: string; cls: string; label: string }> = {
  sent: { icon: "✓", cls: "text-good-text", label: "Sent" },
  failed: { icon: "✕", cls: "text-bad-text", label: "Failed" },
  "no webhook": { icon: "–", cls: "text-ink-2", label: "No webhook" },
  pending: { icon: "…", cls: "text-ink-2", label: "Sending" },
};

export default function Budgets() {
  const budgets = useApi<Budget[]>("/api/budgets");
  const alerts = useApi<Alert[]>("/api/alerts");
  const { data: projects } = useApi<string[]>("/api/projects");
  const [editing, setEditing] = useState<Budget | "new" | null>(null);

  const reload = () => {
    budgets.reload();
    alerts.reload();
  };
  const formInitial = (b: Budget): Form => ({
    name: b.name,
    project: b.project ?? "",
    period: b.period,
    limit_usd: String(b.limit_usd),
    thresholds: b.thresholds.join(", "),
    webhook_url: "",
    clearWebhook: false,
  });

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Budgets</h1>
          <p className="text-sm text-ink-2">
            Spending limits per project. Checked every minute; each threshold alerts once per period.
          </p>
        </div>
        {editing === null && <Button variant="primary" onClick={() => setEditing("new")}>New budget</Button>}
      </div>

      <ErrorNote error={budgets.error} />

      {editing !== null && (
        <Card title={editing === "new" ? "New budget" : `Edit “${editing.name}”`}>
          <BudgetForm
            key={editing === "new" ? "new" : editing.id}
            initial={editing === "new" ? EMPTY : formInitial(editing)}
            editing={editing === "new" ? null : editing}
            projects={projects ?? []}
            onCancel={() => setEditing(null)}
            onDone={() => {
              setEditing(null);
              reload();
            }}
          />
        </Card>
      )}

      {budgets.data?.length === 0 && editing === null && (
        <Card>
          <div className="py-8 text-center text-sm text-ink-2">
            No budgets yet. Create one to get a Slack or Discord message when spend crosses 50%, 80% and 100% of a daily or monthly limit.
          </div>
        </Card>
      )}

      <div className="space-y-4">
        {budgets.data?.map((b) => (
          <BudgetCard key={b.id} b={b} onEdit={() => setEditing(b)} onChanged={reload} />
        ))}
      </div>

      <Card title="Alert history" subtitle="Most recent first">
        <div className="overflow-x-auto">
          <table className="tnum w-full text-sm">
            <thead className="text-left text-xs text-ink-2">
              <tr>
                <th className="py-2 pr-3 font-medium">Time</th>
                <th className="py-2 pr-3 font-medium">Budget</th>
                <th className="py-2 pr-3 text-right font-medium">Threshold</th>
                <th className="py-2 pr-3 text-right font-medium">Spend / limit</th>
                <th className="py-2 font-medium">Delivery</th>
              </tr>
            </thead>
            <tbody>
              {alerts.data?.map((a) => {
                const d = DELIVERY[a.delivery] ?? DELIVERY.pending;
                return (
                  <tr key={a.id} className="border-t border-line">
                    <td className="whitespace-nowrap py-2 pr-3 text-ink-2">{fmtDateTime(a.fired_at)}</td>
                    <td className="py-2 pr-3">
                      {a.budget_name}
                      <div className="text-xs text-ink-2">{a.project ?? "All projects"} · {a.period}</div>
                    </td>
                    <td className="py-2 pr-3 text-right">{a.threshold}%</td>
                    <td className="py-2 pr-3 text-right">{fmtUSD(a.spend_usd)} / {fmtUSD(a.limit_usd)}</td>
                    <td className={`py-2 ${d.cls}`} title={a.delivery_error ?? undefined}>
                      <span aria-hidden>{d.icon}</span> {d.label}
                      {a.delivery_error && <div className="max-w-md truncate text-xs text-ink-2">{a.delivery_error}</div>}
                    </td>
                  </tr>
                );
              })}
              {alerts.data?.length === 0 && (
                <tr><td colSpan={5} className="py-6 text-center text-ink-2">No alerts have fired</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
