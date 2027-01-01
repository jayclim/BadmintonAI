"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { RecoveryBar, RecoveryLegend } from "@/components/RecoveryBar";
import { useEffect, useRef, useState } from "react";
import type { RecoverySummary, ShotRecovery } from "@/lib/shot-recovery";
import styles from "./validation.module.css";

export interface Example {
  id: string; source: "ai" | "labels"; label: string; prediction: string | null; delta: number | null; clip: string;
  seconds: number; set: number; rally: number; contact: number;
}

interface Match {
  id: string; names: string; summary: RecoverySummary; examples: Example[];
}

const number = new Intl.NumberFormat("en-US");
const pct = (n: number) => (100 * n).toFixed(1) + "%";
const title = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);

function Footage({ example, names }: { example: Example; names: string }) {
  const video = useRef<HTMLVideoElement>(null);
  const replaying = useRef(false);
  const [error, setError] = useState(false);
  const { clip, seconds, set, rally, contact, id } = example;
  const href = `/m/${id}/${example.source}/film/?r=${set}-${rally}&contact=${contact}&through=${contact}`;
  useEffect(() => {
    // A local clip can finish loading metadata before hydration attaches listeners.
    const v = video.current;
    if (!v) return;
    const seek = () => { v.currentTime = seconds; };
    if (v.readyState >= 1) seek();
    else v.addEventListener("loadedmetadata", seek, { once: true });
    return () => v.removeEventListener("loadedmetadata", seek);
  }, [seconds]);
  function replay() {
    const v = video.current;
    if (!v) return;
    replaying.current = true;
    v.currentTime = Math.max(0, seconds - 0.9);
    v.playbackRate = 0.65;
    v.play().catch(e => { if (e.name !== "AbortError") setError(true); });
  }
  return (
    <figure>
      {!error ? <video ref={video} src={clip} muted playsInline controls preload="auto"
        className="aspect-video block w-full bg-black rounded-sm"
        aria-label={`${names}, set ${set}, rally ${rally}, shot ${contact}. Labeled ${example.label}, ${example.prediction ? "predicted " + example.prediction : "missed contact"}.`}
        data-contact-time={seconds}
        onTimeUpdate={e => {
          if (replaying.current && e.currentTarget.currentTime >= seconds + 0.8) e.currentTarget.pause();
        }}
        onPause={e => {
          if (replaying.current) e.currentTarget.playbackRate = 1;
          replaying.current = false;
        }}
        onError={() => setError(true)}
      /> : <p role="alert" className="text-sm text-mut py-5">Clip unavailable. Open the rally in the film room.</p>}
      <figcaption className="text-[13px] leading-relaxed mt-3">
        <p>{names}</p>
        <p className="text-mut">Set {set} · Rally {rally} · Shot {contact}</p>
        <div className="flex items-center justify-between gap-3 mt-3">
          {!error && <button className={styles.replay} onClick={replay}>Replay contact at 0.65×</button>}
          <Link href={href} className="underline underline-offset-4 hover:text-ai">Full rally</Link>
        </div>
      </figcaption>
    </figure>
  );
}

function Detail({ row, matches, onSelect }: {
  row: ShotRecovery;
  matches: Match[];
  onSelect: (prediction: string | null, example?: string) => void;
}) {
  const query = useSearchParams();
  const requested = query.get("prediction");
  const prediction = requested === "missed" && row.missed > 0 ? null
    : row.confusions.find(c => c.pred === requested)?.pred ?? row.confusions[0]?.pred ?? null;
  const clips = matches.flatMap(m => m.examples
    .filter(e => e.label === row.shot && e.prediction === prediction)
    .map(example => ({ example, names: m.names })));
  // There is at most one example per match and outcome. A match ID survives reordering.
  const index = Math.max(0, clips.findIndex(c => c.example.id === query.get("example")));
  const current = clips[index];
  function step(direction: number) {
    const next = clips[(index + direction + clips.length) % clips.length];
    onSelect(prediction, next.example.id);
  }
  return (
    <section className={styles.detail} aria-label="Selected shot">
      <div aria-live="polite">
        <h2 className="text-[26px] leading-tight">{title(row.shot)}</h2>
        <p className="text-mut text-sm mt-2">
          <b className="text-ink">{number.format(row.correct)}</b> correct, <b className="text-ink">{row.confused}</b> misclassified and <b className="text-ink">{row.missed}</b> missed.
        </p>
      </div>
      {row.confusions.length || row.missed ? <>
        <div className={styles.picker}>
          <label htmlFor="prediction">AI prediction</label>
          <select id="prediction" className={styles.select} value={prediction ?? ""}
            onChange={e => onSelect(e.target.value || null)}>
            {row.confusions.map(c => <option value={c.pred} key={c.pred}>{title(c.pred)} ({c.n})</option>)}
            {row.missed > 0 && <option value="">Missed contact ({row.missed})</option>}
          </select>
        </div>
        {current ? <>
          <div className="flex items-center gap-2 mb-2 text-[13px]">
            <span>Label <b>{title(row.shot)}</b></span>
            <span className="text-mut">/</span>
            <span>AI <b className={styles.predicted}>{prediction ? title(prediction) : "Missed"}</b></span>
            {clips.length > 1 && <div className="ml-auto flex items-center gap-2">
              <button className={styles.step} aria-label="Previous example" onClick={() => step(-1)}>‹</button>
              <span className="text-mut tabular-nums">{index + 1} of {clips.length}</span>
              <button className={styles.step} aria-label="Next example" onClick={() => step(1)}>›</button>
            </div>}
          </div>
          <Footage key={current.example.id + prediction} {...current} />
        </> : <p className="text-sm text-mut">No unambiguous clip for this outcome.</p>}
      </> : <p className="mt-5 text-sm text-mut">No wrong shot types on matched contacts.</p>}
    </section>
  );
}

export default function Explorer({ pooled, matches }: { pooled: RecoverySummary; matches: Match[] }) {
  const query = useSearchParams();
  const scope = matches.find(m => m.id === query.get("match"));
  const matchId = scope?.id ?? "";
  const shot = query.get("shot") ?? "push";
  const data = scope?.summary ?? pooled;
  const active = data.shots.find(s => s.shot === shot) ?? data.shots.find(s => s.shot === "push") ?? data.shots[0];
  function navigate(id: string, type: string, prediction?: string | null, example?: string) {
    const params = new URLSearchParams();
    if (id) params.set("match", id);
    params.set("shot", type);
    if (prediction !== undefined) params.set("prediction", prediction ?? "missed");
    if (example) params.set("example", example);
    if (params.toString() !== query.toString()) window.history.pushState(null, "", "?" + params);
  }
  const detail = useRef<HTMLDivElement>(null);
  function choose(row: ShotRecovery) {
    if (row.shot !== active.shot) navigate(matchId, row.shot);
    if (window.matchMedia("(max-width: 850px)").matches) {
      detail.current?.focus({ preventScroll: true });
      detail.current?.scrollIntoView({ block: "start" });
    }
  }
  return <div className={styles.explorer}>
    <header className={styles.intro}>
      <div>
        <h1>Shot recovery</h1>
        <p>Which shots does the model get right? Compare its calls with human labels, including the contacts it missed.</p>
      </div>
      <div className={styles.score} aria-live="polite">
        <strong>{pct(data.recovery)}</strong>
        <span>{number.format(data.correct)} of {number.format(data.labeled)} correct</span>
      </div>
    </header>
    {query.get("match") && !scope && <p role="status" className="text-mut text-sm mb-4">
      That match has no comparison data here. Showing all labeled matches.
    </p>}
    <div className={styles.layout}>
      <section aria-label="Recovery by shot type">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="ranking" className="text-xl scroll-mt-5">By shot type</h2>
          <select className={styles.select} value={matchId} aria-label="Filter by match"
            onChange={e => navigate(e.target.value, active.shot)}>
            <option value="">All {matches.length} matches</option>
            {matches.map(m => <option key={m.id} value={m.id}>{m.names}</option>)}
          </select>
        </div>
        <div className="mt-5 mb-4"><RecoveryLegend /></div>
        <div className={styles.heading}><span>Label</span><span></span><span>Correct</span><span>Rate</span></div>
        {data.shots.map(row => <button key={row.shot} className={styles.row}
          aria-pressed={active.shot === row.shot} onClick={() => choose(row)}
          aria-label={`${title(row.shot)}, ${pct(row.recovery)} recovered, ${row.correct} of ${row.labeled} correct, ${row.confused} wrong type, ${row.missed} missed`}>
          <span>{title(row.shot)}</span><RecoveryBar row={row} />
          <span className={styles.count}>{row.correct}/{row.labeled}</span>
          <strong>{pct(row.recovery)}</strong>
        </button>)}
        <p className="text-mut mt-4 text-[13px] leading-relaxed">
          Select a shot to inspect errors. The overall rate includes {data.unmapped} labels outside the ten shot types shown.
        </p>
      </section>
      <div ref={detail} tabIndex={-1} className="scroll-mt-4">
        <Detail key={matchId + "/" + active.shot} row={active} matches={scope ? [scope] : matches}
          onSelect={(prediction, example) => navigate(matchId, active.shot, prediction, example)} />
        <a href="#ranking" className={styles.back}>Back to shot types</a>
      </div>
    </div>
    <section className={styles.compare}>
      <h2 className="text-xl mb-4">{title(active.shot)} recovery across matches</h2>
      {matches.map(m => {
        const row = m.summary.shots.find(s => s.shot === active.shot);
        return <div key={m.id} className={styles.match}>
          <Link href={`/m/${m.id}/ai/lab/`} className="hover:underline underline-offset-4">{m.names}</Link>
          {row ? <><RecoveryBar row={row} /><span className={styles.count}>{row.correct}/{row.labeled}</span><strong>{pct(row.recovery)}</strong></> :
            <span className="text-mut">No labels</span>}
        </div>;
      })}
    </section>
    <details className="text-sm text-mut leading-relaxed border-t border-[var(--line)] pt-5">
      <summary className="cursor-pointer text-ink">How recovery is measured</summary>
      <p className="mt-3 max-w-3xl">Each ShuttleSet22 label gets one chance to match the nearest unused contact within six frames. A correct shot type counts even if the model picked the wrong player. The overall rate weights each stroke equally. Only matches with both human labels and AI predictions appear here.</p>
      <p className="mt-3 max-w-3xl">The classifier trained on other matches. Detection thresholds were tuned on the India Open final. Clip examples use the review tool’s stricter timing check, which excludes ties. Each label and prediction pair shows up to one example per match.</p>
    </details>
  </div>;
}
