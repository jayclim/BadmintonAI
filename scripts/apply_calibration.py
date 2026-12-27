"""Move the four labeled singles matches onto the corrected court calibration, end to end.

  PYTHONPATH=src .venv/bin/python scripts/apply_calibration.py            # dry run
  PYTHONPATH=src .venv/bin/python scripts/apply_calibration.py --write

--write backs up the database, config and snapshots, re-projects the stored tracks, rebuilds
strokes and scores, and compares accuracy before and after. It undoes everything if pooled
shot recovery drops by more than 0.5 points or any set final changes; otherwise it refreshes
the web data. No re-tracking. Close the Streamlit app first: the database takes one writer.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from badminton import config, db, export_web, labelfree, reproject  # noqa: E402

ROOT = config.REPO_ROOT
CORNERS = ROOT / "docs/calibration_audit.json"
MATCHES = ["india_open_2022_final", "denmark_open_2022_sf",
           "all_england_2022_sf", "all_england_2022_ws_final"]
MAX_DROP = 0.005


def score() -> dict:
    """Per-match agreement with human labels, and each set final."""
    out = {}
    for m in MATCHES:
        a, t = export_web._agreement(m), export_web._tracking_validation(m)
        out[m] = dict(n=a["nLabel"], recovered=a["e2e"], joint=a["jointE2e"], tracking_m=t["medianM"],
                      finals=json.loads(labelfree.snapshot_path(m).read_text())["set_finals"])
    return out


def pooled(s: dict) -> float:
    return sum(r["recovered"] * r["n"] for r in s.values()) / sum(r["n"] for r in s.values())


def verdict(before: dict, after: dict) -> str | None:
    """Reason to reject the new data, or None."""
    changed = [m for m in before if before[m]["finals"] != after[m]["finals"]]
    if changed:
        return "set finals changed: " + ", ".join(changed)
    if pooled(after) < pooled(before) - MAX_DROP:
        return f"pooled shot recovery fell {pooled(before):.1%} -> {pooled(after):.1%}"
    return None


def protected() -> list[Path]:
    return [db.DEFAULT_DB, config.MATCHES_YAML, *(labelfree.snapshot_path(m) for m in MATCHES)]


def backup(dest: Path) -> None:
    db.connect().close()        # folds any leftover write-ahead log into the file; fails if in use
    dest.mkdir(parents=True)
    for p in protected():
        shutil.copy2(p, dest / p.name)


def restore(dest: Path) -> None:
    # A log from the abandoned run would otherwise replay onto the restored file.
    db.DEFAULT_DB.with_name(db.DEFAULT_DB.name + ".wal").unlink(missing_ok=True)
    for p in protected():
        shutil.copy2(dest / p.name, p)


def stage(*args: str) -> None:
    print("\n== " + " ".join(args), flush=True)
    subprocess.run([sys.executable, *args], cwd=ROOT, check=True,
                   env=dict(os.environ, PYTHONPATH=str(ROOT / "src")))


def rebuild() -> None:
    # Two passes per match: the first score timeline certifies which rallies were missed.
    for flags in (["--no-rescue"], []):
        for m in MATCHES:
            stage("-m", "badminton.pipeline", m, "--label-free", "--write", *flags)
            stage("-m", "badminton.labelfree", m, "--build")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--no-clips", action="store_true", help="skip re-rendering the annotated clips")
    args = ap.parse_args()
    lost = [str(p) for p in protected() if not p.exists()]
    if lost:
        raise SystemExit("not found: " + ", ".join(lost))

    corners = {m: reproject.read_corners(CORNERS, m) for m in MATCHES}
    for m in MATCHES:
        r = reproject.reproject(m, corners[m])
        print(f"{m}: {r['rows']:,} tracks would move, median {r['shift_median_m']:.2f} m, "
              f"p90 {r['shift_p90_m']:.2f} m")
    if not args.write:
        print("dry run; pass --write to apply")
        return

    before = score()
    saved = ROOT / "data/db" / f"backup-{datetime.now():%Y%m%d-%H%M%S}"
    backup(saved)
    print(f"backup -> {saved}")
    try:
        # All four move before any rebuild: each classifier trains on the other three.
        for m in MATCHES:
            reproject.reproject(m, corners[m], write=True)
        rebuild()
        after = score()
        print(f"\n{'match':<28}{'shot recovery':>18}{'tracking error':>20}")
        for m in MATCHES:
            b, a = before[m], after[m]
            print(f"{m:<28}{b['recovered']:>9.1%} ->{a['recovered']:>6.1%}"
                  f"{b['tracking_m']:>11.2f} ->{a['tracking_m']:>5.2f} m")
        print(f"{'pooled':<28}{pooled(before):>9.1%} ->{pooled(after):>6.1%}")
        reason = verdict(before, after)
        if reason:
            raise RuntimeError(reason)
    except BaseException as e:
        restore(saved)
        raise SystemExit(f"\nundone, everything restored from {saved}: {e!r}")
    (saved / "result.json").write_text(json.dumps(dict(before=before, after=after), indent=1))

    if not args.no_clips:
        for m in MATCHES:
            stage("scripts/render_web_clips.py", "--match", m, "--force")
    stage("-m", "badminton.export_web")
    print(f"\ndone. Before/after numbers: {saved / 'result.json'}\n"
          "Next: update the README accuracy table, then review and commit web/public.")


if __name__ == "__main__":
    main()
