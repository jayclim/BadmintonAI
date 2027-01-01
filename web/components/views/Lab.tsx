"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import type { ViewProps } from "@/components/Dashboard";
import { AiTag, Card, Metric, Section, Select, useChartTip } from "@/components/ui";
import { Confusion, HBars, OcrStairs } from "@/components/charts";
import { RecoveryBar, RecoveryLegend } from "@/components/RecoveryBar";
import { MatchBenchmark } from "@/components/Benchmark";
import { Replay2D } from "@/components/court";
import RallyVideo from "@/components/RallyVideo";
import { useReplay, useShowcase } from "@/lib/data";
import { summarizeRecovery } from "@/lib/shot-recovery";
import type { Replay } from "@/lib/types";
import { SHOT_ORDER } from "@/lib/types";

export default function Lab({ d, id, src }: ViewProps) {
  const { data: sc, error, retry } = useShowcase(id);
  const { meta, rallies } = d;
  const recovery = useMemo(() => summarizeRecovery(sc?.agreement), [sc]);
  const validationUrl = `/validation/?match=${encodeURIComponent(id)}`;

  const [ralKey, setRalKey] = useState<string>(() => {
    const r = rallies.reduce((best, r) => (r.shots > best.shots ? r : best), rallies[0]);
    return r ? `${r.set}-${r.rally}` : "";
  });
  const sel = rallies.find((r) => `${r.set}-${r.rally}` === ralKey) ?? rallies[0];
  const rep = useReplay(id, src, sel?.set ?? null, sel?.rally ?? null);

  const stages = useMemo(() => {
    if (!sc) return [];
    return [
      sc.tracking && {
        name: "PLAYER TRACKING",
        tech: "YOLO11x-pose + ByteTrack + homography",
        metric: `${sc.tracking.medianM} m`,
        sub: `Median position error across ${sc.tracking.n} labeled strokes.`,
        vs: `Near court ${sc.tracking.nearM} m · Far court ${sc.tracking.farM} m`,
      },
      {
        name: "SHUTTLE TRACKING",
        tech: "TrackNetV3, full broadcast",
        metric: "2D trajectory",
        sub: "Shuttle positions in broadcast pixels, including detection gaps",
        vs: "Screen coordinates do not measure shuttle height or 3D flight",
      },
      sc.hits && {
        name: "HIT DETECTION",
        tech: "velocity kinks + serve onset + wrist motion",
        metric: `F1 ${(sc.hits.f1 * 100).toFixed(1)}`,
        sub: `${(sc.hits.precision * 100).toFixed(0)}% precision and ${(sc.hits.recall * 100).toFixed(0)}% recall within six frames.`,
        vs: `${(sc.hits.attribution * 100).toFixed(0)}% hitter accuracy${sc.hits.landingMedM == null ? "" : " · " + sc.hits.landingMedM + " m median landing error"}`,
      },
      sc.agreement && {
        name: "SHOT CLASSIFICATION",
        tech: "BST-0 + geometry + contact-height stack",
        metric: sc.agreement.shotAcc == null ? "—" : `${(sc.agreement.shotAcc * 100).toFixed(1)}%`,
        sub: recovery
          ? `on ${recovery.matched - recovery.unmappedMatched} matched contacts with a known shot type`
          : "on matched contacts with a known shot type",
        vs: "This stage excludes missed contacts. End-to-end recovery includes them.",
      },
      sc.segmentation && {
        name: "RALLY SEGMENTATION",
        tech: "camera runs + restart splitting + score rescue",
        metric: `F1 ${(sc.segmentation.f1 * 100).toFixed(1)}`,
        sub: `${sc.segmentation.nDet} detected vs ${sc.segmentation.nLabel} labeled rallies`,
        vs: "Compare the score-derived rally counts below to see remaining gaps",
      },
      {
        name: "SCORE OCR",
        tech: "template-matched 12 px digits",
        metric: `${sc.ocr.events.length} events`,
        sub: "Score changes read from this broadcast, repaired using scoring rules",
        vs: "A correct final score does not guarantee each rally winner is correct",
      },
    ].filter(Boolean) as {
      name: string;
      tech: string;
      metric: string;
      sub: string;
      vs: string;
    }[];
  }, [sc, recovery]);

  return (
    <div className="space-y-10">
      <div className="card divide-y divide-[var(--line)] text-[13px]">
        {sc && (
          <section className="flex flex-wrap items-center gap-x-5 gap-y-3 p-4 sm:px-5">
            {recovery ? (
              <>
                <div className="bignum text-[2.6rem] text-ai">{(100 * recovery.recovery).toFixed(1)}%</div>
                <div className="flex-1 min-w-[12rem]">
                  <h2 className="text-base">End-to-end shot recovery</h2>
                  <p className="text-mut mt-1">
                    The pipeline found <strong className="text-ink tabular-nums">{recovery.correct.toLocaleString("en-US")} of {recovery.labeled.toLocaleString("en-US")}</strong> labeled
                    strokes with the correct shot type. Missed contacts count against this rate.
                  </p>
                </div>
                <Link href={validationUrl} className="rounded border border-[var(--line)] px-3 py-2 font-medium hover:bg-[var(--ai-soft)]">
                  Explore this match by shot →
                </Link>
              </>
            ) : (
              <>
                {sc.agreement
                  ? <p className="text-mut">This export lacks the counts needed to calculate shot recovery.</p>
                  : <MatchBenchmark id={id} />}
                <Link href="/validation/" className="ml-auto underline underline-offset-4">Explore reference matches →</Link>
              </>
            )}
          </section>
        )}
        <div className="px-4 sm:px-5 py-3 flex flex-wrap items-center gap-3">
          <p className="text-mut">{sc?.agreement
            ? "Inspect uncertain contacts and reference disagreements, then save a separate review record."
            : "Review uncertain predictions against the footage and save corrections separately."}</p>
          <Link href={`/m/${id}/ai/review/`} className="ml-auto shrink-0 underline underline-offset-4">Open accuracy review →</Link>
        </div>
      </div>
      {error && <div role="alert" className="card p-5">
        <p className="text-err">Couldn’t load validation data.</p>
        <button onClick={retry} className="mt-3 rounded border border-[var(--line)] px-3 py-1.5">Try again</button>
      </div>}
      {!sc && !error && <p role="status" className="mono text-mut">Loading validation data…</p>}
      <section>
        <Section
          kicker="THE LABEL-FREE CHAIN"
          title="Pipeline stages"
          hint={
            sc && !sc.agreement
              ? "Only stages that can be inspected without human labels are shown."
              : "The shot classifier was trained on the other matches. Detection thresholds and pretrained models have separate validation histories."
          }
        >
          <AiTag text="VALIDATION" />
        </Section>
        <div className={`grid sm:grid-cols-2 ${stages.length > 2 ? "lg:grid-cols-3" : ""} gap-3`}>
          {stages.map((s, i) => (
            <Card key={s.name} delay={Math.min(i + 1, 5) as 1} className="flex flex-col">
              <div className="mono text-[11px] text-mut tracking-[0.09em] mb-2">
                {String(i + 1).padStart(2, "0")} · {s.name}
              </div>
              <div className="bignum text-[2rem]" style={{ color: "var(--ai)" }}>
                {s.metric}
              </div>
              <p className="text-[14px] mt-2 leading-snug">{s.sub}</p>
              <p className="text-[13px] text-mut mt-1 mb-4 leading-snug">{s.vs}</p>
              <div className="mono text-[11px] text-mut mt-auto pt-3 border-t border-[var(--line)]">{s.tech}</div>
            </Card>
          ))}
        </div>
      </section>

      {!!sc?.rallyCoverage?.length && <section>
        <Section kicker="CHECK THE DENOMINATOR" title="How much of the match was recovered?"
          hint="Each point requires one rally. Compare detected rally windows with the decoded final score. Matching counts alone do not prove that the right rallies were found." />
        <div className={`grid ${sc.rallyCoverage.length === 2 ? "sm:grid-cols-2" : "sm:grid-cols-3"} gap-3`}>
          {sc.rallyCoverage.map((s) => <Card key={s.set}>
            <div className="kicker mb-2">SET {s.set}</div>
            <Metric label="RALLIES DETECTED / POINTS" value={`${s.detected} / ${s.expected}`} size="text-[1.8rem]" />
            <p className="text-[13px] mt-3" style={{ color: s.missing ? "var(--warn)" : "var(--mut)" }}>
              {s.missing > 0 ? `${s.missing} missing ${s.missing === 1 ? "rally" : "rallies"}` : s.missing < 0 ? `${-s.missing} extra ${s.missing === -1 ? "window" : "windows"}` : "Rally count matches the score"}
            </p>
            <p className="text-[12px] text-mut mt-1">{s.unknownWinners} {s.unknownWinners === 1 ? "winner" : "winners"} still unknown</p>
          </Card>)}
        </div>
      </section>}

      <div className="rule" />

      {/* rally x-ray */}
      <section>
        <Section
          kicker="ONE RALLY"
          title="Rally breakdown"
          hint="Inspect the same rally in the broadcast, tracked court, and shuttle trajectory. Each player has separate playback controls. Yellow = machine; dashed gray = human label, where one exists."
        />
        <div className="max-w-xs mb-3">
          <Select
            label="RALLY"
            value={sel ? `${sel.set}-${sel.rally}` : ""}
            onChange={setRalKey}
            options={rallies.map((r) => `${r.set}-${r.rally}`)}
          />
        </div>
        <div className="grid lg:grid-cols-2 gap-4 [&>*]:min-w-0">
          <Card className="rise-1">
            <div className="kicker mb-2">FOOTAGE · TURN ON THE OVERLAY TO SEE TRACKS</div>
            {sel && <RallyVideo rally={sel} youtubeId={meta.youtubeId} />}
            <div className="kicker mt-4 mb-2">TRACKED COURT</div>
            {rep.error ? <div role="alert" className="text-[13px] py-6">
              <p>Couldn’t load this rally’s tracking.</p>
              <button onClick={rep.retry} className="mt-2 rounded border border-[var(--line)] px-3 py-1.5">Try again</button>
            </div> : rep.data ? (
              <Replay2D key={`${id}-${src}-${sel?.set}-${sel?.rally}`} rep={rep.data} ai />
            ) : (
              <div role="status" className="text-dim mono text-[12px] py-10 text-center">{sel ? "Loading rally…" : "No rallies available."}</div>
            )}
          </Card>
          <Card className="rise-2">
            <div className="kicker mb-2">
              SHUTTLE TRAJECTORY — SCREEN PX VS TIME · <span style={{ color: "var(--ai)" }}>│ DETECTED HIT</span>
              {rep.data?.refHits.length ? " · ┊ HUMAN LABEL" : ""}
            </div>
            {rep.data && <Trajectory rep={rep.data} />}
            {rep.data && (
              <div className="kicker mt-4 mb-2">
                {rep.data.hits.length} DETECTED CONTACTS — SCROLL
              </div>
            )}
            <div className="mt-1 space-y-1.5 max-h-[300px] overflow-y-auto pr-1">
              {rep.data?.hits.map((h) => (
                <div key={h.f} className="flex items-center gap-2 text-[12px]">
                  <span className="mono text-[10.5px] text-dim w-16">f{h.f}</span>
                  <span className="mono text-[10.5px] px-1.5 rounded"
                    style={{ background: "var(--ai-soft)", color: "var(--ai)" }}>
                    {meta.players[h.p].split(" ").map((w) => w[0]).join("")}
                  </span>
                  <span className="text-mut">{h.shot}</span>
                  {h.conf != null && (
                    <span className="mono text-[10.5px] text-dim ml-auto">
                      {(h.conf * 100).toFixed(0)}% conf
                    </span>
                  )}
                </div>
              ))}
            </div>
          </Card>
        </div>
      </section>

      <div className="rule" />

      {/* score OCR */}
      {sc && (
        <section>
          <Section
            kicker="READING THE BROADCAST GRAPHICS"
            title="Score OCR"
            hint="The BWF overlay digits are ~12 px — too small for OCR engines, so digit templates are matched directly (bootstrapped once from a labeled match; they transfer across tournaments). Reading the score after every rally yields winners, set boundaries and which side each player is on. Hover the staircase for each reading."
          />
          <div className="grid lg:grid-cols-[0.9fr_1.4fr] gap-4 [&>*]:min-w-0">
            <Card className="rise-1">
              <div className="kicker mb-3">SCOREBOARD CROPS + MACHINE READING</div>
              <div className="space-y-2.5">
                {sc.ocr.crops.map((c) => (
                  <div key={c.frame} className="flex items-center gap-3 flex-wrap">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      src={`/data/${id}/${c.img}`}
                      alt={`scoreboard at frame ${c.frame}`}
                      className="rounded border border-[var(--line)] w-[230px] max-w-full"
                    />
                    <div className="mono text-[12px]">
                      <div style={{ color: "var(--ai)" }}>
                        read: {c.top}–{c.bot}
                      </div>
                      <div className="text-dim text-[10.5px]">set {c.set} · f{c.frame}</div>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
            <Card className="rise-2">
              <div className="kicker mb-2">EVERY MACHINE-READ SCORE CHANGE</div>
              <OcrStairs events={sc.ocr.events} />
              <div className="grid grid-cols-3 gap-3 mt-4 pt-3 border-t border-[var(--line-soft)]">
                <Metric label="SCORE EVENTS" value={sc.ocr.events.length} size="text-[1.6rem]" />
                <Metric
                  label="WINNERS READ"
                  value={sc.ocr.events.filter((e) => e.winner).length}
                  size="text-[1.6rem]"
                />
                <Metric label="SIDE MAP" value="✓ per set" size="text-[1.6rem]"
                  sub="winner serves next → row ↔ court side" />
              </div>
            </Card>
          </div>
        </section>
      )}

      {sc?.agreement && <div className="rule" />}

      {/* agreement vs ground truth */}
      {sc?.agreement && (
        <section>
          <Section
            kicker="AI VS HUMAN LABELS"
            title="AI accuracy vs human labels"
            hint="The label-free pipeline's strokes matched to ShuttleSet's human annotations (±6 frames). This is the exact gap between the GROUND TRUTH and AI VISION toggles."
          />
          <div className="grid sm:grid-cols-4 gap-3 mb-4">
            <Card delay={1}>
              <Metric label="STROKES FOUND" value={`${(sc.agreement.coverage * 100).toFixed(1)}%`}
                sub={`${sc.agreement.nMatched}/${sc.agreement.nLabel} labeled strokes`} accent="var(--ai)" />
            </Card>
            <Card delay={2}>
              <Metric label="WHO HIT IT" value={sc.agreement.hitterAcc == null ? "—" : `${(sc.agreement.hitterAcc * 100).toFixed(1)}%`}
                sub="hitter agreement on matched" accent="var(--ai)" />
            </Card>
            <Card delay={3}>
              <Metric label="SHOT TYPE" value={sc.agreement.shotAcc == null ? "—" : `${(sc.agreement.shotAcc * 100).toFixed(1)}%`}
                sub="correct type among matched contacts with a known type" accent="var(--ai)" />
            </Card>
            <Card delay={4}>
              <Metric label="FULL STROKE ACCURACY" value={sc.agreement.jointE2e == null ? "—" : `${(sc.agreement.jointE2e * 100).toFixed(1)}%`}
                sub="found + correct hitter + correct shot, out of all labeled strokes" accent="var(--ai)" />
            </Card>
          </div>
          <div className="grid lg:grid-cols-2 gap-4 [&>*]:min-w-0">
            <Card>
              <div className="kicker mb-2">CONFUSION — WHERE THE AI DISAGREES</div>
              <Confusion cells={sc.agreement.confusion} order={SHOT_ORDER} />
            </Card>
            <Card className="self-start">
              {recovery ? (
                <>
                  <h3 className="text-base">Shot recovery by type</h3>
                  <p className="text-mut text-[12px] mt-1 mb-3">Correct shots out of all labels for each type. Select a row to see missed contacts and misclassifications.</p>
                  <RecoveryLegend />
                  <div className="mt-2 divide-y divide-[var(--line-soft)]">
                    {recovery.shots.map((row) => (
                      <Link key={row.shot}
                        href={`${validationUrl}&shot=${encodeURIComponent(row.shot)}`}
                        aria-label={`Explore ${row.shot}, ${row.correct} of ${row.labeled} recovered (${(100 * row.recovery).toFixed(1)}%), ${row.confused} wrong type, ${row.missed} missed`}
                        className="group flex min-h-10 items-center gap-1.5 sm:gap-2 text-[12px] hover:bg-[var(--ai-soft)]">
                        <span className="w-[4.5rem] shrink-0 capitalize group-hover:underline">{row.shot}</span>
                        <span className="flex-1"><RecoveryBar row={row} /></span>
                        <span className="mono text-mut text-right w-[7ch]">{row.correct}/{row.labeled}</span>
                        <span className="mono text-right w-[6ch]">{(100 * row.recovery).toFixed(1)}%</span>
                        <span aria-hidden="true" className="text-mut">→</span>
                      </Link>
                    ))}
                  </div>
                </>
              ) : (
                <>
                  <div className="kicker mb-3">Shot recall on matched contacts</div>
                  <HBars
                    rows={sc.agreement.recall
                      .flatMap((r) => r.recall == null ? [] : [{ label: r.shot, value: r.recall }])
                      .sort((a, b) => b.value - a.value)}
                    color="var(--ai)"
                    format={(v) => `${(v * 100).toFixed(0)}%`}
                  />
                </>
              )}
            </Card>
          </div>
        </section>
      )}
    </div>
  );
}

/* shuttle screen-trajectory chart with detected vs labeled hit rules */
function Trajectory({ rep }: { rep: Replay }) {
  const W = 640, H = 300, pad = 34;
  const pts = rep.shuttle;
  const { ref, on, tipEl } = useChartTip();
  if (!pts.length) return <div className="text-dim text-[12px]">No shuttle track.</div>;
  const f0 = rep.f0, f1 = rep.f1;
  const x = (f: number) => pad + ((W - 2 * pad) * (f - f0)) / Math.max(1, f1 - f0);
  const yx = (v: number) => pad + ((H - 2 * pad) * v) / 1280;
  const yy = (v: number) => pad + ((H - 2 * pad) * v) / 720;
  const seg = (key: 1 | 2, scale: (v: number) => number) => {
    let d = "", pen = false;
    let prevF = -10;
    for (const p of pts) {
      const X = x(p[0]), Y = scale(p[key]);
      if (!pen || p[0] - prevF > 3) d += `M${X.toFixed(1)},${Y.toFixed(1)}`;
      else d += `L${X.toFixed(1)},${Y.toFixed(1)}`;
      pen = true;
      prevF = p[0];
    }
    return d;
  };
  return (
    <div className="relative" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full">
        {/* Contact rules sit BEHIND the traces and are drawn as rail ticks with only a
            whisper of a full-height line — a long rally has 40+ of them and solid rules
            at full opacity bury the very trajectories they annotate. */}
        {rep.refHits.map((h) => (
          <line key={`r${h.f}`} x1={x(h.f)} y1={pad - 6} x2={x(h.f)} y2={H - pad}
            stroke="var(--ref-tick)" strokeDasharray="2 5" opacity={0.5} />
        ))}
        {rep.hits.map((h) => (
          <g key={`d${h.f}`}>
            <line x1={x(h.f)} y1={pad - 6} x2={x(h.f)} y2={H - pad}
              stroke="var(--ai)" strokeWidth={1} opacity={0.16} />
            <line x1={x(h.f)} y1={pad - 6} x2={x(h.f)} y2={pad + 7}
              stroke="var(--ai)" strokeWidth={1.6} opacity={0.95} />
            <line x1={x(h.f)} y1={H - pad - 7} x2={x(h.f)} y2={H - pad}
              stroke="var(--ai)" strokeWidth={1.6} opacity={0.95} />
          </g>
        ))}
        <path d={seg(1, yx)} fill="none" stroke="var(--trace-x)" strokeWidth={1.8} />
        <path d={seg(2, yy)} fill="none" stroke="var(--trace-y)" strokeWidth={1.8} />
        {/* invisible wide hover targets over the hit rules */}
        {rep.refHits.map((h) => (
          <line key={`rh${h.f}`} x1={x(h.f)} y1={pad - 6} x2={x(h.f)} y2={H - pad}
            stroke="transparent" strokeWidth={8}
            {...on(<span>human-labeled hit · <span className="mono">f{h.f}</span></span>)} />
        ))}
        {rep.hits.map((h) => (
          <line key={`dh${h.f}`} x1={x(h.f)} y1={pad - 6} x2={x(h.f)} y2={H - pad}
            stroke="transparent" strokeWidth={8}
            {...on(
              <span>
                detected: <b style={{ color: "var(--ai)" }}>{h.shot}</b>
                {h.conf != null && <span className="text-dim"> {(h.conf * 100).toFixed(0)}%</span>}
                {" · "}<span className="mono">f{h.f}</span>
              </span>,
            )} />
        ))}
        <text x={pad} y={14} fontSize={10} fill="var(--trace-x)" className="mono">x(px)</text>
        <text x={pad + 44} y={14} fontSize={10} fill="var(--trace-y)" className="mono">y(px)</text>
        <text x={W - pad} y={H - 8} textAnchor="end" fontSize={9.5} fill="var(--dim)" className="mono">
          VIDEO FRAME →
        </text>
      </svg>
      {tipEl}
    </div>
  );
}
