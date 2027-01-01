"""Tests for labelfree OCR sanitization, boundary repair, smoothing, and shuttle chunking."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from badminton import analytics, labelfree, shuttle  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ALL_MATCHES = [
    "india_open_2022_final",
    "denmark_open_2022_sf",
    "all_england_2022_sf",
    "all_england_2022_ws_final",
    "ss22_022",
]


def _no_nan(val):
    raise AssertionError(f"invalid JSON constant: {val}")


def test_fill_unassigned_sets_splits_at_game_break():
    rows = [
        {"rally_key": 1, "f0": 100, "f1": 200, "set_no": 1},
        {"rally_key": 2, "f0": 550, "f1": 650, "set_no": None},     # gap 350 before -> G1 set point
        {"rally_key": 3, "f0": 5300, "f1": 5500, "set_no": None},   # gap 4650 before -> G2 opener
        {"rally_key": 4, "f0": 6000, "f1": 6200, "set_no": 2},
    ]
    labelfree._fill_unassigned_sets(rows, default_set=2)
    assert [r["set_no"] for r in rows] == [1, 1, 2, 2], rows


def test_build_strips_spikes_and_nan_winners_and_writes_strict_json():
    with TemporaryDirectory() as tmp:
        snap_dir = Path(tmp)
        seed = {
            "match_id": "toy",
            "rallies": [
                {"rally_key": 1, "f0": 100, "f1": 200, "serve_side": "near", "side_a": "near"},
                {"rally_key": 2, "f0": 300, "f1": 400, "serve_side": "far", "side_a": "near"},
                {"rally_key": 3, "f0": 500, "f1": 600, "serve_side": "near", "side_a": "near"},
            ],
            "events": [
                {"frame": 250, "set_no": 1, "top": 1, "bot": 0, "winner": float("nan"), "new_set": False, "jump": None},
                {"frame": 350, "set_no": 1, "top": 1, "bot": 8, "winner": "bot", "new_set": False, "jump": 8},
                {"frame": 450, "set_no": 1, "top": 2, "bot": 0, "winner": "top", "new_set": False, "jump": 1},
                {"frame": 650, "set_no": 1, "top": 3, "bot": 0, "winner": "top", "new_set": False, "jump": 1},
            ],
            "flips": {},
        }
        (snap_dir / "toy.json").write_text(json.dumps(seed))
        with patch.object(labelfree, "SNAP_DIR", snap_dir):
            labelfree.build("toy", verbose=False, from_snapshot=True)
            raw_text = (snap_dir / "toy.json").read_text()
        parsed = json.loads(raw_text, parse_constant=_no_nan)
        assert parsed["events"][0]["winner"] is None
        scores = [(r["score_a"], r["score_b"]) for r in parsed["rallies"]]
        assert scores == [(1, 0), (2, 0), (3, 0)], scores
        assert [r["winner"] for r in parsed["rallies"]] == ["A", "A", "A"]


def test_game_closing_winner_prefers_game_winner_on_tie_delta():
    with TemporaryDirectory() as tmp:
        snap_dir = Path(tmp)
        seed = {
            "match_id": "tie_close",
            "rallies": [
                {"rally_key": 1, "f0": 100, "f1": 200, "serve_side": "near", "side_a": "near"},
                {"rally_key": 2, "f0": 300, "f1": 400, "serve_side": "far", "side_a": "near"},
                {"rally_key": 3, "f0": 5000, "f1": 5100, "serve_side": "near", "side_a": "far"},
                {"rally_key": 4, "f0": 5200, "f1": 5300, "serve_side": "far", "side_a": "far"},
                {"rally_key": 5, "f0": 5400, "f1": 5500, "serve_side": "near", "side_a": "far"},
                {"rally_key": 6, "f0": 10000, "f1": 10100, "serve_side": "near", "side_a": "near"},
            ],
            "events": [
                {"frame": 250, "set_no": 1, "top": 21, "bot": 13, "winner": "top", "new_set": False, "jump": 1},
                # prev before final rally is (11, 20), final OCR reads (12, 20) -> closed to (12, 21): da=1, db=1 -> B!
                {"frame": 5150, "set_no": 2, "top": 11, "bot": 20, "winner": None, "new_set": True, "jump": None},
                {"frame": 5550, "set_no": 2, "top": 12, "bot": 20, "winner": None, "new_set": False, "jump": 1},
                {"frame": 10150, "set_no": 3, "top": 21, "bot": 19, "winner": None, "new_set": True, "jump": None},
            ],
            "flips": {},
        }
        (snap_dir / "tie_close.json").write_text(json.dumps(seed))
        with patch.object(labelfree, "SNAP_DIR", snap_dir):
            snap = labelfree.build("tie_close", verbose=False, from_snapshot=True)
        g2 = [r for r in snap["rallies"] if r["set_no"] == 2]
        assert (g2[-1]["prev_a"], g2[-1]["prev_b"]) == (11, 20), g2[-1]
        assert (g2[-1]["score_a"], g2[-1]["score_b"]) == (12, 21), g2[-1]
        assert g2[-1]["winner"] == "B", g2[-1]


def test_confirm_winner_reverts_on_zero_delta_collision():
    with TemporaryDirectory() as tmp:
        snap_dir = Path(tmp)
        seed = {
            "match_id": "dup",
            "rallies": [
                {"rally_key": 1, "f0": 100, "f1": 200, "serve_side": "near", "parity_even": True, "side_a": "near"},
                {"rally_key": 2, "f0": 400, "f1": 500, "serve_side": "near", "parity_even": True, "side_a": "near"},
                {"rally_key": 3, "f0": 700, "f1": 800, "serve_side": "near", "parity_even": True, "side_a": "near"},
            ],
            "events": [
                {"frame": 250, "set_no": 1, "top": 15, "bot": 4, "winner": None, "new_set": False, "jump": None},
                # rally 2 is OCR-less; rally 3 reads 16-4. If rally 2 filled A->16-4, rally 3 sees delta (0,0) and must revert.
                {"frame": 850, "set_no": 1, "top": 16, "bot": 4, "winner": "top", "new_set": False, "jump": 1},
            ],
            "flips": {},
        }
        (snap_dir / "dup.json").write_text(json.dumps(seed))
        with patch.object(labelfree, "SNAP_DIR", snap_dir):
            snap = labelfree.build("dup", verbose=False, from_snapshot=True)
        rallies = snap["rallies"]
        assert rallies[1]["winner"] is None, rallies
        assert (rallies[1]["score_a"], rallies[1]["score_b"]) == (15, 4), rallies
        assert rallies[2]["winner"] == "A", rallies
        assert (rallies[2]["score_a"], rallies[2]["score_b"]) == (16, 4), rallies


def test_committed_snapshots_are_strict_json_and_monotone():
    for mid in ALL_MATCHES:
        text = (ROOT / "data/labelfree" / f"{mid}.json").read_text()
        snap = json.loads(text, parse_constant=_no_nan)
        prev: dict[int, tuple[int, int]] = {}
        for r in snap["rallies"]:
            sn = r["set_no"]
            cur = (r["score_a"], r["score_b"])
            if sn in prev:
                assert cur[0] >= prev[sn][0] and cur[1] >= prev[sn][1], f"{mid} set {sn}: {prev[sn]} -> {cur}"
            prev[sn] = cur


def test_analytics_smooth_matches_reference_loop():
    rng = np.random.default_rng(0)
    for n in (1, 3, 5, 6, 25):
        a = rng.normal(size=n)
        got = analytics._smooth(a, win=5)
        h = 2
        want = a if n < 5 else np.array([np.median(a[max(0, i - h):i + h + 1]) for i in range(n)])
        assert np.allclose(got, want), (n, got, want)


def test_shuttle_track_window_skips_only_complete_and_isolates():
    calls = []
    coverage = {(0, 9): 10, (10, 19): 5, (20, 29): 0}

    def fake_covered(_mid, c0, c1):
        return coverage[(c0, c1)]

    def fake_run(cmd, **_kw):
        i = cmd.index("--window")
        c0, c1 = int(cmd[i + 1]), int(cmd[i + 2])
        calls.append((c0, c1, "--in-process" in cmd))
        coverage[(c0, c1)] = c1 - c0 + 1

    with patch.object(shuttle, "_covered", side_effect=fake_covered), \
            patch.object(shuttle.subprocess, "run", side_effect=fake_run):
        total = shuttle.track_window("m", 0, 29, chunk=10, resume=True, isolate=True)
    assert calls == [(10, 19, True), (20, 29, True)], calls
    assert total == 20


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)}/{len(fns)} passed")
