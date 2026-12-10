export const fmtUSD = (v: number | null | undefined) => {
  if (v === null || v === undefined) return "–";
  if (v === 0) return "$0";
  if (Math.abs(v) < 0.01) return `$${v.toFixed(4)}`;
  if (Math.abs(v) < 100) return `$${v.toFixed(2)}`;
  return `$${Math.round(v).toLocaleString()}`;
};

export const fmtNum = (v: number | null | undefined) => {
  if (v === null || v === undefined) return "–";
  return new Intl.NumberFormat("en", { notation: v >= 10_000 ? "compact" : "standard", maximumFractionDigits: 1 }).format(v);
};

export const fmtMs = (v: number | null | undefined) => {
  if (v === null || v === undefined) return "–";
  if (v < 1000) return `${Math.round(v)} ms`;
  if (v < 60_000) return `${(v / 1000).toFixed(v < 10_000 ? 2 : 1)} s`;
  return `${(v / 60_000).toFixed(1)} min`;
};

export const fmtPct = (v: number | null | undefined, digits = 1) =>
  v === null || v === undefined ? "–" : `${(v * 100).toFixed(digits)}%`;

export const fmtScore = (v: number | null | undefined) => (v === null || v === undefined ? "–" : v.toFixed(2));

export const fmtDateTime = (ts: number) =>
  new Date(ts * 1000).toLocaleString("en", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

export function fmtBucket(ts: number, step: number) {
  const d = new Date(ts * 1000);
  if (step < 86400 && step <= 3600) return d.toLocaleTimeString("en", { hour: "2-digit", minute: "2-digit" });
  if (step < 86400) return d.toLocaleString("en", { month: "short", day: "numeric", hour: "2-digit" });
  return d.toLocaleDateString("en", { month: "short", day: "numeric" });
}

export const shortModel = (m: string | null | undefined) => (m ? m.replace(/^claude-/, "") : "unknown");
