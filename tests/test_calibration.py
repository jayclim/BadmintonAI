"""Calibration, re-projection and match-runner tests. No video, weights or real database."""
import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
import pandas as pd

from badminton import add_match, auto_calibrate as ac, config, court, db, device, pipeline, reproject

TRUE = np.array([[193, 655], [1072, 656], [848, 274], [401, 272]], float)
STALE = np.array([[185, 658], [1010, 653], [858, 277], [372, 278]], float)


def scene(corners=TRUE, seed=0, mat=(70, 140, 50), players=True):
    """A rendered broadcast frame: mat, 4 cm lines, net tape, graphics, noise."""
    rng = np.random.default_rng(seed)
    big = 2
    img = np.full((720 * big, 1280 * big, 3), (120, 60, 20), np.uint8)
    P = np.linalg.inv(court.compute_homography(corners).astype(float))
    px = lambda pts: np.rint(ac._project(P, np.array(pts, float)) * big).astype(np.int32)  # noqa: E731
    cv2.fillPoly(img, [px([(-1, -1), (7.1, -1), (7.1, 14.4), (-1, 14.4)])], mat)
    for a, b in ac.model_segments():
        a, b = np.array(a), np.array(b)
        d = (b - a) / np.linalg.norm(b - a)
        n = np.array([-d[1], d[0]]) * .02
        cv2.fillPoly(img, [px([a - n, b - n, b + n, a + n])], (240, 240, 240))
    y = int(corners[2:, 1].mean() - 18) * big       # the net tape, a white line off the floor
    cv2.line(img, (330 * big, y), (930 * big, y), (235, 235, 235), 4 * big)
    cv2.rectangle(img, (200 * big, 40 * big), (440 * big, 85 * big), (230, 230, 230), -1)
    if players:
        for y0, y1, h in ((300, 420, 90), (480, 620, 170)):
            x, foot = rng.integers(420, 860), rng.integers(y0, y1)
            cv2.ellipse(img, (int(x) * big, int(foot - h / 2) * big), (22 * big, h // 2 * big), 0, 0, 360,
                        tuple(int(c) for c in rng.integers(0, 255, 3)), -1)
    img = cv2.resize(img, (1280, 720), interpolation=cv2.INTER_AREA)
    return np.clip(img + rng.normal(0, 4, img.shape), 0, 255).astype(np.uint8)


def closeup(seed):
    rng = np.random.default_rng(seed)
    return cv2.resize(rng.integers(0, 255, (9, 16, 3), dtype=np.uint8), (1280, 720), interpolation=cv2.INTER_CUBIC)


def corner_error(cal, truth=TRUE):
    return np.linalg.norm(cal.corners_px - truth, axis=1).max()


def raises(kind, call):
    try:
        call()
    except kind as e:
        return str(e)
    raise AssertionError(f"expected {kind.__name__}")


def test_recovers_known_court_on_three_mat_colours():
    for mat in ((70, 140, 50), (70, 60, 200), (170, 90, 40)):
        assert corner_error(ac.fit_image(scene(mat=mat))) < 1.5, mat


def test_minority_cutaways_do_not_move_the_fit():
    frames = [scene(seed=i) for i in range(8)] + [closeup(i) for i in range(5)]
    cal, _ = ac.fit_frames(frames)
    assert corner_error(cal) < 1.0
    assert (cal.frames_used, cal.frames_sampled) == (8, 13)


def test_refuses_footage_without_a_court():
    raises(ac.CalibrationError, lambda: ac.fit_image(closeup(1)))
    raises(ac.CalibrationError, lambda: ac.fit_image(np.zeros((720, 1280, 3), np.uint8)))
    raises(ac.CalibrationError, lambda: ac.fit_frames([closeup(i) for i in range(6)]))
    raises(ac.CalibrationError, lambda: ac.fit_image(np.zeros((720, 960, 3), np.uint8)))


def workspace(tmp):
    """Temp DuckDB + matches.yaml holding one match tracked under the stale corners."""
    path, cfg = Path(tmp) / "t.duckdb", Path(tmp) / "matches.yaml"
    db.init_db(path)
    with db.transaction(path) as con:
        con.execute("INSERT INTO matches (match_id) VALUES ('m'), ('other')")
    H = court.compute_homography(STALE)
    feet = np.array([[500., 600.], [610., 330.], [900., 640.]])
    m = court.image_to_court(feet, H)
    with db.transaction(path) as con:
        for i, (f, pid) in enumerate(((1, "near"), (1, "far"), (2, "near"))):
            con.execute("INSERT INTO tracks (match_id, frame_num, player_id, court_x, court_y, img_x, img_y)"
                        " VALUES ('m',?,?,?,?,?,?)", [f, pid, *map(float, m[i]), *map(float, feet[i])])
        con.execute("INSERT INTO tracks (match_id, frame_num, player_id, court_x, court_y, img_x, img_y)"
                    " VALUES ('other',1,'near',1,2,3,4)")
    cfg.write_text(json.dumps({"m": dict(match_id="m", discipline="singles", court_corners_px=STALE.tolist(),
                                         homography=H.flatten().tolist())}))
    load, upd, conn, tx = config.load_matches, config.update_match, db.connect, db.transaction
    return path, cfg, feet, (
        patch.object(config, "get_match", lambda i: load(cfg)[i]),
        patch.object(config, "update_match", lambda i, u: upd(i, u, cfg)),
        patch.object(db, "connect", lambda *a, **k: conn(path, **k)),
        patch.object(db, "transaction", lambda *a, **k: tx(path)))


def stored(path):
    con = db.duckdb.connect(str(path))
    try:
        return con.execute("SELECT match_id, frame_num, player_id, court_x, court_y FROM tracks ORDER BY ALL").fetchall()
    finally:
        con.close()


def test_reproject_moves_tracks_and_config_together():
    with TemporaryDirectory() as tmp:
        path, cfg, feet, ps = workspace(tmp)
        before = stored(path)
        with ps[0], ps[1], ps[2], ps[3]:
            r = reproject.reproject("m", TRUE)
            assert r["rows"] == 3 and r["shift_median_m"] > .1
            assert stored(path) == before, "dry run must not write"
            reproject.reproject("m", TRUE, write=True)
            reproject.reproject("m", TRUE, write=True)      # repeatable
        want = court.image_to_court(feet, court.compute_homography(TRUE))
        got = {(f, p): (x, y) for m, f, p, x, y in stored(path) if m == "m"}
        assert np.allclose([got[1, "near"], got[1, "far"], got[2, "near"]], want, atol=1e-4)
        assert [r for r in stored(path) if r[0] == "other"] == [("other", 1, "near", 1.0, 2.0)]
        m = config.load_matches(cfg)["m"]
        assert np.allclose(m["court_corners_px"], TRUE) and np.allclose(m["court_corners_hand_px"], STALE)


def test_reproject_rolls_back_when_config_write_fails():
    with TemporaryDirectory() as tmp:
        path, cfg, _, ps = workspace(tmp)
        before, text = stored(path), cfg.read_text()

        def fail(*_):
            raise OSError("disk full")
        with ps[0], patch.object(config, "update_match", fail), ps[2], ps[3]:
            raises(OSError, lambda: reproject.reproject("m", TRUE, write=True))
        assert stored(path) == before and cfg.read_text() == text


def test_corner_files_are_checked_against_the_match():
    with TemporaryDirectory() as tmp:
        p = Path(tmp) / "c.json"
        p.write_text(json.dumps(dict(match_id="a", auto_corners_px=TRUE.tolist())))
        assert np.allclose(reproject.read_corners(p, "a"), TRUE)
        raises(ValueError, lambda: reproject.read_corners(p, "b"))


def test_runner_stops_on_failure_then_resumes_and_adds_time():
    with TemporaryDirectory() as tmp:
        path, state, seen = Path(tmp) / "run.json", dict(stages={}), []
        clock = iter(range(0, 1000, 10))

        def execute(cmd):
            seen.append(cmd)
            return 1 if len(seen) == 3 else 0
        with patch.object(add_match.time, "monotonic", lambda: next(clock)):
            raises(SystemExit, lambda: add_match.run("m", add_match.pending(state, None), state, path,
                                                     lambda: (5, 90), execute))
            state = json.loads(path.read_text())
            assert add_match.pending(state, None)[0] == "players"
            add_match.run("m", add_match.pending(state, None), state, path, lambda: (5, 90), execute)
        assert add_match.pending(state, None) == []
        assert state["stages"]["players"] == dict(state["stages"]["players"], status="done", seconds=20.0)
        assert add_match.pending(state, "scores") == add_match.STAGES[add_match.STAGES.index("scores"):]
        assert "$" in add_match.summary(state, 2.0)


def test_runner_flags_exist_in_each_stage_cli():
    root = config.REPO_ROOT
    assert list(add_match.commands("m", 0, 9)) == add_match.STAGES
    for name, cmd in add_match.commands("m", 0, 9).items():
        src = root / cmd[1] if cmd[1] != "-m" else root / "src" / (cmd[2].replace(".", "/") + ".py")
        text = src.read_text()
        for flag in [c for c in cmd[2:] if re.match(r"--", c)]:
            assert f'"{flag}"' in text, f"{name}: {src.name} has no {flag}"


def test_refresh_undoes_itself_when_accuracy_or_scores_get_worse():
    sys.path.insert(0, str(config.REPO_ROOT / "scripts"))
    import apply_calibration as app

    def result(recovered, final):
        return {m: dict(n=100, recovered=recovered, joint=recovered, tracking_m=.5, finals={"1": final})
                for m in app.MATCHES}
    good, slip, worse = result(.70, [21, 15]), result(.697, [21, 15]), result(.68, [21, 15])
    assert app.verdict(good, slip) is None
    assert "recovery" in app.verdict(good, worse)
    assert "finals" in app.verdict(good, result(.80, [21, 14]))

    def attempt(after, rebuild=lambda: None):
        with TemporaryDirectory() as tmp:
            files = [Path(tmp) / n for n in ("x.duckdb", "m.yaml")]
            for f in files:
                f.write_text("original")

            def move(m, corners, write=False):
                if write:
                    for f in files:
                        f.write_text("moved")
                return dict(rows=1, shift_median_m=0., shift_p90_m=0.)
            scores, stages = iter([good, after]), []
            with patch.object(app, "protected", lambda: files), patch.object(app, "ROOT", Path(tmp)), \
                    patch.object(app.reproject, "reproject", move), patch.object(app, "rebuild", rebuild), \
                    patch.object(app.db, "connect", Mock()), \
                    patch.object(app, "score", lambda: next(scores)), \
                    patch.object(app, "stage", lambda *a: stages.append(a)), \
                    patch.object(app, "CORNERS", config.REPO_ROOT / "docs/calibration_audit.json"), \
                    patch.object(sys, "argv", ["apply", "--write"]):
                try:
                    app.main()
                    ok = True
                except SystemExit:
                    ok = False
            return ok, {f.read_text() for f in files}, bool(stages)

    def crash():
        raise KeyboardInterrupt
    assert attempt(slip) == (True, {"moved"}, True)
    assert attempt(worse) == (False, {"original"}, False)
    assert attempt(slip, crash) == (False, {"original"}, False)


def test_device_prefers_cuda_then_mps_then_cpu():
    for cuda, mps, want in ((1, 1, "cuda"), (0, 1, "mps"), (0, 0, "cpu")):
        torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda c=cuda: bool(c)),
                                backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda m=mps: bool(m))))
        with patch.dict(sys.modules, {"torch": torch}):
            assert device.best() == want


def test_unlabeled_match_can_be_stored_and_run():
    with TemporaryDirectory() as tmp:
        path, _, _, ps = workspace(tmp)
        new = dict(match_id="new", discipline="singles", fps=30.0, match_date="", homography=[1.] * 9)
        with patch.object(config, "get_match", lambda _: new), ps[2], ps[3]:
            with db.transaction() as con:
                db.ensure_match(con, "new")
                db.ensure_match(con, "new")
                con.execute("INSERT INTO tracks (match_id, frame_num, player_id) VALUES ('new',1,'near')")
            strokes = pd.DataFrame(dict(frame_num=[1, 2]))
            with patch.object(pipeline, "build_strokes", lambda *a, **k: strokes), \
                    patch.object(pipeline, "classify", lambda df, *a, **k: df):
                r = pipeline.evaluate("new", "x", label_free=True)
        assert r["n_label"] == 0 and r["df"] is strokes


def test_scoreboard_fragmented_locator():
    from badminton import scoreboard
    blank = np.zeros((720, 1280, 3), dtype=np.uint8)
    assert scoreboard.locate_rows(blank) is None
    assert scoreboard.locate_rows(blank, fragmented=True) is None
    # Simulate a short gray name strip split by an 8 px dark letter gap.
    frame = blank.copy()
    frame[20:65, 140:185] = (200, 200, 200)
    frame[20:65, 193:238] = (200, 200, 200)
    assert scoreboard.locate_rows(frame) is None
    box = scoreboard.locate_rows(frame, fragmented=True)
    assert box is not None
    y0, y1, x0, x1 = box
    assert 19 <= y0 <= 21 and 63 <= y1 <= 65 and x0 == 140 and x1 == 237


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"{len(tests)}/{len(tests)} passed")
