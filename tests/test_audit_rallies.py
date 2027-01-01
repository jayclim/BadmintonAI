"""Offline tests for independent rally and score validation."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.audit_rallies import compare


def window(n, game, start, end, score, winner):
    return dict(rally_id=n, set_no=game, f0=start, f1=end,
                score_a=score[0], score_b=score[1], winner=winner)


class RallyAudit(unittest.TestCase):
    def test_time_alignment_prevents_score_leakage(self):
        rows = [(1, 1, 100, 1, 0, "A"), (1, 3, 300, 2, 1, None), (2, 1, 500, 1, 0, "A")]
        snap = dict(set_finals={"1": [2, 1], "2": [1, 0]}, rallies=[
            window(1, 1, 80, 80, (0, 1), "B"), window(2, 1, 180, 180, (1, 0), "A"),
            window(3, 1, 280, 280, (2, 1), "B"), window(1, 2, 480, 480, (1, 0), None)])
        report = compare(rows, snap, -20)
        a, b = report["games"]
        self.assertTrue(a["finals_agree"])
        self.assertEqual((a["points"], a["annotated"], a["aligned"], a["correct_scores"]), (3, 2, 2, 1))
        self.assertEqual((a["winner_labels"], a["winners_compared"], a["correct_winners"]), (1, 1, 0))
        self.assertEqual((b["winner_labels"], b["winners_compared"], b["correct_winners"]), (1, 0, 0))
        self.assertEqual(report["unpaired_detections"], 1)

    def test_split_merge_and_wrong_game(self):
        rows = [(1, 1, 20, 1, 0, ""), (1, 1, 50, 1, 0, "A"), (1, 2, 85, 1, 1, "B")]
        snap = dict(set_finals={}, rallies=[window(1, 2, 30, 90, (1, 0), "A")])
        game = compare(rows, snap, 0)["games"][0]
        self.assertEqual(game["aligned"], 1)
        self.assertFalse(game["finals_agree"])
        self.assertEqual(game["correct_scores"], 0)
        self.assertEqual(len(game["discrepancies"]), 2)
        self.assertEqual(game["discrepancies"][1]["reason"], "no overlapping window")


if __name__ == "__main__":
    unittest.main()
