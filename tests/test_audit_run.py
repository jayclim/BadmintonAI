"""Offline regression tests. Run with PYTHONPATH=src .venv/bin/python tests/test_audit_run.py."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import audit_run as a

MID = "ss22_022"


class AuditTests(unittest.TestCase):
    def test_input_change_and_busy_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "data/logs" / MID
            folder.mkdir(parents=True)
            (folder / "runner.pid").write_text(str(os.getpid()))
            (folder / "run.log").write_text("== players")
            inputs = {k: hashlib.sha256(b"file").hexdigest() for k in ("video", "pose", "tracknet", "inpaint")}
            stages = {name: {"status": "done"} for name in ("download", "calibrate")}
            stages["players"] = {"status": "running"}
            (folder / "run.json").write_text(json.dumps(dict(match_id=MID, start=0, end=93450,
                                                            stages=stages, inputs=inputs)))
            video = f"data/raw/{MID}.mp4"
            (root / "config").mkdir()
            (root / "config/matches.yaml").write_text(json.dumps({MID: dict(video_path=video, fps=30)}))
            for path in (video, "yolo11x-pose.pt", "third_party/TrackNetV3/ckpts/TrackNet_best.pt",
                         "third_party/TrackNetV3/ckpts/InpaintNet_best.pt"):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_bytes(b"file")
            with patch.object(duckdb, "connect", side_effect=duckdb.IOException("file lock")) as connect:
                result = a.audit(MID, root)
                self.assertEqual(result["status"], "pending")
                self.assertIn("database busy", result["warnings"][0])
                connect.assert_called_once_with(str(root / "data/db/badminton.duckdb"), read_only=True)
                (root / video).write_bytes(b"changed")
                self.assertIn("video changed since launch", a.audit(MID, root)["errors"])

    def test_actual_sql_and_empty_player_chunks(self):
        with duckdb.connect() as con:
            con.execute("CREATE TABLE strokes(match_id VARCHAR,source VARCHAR)")
            con.executemany("INSERT INTO strokes VALUES (?, 'shuttleset')", [(m,) for m in a.benchmark.REFERENCE.values()])
            con.execute("CREATE TABLE singles_pose_checkpoints AS SELECT 'ss22_022' match_id, 0 first_frame, "
                        "4000 end_exclusive, 0 n_rows, 'sig' inputs UNION ALL SELECT 'ss22_022',4000,4100,1,'sig'")
            con.execute("CREATE TABLE tracks AS SELECT 'ss22_022' match_id, 4099 frame_num")
            con.execute("CREATE TABLE shuttle AS SELECT 'ss22_022' match_id, i frame_num FROM range(4100) t(i)")
            errors = []
            totals = a.check_coverage(a.snapshot(con, MID), 4100, "sig", {"players", "shuttle"}, errors)
            self.assertEqual(errors, [])
            self.assertEqual((totals["player_frames"], totals["track_rows"], totals["shuttle_frames"]), (4100, 1, 4100))
            con.execute("UPDATE tracks SET frame_num=3999")  # Same overall count, wrong chunk.
            con.execute("DELETE FROM shuttle WHERE frame_num=8 OR frame_num BETWEEN 1500 AND 2999")
            con.execute("INSERT INTO strokes VALUES ('ss22_022', 'shuttleset')")
            a.check_coverage(a.snapshot(con, MID), 4100, "other", {"players", "shuttle"}, errors)
            self.assertEqual(sum("shuttle gap" in e for e in errors), 2)
            for issue in ("player row", "player input", "training roster"):
                self.assertTrue(any(issue in e for e in errors), errors)

    def test_partial_and_missing_checkpoints(self):
        data = (set(a.benchmark.REFERENCE.values()), [(0, 4000, 0, "sig")], [], [(0, 1500, 0, 1499)])
        errors = []
        a.check_coverage(data, 9500, "sig", set(), errors)
        self.assertEqual(errors, [])
        data[1].append((8000, 9500, 0, "sig"))
        a.check_coverage(data, 9500, "sig", {"players", "shuttle"}, errors)
        self.assertTrue(any("player checkpoint gap" in e for e in errors))
        self.assertIn("incomplete shuttle coverage", errors)

    def test_log_and_liveness(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(a.audit(MID, root)["status"], "pending")
            (root / "runner.pid").write_text(str(os.getpid()))
            log = root / "run.log"
            log.write_text("exit 1\nUsing Apple MPS, local source\n[pipeline] stack unavailable (failed)\n")
            os.utime(log, (1, 1))
            result = dict(errors=[], warnings=[])
            a.check_runner(root, {"download": {"status": "running"}}, result)
            self.assertEqual(result["errors"], [])
            self.assertEqual(len(result["warnings"]), 2)
            with log.open("a") as stream:
                stream.write("Using Apple MPS, local source\n== scores\n")
            resumed = dict(errors=[], warnings=[])
            a.check_runner(root, {"download": {"status": "running"}}, resumed)
            self.assertEqual(resumed["warnings"], ["classifier fallback in run.log"])
            log.write_text("exit 1\n")
            with patch.object(a.os, "kill", side_effect=ProcessLookupError):
                a.check_runner(root, {"players": {"status": "failed"}}, result)
            for message in ("failure", "failed", "exited", "before download"):
                self.assertTrue(any(message in e for e in result["errors"]), result)

    def test_export_clips_scores_and_index(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(a.benchmark, "CACHE", Path(tmp) / "cache"):
            root = Path(tmp)
            public = root / "web/public"
            data = public / "data"
            dest = data / MID
            def write(path, value):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value if isinstance(value, str) else json.dumps(value))
            entries = [{"id": m, "sources": ["labels", "ai"]} for m in a.benchmark.REFERENCE.values()]
            entries.append(dict(id=MID, sources=["ai"], rallies=1, sets=[[21, 4], [21, 7]]))
            write(data / "index.json", dict(matches=entries))
            clip = f"/clips/{MID}/f1-40.mp4"
            write(public / clip[1:], "video")
            write(dest / "ai.json", dict(meta=dict(source="ai", id=MID), rallies=[dict(set=1, rally=1, clip=clip)]))
            write(dest / "showcase.json", dict(agreement=None))
            write(dest / "replay/ai/s1r1.json", {})
            snap = root / f"data/labelfree/{MID}.json"
            write(snap, dict(set_finals={"1": [21, 4], "2": [21, 7]}))
            for n, b in enumerate([4, 7], 1):
                write(a.benchmark.CACHE / MID / f"set{n}.csv", f"roundscore_A,roundscore_B\n20,3\n21,{b}\n")
            errors = []
            a.check_export(root, MID, errors)
            self.assertEqual(errors, [])
            entries[-1]["sources"].append("labels")
            write(data / "index.json", dict(matches=entries[1:]))
            write(public / clip[1:], "")
            write(dest / "replay/ai/s1r1.json", "")
            write(snap, dict(set_finals={"1": [21, 4]}))
            a.check_export(root, MID, errors)
            for issue in ("clip", "replay", "AI-only", "original index", "finals"):
                self.assertTrue(any(issue in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
