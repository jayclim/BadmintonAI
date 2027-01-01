"""Compare stored score timelines with annotated rallies by time, independently of score."""
import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from badminton import config, db
from scripts import benchmark


def annotations(mid):
    if mid in benchmark.REFERENCE.values():
        duckdb.execute("SELECT ?", [mid]).fetchone()
        with db.connect(read_only=True) as con:
            return con.execute(
                "SELECT set_no, rally_id, frame_num, roundscore_near, roundscore_far, getpoint_player "
                "FROM strokes WHERE match_id=? AND source='shuttleset' "
                "ORDER BY set_no, rally_id, ball_round", [mid]).fetchall()
    rows = []
    for game in range(1, int(dict(benchmark.cohort())[mid]["set"]) + 1):
        with (benchmark.CACHE / mid / f"set{game}.csv").open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                rows.append((game, *(int(float(row[key])) for key in
                                    ("rally", "frame_num", "roundscore_A", "roundscore_B")),
                             row["getpoint_player"]))
    return rows


def compare(rows, snapshot, offset):
    """Use the segment validator's 15-frame padding and one-to-one longest overlap.

    These are final pipeline contact spans, including rescued rallies. Only explicit
    A/B winner labels count. Do not use the score, winner or ordinal to align rallies.
    """
    labels = defaultdict(list)
    for game, rally, frame, a, b, winner in rows:
        labels[game, rally].append((frame + offset, a, b, winner))
    candidates = []
    detected = snapshot["rallies"]
    for key, strokes in labels.items():
        start = min(s[0] for s in strokes) - 15
        end = max(s[0] for s in strokes) + 15
        for i, r in enumerate(detected):
            overlap = min(end, r["f1"]) - max(start, r["f0"]) + 1
            if overlap > 0:
                candidates.append((overlap, key, i))
    pairs, used = {}, set()
    for _, key, i in sorted(candidates, reverse=True):
        if key not in pairs and i not in used:
            pairs[key] = detected[i]
            used.add(i)

    games = []
    for game in sorted({sn for sn, _ in labels}):
        keys = sorted(k for k in labels if k[0] == game)
        final = list(labels[keys[-1]][-1][1:3])
        decoded = snapshot["set_finals"].get(str(game))
        result = dict(game=game, reference=final, decoded=decoded, finals_agree=final == decoded,
                      points=sum(final), annotated=len(keys), aligned=0, correct_scores=0,
                      winner_labels=0, winners_compared=0, correct_winners=0, discrepancies=[])
        for key in keys:
            score = list(labels[key][-1][1:3])
            winners = {s[3] for s in labels[key] if s[3] in ("A", "B")}
            winner = next(iter(winners)) if len(winners) == 1 else None
            result["winner_labels"] += int(winner is not None)
            pred = pairs.get(key)
            if pred is None:
                result["discrepancies"].append(dict(rally=key[1], reason="no overlapping window"))
                continue
            result["aligned"] += 1
            actual = [pred["score_a"], pred["score_b"]]
            same_game = pred["set_no"] == game
            result["correct_scores"] += int(same_game and actual == score)
            if winner and pred["winner"] in ("A", "B"):
                result["winners_compared"] += 1
                result["correct_winners"] += int(pred["winner"] == winner)
            if not same_game or actual != score or (winner and pred["winner"] != winner):
                result["discrepancies"].append(dict(
                    rally=key[1], predicted_game=pred["set_no"], predicted_rally=pred["rally_id"],
                    score=score, predicted_score=actual, winner=winner, predicted_winner=pred["winner"]))
        games.append(result)
    return dict(offset=offset, games=games, detected=len(detected), unpaired_detections=len(detected)-len(used))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("match_id", choices=[*benchmark.REFERENCE.values(), *dict(benchmark.cohort())])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    mid = args.match_id
    if mid not in benchmark.REFERENCE.values() and not benchmark.inference_done(mid):
        parser.error("wait for the rescore stage to finish")
    offset = config.get_match(mid).get("ss_shuttle_offset")
    if offset is None:
        parser.error("verify the per-game frame offset before auditing rallies")
    snap = json.loads((config.REPO_ROOT / f"data/labelfree/{mid}.json").read_text())
    if snap["match_id"] != mid:
        parser.error("wrong score snapshot")
    report = dict(match_id=mid, **compare(annotations(mid), snap, int(offset)))
    if args.json:
        print(json.dumps(report, indent=2))
        return
    for g in report["games"]:
        print(f"Game {g['game']}  decoded {g['decoded']}  reference {g['reference']}  "
              f"{g['annotated']}/{g['points']} points annotated  {g['aligned']} aligned  "
              f"{g['correct_scores']}/{g['annotated']} exact scores  "
              f"{g['correct_winners']}/{g['winner_labels']} explicit winners recovered "
              f"({g['winners_compared']} comparable)")
    print(f"{report['unpaired_detections']} of {report['detected']} detections had no label match")


if __name__ == "__main__":
    main()
