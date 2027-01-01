import Link from "next/link";
import { RecoveryBar, RecoveryLegend } from "@/components/RecoveryBar";
import { readRecovery } from "@/lib/recovery-data";
import type { IndexData } from "@/lib/types";

export default function HomeRecovery({ index }: { index: IndexData }) {
  const data = readRecovery(index);
  if (!data) return null;
  const { pooled, matches } = data;
  return (
    <section aria-labelledby="shot-recovery" className="border-y border-[var(--line)] py-8 mb-12 grid gap-7 lg:grid-cols-[17rem_1fr] lg:gap-12">
      <div>
        <h2 id="shot-recovery" className="text-2xl tracking-tight">Shot recovery</h2>
        <p className="bignum text-[clamp(3rem,5vw,4.2rem)] mt-3" style={{ color: "color-mix(in srgb,var(--ai),var(--ink) 18%)" }}>
          {(100 * pooled.recovery).toFixed(1)}%
        </p>
        <p className="text-mut text-sm leading-relaxed mt-3">
          The model found and correctly classified <strong className="text-ink">{pooled.correct.toLocaleString("en-US")} of {pooled.labeled.toLocaleString("en-US")}</strong> labeled
          strokes across {matches.length} reference matches. Missed contacts count as errors.
        </p>
        <Link href="/validation/" className="inline-flex items-center gap-2 mt-4 text-sm font-semibold underline underline-offset-4 hover:text-ai">
          Explore shot recovery <span aria-hidden="true">→</span>
        </Link>
      </div>
      <div className="min-w-0">
        <div className="flex items-center justify-between gap-2 flex-wrap mb-3">
          <RecoveryLegend />
          <span className="text-[12px] text-mut">Select a shot to see examples</span>
        </div>
        <div className="grid sm:grid-flow-col sm:grid-rows-5 sm:grid-cols-2 gap-x-8">
          {pooled.shots.map(row => {
            const rate = (100 * row.recovery).toFixed(1) + "%";
            return (
              <Link key={row.shot} href={`/validation/?shot=${encodeURIComponent(row.shot)}`} prefetch={false}
                aria-label={`${row.shot}, ${rate} recovered, ${row.correct} correct, ${row.confused} wrong type, ${row.missed} missed`}
                className="group grid grid-cols-[5.25rem_1fr_3.5rem] gap-2 items-center min-h-11 text-[13.5px] border-t border-[var(--line-soft)] hover:bg-[var(--ai-soft)]">
                <span className="font-medium first-letter:uppercase group-hover:underline underline-offset-4">{row.shot}</span>
                <RecoveryBar row={row} />
                <strong className="tabular-nums text-right">{rate}</strong>
              </Link>
            );
          })}
        </div>
      </div>
    </section>
  );
}
