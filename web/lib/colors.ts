// Color follows the entity, never its rank: each model owns a fixed categorical slot,
// so filtering never repaints the survivors. Models outside the list use a neutral mark.
const MODEL_ORDER = [
  "claude-opus-5-5",
  "claude-sonnet-5-5",
  "claude-haiku-5-5",
  "claude-fable-5-2",
  "claude-opus-5",
  "claude-sonnet-5",
  "claude-opus-4-8",
  "claude-haiku-4-5",
];

export function modelColor(model: string | null | undefined): string {
  const i = MODEL_ORDER.indexOf(model ?? "");
  return i === -1 ? "var(--neutral-mark)" : `var(--series-${i + 1})`;
}

export function sortModels(models: string[]): string[] {
  const rank = (m: string) => {
    const i = MODEL_ORDER.indexOf(m);
    return i === -1 ? 99 : i;
  };
  return [...models].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
}

export const CRITERION_COLOR: Record<string, string> = {
  relevance: "var(--series-1)",
  correctness: "var(--series-2)",
  helpfulness: "var(--series-3)",
  instruction_following: "var(--series-4)",
};

export const criterionLabel = (c: string) => c.replace(/_/g, " ").replace(/^\w/, (s) => s.toUpperCase());
