"""Shuttle tracking via TrackNetV3 (vendored at third_party/TrackNetV3) → `shuttle` table.

We run the upstream predict.py UNMODIFIED via runpy, after monkeypatching:
- Tensor.cuda / Module.cuda → .to(cuda|mps|cpu)   (their code hardcodes .cuda())
- torch.load → map_location='cpu', weights_only=False  (ckpts saved on CUDA, torch 1.10)

Their pipeline: 8-frame sliding window heatmap UNet (with median-background as an extra
input channel) → temporal ensemble → InpaintNet rectifies occluded segments from the
trajectory itself. Output CSV: Frame, X, Y, Visibility (pixels in source resolution;
X=Y=0 means "not visible"). We import that into DuckDB keyed (match_id, frame_num),
with interpolated=True for the rows InpaintNet repaired (visible but heatmap missed).

CLI:
  PYTHONPATH=src python -m badminton.shuttle <match_id>             # full match (hours)
  PYTHONPATH=src python -m badminton.shuttle <match_id> --clip data/clips/..._s1_r1.mp4 \
      --start-frame F      # one clip, frame_num offset by F (smoke tests / per-rally runs)
"""

from __future__ import annotations

import argparse
import csv
import os
import runpy
import subprocess
import sys
from pathlib import Path

from . import config, db, device

TRACKNET_DIR = config.REPO_ROOT / "third_party" / "TrackNetV3"
CKPT_TRACKNET = TRACKNET_DIR / "ckpts" / "TrackNet_best.pt"
CKPT_INPAINT = TRACKNET_DIR / "ckpts" / "InpaintNet_best.pt"
PRED_DIR = config.REPO_ROOT / "data" / "shuttle_pred"


def _patch_torch():
    """Send TrackNetV3's hardcoded .cuda()/torch.load to the best available device."""
    import torch

    dev = torch.device(device.best())
    torch.Tensor.cuda = lambda self, *a, **k: self.to(dev)
    torch.nn.Module.cuda = lambda self, *a, **k: self.to(dev)
    _load = torch.load

    def load(*a, **k):
        k.setdefault("map_location", "cpu")
        k["weights_only"] = False
        return _load(*a, **k)

    torch.load = load

    # Force num_workers=0 on every DataLoader. predict.py sets num_workers=batch_size, and on
    # macOS DataLoader workers SPAWN — each pickles a full copy of the in-RAM frame_arr (~4GB at
    # 720p), so 8 workers = ~32GB+ → 70GB swap → OOM. In-process loading copies nothing; the MPS
    # forward is the bottleneck anyway. ponytail: blunt override, the only knob that caps the fan-out.
    import torch.utils.data as _tud
    _DataLoader = _tud.DataLoader

    def _dl(*a, **k):
        k["num_workers"] = 0
        k.pop("persistent_workers", None)
        k.pop("prefetch_factor", None)
        return _DataLoader(*a, **k)

    _tud.DataLoader = _dl                 # predict.py's `from torch.utils.data import DataLoader`
    return dev                            # runs after this patch, so it binds our wrapper


def run_tracknet(video_file: Path, save_dir: Path, eval_mode: str = "weight",
                 large_video: bool = True, batch_size: int = 8) -> Path:
    """Run upstream predict.py on a video; returns the prediction CSV path."""
    video_file = video_file.resolve()       # we chdir below — relative paths would break
    save_dir = save_dir.resolve()
    save_dir.mkdir(parents=True, exist_ok=True)
    dev = _patch_torch()
    print(f"[shuttle] TrackNetV3 on {video_file.name} (device={dev}, mode={eval_mode})")

    argv = ["predict.py",
            "--video_file", str(video_file),
            "--tracknet_file", str(CKPT_TRACKNET),
            "--inpaintnet_file", str(CKPT_INPAINT),
            "--save_dir", str(save_dir),
            "--eval_mode", eval_mode,
            "--batch_size", str(batch_size)]
    if large_video:
        argv.append("--large_video")

    old_argv, old_path, old_cwd = sys.argv, list(sys.path), Path.cwd()
    try:
        sys.argv = argv
        sys.path.insert(0, str(TRACKNET_DIR))
        import os
        os.chdir(TRACKNET_DIR)          # their utils assume repo-relative paths
        runpy.run_path(str(TRACKNET_DIR / "predict.py"), run_name="__main__")
    finally:
        sys.argv, sys.path = old_argv, old_path
        import os
        os.chdir(old_cwd)
    return save_dir / f"{video_file.stem}_ball.csv"


def import_csv(match_id: str, csv_file: Path, frame_offset: int = 0,
               replace_window: tuple[int, int] | None = None) -> int:
    """Load a TrackNetV3 prediction CSV into the shuttle table.

    frame_offset shifts CSV frame indices into full-video frame numbers (for clips).
    Rows in the target frame range are replaced (re-runs are idempotent).
    """
    rows = []
    with open(csv_file) as f:
        for r in csv.DictReader(f):
            fn = int(r["Frame"]) + frame_offset
            x, y, vis = float(r["X"]), float(r["Y"]), int(r["Visibility"])
            rows.append((match_id, fn, x if vis else None, y if vis else None, bool(vis)))
    if not rows:
        return 0

    lo, hi = replace_window or (rows[0][1], rows[-1][1])
    with db.transaction() as con:
        db.ensure_match(con, match_id)
        con.execute("DELETE FROM shuttle WHERE match_id=? AND frame_num BETWEEN ? AND ?",
                    [match_id, lo, hi])
        con.executemany(
            "INSERT INTO shuttle (match_id, frame_num, img_x, img_y, visible) "
            "VALUES (?, ?, ?, ?, ?)", rows)
    return len(rows)


def cut_exact(match_id: str, f0: int, f1: int) -> Path:
    """Write a frame-accurate clip [f0, f1] from the match video via cv2 (ffmpeg -ss
    seeks by time and can land frames off; we seek by exact frame index)."""
    import cv2
    m = config.get_match(match_id)
    video = config.REPO_ROOT / m["video_path"]
    out = PRED_DIR / match_id / f"win_{f0}_{f1}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(video))
    cap.set(cv2.CAP_PROP_POS_FRAMES, f0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    vw = cv2.VideoWriter(str(out), cv2.VideoWriter_fourcc(*"mp4v"),
                         cap.get(cv2.CAP_PROP_FPS), (w, h))
    for _ in range(f1 - f0 + 1):
        ok, frame = cap.read()
        if not ok:
            break
        vw.write(frame)
    cap.release()
    vw.release()
    return out


def track_video(match_id: str, clip: Path | None = None, frame_offset: int = 0,
                eval_mode: str = "weight") -> int:
    """Track one video (full match or clip) and persist to the shuttle table."""
    if clip is None:
        m = config.get_match(match_id)
        video = config.REPO_ROOT / m["video_path"]
        large = True
    else:
        video, large = clip, False
    out_csv = run_tracknet(video, PRED_DIR / match_id, eval_mode=eval_mode,
                           large_video=large)
    n = import_csv(match_id, out_csv, frame_offset=frame_offset)
    print(f"[shuttle] imported {n:,} frames into shuttle table ({match_id})")
    return n


def _chunk_ranges(f0: int, f1: int, chunk: int) -> list[tuple[int, int]]:
    """[(c0, c1), ...] inclusive sub-windows tiling [f0, f1]. Pure (resume/logging math)."""
    return [(c0, min(c0 + chunk - 1, f1)) for c0 in range(f0, f1 + 1, chunk)]


def _covered(match_id: str, c0: int, c1: int) -> int:
    con = db.connect(read_only=True)
    try:
        return con.execute("SELECT COUNT(*) FROM shuttle WHERE match_id=? AND frame_num "
                           "BETWEEN ? AND ?", [match_id, c0, c1]).fetchone()[0]
    finally:
        con.close()


def track_window(match_id: str, f0: int, f1: int, chunk: int = 1500,
                 resume: bool = False, eval_mode: str = "weight",
                 isolate: bool | None = None) -> int:
    """Chunked shuttle tracking over [f0, f1]: each chunk is cut → predicted → imported →
    its clip deleted, so progress is checkpointed (commit per chunk) and logged. With
    resume, only chunks with complete frame coverage are skipped; partial chunks are
    re-run atomically. On MPS, multi-chunk runs default to one fresh subprocess per
    chunk so unified memory is released between chunks."""
    import time
    chunks = _chunk_ranges(f0, f1, chunk)
    if isolate is None:
        isolate = device.best() == "mps" and len(chunks) > 1
    span, total, t0 = f1 - f0 + 1, 0, time.time()
    print(f"[shuttle] {match_id}: {len(chunks)} chunks over frames {f0}-{f1} "
          f"(chunk={chunk}, resume={resume}, isolate={isolate})", flush=True)
    for i, (c0, c1) in enumerate(chunks, 1):
        expected = c1 - c0 + 1
        if resume:
            cov = _covered(match_id, c0, c1)
            if cov == expected:
                print(f"[shuttle] [{i}/{len(chunks)}] skip {c0}-{c1} (already tracked)", flush=True)
                continue
            if cov > 0:
                print(f"[shuttle] [{i}/{len(chunks)}] partial {c0}-{c1} ({cov}/{expected}); re-running",
                      flush=True)
        if isolate and len(chunks) > 1:
            env = dict(os.environ)
            src_dir = str(config.REPO_ROOT / "src")
            existing = env.get("PYTHONPATH", "")
            if src_dir not in existing.split(os.pathsep):
                env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing}" if existing else src_dir
            subprocess.run(
                [sys.executable, "-m", "badminton.shuttle", match_id,
                 "--window", str(c0), str(c1), "--chunk", str(chunk),
                 "--eval-mode", eval_mode, "--in-process"],
                cwd=config.REPO_ROOT, env=env, check=True)
            cov = _covered(match_id, c0, c1)
            if cov != expected:
                raise RuntimeError(
                    f"incomplete shuttle window {c0}-{c1}: {cov}/{expected} frames")
            n = cov
        else:
            clip = cut_exact(match_id, c0, c1)
            # large_video=False (non-streaming): the streaming reader crashes at clip boundaries
            # (upstream dataset.py frame_list[-1] on empty). Memory is bounded by keeping --chunk
            # small: a 720p frame is ~2.76MB, so 1500 frames ~= 4GB. ponytail: shrink --chunk if OOM.
            out_csv = run_tracknet(clip, PRED_DIR / match_id, eval_mode=eval_mode, large_video=False)
            n = import_csv(match_id, out_csv, frame_offset=c0, replace_window=(c0, c1))
            clip.unlink(missing_ok=True)    # chunk mp4 imported; don't hoard disk
            device.empty_cache()            # release accelerator cache between chunks (OOM insurance)
        total += n
        done = c1 - f0 + 1
        el = (time.time() - t0) / 60
        eta = el / done * (span - done) if done else 0
        print(f"[shuttle] [{i}/{len(chunks)}] {c0}-{c1} -> {n:,} frames | "
              f"{100 * done / span:.0f}% | elapsed {el:.1f}m | ETA {eta:.0f}m", flush=True)
    print(f"[shuttle] DONE {match_id}: {total:,} frames imported this run", flush=True)
    return total


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="TrackNetV3 shuttle tracking → DuckDB")
    ap.add_argument("match_id")
    ap.add_argument("--clip", type=Path, default=None,
                    help="track a clip instead of the full match video")
    ap.add_argument("--start-frame", type=int, default=0,
                    help="full-video frame number of the clip's first frame")
    ap.add_argument("--window", type=int, nargs=2, metavar=("F0", "F1"), default=None,
                    help="track exact video frames [F0, F1] (chunked, resumable)")
    ap.add_argument("--chunk", type=int, default=1500,
                    help="frames per checkpointed chunk (~2.76MB/frame at 720p; keep RAM-safe)")
    ap.add_argument("--resume", action="store_true", help="skip chunks already in the table")
    ap.add_argument("--eval-mode", default="weight",
                    choices=["nonoverlap", "average", "weight"],
                    help="temporal ensemble mode (nonoverlap = 8x faster, less accurate)")
    iso = ap.add_mutually_exclusive_group()
    iso.add_argument("--isolate", action="store_true",
                     help="run each chunk in a fresh subprocess to reclaim accelerator memory")
    iso.add_argument("--in-process", action="store_true",
                     help="run all chunks in the current process (overrides MPS default)")
    args = ap.parse_args()
    if args.clip:                            # single small clip — no chunking needed
        track_video(args.match_id, clip=args.clip, frame_offset=args.start_frame,
                    eval_mode=args.eval_mode)
    else:
        if args.window:
            f0, f1 = args.window
        else:                                # full match: frame range from the video
            import cv2
            cap = cv2.VideoCapture(str(config.REPO_ROOT / config.get_match(args.match_id)["video_path"]))
            f0, f1 = 0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) - 1
            cap.release()
        isolate = True if args.isolate else (False if args.in_process else None)
        track_window(args.match_id, f0, f1, args.chunk, args.resume, args.eval_mode,
                     isolate=isolate)
