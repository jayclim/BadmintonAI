"""Prepare held-out ShuttleSet22 labels and score stored predictions without training on them.

PYTHONPATH=src .venv/bin/python scripts/benchmark.py [--fetch] [--json | --markdown]
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import statistics
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import nullcontext
from urllib.parse import quote
from urllib.request import urlopen

import duckdb

from badminton import add_match, config, db, insights, shuttleset

REVISION = "45517f7d4cb936b03f3eabf939cc7959d39226fe"
BASE = (f"https://raw.githubusercontent.com/wywyWang/CoachAI-Projects/{REVISION}/"
        "CoachAI-Challenge-IJCAI2023/ShuttleSet22/set")
CACHE = config.REPO_ROOT / "data/cache/benchmark" / REVISION
REFERENCE = {8: "india_open_2022_final", 10: "all_england_2022_ws_final",
             38: "all_england_2022_sf", 46: "denmark_open_2022_sf"}
# Fixed before looking at results. IDs refer to the committed match_ss22.csv.
MS = (9, 11, 16, 19, 22, 25, 30, 39, 42, 44, 56)
WS = (12, 13, 17, 18, 23, 27, 33, 35, 37, 49, 57)


def cohort():
    with (config.REPO_ROOT / "data/shuttleset/match_ss22.csv").open() as f:
        catalog = {int(r["id"]): r for r in csv.DictReader(f)}
    for number in sorted(MS + WS):
        row = catalog[number]
        yield f"ss22_{number:03}", row


def parse_set(data: bytes):
    rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    labels = [(int(float(r["frame_num"])), shuttleset.canonical_shot_type(r["type"]))
              for r in rows]
    if not labels or not any(shot for _, shot in labels):
        raise ValueError("missing or unrecognized shot labels")
    return labels


def annotations(mid, row, fetch):
    labels = []
    for i in range(1, int(row["set"]) + 1):
        path = CACHE / mid / f"set{i}.csv"
        if not path.exists():
            if not fetch:
                return None
            url = f"{BASE}/{quote(row['video'], safe='')}/{path.name}"
            with urlopen(url, timeout=30) as response:
                data = response.read()
            parsed = parse_set(data)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
        else:
            parsed = parse_set(path.read_bytes())
        labels.extend(parsed)
    return labels


def breakdown(counts, hits):
    """Counts include misses. A missing prediction type on a matched contact is still a hit."""
    rows = []
    for shot in insights.SHOT_ORDER:
        n = counts[shot]
        if not n:
            continue
        predictions = hits[shot]
        matched = sum(predictions.values())
        correct = predictions[shot]
        ranked = sorted(predictions.items(), key=lambda pair: (-pair[1], pair[0] or ""))
        rows.append(dict(shot=shot, labels=n, matched=matched, correct=correct,
                         missed=n - matched, wrong_type=matched - correct, recovery=correct / n,
                         confusions=[dict(pred=p, n=k) for p, k in ranked if p != shot]))
    unknown_matched = sum(hits[None].values())
    unknown = dict(labels=counts[None], matched=unknown_matched, missed=counts[None] - unknown_matched)
    return dict(by_shot=rows, unknown=unknown, wrong_type=sum(r["wrong_type"] for r in rows),
                missed=sum(r["missed"] for r in rows) + unknown["missed"])


def score(labels, predictions, offset):
    """Same greedy, one-to-one contact matching as export_web._agreement, in label order."""
    frames = [frame for frame, _ in predictions]  # sorted by video frame
    used = set()
    counts = Counter()
    hits = defaultdict(Counter)
    for frame, shot in labels:
        if shot not in insights.SHOT_ORDER:
            shot = None
        counts[shot] += 1
        target = frame + offset
        window = range(bisect_left(frames, target - 6), bisect_right(frames, target + 6))
        j = min((i for i in window if i not in used),
                key=lambda i: (abs(frames[i] - target), i), default=None)
        if j is not None:
            used.add(j)
            hits[shot][predictions[j][1]] += 1
    details = breakdown(counts, hits)
    correct = sum(row["correct"] for row in details["by_shot"])
    return dict(matched=len(used), correct=correct, predictions=len(predictions),
                offset=offset, recovery=correct / len(labels) if labels else None, **details)


def alignment(contacts, points):
    """Use only shuttle pixels, with independent sweeps for each game to expose drift."""
    result = {}
    for game in sorted({n for n, *_ in contacts}):
        rows = [(f, x, y) for n, f, x, y in contacts if n == game]
        sweep = []
        for offset in range(-10, 11):
            distances = [math.dist(points[f + offset], (x, y)) for f, x, y in rows
                         if f + offset in points]
            if distances:
                sweep.append(dict(offset=offset, visible=len(distances),
                                  median_px=statistics.median(distances)))
        result[game] = dict(contacts=len(rows), candidates=sorted(sweep, key=lambda d: d["median_px"]))
    return result


def alignment_inputs(mid):
    if mid not in REFERENCE.values():
        row = dict(cohort())[mid]
        state_path = config.REPO_ROOT / "data/logs" / mid / "run.json"
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
        if state.get("stages", {}).get("shuttle", {}).get("status") != "done":
            raise SystemExit(f"{mid}: waiting for shuttle tracking to finish")
        contacts = []
        for game in range(1, int(row["set"]) + 1):
            with (CACHE / mid / f"set{game}.csv").open(encoding="utf-8-sig") as f:
                contacts.extend((game, int(float(r["frame_num"])), float(r["hit_x"]), float(r["hit_y"]))
                                for r in csv.DictReader(f) if r["hit_x"] and r["hit_y"])
    with db.connect(read_only=True) as con:
        if mid in REFERENCE.values():
            contacts = con.execute(
                "SELECT set_no, frame_num, hit_x, hit_y FROM strokes WHERE match_id=? "
                "AND source='shuttleset' AND hit_x IS NOT NULL AND hit_y IS NOT NULL", [mid]).fetchall()
        samples = con.execute(
            "SELECT frame_num, img_x, img_y FROM shuttle WHERE match_id=? AND visible", [mid]).fetchall()
    points = {f: (x, y) for f, x, y in samples}
    if not contacts or not points:
        raise SystemExit(f"{mid}: no hit coordinates or visible shuttle samples")
    return contacts, points


def summary(rows):
    scored = [r for r in rows if "correct" in r]
    n = sum(r["labels"] for r in scored)
    correct = sum(r["correct"] for r in scored)
    counts = Counter()
    hits = defaultdict(Counter)
    for result in scored:
        counts[None] += result["unknown"]["labels"]
        hits[None][None] += result["unknown"]["matched"]
        for row in result["by_shot"]:
            shot = row["shot"]
            counts[shot] += row["labels"]
            hits[shot][shot] += row["correct"]
            for cell in row["confusions"]:
                hits[shot][cell["pred"]] += cell["n"]
    return dict(planned=len(rows), scored=len(scored), available_labels=sum(r["labels"] for r in rows),
                unmapped=sum(r["unmapped"] for r in rows), scored_labels=n, correct=correct,
                pooled=correct / n if n else None,
                mean_match=sum(r["recovery"] for r in scored) / len(scored) if scored else None,
                matches=rows, **breakdown(counts, hits))


def inference_done(mid):
    # A first-pass stroke table may already exist while the rescue pass is pending.
    path = config.REPO_ROOT / "data/logs" / mid / "run.json"
    state = json.loads(path.read_text()) if path.exists() else {}
    stages = state.get("stages", {})
    required = add_match.STAGES[:add_match.STAGES.index("rescore") + 1]
    return state.get("match_id") == mid and all(
        stages.get(s, {}).get("status") == "done" for s in required)


def report(con, matches, fetch=False):
    # Fetch and parse the CSVs before taking a reader lock. The tracking process
    # needs an exclusive lock at each checkpoint.
    held_out = list(cohort())
    labels = {mid: annotations(mid, row, fetch) for mid, row in held_out}
    ready = {mid for mid in labels if inference_done(mid)}
    with nullcontext(con) if con is not None else db.connect(read_only=True) as reader:
        reference_rows = reader.execute(
            "SELECT match_id, frame_num, shot_type FROM strokes WHERE source='shuttleset' "
            "ORDER BY match_id, set_no, rally_id, ball_round").fetchall()
        predicted_rows = reader.execute(
            "SELECT match_id, frame_num, shot_type FROM strokes WHERE source='pipeline' "
            "AND set_no=0 AND match_id=ANY(?) ORDER BY match_id, frame_num, stroke_id",
            [[*REFERENCE.values(), *ready]]).fetchall()

    training = {mid for mid, _, _ in reference_rows}
    if training != set(REFERENCE.values()):
        raise ValueError(f"Expected only the four reference matches for training, got {sorted(training)}")
    for mid, frame, shot in reference_rows:
        labels.setdefault(mid, []).append((frame, shot))
    predictions = defaultdict(list)
    for mid, frame, shot in predicted_rows:
        predictions[mid].append((frame, shot))

    def evaluate(mid):
        strokes = labels[mid] or []
        result = dict(match_id=mid, labels=len(strokes),
                      unmapped=sum(s not in insights.SHOT_ORDER for _, s in strokes))
        if not strokes:
            return dict(result, status="missing labels")
        if mid not in training and mid not in ready:
            return dict(result, status="pending inference")
        offset = matches.get(mid, {}).get("ss_shuttle_offset")
        if offset is None:
            return dict(result, status="needs verified frame offset")
        if mid in training and not predictions[mid]:
            raise ValueError(f"missing reference predictions for {mid}")
        return dict(result, status="scored", **score(strokes, predictions[mid], int(offset)))

    baseline = [evaluate(mid) for mid in REFERENCE.values()]
    benchmark = [dict(evaluate(mid), event=row["video"], sets=int(row["set"]),
                      discipline="MS" if int(row["id"]) in MS else "WS") for mid, row in held_out]
    return dict(revision=REVISION, reference=summary(baseline), benchmark=summary(benchmark))


def markdown(data):
    """Keep reference and held-out results separate, including when no new match is ready."""
    lines = ["# ShuttleSet22 shot recovery", "",
             "A stroke counts when a contact within six frames has the right shot type. "
             "Missed contacts and unknown labels stay in the denominator. "
             "Only scored matches contribute to recovery.", ""]
    for group, title in (("reference", "Reference matches"), ("benchmark", "Held-out matches")):
        totals = data[group]
        lines.extend([f"## {title}", "",
                      f"**{totals['scored']}/{totals['planned']} scored** · "
                      f"{totals['available_labels']:,} available labels, {totals['unmapped']:,} unknown.", ""])
        if totals["scored"]:
            lines.extend([f"**{totals['pooled']:.1%} pooled** "
                          f"({totals['correct']:,}/{totals['scored_labels']:,}) · "
                          f"{totals['mean_match']:.1%} mean per match.", ""])
        lines.extend(["| Match | Labels | Correct | Recovery | Status |",
                      "| --- | ---: | ---: | ---: | --- |"])
        for r in totals["matches"]:
            counts = f"{r['correct']:,} | {r['recovery']:.1%}" if "correct" in r else "n/a | n/a"
            n = f"{r['labels']:,}" if r["labels"] else "n/a"
            lines.append(f"| `{r['match_id']}` | {n} | {counts} | {r['status']} |")
        lines.append("")
        if not totals["scored"]:
            continue
        lines.extend(["| Shot | Labeled | Correct | Wrong type | Missed | Recovery | Predicted instead |",
                      "| --- | ---: | ---: | ---: | ---: | ---: | --- |"])
        for r in sorted(totals["by_shot"], key=lambda row: row["recovery"]):
            errors = ", ".join(f"{insights.SHOT_DISPLAY.get(c['pred'], c['pred'] or 'unclassified')} "
                               f"({c['n']})" for c in r["confusions"][:3])
            name = insights.SHOT_DISPLAY.get(r["shot"], r["shot"])
            lines.append(f"| {name} | {r['labels']:,} | {r['correct']:,} | {r['wrong_type']:,} | "
                         f"{r['missed']:,} | {r['recovery']:.1%} | {errors or 'none'} |")
        unknown = totals["unknown"]
        lines.extend(["", "The table lists up to three common confusions per shot. "
                      f"Unknown labels in scored matches total {unknown['labels']:,} "
                      f"({unknown['matched']:,} matched, {unknown['missed']:,} missed).", ""])
    return "\n".join(lines)


def dashboard(data, entries):
    """Publish aggregate counts only, separate from the four reference exports."""
    group = data["benchmark"]
    index = {entry["id"]: entry for entry in entries}
    matches = []
    for row in group["matches"]:
        if row["status"] != "scored":
            continue
        mid = row["match_id"]
        entry = index.get(mid)
        if not entry or entry["sources"] != ["ai"] or entry["shots"] != row["predictions"]:
            raise ValueError(f"{mid}: expected a matching AI-only export before publishing")
        shots = [dict(shot=insights.SHOT_DISPLAY.get(s["shot"], s["shot"]), labeled=s["labels"],
                      correct=s["correct"], confused=s["wrong_type"], missed=s["missed"])
                 for s in sorted(row["by_shot"], key=lambda s: -s["recovery"])]
        matches.append(dict(id=mid, tournament=entry["tournament"], round=entry["round"], shots=shots,
                            correct=row["correct"], labels=row["labels"], missed=row["missed"],
                            wrongType=row["wrong_type"], unknown=row["unknown"]["labels"],
                            unknownMatched=row["unknown"]["matched"]))
    return dict(revision=data["revision"], planned=group["planned"], matches=matches)


def main():
    # First parameter binding can lazily import pandas. Keep that work outside
    # the shared file lock so a checkpoint writer can still open the database.
    duckdb.execute("SELECT ?", [0]).fetchone()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="cache missing evaluation CSVs")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="include exact counts and offsets")
    output.add_argument("--markdown", action="store_true", help="print a Markdown scorecard")
    output.add_argument("--dashboard", action="store_true", help="print only scored new-match counts as JSON")
    parser.add_argument("--alignment", metavar="MATCH", choices=[*REFERENCE.values(), *dict(cohort())],
                        help="inspect per-game frame offsets using cached labels and tracked shuttle pixels")
    args = parser.parse_args()
    if args.alignment:
        if args.markdown or args.dashboard:
            parser.error("use --json for alignment")
        inputs = alignment_inputs(args.alignment)
        games = alignment(*inputs)
        if args.json:
            print(json.dumps(games, indent=2))
        else:
            for game, row in games.items():
                best = [f"{c['offset']:+d} frames ({c['median_px']:.1f} px, "
                        f"{c['visible']}/{row['contacts']} visible)" for c in row["candidates"][:3]]
                print(f"Game {game}: " + (", ".join(best) or "no overlap"))
        return
    data = report(None, config.load_matches(), args.fetch)
    if args.dashboard:
        index = json.loads((config.REPO_ROOT / "web/public/data/index.json").read_text())
        print(json.dumps(dashboard(data, index["matches"]), indent=2))
        return
    if args.markdown:
        print(markdown(data))
        return
    if args.json:
        print(json.dumps(data, indent=2))
        return
    for group in ("reference", "benchmark"):
        totals = data[group]
        for r in totals["matches"]:
            outcome = f"{r['correct']}/{r['labels']} ({r['recovery']:.1%})" if "correct" in r else r["status"]
            print(f"{r['match_id']:<28} {r['labels']:>5} labels  {outcome}")
        n = totals["scored_labels"]
        pooled = f"{totals['correct']}/{n} ({totals['pooled']:.1%})" if n else "unscored"
        print(f"{group}: {totals['scored']}/{totals['planned']} matches scored, "
              f"{totals['available_labels']} labels ({totals['unmapped']} unmapped), pooled {pooled}")


if __name__ == "__main__":
    main()
