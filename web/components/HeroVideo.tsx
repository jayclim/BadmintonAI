"use client";

import { useEffect, useRef, useState } from "react";

export default function HeroVideo() {
  const video = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    const player = video.current!;
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const pause = () => { if (motion.matches) player.pause(); };
    if (!motion.matches) void player.play().catch(() => {});
    motion.addEventListener("change", pause);
    return () => motion.removeEventListener("change", pause);
  }, []);

  return (
    <div className="card overflow-hidden relative">
      <video ref={video} className="w-full block" src="/hero.mp4" poster="/hero.jpg"
        muted loop playsInline preload="metadata"
        aria-label="Badminton replay showing player poses, shuttle tracking, shot calls and a court diagram"
        onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} />
      <button
        type="button"
        aria-label={playing ? "Pause demo" : "Play demo"}
        className="absolute bottom-2 right-2 size-10 grid place-items-center rounded-full bg-black/75 text-white hover:bg-black"
        onClick={() => {
          const player = video.current!;
          if (player.paused) void player.play().catch(() => {});
          else player.pause();
        }}
      >
        <svg aria-hidden="true" width="18" height="18" viewBox="0 0 18 18" fill="currentColor">
          <path d={playing ? "M4 2h3v14H4zM11 2h3v14h-3z" : "M4 2l12 7-12 7z"} />
        </svg>
      </button>
    </div>
  );
}
