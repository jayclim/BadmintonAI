"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useIndex, useMatch } from "@/lib/data";
import { useOverlayPref } from "@/lib/overlay";
import type { MatchData, Source } from "@/lib/types";
import { fmtClock } from "@/lib/fmt";
import Overview from "@/components/views/Overview";
import Points from "@/components/views/Points";
import CourtView from "@/components/views/CourtView";
import Patterns from "@/components/views/Patterns";
import Film from "@/components/views/Film";
import Lab from "@/components/views/Lab";
import Review from "@/components/views/Review";
import ThemeToggle from "@/components/ThemeToggle";
import { ViewPager } from "@/components/ui";
import SiteFooter from "@/components/SiteFooter";

const TABS: [string, string][] = [
  ["overview", "Overview"],
  ["points", "Points"],
  ["court", "Court"],
  ["patterns", "Patterns"],
  ["film", "Film room"],
  ["lab", "Validation"],
  ["review", "Review"],
];

export interface ViewProps {
  d: MatchData;
  id: string;
  src: Source;
  goFilm: (title: string, keys: [number, number][]) => void;
  goRally: (set: number, rally: number) => void;
}

export default function Dashboard({ id, src, view }: { id: string; src: Source; view: string }) {
  const { data: d, error, retry } = useMatch(id, src);
  const { data: idx } = useIndex();
  const router = useRouter();
  const pathname = usePathname();

  const entry = idx?.matches.find((m) => m.id === id);
  const hasBoth = (entry?.sources.length ?? 0) > 1;
  const [overlayOn, setOverlayOn] = useOverlayPref();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);

  const goFilm = (title: string, keys: [number, number][]) => {
    const k = keys.map(([s, r]) => `${s}-${r}`).join(".");
    router.push(`/m/${id}/${src}/film/?title=${encodeURIComponent(title)}&keys=${k}`);
  };
  const goRally = (set: number, rally: number) => {
    router.push(`/m/${id}/${src}/film/?r=${set}-${rally}`);
  };

  /* Ordered walk-through for a first-time visitor: home → the seven views → the picker. */
  const steps: [string, string][] = [
    ["/", "Home"],
    ...TABS.map(([v, label]) => [`/m/${id}/${src}/${v}/`, label] as [string, string]),
    ["/matches/", "Explore other matches"],
  ];
  const stepIx = TABS.findIndex(([v]) => v === view) + 1;

  return (
    <main className="max-w-[1400px] mx-auto px-5 pb-20 w-full">
      {/* ── top bar ── */}
      <nav aria-label="Match navigation" className="flex items-center flex-wrap gap-2 xl:gap-3 py-2 xl:py-3.5 border-b border-[var(--line)] sticky top-0 z-40 bg-[var(--bg)]/95 backdrop-blur-md -mx-5 px-3 sm:px-5">
        <Link href="/" className="disp font-bold text-base sm:text-xl tracking-tight shrink-0">
          COURT<span style={{ color: "var(--ai)" }}>SIDE</span>
        </Link>
        <div
          className="max-xl:ml-auto"
          onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}
          onKeyDown={e => {
            if (open && e.key === "Escape") {
              setOpen(false);
              trigger.current?.focus();
            }
          }}
        >
          <button
            ref={trigger}
            className="xl:hidden text-sm font-semibold rounded-md border border-[var(--line)] px-2.5 min-h-10"
            aria-expanded={open}
            aria-controls="match-views"
            onClick={() => setOpen(!open)}
          >
            {TABS[stepIx - 1]?.[1]} <span aria-hidden="true">{open ? "▴" : "▾"}</span>
          </button>
          <div id="match-views" className={`${open ? "grid" : "hidden"} xl:flex gap-0.5 max-xl:absolute max-xl:inset-x-3 max-xl:top-full max-xl:grid-cols-2 max-xl:rounded-lg max-xl:border max-xl:border-[var(--line)] max-xl:bg-[var(--panel-solid)] max-xl:shadow-xl max-xl:p-2`}>
            {TABS.map(([v, label]) => {
              const on = view === v;
              return (
                <Link
                  key={v}
                  aria-current={on ? "page" : undefined}
                  href={`/m/${id}/${src}/${v}/`}
                  onClick={() => setOpen(false)}
                  className="px-3 py-3 xl:py-1.5 rounded-md text-[13.5px] transition-colors whitespace-nowrap hover:underline underline-offset-4"
                  style={{
                    color: on ? "var(--ink)" : "var(--mut)",
                    background: on ? "var(--panel-solid)" : "transparent",
                    border: `1px solid ${on ? "var(--line)" : "transparent"}`,
                    fontWeight: on ? 600 : 400,
                  }}
                >
                  {v === "lab" ? (
                    <span>
                      {label} <span aria-hidden="true" style={{ color: "var(--ai)" }}>●</span>
                    </span>
                  ) : (
                    label
                  )}
                </Link>
              );
            })}
          </div>
        </div>
        <ThemeToggle className="xl:order-last max-xl:min-h-10" />
        <div className="flex w-full sm:w-auto items-center gap-2 xl:gap-3 xl:ml-auto">
          <button
            aria-pressed={overlayOn}
            onClick={() => setOverlayOn(!overlayOn)}
            className="mono text-[11px] xl:tracking-[0.08em] px-2 py-1.5 rounded-md border transition-colors shrink-0 max-xl:min-h-10"
            style={{
              borderColor: overlayOn ? "var(--ai)" : "var(--line)",
              color: overlayOn ? "var(--ai)" : "var(--mut)",
              background: overlayOn ? "var(--ai-soft)" : "transparent",
            }}
            title="Show tracked players, the shuttle and AI calls on rally clips"
          >
            <span className="hidden xl:inline">AI </span>OVERLAY {overlayOn ? "ON" : "OFF"}
          </button>
          {hasBoth && (
            <div className="flex ml-auto rounded-md overflow-hidden border border-[var(--line)] mono text-[11px] xl:tracking-[0.08em] shrink-0">
              {(["labels", "ai"] as Source[]).map((s) => {
                const on = src === s;
                return (
                  <Link
                    key={s}
                    aria-current={on ? "true" : undefined}
                    href={`${pathname.replace(`/${src}/`, `/${s}/`)}`}
                    className="flex items-center px-2 xl:px-3 max-xl:min-h-10 py-1.5 transition-colors"
                    style={{
                      background: on ? (s === "ai" ? "var(--ai)" : "var(--ink)") : "transparent",
                      color: on ? "var(--bg)" : "var(--mut)",
                      fontWeight: on ? 600 : 400,
                    }}
                  >
                    {s === "labels" ? "GROUND TRUTH" : "AI VISION"}
                  </Link>
                );
              })}
            </div>
          )}
        </div>
      </nav>

      {/* The source toggle is the whole point of the project, and two buttons in the top-right
          don't say so. Each mode states what it is and points at the other one. */}
      {view !== "lab" && src === "ai" && (
        <div className="mt-4 mb-1 px-4 py-2.5 rounded-md border border-[var(--ai)]/30 text-[13px] flex items-center gap-x-3 gap-y-1.5 flex-wrap rise">
          <span className="mono text-[10px] tracking-[0.18em] text-[var(--ai)] font-semibold shrink-0">
            AI VISION
          </span>
          <span className="text-mut">
            The model reads the score and infers rallies and shots from broadcast video.
          </span>
          <Link
            href="/how/"
            className="ml-auto shrink-0 text-dim hover:text-ink transition-colors whitespace-nowrap"
          >
            how it works →
          </Link>
        </div>
      )}

      {view !== "lab" && src === "labels" && hasBoth && (
        <div className="mt-4 mb-1 px-4 py-2.5 rounded-md border border-[var(--line)] text-[13px] flex items-center gap-x-3 gap-y-1.5 flex-wrap rise">
          <span className="mono text-[10px] tracking-[0.18em] text-mut font-semibold shrink-0">
            GROUND TRUTH
          </span>
          <span className="text-mut">
            ShuttleSet22 annotators labeled these rallies and shots.
          </span>
          <Link
            href={`${pathname.replace(`/${src}/`, "/ai/")}`}
            className="ml-auto shrink-0 mono text-[10.5px] tracking-[0.12em] px-2.5 py-1 rounded border transition-colors whitespace-nowrap"
            style={{
              borderColor: "var(--ai)",
              color: "var(--ai)",
              background: "var(--ai-soft)",
            }}
          >
            REBUILD THIS PAGE FROM VIDEO →
          </Link>
        </div>
      )}

      {error && (
        <div className="card p-6 mt-6 text-err text-[14px]">
          Failed to load match data: {error}
          <button onClick={retry} className="block mt-3 underline underline-offset-4">Retry match data</button>
        </div>
      )}

      {!d && !error && (
        <div className="py-32 text-center text-dim mono text-[13px] animate-pulse">
          LOADING MATCH DATA…
        </div>
      )}

      {d && (
        <>
          <ScoreHeader d={d} />
          {view === "overview" && <Overview d={d} id={id} src={src} goFilm={goFilm} goRally={goRally} />}
          {view === "points" && <Points d={d} id={id} src={src} goFilm={goFilm} goRally={goRally} />}
          {view === "court" && <CourtView d={d} id={id} src={src} goFilm={goFilm} goRally={goRally} />}
          {view === "patterns" && <Patterns d={d} id={id} src={src} goFilm={goFilm} goRally={goRally} />}
          {view === "film" && <Film d={d} id={id} src={src} goFilm={goFilm} goRally={goRally} />}
          {view === "lab" && <Lab d={d} id={id} src={src} goFilm={goFilm} goRally={goRally} />}
          {view === "review" && <Review d={d} id={id} src={src} goFilm={goFilm} goRally={goRally} />}
          <ViewPager steps={steps} current={stepIx < 0 ? 0 : stepIx} />
          <SiteFooter />
        </>
      )}
    </main>
  );
}

function ScoreHeader({ d }: { d: MatchData }) {
  const { meta } = d;
  return (
    <header className="rise flex flex-wrap gap-x-6 gap-y-3 items-center justify-between py-5">
      <table className="max-sm:w-full text-left">
        <caption className="sr-only">Game scores</caption>
        <thead className="sr-only"><tr>
          <th scope="col">Player</th>
          {meta.sets.map(s => <th scope="col" key={s.set}>Game {s.set}</th>)}
        </tr></thead>
        <tbody>
          {(["A", "B"] as const).map(p => (
            <tr key={p}>
              <th scope="row" className="disp text-xl sm:text-2xl leading-tight pr-3 py-0.5">
                <Link href={`/players/?player=${encodeURIComponent(meta.players[p])}&source=${meta.source}`}
                  className={`${p === "A" ? "text-pa" : "text-pb"} hover:underline underline-offset-4`}>
                  {meta.players[p]}
                </Link>
              </th>
              {meta.sets.map(s => {
                const score = p === "A" ? s.a : s.b;
                const won = score > (p === "A" ? s.b : s.a);
                return <td key={s.set} className={`mono text-center w-10 sm:w-12 border-l border-[var(--line)] ${won ? "font-bold" : "text-mut"}`}>
                  {score}
                </td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="text-[13px] leading-relaxed md:text-right">
        <p>{meta.tournament} · {meta.round}</p>
        <p className="text-mut tabular-nums">
          {meta.totals.shots.toLocaleString()} shots · {meta.totals.rallies} rallies · {fmtClock(meta.totals.rallySecs)} rally time
        </p>
      </div>
    </header>
  );
}
