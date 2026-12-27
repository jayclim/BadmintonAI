"""A match with no human labels must export as an AI-only match.

Rebuilds a small database from the committed Denmark export (tracks, shuttle, pipeline
strokes) under a new match id, so no video, weights or real DuckDB is needed.
Run with --keep DIR to export into DIR and inspect the result in the dashboard.
"""
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from badminton import config, db, export_web, insights, labelfree

SRC, NEW = "denmark_open_2022_sf", "unlabeled_match"
CANON = {v: k for k, v in insights.SHOT_DISPLAY.items()}


@contextmanager
def unlabeled(tmp):
    """Patched project whose only match is NEW, with pipeline rows and no labels."""
    path, snaps = Path(tmp) / "t.duckdb", Path(tmp) / "snaps"
    snaps.mkdir()
    snap = json.loads(labelfree.snapshot_path(SRC).read_text())
    (snaps / f"{NEW}.json").write_text(json.dumps(dict(snap, match_id=NEW)))
    match = dict(config.get_match(SRC), match_id=NEW)
    match.pop("shuttleset_dir", None)
    data = config.REPO_ROOT / "web/public/data" / SRC
    ai = json.loads((data / "ai.json").read_text())
    tracks, shuttle = {}, {}
    for p in (data / "replay/ai").glob("*.json"):
        r = json.loads(p.read_text())
        for side in ("near", "far"):
            tracks.update({(f, side): (x, y) for f, x, y in r[side]})
        shuttle.update({f: (x, y) for f, x, y in r["shuttle"]})
    keys = {(r["set_no"], r["rally_id"]): (r["rally_key"], r["side_a"]) for r in snap["rallies"]}
    strokes = []
    for i, s in enumerate(ai["strokes"]):
        key, side_a = keys[s["set"], s["rally"]]
        side = side_a if s["p"] == "A" else {"near": "far", "far": "near"}[side_a]
        other = "far" if side == "near" else "near"
        rx, ry = tracks.get((s["f"], other), (None, None))
        strokes.append((i, NEW, 0, key, s["br"], s["f"], side, other, CANON.get(s["shot"], s["shot"]),
                        "court_m", s["hx"], s["hy"], rx, ry, s["lx"], s["ly"], s["conf"], "pipeline"))
    db.init_db(path)
    connect, transaction = db.connect, db.transaction
    with patch.object(config, "get_match", lambda _: match), \
            patch.object(labelfree, "SNAP_DIR", snaps), \
            patch.object(db, "connect", lambda *a, **k: connect(path, **k)), \
            patch.object(db, "transaction", lambda *a, **k: transaction(path)):
        with db.transaction() as con:
            db.ensure_match(con, NEW)
            import pandas as pd
            t = pd.DataFrame([(f, s, x, y) for (f, s), (x, y) in tracks.items()], columns=["f", "s", "x", "y"])
            h = pd.DataFrame([(f, x, y) for f, (x, y) in shuttle.items()], columns=["f", "x", "y"])
            con.register("t", t)
            con.register("h", h)
            con.execute("INSERT INTO tracks (match_id, frame_num, player_id, court_x, court_y)"
                        " SELECT ?, f, s, x, y FROM t", [NEW])
            con.execute("INSERT INTO shuttle (match_id, frame_num, img_x, img_y, visible)"
                        " SELECT ?, f, x, y, TRUE FROM h", [NEW])
            con.executemany(
                "INSERT INTO strokes (stroke_id, match_id, set_no, rally_id, ball_round, frame_num, hitter,"
                " receiver, shot_type, coord_space, hitter_x, hitter_y, receiver_x, receiver_y, landing_x,"
                " landing_y, shot_type_conf, source) VALUES (" + ",".join("?" * 18) + ")", strokes)
        yield ai


def export(out):
    with TemporaryDirectory() as tmp, unlabeled(tmp) as ai, \
            patch.object(export_web, "_ocr_demo", lambda m, _: dict(        # crops need the video
                events=json.loads(labelfree.snapshot_path(m).read_text())["events"],
                rowA="top", sideA={}, crops=[])), \
            patch.object(sys, "argv", ["export_web", "--match", NEW, "--out", str(out)]):
        export_web.main()
        return ai


def test_unlabeled_match_exports_as_ai_only():
    with TemporaryDirectory() as tmp:
        out = Path(tmp)
        was = export(out)
        entry, = json.loads((out / "index.json").read_text())["matches"]
        assert entry["id"] == NEW and entry["sources"] == ["ai"]
        assert not (out / NEW / "labels.json").exists()
        sc = json.loads((out / NEW / "showcase.json").read_text())
        assert sc["tracking"] is None and sc["agreement"] is None and "hits" not in sc
        assert [r["expected"] for r in sc["rallyCoverage"]] == [39, 36] and sc["ocr"]["events"]
        now = json.loads((out / NEW / "ai.json").read_text())
        assert now["meta"]["sets"] == was["meta"]["sets"]
        assert len(now["rallies"]) == len(was["rallies"]) and len(now["strokes"]) == len(was["strokes"])
        assert set(now["movement"]) == {"A", "B"}
        assert len(list((out / NEW / "replay/ai").glob("*.json"))) == len(now["rallies"])


if __name__ == "__main__":
    if "--keep" in sys.argv:
        export(Path(sys.argv[sys.argv.index("--keep") + 1]))
    else:
        test_unlabeled_match_exports_as_ai_only()
        print("PASS test_unlabeled_match_exports_as_ai_only")
