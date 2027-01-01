"""Inspect cached ShuttleSet22 labels without changing the benchmark or opening DuckDB.

PYTHONPATH=src .venv/bin/python scripts/audit_labels.py [--match ss22_022] [--json]
"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from badminton import shuttleset
from scripts import benchmark


def ranges(ids):
    """Inclusive ranges, including singleton gaps."""
    spans = []
    for rid in sorted(ids):
        if spans and rid == spans[-1][1] + 1:
            spans[-1][1] = rid
        else:
            spans.append([rid, rid])
    return spans


def audit_game(rows):
    """Preserve file order. Neither gaps nor score changes supply winner labels."""
    if not rows:
        raise ValueError("no strokes")
    rallies = defaultdict(list)
    frames = Counter()
    backwards, invalid_frames = [], []
    previous = None
    for line, row in enumerate(rows, 2):
        rid = int(row["rally"])
        rallies[rid].append(row)
        try:
            frame = float(row["frame_num"])
            if frame < 0 or not frame.is_integer():
                raise ValueError
        except (ValueError, TypeError):
            invalid_frames.append(line)
            previous = None
            continue
        frame = int(frame)
        frames[frame] += 1
        if previous is not None and frame < previous:
            backwards.append(dict(line=line, rally=rid, previous=previous, frame=frame))
        previous = frame

    def score(row):
        return int(row["roundscore_A"]), int(row["roundscore_B"])

    # This is the last recorded score, which may itself be incomplete.
    final = score(rows[-1])
    expected = set(range(1, sum(final) + 1))
    missing = expected.difference(rallies)
    winners = Counter()
    no_winner, repeated, mismatches, bad_scores, bad_rounds = [], [], [], [], []
    prior_id, prior = 0, (0, 0)
    for rid, strokes in rallies.items():
        marks = [r["getpoint_player"] for r in strokes if r["getpoint_player"] in ("A", "B")]
        if not marks:
            no_winner.append(rid)
        if len(marks) > 1:
            repeated.append(rid)
        winner = marks[0] if len(set(marks)) == 1 else None
        if winner:
            winners[winner] += 1
        if [int(r["ball_round"]) for r in strokes] != list(range(1, len(strokes) + 1)):
            bad_rounds.append(rid)
        current = score(strokes[-1])
        delta = (current[0] - prior[0], current[1] - prior[1])
        if (rid <= prior_id or sum(current) != rid or min(delta) < 0
                or any(score(r) != current for r in strokes)):
            bad_scores.append(rid)
        elif (winner and rid == prior_id + 1 and delta in ((1, 0), (0, 1))
              and delta != ((1, 0) if winner == "A" else (0, 1))):
            mismatches.append(rid)
        prior_id, prior = rid, current

    return dict(strokes=len(rows), unmapped=sum(shuttleset.canonical_shot_type(r["type"]) is None
                                               for r in rows),
                final_score=final, score_points=sum(final), ends_below_21=max(final) < 21,
                annotated_rallies=len(rallies), missing_ids=len(missing), missing_ranges=ranges(missing),
                outside_score_ids=sorted(set(rallies) - expected),
                winner_a=winners["A"], winner_b=winners["B"], missing_winner_ids=no_winner,
                repeated_winner_ids=repeated, winner_disagreement_ids=mismatches,
                inconsistent_score_ids=bad_scores, irregular_ball_round_ids=bad_rounds,
                duplicate_rows=sum(n - 1 for n in frames.values()),
                duplicate_frames=[dict(frame=f, rows=n) for f, n in frames.items() if n > 1],
                backward_steps=backwards, invalid_frame_lines=invalid_frames,
                missing_nonserve_xy=sum(int(r["ball_round"]) > 1 and (not r["hit_x"] or not r["hit_y"])
                                        for r in rows))


def audit(match=None):
    games, unavailable = [], []
    for mid, entry in benchmark.cohort():
        if match and match != mid:
            continue
        for game in range(1, int(entry["set"]) + 1):
            path = benchmark.CACHE / mid / f"set{game}.csv"
            try:
                with path.open(encoding="utf-8-sig", newline="") as f:
                    result = audit_game(list(csv.DictReader(f)))
            except (OSError, ValueError, TypeError, KeyError, csv.Error) as exc:
                unavailable.append(dict(match_id=mid, game=game, reason=str(exc)))
                continue
            games.append(dict(match_id=mid, game=game, **result))
    totals = {key: sum(g[key] for g in games) for key in (
        "strokes", "unmapped", "score_points", "annotated_rallies", "missing_ids", "winner_a",
        "winner_b", "duplicate_rows", "missing_nonserve_xy", "ends_below_21")}
    for key in ("missing_winner_ids", "repeated_winner_ids", "winner_disagreement_ids",
                "inconsistent_score_ids", "irregular_ball_round_ids", "outside_score_ids",
                "backward_steps", "invalid_frame_lines"):
        totals[key] = sum(len(g[key]) for g in games)
    return dict(revision=benchmark.REVISION, games_read=len(games), unavailable=unavailable,
                totals=totals, games=games)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--match", choices=dict(benchmark.cohort()))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = audit(args.match)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("Match    Game  Last A-B  IDs/pts  Won A/B  No winner   Missing IDs   Dup  Back")
        for g in result["games"]:
            a, b = g["final_score"]
            gaps = ",".join(str(x) if x == y else f"{x}-{y}" for x, y in g["missing_ranges"])
            absent = ",".join(map(str, g["missing_winner_ids"]))
            print(f"{g['match_id']}  {g['game']:>2}    {a:>2}-{b:<2}    {g['annotated_rallies']:>2}/"
                  f"{g['score_points']:<2}    {g['winner_a']:>2}/{g['winner_b']:<2}    "
                  f"{absent or '-':<11} {gaps or '-':<13} {g['duplicate_rows']:>3}  "
                  f"{len(g['backward_steps']):>4}")
        for g in result["unavailable"]:
            print(f"{g['match_id']} game {g['game']} unavailable ({g['reason']})")
        t = result["totals"]
        print(f"Games read {result['games_read']} · Strokes {t['strokes']:,} · "
              f"Rally IDs {t['annotated_rallies']:,}/{t['score_points']:,} · "
              f"Missing IDs {t['missing_ids']} · Missing winners {t['missing_winner_ids']} · "
              f"Repeated frames {t['duplicate_rows']} · Backward steps {t['backward_steps']}")
        print("Last scores are recorded values. Use --json for row details and score anomalies.")
    if result["unavailable"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
