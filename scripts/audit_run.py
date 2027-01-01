"""Read-only audit for the local checkpointed singles runner.

PYTHONPATH=src .venv/bin/python scripts/audit_run.py [ss22_022] [--json]
Exit 1 for a failed check, 2 for warnings or a deferred DB read, 0 for a
healthy pending or completed run. No inference, label import or network access.
"""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from badminton import add_match, config
from scripts import benchmark


def check_runner(folder, stages, result):
    errors, warnings = result["errors"], result["warnings"]
    if stages.keys() - set(add_match.STAGES):
        errors.append("unexpected stage in run.json")
    done = set()
    for name in add_match.STAGES:
        status = stages.get(name, {}).get("status")
        if status == "done" and "stage" not in result:
            done.add(name)
            continue
        if "stage" in result and status is not None:
            errors.append(f"{name} recorded before {result['stage']} completed")
        result.setdefault("stage", name)
        if status not in (None, "running"):
            errors.append(f"{name}: {status}")
    log = folder / "run.log"
    # Previous attempts remain in the append-only log after a successful resume.
    history = log.read_text(errors="replace")
    text = history.rsplit("Using Apple MPS, local source", 1)[-1]
    if re.search(r"Traceback \(most recent call last\)|^\w+Error:|^exit [1-9]|out of memory|segmentation fault", text, re.M | re.I):
        errors.append("run.log reports a failure")
    # A later OCR or export retry can reuse strokes from a previous process.
    if re.search(r"\[pipeline\] (BST|stack) unavailable|geometry only|classifier fallback", history, re.I):
        warnings.append("classifier fallback in run.log")
    if "export" in done:
        result["stage"] = "complete"
        return done
    pid = int((folder / "runner.pid").read_text())
    if pid <= 0:
        raise ValueError("invalid runner PID")
    result["runner_pid"] = pid
    try:
        os.kill(pid, 0)  # existence check only
        result["alive"] = True
    except ProcessLookupError:
        result["alive"] = False
        errors.append("runner exited before completion")
    except PermissionError:
        warnings.append("runner PID check denied")
    if time.time() - log.stat().st_mtime > 45 * 60:
        warnings.append("no log activity for 45 minutes")
    return done


def check_inputs(root, mid, state, match, errors):
    if (state["match_id"] != mid or state["start"] != 0 or state["end"] <= 0
            or (mid == "ss22_022" and state["end"] != 93450)):
        errors.append("wrong match or frame window")
    if match["video_path"] != f"data/raw/{mid}.mp4" or match["fps"] != 30:
        errors.append("unexpected video path or frame rate")
    weights = "third_party/TrackNetV3/ckpts/"
    for key, path in {"video": match["video_path"], "pose": "yolo11x-pose.pt",
                      "tracknet": weights + "TrackNet_best.pt", "inpaint": weights + "InpaintNet_best.pt"}.items():
        with (root / path).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != state["inputs"][key]:
                errors.append(f"{key} changed since launch")
    return json.dumps([state["inputs"], match.get("homography"), 1280, 1, 0.7, 4000], sort_keys=True)


def snapshot(con, mid):
    """Only aggregate reads. Release the shared lock before comparing files."""
    training = {m for m, in con.execute(
        "SELECT DISTINCT match_id FROM strokes WHERE source='shuttleset'").fetchall()}
    markers = con.execute("SELECT first_frame,end_exclusive,n_rows,inputs FROM singles_pose_checkpoints "
                          "WHERE match_id=? ORDER BY first_frame", [mid]).fetchall()
    tracks = con.execute("SELECT frame_num // 4000 * 4000, count(*), min(frame_num), max(frame_num) "
                         "FROM tracks WHERE match_id=? GROUP BY 1", [mid]).fetchall()
    shuttle = con.execute("SELECT frame_num // 1500 * 1500, count(*), min(frame_num), max(frame_num) "
                          "FROM shuttle WHERE match_id=? GROUP BY 1 ORDER BY 1", [mid]).fetchall()
    return training, markers, tracks, shuttle


def check_coverage(data, end, signature, done, errors):
    training, markers, tracks, shuttle = data
    if training != set(benchmark.REFERENCE.values()):
        errors.append("training roster differs from four reference matches")
    rows = {start: n for start, n, _, _ in tracks}
    if any(lo < 0 or hi >= end for _, _, lo, hi in tracks):
        errors.append("tracks outside run window")
    upto = 0
    for lo, hi, count, inputs in markers:
        if lo != upto or lo >= end or hi != min(lo + 4000, end):
            errors.append(f"player checkpoint gap or invalid range at {lo}")
        if rows.pop(lo, 0) != count:
            errors.append(f"player row mismatch at {lo}")
        if inputs != signature:
            errors.append(f"player input mismatch at {lo}")
        upto = hi
    if rows or ("players" in done and upto != end):
        errors.append("unmarked tracks or incomplete player checkpoints")
    # The shuttle PK is (match_id, frame_num). Bounds + count prove each chunk.
    limit = 0
    for start, n, lo, hi in shuttle:
        stop = min(start + 1500, end)
        if start != limit or lo != start or hi != stop - 1 or n != stop - start:
            errors.append(f"shuttle gap or partial chunk at {limit}")
        limit = stop
    if "shuttle" in done and limit != end:
        errors.append("incomplete shuttle coverage")
    return dict(player_chunks=len(markers), player_frames=upto, track_rows=sum(t[1] for t in tracks),
                shuttle_chunks=len(shuttle), shuttle_frames=sum(t[1] for t in shuttle), expected_frames=end)


def check_export(root, mid, errors):
    public = root / "web/public"
    folder = public / "data" / mid
    index = json.loads((public / "data/index.json").read_text())["matches"]
    entries = {m["id"]: m for m in index}
    if len(entries) != len(index) or any(
            set(entries.get(m, {}).get("sources", [])) != {"ai", "labels"} for m in benchmark.REFERENCE.values()):
        errors.append("duplicate or missing original index entries")
    entry = entries[mid]
    ai = json.loads((folder / "ai.json").read_text())
    showcase = json.loads((folder / "showcase.json").read_text())
    if (entry["sources"] != ["ai"] or ai["meta"]["source"] != "ai" or ai["meta"]["id"] != mid
            or showcase["agreement"] is not None or (folder / "labels.json").exists()):
        errors.append("export is not AI-only")
    if not ai["rallies"] or len(ai["rallies"]) != entry["rallies"]:
        errors.append("rally count disagrees with index or is empty")
    for r in ai["rallies"]:
        key = f"s{r['set']}r{r['rally']}"
        clip = r.get("clip") or ""
        if not re.fullmatch(rf"/clips/{re.escape(mid)}/f\d+-\d+\.mp4", clip) or not nonempty(public / clip[1:]):
            errors.append(f"missing clip for {key}")
        if not nonempty(folder / "replay/ai" / f"{key}.json"):
            errors.append(f"missing replay for {key}")
    finals = json.loads((root / f"data/labelfree/{mid}.json").read_text())["set_finals"]
    expected = {}
    for sn in range(1, int(dict(benchmark.cohort())[mid]["set"]) + 1):
        with (benchmark.CACHE / mid / f"set{sn}.csv").open(encoding="utf-8-sig") as f:
            last = list(csv.DictReader(f))[-1]
        expected[str(sn)] = [int(float(last[f"roundscore_{p}"])) for p in "AB"]
    if finals != expected or entry["sets"] != list(expected.values()):
        errors.append("OCR or exported set finals differ from cached labels")
    return dict(rallies=len(ai["rallies"]), ocr=finals, reference=expected)


def nonempty(path):
    return path.is_file() and path.stat().st_size > 0


def audit(mid, root=config.REPO_ROOT):
    result = dict(match_id=mid, status="pending", errors=[], warnings=[])
    folder = root / "data/logs" / mid
    path = folder / "run.json"
    if not path.exists():
        return dict(result, stage="not started")
    try:
        state = json.loads(path.read_text())
        done = check_runner(folder, state["stages"], result)
        match = config.get_match(mid, root / "config/matches.yaml")
        signature = check_inputs(root, mid, state, match, result["errors"])
        db = root / "data/db/badminton.duckdb"
        try:
            # The first parameter bind can lazily import pandas. Do that before taking a file lock.
            duckdb.execute("SELECT ?", [mid]).fetchone()
            with duckdb.connect(str(db), read_only=True) as con:
                data = snapshot(con, mid)
            result["coverage"] = check_coverage(data, state["end"], signature, done, result["errors"])
        except duckdb.IOException as exc:
            if "lock" not in str(exc).lower():
                raise
            result["warnings"].append("database busy, retry after the write")
        if "export" in done:
            result["export"] = check_export(root, mid, result["errors"])
            if "coverage" in result:
                result["status"] = "complete"
    except (OSError, ValueError, KeyError, IndexError, TypeError, duckdb.Error) as exc:
        result["errors"].append(f"{type(exc).__name__}: {exc}")
    if result["errors"]:
        result["status"] = "failed"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("match_id", nargs="?", default="ss22_022", choices=dict(benchmark.cohort()))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = audit(args.match_id)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(result["match_id"], result["status"], result.get("stage", ""))
        for key in ("coverage", "export", "warnings", "errors"):
            if result.get(key):
                print(key, result[key])
    return 1 if result["errors"] else 2 if result["warnings"] else 0


if __name__ == "__main__":
    sys.exit(main())
