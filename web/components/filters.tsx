"use client";

import { createContext, useContext, useEffect, useState } from "react";
import { useApi } from "@/lib/api";

export type RangeKey = "1h" | "24h" | "7d" | "30d";
export const RANGES: { key: RangeKey; label: string }[] = [
  { key: "1h", label: "1h" },
  { key: "24h", label: "24h" },
  { key: "7d", label: "7d" },
  { key: "30d", label: "30d" },
];

type Filters = { range: RangeKey; project: string; setRange: (r: RangeKey) => void; setProject: (p: string) => void };
const Ctx = createContext<Filters | null>(null);

export function FiltersProvider({ children }: { children: React.ReactNode }) {
  const [range, setRangeState] = useState<RangeKey>("24h");
  const [project, setProjectState] = useState("");

  useEffect(() => {
    // URL (?range=30d&project=x) wins over the last saved choice, so links are shareable.
    const url = new URLSearchParams(window.location.search);
    const saved = JSON.parse(localStorage.getItem("llmobs.filters") ?? "{}");
    const r = url.get("range") ?? saved.range;
    if (r && RANGES.some((x) => x.key === r)) setRangeState(r as RangeKey);
    const p = url.get("project") ?? saved.project;
    if (p !== undefined && p !== null) setProjectState(p);
  }, []);

  const persist = (r: RangeKey, p: string) => localStorage.setItem("llmobs.filters", JSON.stringify({ range: r, project: p }));
  const setRange = (r: RangeKey) => (setRangeState(r), persist(r, project));
  const setProject = (p: string) => (setProjectState(p), persist(range, p));

  return <Ctx.Provider value={{ range, project, setRange, setProject }}>{children}</Ctx.Provider>;
}

export function useFilters() {
  const c = useContext(Ctx);
  if (!c) throw new Error("useFilters outside FiltersProvider");
  return c;
}

/** One filter row above the charts: project + time range. */
export function FilterBar({ children }: { children?: React.ReactNode }) {
  const { range, project, setRange, setProject } = useFilters();
  const { data: projects } = useApi<string[]>("/api/projects");

  return (
    <div className="flex flex-wrap items-center gap-3">
      <label className="flex items-center gap-2 text-sm text-ink-2">
        Project
        <select
          value={project}
          onChange={(e) => setProject(e.target.value)}
          className="rounded-md border border-line bg-surface px-2.5 py-1.5 text-sm text-ink"
        >
          <option value="">All projects</option>
          {projects?.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
      </label>
      <div role="radiogroup" aria-label="Time range" className="flex rounded-md border border-line bg-surface p-0.5">
        {RANGES.map((r) => (
          <button
            key={r.key}
            role="radio"
            aria-checked={range === r.key}
            onClick={() => setRange(r.key)}
            className={`rounded px-3 py-1 text-sm ${range === r.key ? "bg-ink text-surface font-semibold" : "text-ink-2 hover:bg-hover"}`}
          >
            {r.label}
          </button>
        ))}
      </div>
      {children}
    </div>
  );
}
