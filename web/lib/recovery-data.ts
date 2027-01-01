// Server-only build data. Exclude AI-only matches and never silently pool partial exports.
import fs from "node:fs";
import path from "node:path";
import type { IndexData, Showcase } from "./types";
import { aggregateRecovery } from "./shot-recovery";

export function readRecovery(index: IndexData) {
  const labeled = index.matches.filter(m => m.sources.includes("labels") && m.sources.includes("ai"));
  const results = aggregateRecovery(labeled.map(({ id }) => {
    const file = path.join(process.cwd(), "public", "data", id, "showcase.json");
    const data: Showcase | null = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : null;
    return { id, agreement: data?.agreement };
  }));
  if (!results.pooled || results.matches.some(m => !m.summary)) return null;
  return {
    pooled: results.pooled,
    matches: labeled.map((m, i) => ({
      id: m.id, names: m.players.A + " vs " + m.players.B,
      summary: results.matches[i].summary!,
    })),
  };
}
