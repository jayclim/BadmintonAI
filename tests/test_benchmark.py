"""Offline checks for the separate training and benchmark cohorts."""
import json
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import benchmark as b


class BenchmarkTests(unittest.TestCase):
    def test_alignment_reports_drift_and_missing_data_without_using_shots(self):
        contacts = [(1, 100, 3, 8), (2, 200, 6, 2), (3, 300, 0, 0)]
        points = {98: (3, 8), 101: (13, 8), 203: (6, 2)}
        games = b.alignment(contacts, points)
        self.assertEqual(games[1]["candidates"][0]["offset"], -2)
        self.assertEqual(games[2]["candidates"][0]["offset"], 3)
        self.assertEqual(games[3]["candidates"], [])

    def test_fixed_cohort(self):
        rows = list(b.cohort())
        self.assertEqual(len(set(b.MS + b.WS)), 22)
        self.assertEqual(len(b.MS), len(b.WS))
        self.assertFalse(set(b.REFERENCE).intersection(b.MS + b.WS))
        self.assertEqual(sum(int(r["set"]) for _, r in rows), 53)
        self.assertTrue(all("trim" not in r["video"].lower() for _, r in rows))

    def test_dashboard_is_separate_and_requires_matching_export(self):
        mid = "ss22_022"
        row = dict(match_id=mid, status="pending inference", labels=3)
        data = dict(revision="v", benchmark=dict(matches=[row], planned=22))
        self.assertEqual(b.dashboard(data, [])["matches"], [])
        row.update(status="scored", **b.score([(1, "lob"), (21, None), (41, "clear")],
                                               [(1, "lob"), (21, "clear")], 0))
        entry = dict(id=mid, tournament="Example", round="Finals", sources=["ai"], shots=2)
        for entries in ([], [dict(entry, sources=["ai", "labels"])], [dict(entry, shots=3)]):
            with self.assertRaisesRegex(ValueError, "AI-only"):
                b.dashboard(data, entries)
        result = b.dashboard(data, [entry])["matches"][0]
        self.assertEqual((result["correct"], result["missed"], result["unknownMatched"]), (1, 1, 1))
        self.assertNotIn("by_shot", result)
        self.assertEqual(result["unknown"], 1)
        self.assertEqual(result["shots"], [
            dict(shot="lift", labeled=1, correct=1, confused=0, missed=0),
            dict(shot="clear", labeled=1, correct=0, confused=0, missed=1)])

    def test_matching(self):
        # The first contact is tied at +/-6 after the offset. Choose the earlier one.
        # No prediction can be reused. Unmapped shots and misses stay in the denominator.
        labels = [(11, "lob"), (12, "drop"), (13, "drop"), (31, None), (51, "clear")]
        predictions = [(4, "lob"), (16, "drop"), (30, None), (57, "clear")]
        result = b.score(labels, predictions, -1)
        self.assertEqual((result["matched"], result["correct"], result["recovery"]), (3, 2, 0.4))
        self.assertEqual(result["unknown"], dict(labels=1, matched=1, missed=0))
        self.assertEqual(result["missed"], 2)
        self.assertEqual(result["wrong_type"], 0)
        self.assertEqual(b.score(labels, [], 0)["recovery"], 0)
        self.assertIsNone(b.score([], [], 0)["recovery"])

    def test_types_and_confusions(self):
        labels = [(i * 20, "push/rush") for i in range(7)] + [(160, None), (180, "unknown")]
        predictions = [(i * 20, shot) for i, shot in enumerate(
            ("lob", "push/rush", "drive", "lob", "drive", None))]
        result = b.score(labels, predictions, 0)
        self.assertEqual(result["unknown"], dict(labels=2, matched=0, missed=2))
        self.assertEqual(result["by_shot"], [
            dict(shot="push/rush", labels=7, matched=6, correct=1, missed=1, wrong_type=5,
                 recovery=1/7, confusions=[dict(pred="drive", n=2), dict(pred="lob", n=2),
                                           dict(pred=None, n=1)])])
        self.assertEqual(result["recovery"], 1/9)
        self.assertEqual(result["missed"], 3)
        row = dict(labels=9, unmapped=2, **result)
        pooled = b.summary([row, row])
        self.assertEqual(pooled["by_shot"][0]["confusions"][0], dict(pred="drive", n=4))
        self.assertEqual(pooled["unknown"], dict(labels=4, matched=0, missed=4))
        self.assertEqual(pooled["scored_labels"], pooled["correct"] + pooled["wrong_type"]
                         + pooled["missed"] + pooled["unknown"]["matched"])

    def test_denominators(self):
        rows = [dict(labels=n, unmapped=0,
                     **b.score([(i, "clear") for i in range(n)], predictions, 0))
                for n, predictions in [(1, [(0, "clear")]), (9, [])]]
        pending = dict(labels=100, unmapped=1, status="pending inference")
        self.assertIsNone(b.summary([pending])["pooled"])
        totals = b.summary(rows + [pending])
        self.assertEqual((totals["pooled"], totals["mean_match"]), (0.1, 0.5))
        self.assertEqual(totals["by_shot"][0]["labels"], 10)
        self.assertEqual(totals["by_shot"][0]["missed"], 9)
        self.assertEqual(totals["unknown"]["labels"], 0)
        self.assertEqual(totals["unmapped"], 1)
        self.assertEqual(b.summary([pending])["by_shot"], [])

    def test_fetch_and_scoring_outside_reader_lock(self):
        events = []

        @contextmanager
        def reader(*, read_only):
            self.assertTrue(read_only)
            with duckdb.connect() as con:
                con.execute("CREATE TABLE strokes(match_id VARCHAR, source VARCHAR, frame_num INT, "
                            "shot_type VARCHAR, set_no INT, rally_id INT, ball_round INT, stroke_id INT)")
                con.execute("INSERT INTO strokes VALUES ('ref', 'shuttleset', 1, 'lob', 1, 1, 1, 1), "
                            "('ref', 'pipeline', 1, 'lob', 0, 1, 1, 2)")
                events.append("open")
                yield con
                events.append("closed")

        def annotations(mid, row, fetch):
            self.assertTrue(fetch)
            events.append("fetch")
            return None

        original_score = b.score

        def score(*args):
            events.append("score")
            return original_score(*args)

        with patch.object(b.db, "connect", reader), patch.object(b, "REFERENCE", {1: "ref"}), \
                patch.object(b, "cohort", return_value=[("x", {"video": "v", "set": "1", "id": "2"})]), \
                patch.object(b, "annotations", annotations), patch.object(b, "score", score):
            b.report(None, {"ref": {"ss_shuttle_offset": 0}}, fetch=True)
        self.assertEqual(events, ["fetch", "open", "closed", "score"])

    def test_isolation_and_completion(self):
        with TemporaryDirectory() as tmp, duckdb.connect() as con, \
                patch.object(b.config, "REPO_ROOT", Path(tmp)), \
                patch.object(b, "CACHE", Path(tmp) / "labels"), \
                patch.object(b, "cohort", return_value=[("ss22_022", {"id": "22", "set": "1", "video": "v"})]):
            con.execute("CREATE TABLE strokes(match_id VARCHAR, source VARCHAR, frame_num INT, "
                        "shot_type VARCHAR, set_no INT, rally_id INT, ball_round INT, stroke_id INT)")
            matches = {mid: {"ss_shuttle_offset": 0} for mid in b.REFERENCE.values()}
            for mid in matches:
                con.execute("INSERT INTO strokes VALUES (?, 'shuttleset', 10, 'lob', 1, 1, 1, 1), "
                            "(?, 'pipeline', 10, 'lob', 0, 1, 1, 2)", [mid, mid])
            mids = "ss22_022"
            con.execute("INSERT INTO strokes VALUES (?, 'pipeline', 10, 'lob', 0, 1, 1, 3)", [mids])

            def result():
                return b.report(con, matches)["benchmark"]["matches"][0]

            self.assertEqual(result()["status"], "missing labels")
            md = b.markdown(b.report(con, matches))
            self.assertIn("**4/4 scored**", md)
            held_out = md.split("## Held-out matches")[1]
            self.assertIn("**0/1 scored**", held_out)
            self.assertIn("missing labels", held_out)
            self.assertNotIn("%", held_out)
            self.assertNotIn("Wrong type", held_out)
            label = b.CACHE / mids / "set1.csv"
            label.parent.mkdir(parents=True)
            label.write_text("frame_num,type\n10,挑球\n20,未知球種\n")
            self.assertEqual(result()["status"], "pending inference")
            log = Path(tmp) / "data/logs" / mids / "run.json"
            log.parent.mkdir(parents=True)
            stages = {s: {"status": "done"} for s in b.add_match.STAGES if s not in ("clips", "export")}
            log.write_text(json.dumps(dict(match_id=mids, stages=stages)))
            self.assertEqual(result()["status"], "needs verified frame offset")
            matches[mids] = {"ss_shuttle_offset": 0}
            self.assertEqual(result()["recovery"], 0.5)
            md = b.markdown(b.report(con, matches))
            reference, benchmark = md.split("## Held-out matches")
            self.assertIn("**100.0% pooled** (4/4)", reference)
            self.assertIn("**50.0% pooled** (1/2)", benchmark)
            self.assertIn("| lift | 1 | 1 | 0 | 0 | 100.0% |", benchmark)
            self.assertIn("Unknown labels in scored matches total 1 (0 matched, 1 missed)", benchmark)
            self.assertNotIn("5/6", md)
            con.execute("INSERT INTO strokes VALUES (?, 'shuttleset', 10, 'lob', 1, 1, 1, 4)", [mids])
            with self.assertRaisesRegex(ValueError, "training"):
                result()


if __name__ == "__main__":
    unittest.main()
