"""One command from a broadcast URL to dashboard data, resumable and timed.

  python -m badminton.add_match my_match --url https://youtu.be/... \\
      --players "Loser Name" "Winner Name" --tournament "Open 2025" --round Finals --date 2025-01-01
  python -m badminton.add_match my_match                  # resume after a failure
  python -m badminton.add_match my_match --from strokes   # redo a stage and all after it
  python -m badminton.add_match my_match --dry-run

Each stage is the existing CLI in its own process, so accelerator memory is returned between
stages. data/logs/<match>/run.json records status and wall time; with --usd-per-hour it also
gives the cost of a rented GPU. The shot classifier trains on the labeled matches, so a fresh
machine needs a copy of data/db/badminton.duckdb as well as the vendored checkpoints.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config, db

STAGES = ["download", "calibrate", "players", "shuttle", "strokes", "scores",
          "rescue", "rescore", "clips", "export"]
TRAIN_MATCH = "india_open_2022_final"       # geometry-only fallback classifier


def commands(match_id: str, start: int, end: int) -> dict[str, list[str]]:
    mod = lambda name, *a: [sys.executable, "-m", f"badminton.{name}", match_id, *a]    # noqa: E731
    script = lambda name, *a: [sys.executable, f"scripts/{name}.py", "--match", match_id, *a]  # noqa: E731
    return {
        "download": mod("fetch_video"),
        "calibrate": mod("auto_calibrate", "--write", "--start", str(start), "--end", str(end)),
        "players": script("parse_match", "--model", "yolo11x-pose.pt",
                          "--start", str(start), "--end", str(end), "--resume"),
        "shuttle": mod("shuttle", "--window", str(start), str(end - 1), "--resume"),
        # Two passes: the first score timeline certifies which rallies were missed, the second
        # stroke pass goes back for them, and the scores are then rebuilt on the full list.
        "strokes": mod("pipeline", "--label-free", "--write", "--no-rescue", "--train-match", TRAIN_MATCH),
        "scores": mod("labelfree", "--build"),
        "rescue": mod("pipeline", "--label-free", "--write", "--train-match", TRAIN_MATCH),
        "rescore": mod("labelfree", "--build"),
        "clips": script("render_web_clips", "--force"),
        "export": [sys.executable, "-m", "badminton.export_web", "--match", match_id],
    }


def missing() -> list[str]:
    """Everything a run needs that is not in git, checked before hours of GPU time."""
    third = config.REPO_ROOT / "third_party"
    need = [third / "TrackNetV3/ckpts/TrackNet_best.pt", third / "TrackNetV3/ckpts/InpaintNet_best.pt",
            third / "BST/bst_weights/bst_0_JnB_bone_merged.pt", db.DEFAULT_DB]
    return [f"command {c}" for c in ("ffmpeg", "yt-dlp") if not shutil.which(c)] + \
           [str(p.relative_to(config.REPO_ROOT)) for p in need if not p.exists()]


def register(match_id: str, args) -> None:
    if match_id in config.load_matches():
        if args.url or args.players:
            raise SystemExit(f"{match_id} is already registered; edit config/matches.yaml to change it")
        return
    if not (args.url and args.players):
        raise SystemExit("a new match needs --url and --players LOSER WINNER")
    config.update_match(match_id, dict(
        match_id=match_id, discipline="singles", tournament=args.tournament, round=args.round,
        match_date=args.date, players=list(args.players), video_url=args.url,
        video_path=f"data/raw/{match_id}.mp4", fps=30.0))


def frame_count(match_id: str) -> int:
    import cv2

    path = config.REPO_ROOT / config.get_match(match_id)["video_path"]
    cap = cv2.VideoCapture(str(path))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    if n <= 0:
        raise SystemExit(f"cannot read {path}")
    return n


def run(match_id: str, plan: list[str], state: dict, state_path: Path, window, execute) -> None:
    """Run ``plan`` in order, saving state after every stage and stopping at the first failure."""
    def save():
        state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1))
        tmp.replace(state_path)

    for name in plan:
        # The frame window is only known once the video exists.
        start, end = (0, 0) if name == "download" else window()
        entry = state["stages"].setdefault(name, dict(seconds=0.0))
        entry.update(status="running", started=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        save()
        print(f"\n== {name}", flush=True)
        t = time.monotonic()
        code = 1
        try:
            code = execute(commands(match_id, start, end)[name])
        finally:                # an interrupted attempt still used (paid) time
            entry["seconds"] = round(entry["seconds"] + time.monotonic() - t, 1)
            entry["status"] = "done" if code == 0 else "failed"
            save()
        if code:
            raise SystemExit(f"{name} failed (exit {code}). Fix it, then rerun the same command to resume.")


def pending(state: dict, from_stage: str | None) -> list[str]:
    """First unfinished stage onward: anything after a redone stage is stale."""
    if from_stage:
        return STAGES[STAGES.index(from_stage):]
    for i, s in enumerate(STAGES):
        if state["stages"].get(s, {}).get("status") != "done":
            return STAGES[i:]
    return []


def summary(state: dict, usd_per_hour: float | None) -> str:
    lines = [f"  {s:<10} {state['stages'][s]['seconds'] / 60:7.1f} min  {state['stages'][s]['status']}"
             for s in STAGES if s in state["stages"]]
    hours = sum(e["seconds"] for e in state["stages"].values()) / 3600
    cost = f"  ${hours * usd_per_hour:.2f}" if usd_per_hour is not None else ""
    return "\n".join(lines + [f"  {'total':<10} {hours * 60:7.1f} min{cost}"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("match_id")
    ap.add_argument("--url")
    ap.add_argument("--players", nargs=2, metavar=("LOSER", "WINNER"))
    ap.add_argument("--tournament", default="")
    ap.add_argument("--round", default="")
    ap.add_argument("--date", default="")
    ap.add_argument("--start", type=int, default=None, help="first play frame (default 0)")
    ap.add_argument("--end", type=int, default=None, help="frame after the last play (default: video end)")
    ap.add_argument("--from", dest="from_stage", choices=STAGES)
    ap.add_argument("--usd-per-hour", type=float, default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    known = config.load_matches().get(args.match_id)
    if known and known.get("discipline") != "singles":
        raise SystemExit("singles only; doubles has its own chain (docs/DOUBLES.md)")
    state_path = config.REPO_ROOT / "data/logs" / args.match_id / "run.json"
    if state_path.exists():
        state = json.loads(state_path.read_text())
    elif known and known.get("homography"):
        raise SystemExit(f"{args.match_id} was built before this runner; its data is durable, so it will "
                         "not be redone. Use the stage CLIs (docs/ADD_A_MATCH.md) to refresh it.")
    else:
        state = dict(match_id=args.match_id, stages={})
    asked = {k: v for k, v in (("start", args.start), ("end", args.end)) if v is not None}
    changed = any(state.get(k) not in (None, v) for k, v in asked.items())
    if changed and "players" in state["stages"]:
        raise SystemExit("the frame window is fixed once tracking has started")
    state.update(asked)

    if args.from_stage in ("download", "calibrate") and "players" in state["stages"]:
        raise SystemExit("tracks already exist and were projected with the current calibration; "
                         "use badminton.auto_calibrate --out, then badminton.reproject")
    plan = pending(state, args.from_stage)
    if args.dry_run:
        cmds = commands(args.match_id, state.get("start") or 0, state.get("end") or 0)
        print("\n".join(f"{s:<10} {' '.join(cmds[s][1:])}" for s in plan) or "nothing to do")
        print("(--end 0 means: the video's last frame, read after download)")
        print("missing: " + (", ".join(missing()) or "nothing"))
        return
    if not plan:
        print(f"{args.match_id} is complete\n" + summary(state, args.usd_per_hour))
        return
    if gaps := missing():
        raise SystemExit("not ready, missing: " + ", ".join(gaps) + " (docs/ADD_A_MATCH.md, step 0)")
    register(args.match_id, args)

    def window():
        state.setdefault("start", 0)
        if "end" not in state:
            state["end"] = frame_count(args.match_id)
        if not 0 <= state["start"] < state["end"]:
            raise SystemExit(f"bad frame window {state['start']}-{state['end']}")
        return state["start"], state["end"]

    env = dict(os.environ, PYTHONPATH=str(config.REPO_ROOT / "src"))
    execute = lambda cmd: subprocess.run(cmd, cwd=config.REPO_ROOT, env=env).returncode   # noqa: E731
    try:
        run(args.match_id, plan, state, state_path, window, execute)
    finally:
        print("\n" + summary(state, args.usd_per_hour))


if __name__ == "__main__":
    main()
