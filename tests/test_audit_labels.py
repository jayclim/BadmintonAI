"""Offline fixtures. Run with PYTHONPATH=src .venv/bin/python tests/test_audit_labels.py."""
import csv
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import audit_labels as audit


def stroke(rid, frame, a, b, winner="", ball=1, shot="挑球"):
    return dict(rally=str(rid), frame_num=str(frame), roundscore_A=str(a), roundscore_B=str(b),
                getpoint_player=winner, ball_round=str(ball), type=shot, hit_x="", hit_y="")


class LabelAuditTests(unittest.TestCase):
    def test_rally_gaps_are_distinct_from_missing_winner_marks(self):
        rows = [stroke(1, 10, 1, 0, "A"), stroke(4, 40, 3, 1),
                stroke(6, 60, 4, 2, "B"), stroke(7, 70, 5, 2, "A")]
        game = audit.audit_game(rows)
        self.assertEqual(game["final_score"], (5, 2))
        self.assertTrue(game["ends_below_21"])
        self.assertEqual(game["annotated_rallies"], 4)
        self.assertEqual(game["missing_ranges"], [[2, 3], [5, 5]])
        self.assertEqual(game["missing_ids"], 3)
        self.assertEqual(game["missing_winner_ids"], [4])
        self.assertEqual((game["winner_a"], game["winner_b"]), (2, 1))
        self.assertEqual(game["winner_disagreement_ids"], [])

    def test_duplicate_frames_and_backwards_steps_keep_csv_order(self):
        rows = [stroke(1, 21, 1, 0), stroke(1, 25, 1, 0, "A", 2),
                stroke(2, 21, 1, 1), stroke(2, 21, 1, 1, "B", 3, "未知球種"),
                stroke(3, "", 2, 1, "A")]
        game = audit.audit_game(rows)
        self.assertEqual(game["duplicate_frames"], [dict(frame=21, rows=3)])
        self.assertEqual(game["duplicate_rows"], 2)
        self.assertEqual(game["backward_steps"], [dict(line=4, rally=2, previous=25, frame=21)])
        self.assertEqual(game["invalid_frame_lines"], [6])
        self.assertEqual(game["irregular_ball_round_ids"], [2])
        self.assertEqual(game["missing_nonserve_xy"], 2)
        self.assertEqual(game["unmapped"], 1)

    def test_conflicting_marks_and_score_reversal(self):
        game = audit.audit_game([stroke(1, 10, 1, 0, "B"), stroke(2, 20, 2, 0, "A"),
                                 stroke(2, 30, 2, 0, "B", 2), stroke(3, 40, 1, 2, "B")])
        self.assertEqual(game["repeated_winner_ids"], [2])
        self.assertEqual((game["winner_a"], game["winner_b"]), (0, 2))
        self.assertEqual(game["winner_disagreement_ids"], [1])
        self.assertEqual(game["inconsistent_score_ids"], [3])
        self.assertEqual(game["final_score"], (1, 2))

    def test_missing_and_empty_files_stay_unavailable(self):
        with TemporaryDirectory() as tmp, patch.object(audit.benchmark, "CACHE", Path(tmp)), \
                patch.object(audit.benchmark, "cohort", return_value=[("one", {"set": "3"})]), \
                patch.object(audit.benchmark.db, "connect", side_effect=AssertionError("database read")), \
                patch.object(audit.benchmark, "urlopen", side_effect=AssertionError("network access")):
            folder = Path(tmp) / "one"
            folder.mkdir()
            row = stroke(1, 10, 1, 0, "A")
            with (folder / "set1.csv").open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=row)
                writer.writeheader()
                writer.writerow(row)
            (folder / "set2.csv").write_text("")
            result = audit.audit()
            self.assertEqual(result["games_read"], 1)
            self.assertEqual(result["totals"]["annotated_rallies"], 1)
            self.assertEqual([g["game"] for g in result["unavailable"]], [2, 3])
            self.assertFalse((folder / "set3.csv").exists())


if __name__ == "__main__":
    unittest.main()
