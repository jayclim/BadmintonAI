"""Move an already-tracked match onto a corrected court calibration, without re-tracking.

`tracks` stores the pixel each position came from, so a new homography only needs that pixel
projected again. Never edit the homography in matches.yaml by hand for a tracked match:
labels are projected live from the config while tracks keep their stored metres, so the two
would silently disagree. This updates both together.

  python -m badminton.auto_calibrate <match_id> --out corners.json    # needs the video
  python -m badminton.reproject <match_id> --corners corners.json             # dry run
  python -m badminton.reproject <match_id> --corners corners.json --write

Afterwards rebuild what was derived from court metres: pipeline, labelfree, export_web.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from . import config, court, db


def read_corners(path: Path | str, match_id: str) -> np.ndarray:
    """Corners from auto_calibrate --out, or from scripts/calibration_audit.py --out."""
    data = json.loads(Path(path).read_text())
    if isinstance(data, list):
        data = next((r for r in data if r["match_id"] == match_id), None)
        if data is None:
            raise ValueError(f"{path} has no entry for {match_id}")
    if data["match_id"] != match_id:
        raise ValueError(f"{path} is for {data['match_id']}, not {match_id}")
    corners = np.array(data["auto_corners_px"], dtype=float)
    if corners.shape != (4, 2) or not np.isfinite(corners).all():
        raise ValueError(f"{path}: expected 4 finite corner points")
    return corners


def reproject(match_id: str, corners: np.ndarray, write: bool = False) -> dict:
    m = config.get_match(match_id)
    if m.get("discipline") != "singles":
        raise ValueError("singles only: doubles tracks carry smoothed rows owned by badminton.doubles")
    H = court.compute_homography(corners)
    con = db.connect(read_only=True)
    try:
        rows = con.execute(
            "SELECT frame_num, player_id, img_x, img_y, court_x, court_y FROM tracks "
            "WHERE match_id=? AND img_x IS NOT NULL AND img_y IS NOT NULL", [match_id]).df()
        total = con.execute("SELECT COUNT(*) FROM tracks WHERE match_id=?", [match_id]).fetchone()[0]
    finally:
        con.close()
    if not len(rows):
        raise ValueError(f"no tracks for {match_id}")
    if len(rows) != total:
        raise ValueError(f"{total - len(rows)} tracks have no pixel position; re-track instead")
    new = court.image_to_court(rows[["img_x", "img_y"]].to_numpy(), H)
    old = rows[["court_x", "court_y"]].to_numpy()
    shift = np.linalg.norm(new - old, axis=1)
    far = rows["player_id"].eq("far").to_numpy()
    out = dict(rows=total, shift_median_m=float(np.median(shift)), shift_p90_m=float(np.percentile(shift, 90)),
               # Kept under their tracked id: a player at the net is still the same player.
               across_net=int(((new[:, 1] >= court.NET_Y_M) != far).sum()))
    if not write:
        return out

    rows["new_x"], rows["new_y"] = new[:, 0].astype(float), new[:, 1].astype(float)
    updates = {"court_corners_px": corners.tolist(), "homography": H.flatten().tolist(),
               "calibration": "auto"}
    if "court_corners_hand_px" not in m and m.get("calibration") != "auto":
        updates["court_corners_hand_px"] = m["court_corners_px"]
    with db.transaction() as con:
        con.register("moved", rows[["frame_num", "player_id", "new_x", "new_y"]])
        con.execute("UPDATE tracks SET court_x=moved.new_x, court_y=moved.new_y FROM moved "
                    "WHERE tracks.match_id=? AND tracks.frame_num=moved.frame_num "
                    "AND tracks.player_id=moved.player_id", [match_id])
        # matches.homography is an unread copy, and DuckDB refuses to update a referenced row.
        config.update_match(match_id, updates)      # inside: a failed config write rolls back the DB
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("match_id")
    ap.add_argument("--corners", type=Path, required=True)
    ap.add_argument("--write", action="store_true", help="update tracks and matches.yaml")
    args = ap.parse_args()
    r = reproject(args.match_id, read_corners(args.corners, args.match_id), args.write)
    print(f"{r['rows']:,} tracks | moved median {r['shift_median_m']:.2f} m, p90 {r['shift_p90_m']:.2f} m | "
          f"{r['across_net']} now across the net line")
    print("written; now rebuild pipeline, labelfree and export_web" if args.write else "dry run; pass --write to save")


if __name__ == "__main__":
    main()
