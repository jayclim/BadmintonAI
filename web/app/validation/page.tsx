import fs from "node:fs";
import path from "node:path";
import { Suspense } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import ThemeToggle from "@/components/ThemeToggle";
import { BenchmarkSummary } from "@/components/Benchmark";
import { clipWindow, frameToTime } from "@/lib/playback";
import { buildReviewQueue } from "@/lib/review";
import { readRecovery } from "@/lib/recovery-data";
import type { IndexData, MatchData } from "@/lib/types";
import Explorer, { type Example } from "./Explorer";

export const metadata: Metadata = {
  title: "Shot recovery | COURTSIDE",
  description: "Compare shot detection and classification against human labels, then watch the contacts behind the numbers.",
};

function read<T>(...parts: string[]): T {
  return JSON.parse(fs.readFileSync(path.join(process.cwd(), "public", "data", ...parts), "utf8"));
}

// The official counts come from showcase. Only use unambiguous review pairs for footage.
// Keep one close alignment per label/prediction pair, without sending whole matches to the client.
function examplesFor(id: string): Example[] {
  const ai = read<MatchData>(id, "ai.json");
  const labels = read<MatchData>(id, "labels.json");
  if (labels.meta.contactFrameOffset == null) return [];
  const best = new Map<string, Example>();
  for (const { reference, stroke, rally } of buildReviewQueue(ai, labels)) {
    if (!reference || !rally.clip || reference.shot === stroke.shot) continue;
    const bounds = clipWindow(rally.clip);
    if (!bounds || stroke.f < bounds.start || stroke.f > bounds.end) continue;
    const pair = JSON.stringify([reference.shot, stroke.shot]);
    const delta = Math.abs(reference.f - stroke.f);
    if ((best.get(pair)?.delta ?? Infinity) <= delta) continue;
    best.set(pair, {
      id, source: "ai", label: reference.shot, prediction: stroke.shot, delta, clip: rally.clip,
      seconds: frameToTime(stroke.f + 0.5, bounds, ai.meta.fps),
      set: stroke.set, rally: stroke.rally, contact: stroke.br,
    });
  }
  // A tie or a claimed prediction can drop out of the review queue. A missed
  // example must have no candidate at all inside the six-frame matching window.
  const nearby = new Set<number>();
  for (const s of ai.strokes) {
    for (let f = s.f - 6; f <= s.f + 6; f++) nearby.add(f);
  }
  const rallies = new Map(labels.rallies.map(r => [`${r.set}:${r.rally}`, r]));
  for (const stroke of labels.strokes) {
    const pair = JSON.stringify([stroke.shot, null]);
    const frame = stroke.f + labels.meta.contactFrameOffset;
    if (best.has(pair) || nearby.has(frame)) continue;
    const rally = rallies.get(`${stroke.set}:${stroke.rally}`);
    const bounds = clipWindow(rally?.clip ?? null);
    if (!rally?.clip || !bounds || frame < bounds.start || frame > bounds.end) continue;
    best.set(pair, {
      id, source: "labels", label: stroke.shot, prediction: null, delta: null, clip: rally.clip,
      seconds: frameToTime(frame + 0.5, bounds, labels.meta.fps),
      set: stroke.set, rally: stroke.rally, contact: stroke.br,
    });
  }
  return [...best.values()];
}

export default function Validation() {
  const results = readRecovery(read<IndexData>("index.json"));
  return (
    <main className="max-w-6xl mx-auto w-full px-4 sm:px-7 pb-16">
      <nav className="flex items-center gap-5 py-6 border-b border-[var(--line)]">
        <Link href="/" className="font-bold text-xl tracking-tight">COURT<span className="text-ai">SIDE</span></Link>
        <Link href="/how/" className="text-mut hover:text-ink text-sm">How it works</Link>
        <ThemeToggle className="ml-auto" />
      </nav>
      {results ? (
        <Suspense fallback={<p role="status" className="text-mut py-12">Loading shot recovery…</p>}>
          <Explorer pooled={results.pooled} matches={results.matches.map(m => ({
            ...m, examples: examplesFor(m.id),
          }))} />
        </Suspense>
      ) : (
        <section className="py-12">
          <h1 className="text-3xl mb-4">Shot recovery</h1>
          <p>Full comparison data is unavailable. <Link className="underline" href="/#matches">Browse individual matches</Link></p>
        </section>
      )}
      <BenchmarkSummary />
    </main>
  );
}
