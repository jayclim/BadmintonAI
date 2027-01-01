import Link from "next/link";
import result from "@/public/data/benchmark.json";
import { RecoveryBar, RecoveryLegend } from "./RecoveryBar";

type TestMatch = {
  id: string; tournament: string; round: string; correct: number; labels: number;
  missed: number; wrongType: number; unknown: number; unknownMatched: number;
  shots: { shot: string; labeled: number; correct: number; confused: number; missed: number }[];
};

const tests: TestMatch[] = result.matches;
const rate = (row: TestMatch) => (100 * row.correct / row.labels).toFixed(1) + "%";

export function MatchBenchmark({ id }: { id: string }) {
  const row = tests.find(m => m.id === id);
  if (!row) return <p className="text-mut">No label comparison is available for this match.</p>;
  return (
    <div className="flex flex-wrap gap-x-5 gap-y-2 items-center flex-1 min-w-0 basis-full">
      <div className="bignum text-[2.6rem] text-ai">{rate(row)}</div>
      <div className="flex-1 min-w-[12rem]">
        <h2 className="text-base">Shot recovery on a new match</h2>
        <p className="text-mut mt-1">
          <strong className="text-ink">{row.correct} of {row.labels}</strong> labeled strokes recovered.
          The model missed {row.missed} contacts and misclassified {row.wrongType}.
          {row.unknownMatched > 0 && <span> Matched contacts without a known type totaled {row.unknownMatched}.</span>}
        </p>
        <p className="text-mut mt-2">The shot classifier trained on the four reference matches.
          This match’s labels were used for evaluation only. The dashboard shows video predictions.</p>
      </div>
      <details className="w-full pt-2">
        <summary className="cursor-pointer font-semibold hover:underline underline-offset-4 py-2">Shot recovery by type</summary>
        <div className="mt-2 mb-3"><RecoveryLegend /></div>
        <div className="grid sm:grid-flow-col sm:grid-rows-5 sm:grid-cols-2 gap-x-10">
          {row.shots.map(s => (
            <div key={s.shot} className="grid grid-cols-[4.7rem_1fr_3.6rem_3rem] items-center gap-2 py-2 border-t border-[var(--line-soft)] tabular-nums">
              <span className="first-letter:uppercase">{s.shot}</span>
              <RecoveryBar row={s} />
              <span className="sr-only">{s.confused} wrong type, {s.missed} missed</span>
              <span className="text-right text-mut">{s.correct}/{s.labeled}</span>
              <strong className="text-right">{(100 * s.correct / s.labeled).toFixed(1)}%</strong>
            </div>
          ))}
        </div>
        <p className="text-mut mt-3">The overall rate also includes {row.unknown} strokes without a known shot type.
          Individual reference clips are unavailable for this match.</p>
      </details>
    </div>
  );
}

export function BenchmarkSummary() {
  if (!tests.length) return null;
  return (
    <section aria-labelledby="new-matches" className="mt-9 pt-6 border-t border-[var(--line)]">
      <div className="flex items-baseline gap-2 flex-wrap justify-between">
        <h2 id="new-matches" className="text-xl">New matches</h2>
        <span className="text-sm text-mut">{tests.length} of {result.planned} scored</span>
      </div>
      <p className="mt-2 mb-4 text-sm text-mut max-w-3xl leading-relaxed">
        These matches test the classifier trained on the four reference matches.
        Their scores are separate from the reference rate above. Individual labels and clips
        for comparison are available only in the reference group.
      </p>
      {tests.map(row => (
        <Link key={row.id} href={`/m/${row.id}/ai/lab/`}
          className="flex items-center gap-3 py-3 border-t border-[var(--line-soft)] text-sm hover:bg-[var(--ai-soft)]">
          <span className="flex-1 font-medium">{row.tournament} · {row.round}</span>
          <span className="tabular-nums text-mut">{row.correct}/{row.labels}</span>
          <strong className="tabular-nums">{rate(row)}</strong>
          <span aria-hidden="true">→</span>
        </Link>
      ))}
    </section>
  );
}
