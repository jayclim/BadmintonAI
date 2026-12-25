"""Audit stored court calibrations against automatic ones, using only committed files.

Rally clips supply the footage and the web export supplies tracks, so this runs on a fresh
clone with no match video, DuckDB or model weights (needs opencv + numpy + pyyaml).

  PYTHONPATH=src python scripts/calibration_audit.py [--out docs/calibration_audit.json]

Between badminton.reproject and the next export_web, the exported tracks and the config
disagree, so ignore the position and tracking figures in that window.

The judge is the paint itself: how far each homography's model lines land from the white
lines in the image. Comparing auto with hand corners alone cannot say which one is wrong.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from badminton import auto_calibrate as ac, config, court  # noqa: E402

ROOT = config.REPO_ROOT
# Rendered onto the clips, not the broadcast: minimap + legend, AI score, frame counter.
CLIP_GRAPHICS = [(1010, 0, 1280, 580), (0, 0, 440, 90), (0, 680, 160, 720)]
# The doubles clips have the stored court drawn over the paint, so they cannot be a fair test.
MATCHES = ["india_open_2022_final", "denmark_open_2022_sf",
           "all_england_2022_sf", "all_england_2022_ws_final"]
SS_OFFSET = 6       # export_web.SS_OFFSET: label frame -> track frame


def clip_frames(match_id: str) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """(mid-rally frame, final frame) per clip. Final frames are often cutaways."""
    mids, lasts = [], []
    for p in sorted((ROOT / "web/public/clips" / match_id).glob("*.mp4")):
        cap = cv2.VideoCapture(str(p))
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        for at, dest in ((n // 2, mids), (n - 2, lasts)):
            cap.set(cv2.CAP_PROP_POS_FRAMES, at)
            ok, f = cap.read()
            if ok:
                dest.append(cv2.resize(f, (ac.FRAME_W, ac.FRAME_H), interpolation=cv2.INTER_CUBIC))
        cap.release()
    return mids, lasts


def paint_error(plate: np.ndarray, H: np.ndarray, reach: int = 80) -> dict:
    """Distance from model line samples to the nearest painted line, truncated at ``reach``."""
    resp = ac._apply_ignore(ac.line_response(plate), CLIP_GRAPHICS)
    mask = (resp > ac._threshold(resp)).astype(np.uint8) * 255
    dist = np.minimum(cv2.distanceTransform(255 - mask, cv2.DIST_L2, 5), reach)
    uv = np.rint(ac._project(np.linalg.inv(H), ac._samples()[0])).astype(int)
    ok = (uv[:, 0] >= 0) & (uv[:, 0] < ac.FRAME_W) & (uv[:, 1] >= 0) & (uv[:, 1] < ac.FRAME_H)
    d = np.full(len(uv), float(reach))
    d[ok] = dist[uv[ok, 1], uv[ok, 0]]
    return dict(mean_px=round(float(d.mean()), 2), p90_px=round(float(np.percentile(d, 90)), 2),
                on_paint=round(float((d <= 3).mean()), 3))


def tracks(match_id: str) -> dict:
    out = {}
    for p in (ROOT / "web/public/data" / match_id / "replay").glob("*/*.json"):
        j = json.loads(p.read_text())
        for side in ("near", "far"):
            for f, x, y in j[side]:
                out[(f, side)] = (x, y)
    return out


def label_feet(match_id: str) -> list[tuple[int, float, float]]:
    rows = []
    for p in sorted((ROOT / "data/shuttleset" / match_id).glob("set*.csv")):
        for r in csv.DictReader(p.open(encoding="utf-8")):
            if r["player_location_x"] and r["player_location_y"]:
                rows.append((int(float(r["frame_num"])) + SS_OFFSET, float(r["player_location_x"]),
                             float(r["player_location_y"])))
    return rows


def tracking_error(tr: dict, feet: list, H_old: np.ndarray, H: np.ndarray) -> tuple[float, int]:
    """The exported tracking metric (export_web._tracking_validation). Stored track metres go back to pixels through the
    homography that produced them, then both sides are mapped through H."""
    frames, px = [f for f, *_ in feet], np.array([[x, y] for _, x, y in feet])
    lab = court.image_to_court(px, H)
    keys = list(tr)
    back = court.image_to_court(np.array([tr[k] for k in keys]), np.linalg.inv(H_old))
    now = dict(zip(keys, court.image_to_court(back, H)))
    errs = [min(np.linalg.norm(now[(f, s)] - xy) for s in ("near", "far") if (f, s) in now)
            for f, xy in zip(frames, lab) if (f, "near") in now or (f, "far") in now]
    return float(np.median(errs)), len(errs)


def audit(match_id: str) -> dict:
    cv2.setNumThreads(1)
    m = config.get_match(match_id)
    stored = m.get("court_corners_hand_px") or m["court_corners_px"]
    hand = np.array(stored, float)
    H_hand = court.compute_homography(hand)
    H_live = np.array(m["homography"], float).reshape(3, 3)     # what produced the exported tracks
    mids, lasts = clip_frames(match_id)
    cal, plate = ac.fit_frames(mids, CLIP_GRAPHICS)
    halves = [ac.fit_frames(mids[i::2], CLIP_GRAPHICS)[0].corners_px for i in (0, 1)]

    # Single frames: players in shot, no median. Accept/refuse against the main-view fit.
    good = wrong = refused = 0
    for f in (mids + lasts)[::12]:
        try:
            c = ac.fit_image(f, CLIP_GRAPHICS).corners_px
        except ac.CalibrationError:
            refused += 1
            continue
        if np.linalg.norm(c - cal.corners_px, axis=1).max() < 10:
            good += 1
        else:
            wrong += 1

    tr, feet = tracks(match_id), label_feet(match_id)
    px = court.image_to_court(np.array(list(tr.values())), np.linalg.inv(H_live))
    shift = np.linalg.norm(court.image_to_court(px, cal.H) - court.image_to_court(px, H_hand), axis=1)
    before, n = tracking_error(tr, feet, H_live, H_hand)
    after, _ = tracking_error(tr, feet, H_live, cal.H)
    return dict(
        match_id=match_id, frames_used=cal.frames_used, frames_sampled=cal.frames_sampled,
        support=round(cal.support, 3), residual_px=round(cal.residual_px, 2),
        auto_corners_px=np.round(cal.corners_px, 2).tolist(), hand_corners_px=np.round(hand, 2).tolist(),
        hand_vs_auto_corner_px=np.round(np.linalg.norm(cal.corners_px - hand, axis=1), 1).tolist(),
        split_half_corner_px=round(float(np.linalg.norm(halves[0] - halves[1], axis=1).max()), 2),
        paint_hand=paint_error(plate, H_hand), paint_auto=paint_error(plate, cal.H),
        single_frames=dict(right=good, wrong=wrong, refused=refused),
        position_shift_m=dict(median=round(float(np.median(shift)), 2),
                              p90=round(float(np.percentile(shift, 90)), 2)),
        tracking_median_m=dict(hand=round(before, 3), auto=round(after, 3), n=n))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--match", action="append", default=None)
    args = ap.parse_args()
    with ProcessPoolExecutor(4) as pool:
        rows = list(pool.map(audit, args.match or MATCHES))
    for r in rows:
        print(json.dumps({k: v for k, v in r.items() if not k.endswith("corners_px")}))
    if args.out:
        args.out.write_text(json.dumps(rows, indent=1) + "\n")


if __name__ == "__main__":
    main()
