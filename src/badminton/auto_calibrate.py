"""Automatic court calibration: broadcast video -> court homography, no clicks.

The broadcast's main camera is close to static and returns after every cutaway, so:

  1. sample frames across the match and keep the largest group that shares one view;
  2. take their per-pixel median, which removes players, shuttle and most graphics;
  3. find painted lines, then test every pairing of (2 cross-court + 2 lengthwise)
     detected lines with court-model lines and keep the best-supported homography;
  4. refine all 8 homography parameters against the sub-pixel centres of every line.

Fitting whole lines beats picking four corners: no single corner has to be visible.
A weak or inconsistent fit is refused (CalibrationError) rather than saved, because a bad
homography silently corrupts every stage after it.

  python -m badminton.auto_calibrate <match_id>              # print + write a preview
  python -m badminton.auto_calibrate <match_id> --write      # also save to matches.yaml
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import numpy as np

from . import config, court

FRAME_W, FRAME_H = 1280, 720        # the pixel frame every stored homography assumes

# Line CENTRES in metres. Lines are 4 cm wide and belong to the area they bound, so the
# outer lines sit 2 cm inside the 6.10 x 13.40 outline used by court.COURT_CORNERS_M.
_W, _L = court.COURT_WIDTH_M, court.COURT_LENGTH_M
CROSS_Y = np.array([0.02, 0.78, 4.70, _L - 4.70, _L - 0.78, _L - 0.02])
LONG_X = np.array([0.02, 0.48, _W / 2, _W - 0.48, _W - 0.02])

MIN_SUPPORT = 0.60          # share of model line samples lying on painted line
MIN_LINE_SUPPORT = 0.35     # a line counts as seen above this share
MIN_LINES = 8               # of the 12 segments
MAX_RESIDUAL_PX = 1.5       # median model-to-paint distance


class CalibrationError(RuntimeError):
    """No fit good enough to trust."""


@dataclass
class Calibration:
    corners_px: np.ndarray      # (4,2) outer corners, court.COURT_CORNERS_M order
    H: np.ndarray               # image px -> court metres
    support: float
    lines_seen: int
    residual_px: float
    frames_used: int = 1
    frames_sampled: int = 1


def model_segments() -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """The 12 painted segments (the front courts split the centre line in two)."""
    segs = [((0.0, y), (_W, y)) for y in CROSS_Y]
    segs += [((x, 0.0), (x, _L)) for x in LONG_X if x != _W / 2]
    segs += [((_W / 2, 0.0), (_W / 2, 4.70)), ((_W / 2, _L - 4.70), (_W / 2, _L))]
    # The far centre
    # half is short and sits behind the net, hence MIN_LINES well below the total.
    return segs


def _samples(per_segment: int = 60):
    pts, seg = [], []
    for i, (a, b) in enumerate(model_segments()):
        t = np.linspace(0.02, 0.98, per_segment)[:, None]
        pts.append(np.array(a) * (1 - t) + np.array(b) * t)
        seg.append(np.full(per_segment, i))
    return np.vstack(pts), np.concatenate(seg)


def _project(P: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """Court metres -> image px. P is (3,3) or a (N,3,3) batch."""
    q = np.column_stack([pts, np.ones(len(pts))]) @ np.swapaxes(P, -1, -2)
    w = q[..., 2:]
    return q[..., :2] / np.where(np.abs(w) < 1e-9, 1e-9, w)


def line_response(img: np.ndarray) -> np.ndarray:
    """Bright thin ridges on the whiteness (min) channel, float32.

    Coloured mats have at least one dark channel, so white paint separates on green, red
    and blue courts alike. A ridge must beat BOTH flanks, which rejects region edges.
    """
    import cv2

    g = cv2.GaussianBlur(img.min(axis=2).astype(np.float32), (0, 0), 0.8)
    best = np.zeros_like(g)
    for r in (4, 7):
        for dy, dx in ((0, r), (r, 0)):
            a = np.roll(g, (dy, dx), (0, 1))
            b = np.roll(g, (-dy, -dx), (0, 1))
            best = np.maximum(best, g - np.maximum(a, b))
    best[:8] = best[-8:] = 0
    best[:, :8] = best[:, -8:] = 0
    return best


def _apply_ignore(mask: np.ndarray, ignore) -> np.ndarray:
    for x0, y0, x1, y1 in ignore:
        mask[int(y0):int(y1), int(x0):int(x1)] = 0
    return mask


def _merge_lines(lines: list[tuple], limit: int) -> list[np.ndarray]:
    """Collapse near-duplicate Hough segments. Each item: (key_a, key_b, length, a, b),
    where the keys are the line's position at two reference rows/columns."""
    kept: list[list] = []
    for ka, kb, n, line in sorted(lines, key=lambda t: -t[2]):
        for k in kept:
            if abs(k[0] - ka) < 5 and abs(k[1] - kb) < 5:
                k[2] += n
                break
        else:
            kept.append([ka, kb, n, line])
    kept.sort(key=lambda k: -k[2])
    return [k[3] for k in kept[:limit]]


def _detect_lines(mask: np.ndarray):
    """(cross-court lines, lengthwise lines) as homogeneous image lines."""
    import cv2

    segs = cv2.HoughLinesP(mask, 1, np.pi / 720, 60, minLineLength=60, maxLineGap=25)
    cross, long = [], []
    if segs is None:
        return cross, long
    h, w = mask.shape
    for x0, y0, x1, y1 in segs.reshape(-1, 4).astype(float):
        n = np.hypot(x1 - x0, y1 - y0)
        ang = np.degrees(np.arctan2(y1 - y0, x1 - x0))
        ang = (ang + 90) % 180 - 90
        line = np.cross([x0, y0, 1.0], [x1, y1, 1.0])
        line /= np.hypot(*line[:2])
        if abs(ang) < 12:
            at = lambda x: -(line[0] * x + line[2]) / line[1]  # noqa: E731
            cross.append((at(w * .35), at(w * .65), n, line))
        elif abs(ang) > 35:
            at = lambda y: -(line[1] * y + line[2]) / line[0]  # noqa: E731
            long.append((at(h * .5), at(h * .9), n, line))
    return _merge_lines(cross, 12), _merge_lines(long, 10)


def _homographies(quads_px: np.ndarray, quads_m: np.ndarray) -> np.ndarray:
    """Batched 4-point DLT, court metres -> image px. Inputs (N,4,2)."""
    n = len(quads_px)
    X, Y = quads_m[..., 0], quads_m[..., 1]
    u, v = quads_px[..., 0], quads_px[..., 1]
    A = np.zeros((n, 8, 8))
    A[:, 0::2, 0], A[:, 0::2, 1], A[:, 0::2, 2] = X, Y, 1
    A[:, 1::2, 3], A[:, 1::2, 4], A[:, 1::2, 5] = X, Y, 1
    A[:, 0::2, 6], A[:, 0::2, 7] = -u * X, -u * Y
    A[:, 1::2, 6], A[:, 1::2, 7] = -v * X, -v * Y
    b = np.zeros((n, 8, 1))
    b[:, 0::2, 0], b[:, 1::2, 0] = u, v
    ok = np.abs(np.linalg.det(A)) > 1e-6
    out = np.full((n, 3, 3), np.nan)
    if ok.any():
        sol = np.linalg.solve(A[ok], b[ok])[..., 0]
        out[ok] = np.concatenate([sol, np.ones((len(sol), 1))], 1).reshape(-1, 3, 3)
    return out


def _plausible(P: np.ndarray, w: int, h: int) -> np.ndarray:
    """Broadcast baseline view: upright, not mirrored, near end wider, court mostly in shot."""
    c = _project(P, court.COURT_CORNERS_M.astype(float))
    nl, nr, fr, fl = (c[:, i] for i in range(4))
    near, far = nr[:, 0] - nl[:, 0], fr[:, 0] - fl[:, 0]
    depth = (nl[:, 1] + nr[:, 1] - fl[:, 1] - fr[:, 1]) / 2
    with np.errstate(invalid="ignore"):
        return (np.isfinite(c).all((1, 2)) & (near > .35 * w) & (far > .15 * w)
                & (near > 1.05 * far) & (near < 4 * far)
                & (depth > .25 * h) & (depth < 1.1 * h)
                & (np.abs(nl[:, 1] - nr[:, 1]) < .12 * h)
                & (np.abs(fl[:, 1] - fr[:, 1]) < .12 * h)
                & (c[..., 0] > -.15 * w).all(1) & (c[..., 0] < 1.15 * w).all(1)
                & (c[..., 1] > 0).all(1) & (c[..., 1] < 1.15 * h).all(1))


def _search(mask: np.ndarray) -> np.ndarray | None:
    """Best court->image homography over all line pairings, or None."""
    import cv2

    h, w = mask.shape
    cross, long = _detect_lines(mask)
    if len(cross) < 2 or len(long) < 2:
        return None
    at_x = lambda ln: -(ln[0] * w / 2 + ln[2]) / ln[1]      # noqa: E731
    at_y = lambda ln: -(ln[1] * h * .7 + ln[2]) / ln[0]     # noqa: E731
    cross.sort(key=at_x, reverse=True)      # near (bottom) first, like CROSS_Y
    long.sort(key=at_y)                     # left first, like LONG_X

    C, G = np.array(list(combinations(cross, 2))), np.array(list(combinations(long, 2)))
    q = np.stack([np.cross(C[:, None, i], G[None, :, j]) for i, j in ((0, 0), (0, 1), (1, 1), (1, 0))],
                 axis=2).reshape(-1, 4, 3)
    q = q[(np.abs(q[..., 2]) > 1e-9).all(1)]
    img_quads = q[..., :2] / q[..., 2:]
    if not len(img_quads):
        return None
    # unit square -> image once per detected quad; court -> unit square is just a scale and
    # shift per model rectangle, so 150 pairings cost a matrix product instead of a solve.
    unit = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
    U = _homographies(img_quads, np.broadcast_to(unit, img_quads.shape))
    U = U[np.isfinite(U).all((1, 2))]

    # Distance to nearest paint, truncated so an occluded stretch costs a bounded amount.
    dist = np.minimum(cv2.distanceTransform(255 - mask, cv2.DIST_L2, 5), 8.0)

    def cost(P, pts):
        uv = np.rint(_project(P, pts)).astype(int)
        inside = (uv[..., 0] >= 0) & (uv[..., 0] < w) & (uv[..., 1] >= 0) & (uv[..., 1] < h)
        d = np.where(inside, dist[uv[..., 1].clip(0, h - 1), uv[..., 0].clip(0, w - 1)], 8.0)
        return d.mean(1)

    coarse, fine = _samples(6)[0], _samples(20)[0]
    best, best_cost = None, np.inf
    for y0, y1 in combinations(CROSS_Y, 2):
        for x0, x1 in combinations(LONG_X, 2):
            to_unit = np.array([[1 / (x1 - x0), 0, -x0 / (x1 - x0)],
                                [0, 1 / (y1 - y0), -y0 / (y1 - y0)], [0, 0, 1]])
            P = U @ to_unit
            P = P[_plausible(P, w, h)]
            if not len(P):
                continue
            P = P[np.argsort(cost(P, coarse))[:20]]
            c = cost(P, fine)
            i = int(c.argmin())
            if c[i] < best_cost:
                best, best_cost = P[i], c[i]
    return best


def _measure(resp: np.ndarray, P: np.ndarray, reach: float, thresh: float):
    """Signed offset from each model sample to the paint centre along the line normal."""
    import cv2

    pts, seg = _samples()
    ends = np.array(model_segments())
    direction = (ends[:, 1] - ends[:, 0])
    direction = direction / np.linalg.norm(direction, axis=1, keepdims=True)
    uv = _project(P, pts)
    tang = _project(P, pts + 0.01 * direction[seg]) - uv
    tang /= np.linalg.norm(tang, axis=1, keepdims=True) + 1e-12
    normal = np.column_stack([-tang[:, 1], tang[:, 0]])
    offs = np.arange(-reach, reach + .01, 0.5)
    grid = uv[:, None] + offs[None, :, None] * normal[:, None]
    prof = cv2.remap(resp, grid[..., 0].astype(np.float32), grid[..., 1].astype(np.float32),
                     cv2.INTER_LINEAR, borderValue=0)
    peak = prof.argmax(1)
    ok = prof.max(1) > thresh
    # Centroid around the peak: sub-pixel, and symmetric across the paint.
    wts = prof * (np.abs(offs[None] - offs[peak][:, None]) <= 2.5)
    off = (wts * offs).sum(1) / np.maximum(wts.sum(1), 1e-6)
    return pts, seg, uv, normal, off, ok


def _refine(resp: np.ndarray, P: np.ndarray, thresh: float, reaches=(10, 6, 4, 4, 3, 3)) -> np.ndarray:
    """Point-to-line Gauss-Newton with Tukey weights over the 8 free parameters."""
    P = P / P[2, 2]
    for reach in reaches:
        pts, _, uv, nrm, off, ok = _measure(resp, P, reach, thresh)
        if ok.sum() < 40:
            break
        X, Y = pts[ok, 0], pts[ok, 1]
        u, v = uv[ok, 0], uv[ok, 1]
        nx, ny, r = nrm[ok, 0], nrm[ok, 1], off[ok]
        w = P[2, 0] * X + P[2, 1] * Y + 1
        t = nx * u + ny * v
        J = np.column_stack([nx * X, nx * Y, nx, ny * X, ny * Y, ny, -t * X, -t * Y]) / w[:, None]
        wt = (1 - np.clip(r / (reach + 1), -1, 1) ** 2)       # sqrt of the Tukey weight
        scale = np.linalg.norm(J, axis=0) + 1e-12
        step, *_ = np.linalg.lstsq(J / scale * wt[:, None], r * wt, rcond=None)
        P = P + np.append(step / scale, 0).reshape(3, 3)
    return P


def _quality(resp: np.ndarray, P: np.ndarray, thresh: float):
    _, seg, _, _, off, ok = _measure(resp, P, 5, thresh)
    near = ok & (np.abs(off) <= 2.5)
    per = np.array([near[seg == i].mean() for i in range(seg.max() + 1)])
    resid = float(np.median(np.abs(off[ok]))) if ok.any() else np.inf
    return float(near.mean()), int((per > MIN_LINE_SUPPORT).sum()), resid


def _threshold(resp: np.ndarray) -> float:
    return float(max(10.0, np.percentile(resp, 95) * .6))


def fit_image(img: np.ndarray, ignore=()) -> Calibration:
    """Calibrate from one clean image. ``ignore``: (x0,y0,x1,y1) boxes to disregard."""
    import cv2

    h, w = img.shape[:2]
    if (w, h) != (FRAME_W, FRAME_H):
        if abs(w / h - FRAME_W / FRAME_H) > .01:
            raise CalibrationError(f"expected a 16:9 frame, got {w}x{h}")
        img = cv2.resize(img, (FRAME_W, FRAME_H), interpolation=cv2.INTER_CUBIC)
    resp = _apply_ignore(line_response(img), ignore)
    thresh = _threshold(resp)
    P = _search((resp > thresh).astype(np.uint8) * 255)
    if P is None:
        raise CalibrationError("no court found")
    P = _refine(resp, P, thresh)
    support, seen, resid = _quality(resp, P, thresh)
    if support < MIN_SUPPORT or seen < MIN_LINES or resid > MAX_RESIDUAL_PX:
        raise CalibrationError(f"weak fit: support {support:.0%}, {seen} lines, residual {resid:.2f}px")
    corners = _project(P, court.COURT_CORNERS_M.astype(float))
    return Calibration(corners, court.compute_homography(corners), support, seen, resid)


def dominant_views(frames: list[np.ndarray], ignore=(), min_corr: float = .5) -> list[np.ndarray]:
    """Index groups of frames sharing a camera view, largest first (greedy)."""
    import cv2

    desc = []
    for f in frames:
        r = _apply_ignore(np.minimum(line_response(f), 40), ignore)
        d = cv2.resize(cv2.GaussianBlur(r, (0, 0), 3), (160, 90), interpolation=cv2.INTER_AREA)
        d = d[30:].ravel()                  # the court; crowd and score graphics sit above
        d = d - d.mean()
        desc.append(d / (np.linalg.norm(d) + 1e-9))
    sim = np.array(desc) @ np.array(desc).T
    left, groups = np.ones(len(frames), bool), []
    while left.any():
        nb = (sim >= min_corr) & left[None] & left[:, None]
        g = np.flatnonzero(nb[int(nb.sum(1).argmax())])
        if len(g) < 3:
            break
        groups.append(g)
        left[g] = False
    return groups


def fit_frames(frames: list[np.ndarray], ignore=(), max_views: int = 3) -> tuple[Calibration, np.ndarray]:
    """Calibrate from frames sampled across a match. Returns (calibration, median image)."""
    import cv2

    if len(frames) < 3:
        raise CalibrationError(f"need at least 3 frames, got {len(frames)}")
    frames = [f if f.shape[:2] == (FRAME_H, FRAME_W) else
              cv2.resize(f, (FRAME_W, FRAME_H), interpolation=cv2.INTER_CUBIC) for f in frames]
    reasons = []
    for g in dominant_views(frames, ignore)[:max_views]:
        plate = np.median(np.stack([frames[i] for i in g[:: max(1, len(g) // 25)]]), axis=0).astype(np.uint8)
        try:
            cal = fit_image(plate, ignore)
        except CalibrationError as e:
            reasons.append(f"{len(g)} frames: {e}")
            continue
        cal.frames_used, cal.frames_sampled = len(g), len(frames)
        return cal, plate
    raise CalibrationError("no view fits a court (" + ("; ".join(reasons) or "no repeated view") + ")")


def sample_video(path: Path | str, n: int = 80, start: int = 0, end: int | None = None) -> list[np.ndarray]:
    import cv2

    cap = cv2.VideoCapture(str(path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    end = min(end or total, total)
    out = []
    for f in np.linspace(start, max(start, end - 1), n).astype(int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(f))
        ok, img = cap.read()
        if ok:
            out.append(img)
    cap.release()
    if not out:
        raise CalibrationError(f"no frames decoded from {path}")
    return out


def draw(img: np.ndarray, cal: Calibration) -> np.ndarray:
    import cv2

    out, P = img.copy(), np.linalg.inv(cal.H.astype(float))
    for a, b in model_segments():
        p, q = _project(P, np.array([a, b]))
        cv2.line(out, tuple(np.rint(p).astype(int).tolist()), tuple(np.rint(q).astype(int).tolist()),
                 (0, 0, 255), 1, cv2.LINE_AA)
    return out


def main() -> None:
    import cv2

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("match_id")
    ap.add_argument("--frames", type=int, default=80)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--end", type=int, default=None)
    ap.add_argument("--write", action="store_true", help="save to config/matches.yaml")
    ap.add_argument("--force", action="store_true", help="replace an existing calibration")
    ap.add_argument("--preview", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None, help="save corners as JSON for badminton.reproject")
    args = ap.parse_args()

    m = config.get_match(args.match_id)
    if args.write and m.get("homography") and not args.force:
        raise SystemExit(f"{args.match_id} is already calibrated; use --out and "
                         "badminton.reproject if it has tracks, or --force if it has none")
    try:
        cal, plate = fit_frames(sample_video(config.REPO_ROOT / m["video_path"], args.frames,
                                             args.start, args.end))
    except CalibrationError as e:
        raise SystemExit(f"auto-calibration refused: {e}\n"
                         f"Fall back to: python -m badminton.calibrate_court {args.match_id}")
    for lbl, (x, y) in zip(court.CORNER_LABELS, cal.corners_px):
        print(f"  {lbl:>10}: ({x:.1f}, {y:.1f}) px")
    print(f"support {cal.support:.0%} · {cal.lines_seen} lines · residual {cal.residual_px:.2f} px · "
          f"{cal.frames_used}/{cal.frames_sampled} frames in the main view")
    preview = args.preview or config.REPO_ROOT / "data/cache" / f"calibration_{args.match_id}.png"
    preview.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(preview), draw(plate, cal))
    print(f"preview -> {preview}")
    if args.out:
        args.out.write_text(json.dumps(dict(match_id=args.match_id, auto_corners_px=cal.corners_px.tolist())))
    if args.write:
        config.update_match(args.match_id, {"court_corners_px": cal.corners_px.tolist(),
                                            "homography": cal.H.flatten().tolist(),
                                            "calibration": "auto"})
        print("saved -> config/matches.yaml")


if __name__ == "__main__":
    main()
