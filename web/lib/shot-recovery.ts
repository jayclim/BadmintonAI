import type { Showcase } from "./types";

type Agreement = Showcase["agreement"] | undefined;

interface RecoveryCounts {
  labeled: number;
  matched: number;
  missed: number;
  correct: number;
  confused: number;
  /** Fraction of all labels recovered with the correct shot type. */
  recovery: number;
}

export interface ShotRecovery extends RecoveryCounts {
  shot: string;
  confusions: { pred: string; n: number }[];
}

export interface RecoverySummary extends RecoveryCounts {
  /** Labels outside the shot vocabulary still count in the denominator. */
  unmapped: number;
  /** These contacts were found but have no known type to compare. */
  unmappedMatched: number;
  shots: ShotRecovery[];
}

function count(n: number | undefined): n is number {
  return n !== undefined && Number.isSafeInteger(n) && n >= 0;
}

/** Pool integer counts, never the rounded percentages in the export. */
function summarize(agreements: NonNullable<Agreement>[]): RecoverySummary | null {
  let labeled = 0, matched = 0;
  const rows = new Map<string, { labeled: number; matched: number; predictions: Map<string, number> }>();
  for (const a of agreements) {
    if (!count(a.nLabel) || !a.nLabel || !count(a.nMatched) || a.nMatched > a.nLabel
      || !Array.isArray(a.recall) || !a.recall.length || !Array.isArray(a.confusion)) return null;
    labeled += a.nLabel;
    matched += a.nMatched;
    const seen = new Set<string>();
    for (const { shot, nLabel, n } of a.recall) {
      // Legacy files contain only the number matched. They cannot tell us how many were missed.
      if (!shot || seen.has(shot) || !count(nLabel) || !count(n) || n > nLabel) return null;
      seen.add(shot);
      const row = rows.get(shot) ?? { labeled: 0, matched: 0, predictions: new Map<string, number>() };
      row.labeled += nLabel;
      row.matched += n;
      rows.set(shot, row);
    }
    for (const { label, pred, n } of a.confusion) {
      const row = rows.get(label);
      if (!row || !seen.has(label) || !pred || !count(n)) return null;
      if (n) row.predictions.set(pred, (row.predictions.get(pred) ?? 0) + n);
    }
  }
  if (!labeled) return null;

  let correct = 0, confused = 0, unmapped = labeled, unmappedMatched = matched;
  const shots: ShotRecovery[] = [];
  for (const [shot, row] of rows) {
    if (!row.labeled && !row.predictions.size) continue;
    const hits = row.predictions.get(shot) ?? 0;
    const confusions = [...row.predictions]
      .filter(([pred]) => pred !== shot)
      .map(([pred, n]) => ({ pred, n }))
      .sort((a, b) => b.n - a.n || a.pred.localeCompare(b.pred));
    const wrong = confusions.reduce((total, cell) => total + cell.n, 0);
    if (hits + wrong !== row.matched) return null;
    correct += hits;
    confused += wrong;
    unmapped -= row.labeled;
    unmappedMatched -= row.matched;
    shots.push({ shot, labeled: row.labeled, matched: row.matched, missed: row.labeled - row.matched,
      correct: hits, confused: wrong, recovery: hits / row.labeled, confusions });
  }
  if (!shots.length || unmappedMatched < 0 || unmappedMatched > unmapped) return null;
  shots.sort((a, b) => b.recovery - a.recovery || a.shot.localeCompare(b.shot));
  return { labeled, matched, missed: labeled - matched, correct, confused,
    unmapped, unmappedMatched, recovery: correct / labeled, shots };
}

export function summarizeRecovery(agreement: Agreement): RecoverySummary | null {
  return agreement ? summarize([agreement]) : null;
}

/** Preserve unscored matches as null while pooling only matches with usable counts. */
export function aggregateRecovery(inputs: readonly { id: string; agreement: Agreement }[]) {
  const ids = new Set<string>();
  const available: NonNullable<Agreement>[] = [];
  const matches = inputs.map(({ id, agreement }) => {
    if (ids.has(id)) throw new Error("Shot recovery requires unique matches");
    ids.add(id);
    const summary = summarizeRecovery(agreement);
    if (summary && agreement) available.push(agreement);
    return { id, summary };
  });
  return { pooled: summarize(available), matches };
}
