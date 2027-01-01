import fs from "node:fs";
import path from "node:path";
import type { IndexData } from "@/lib/types";
import type { DoublesIndex } from "@/lib/doubles";

export function readIndex(): IndexData {
  const p = path.join(process.cwd(), "public", "data", "index.json");
  return JSON.parse(fs.readFileSync(p, "utf-8"));
}

export function readDoublesIndex(): DoublesIndex {
  const p = path.join(process.cwd(), "public", "data", "doubles_index.json");
  if (!fs.existsSync(p)) return { matches: [] };
  return JSON.parse(fs.readFileSync(p, "utf-8"));
}
