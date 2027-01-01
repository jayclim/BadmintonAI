"""Label-free coach view (Phase 2 integration) — the dashboard with NO ShuttleSet.

Glues the CV chain into stroke_df/rally_df-compatible frames so app.py can render
the full coach view for an unlabeled match:

  strokes rows source='pipeline' (segment.py windows: set_no=0, rally_id=rally_key)
+ scoreboard.events()   — score after every rally, per-rally winner row, set bounds
+ scoreboard.side_map() — per-set row <-> near/far (winner serves next)

Build once per match (slow: the OCR scan seeks ~1 frame/s of video):
    PYTHONPATH=src python -m badminton.pipeline <match_id> --label-free --write
    PYTHONPATH=src python -m badminton.labelfree <match_id> --build
The build snapshots everything derived from the OCR to data/labelfree/<id>.json;
the dashboard only reads the snapshot + the DB.

Conventions (deliberate mirrors of the labeled path):
- frame_num here is the VIDEO frame (offset 0); labeled sdf uses ShuttleSet frames
  (video = ss + 6). Consumers take an offset param for this reason.
- player identity: the scoreboard row that wins the match is 'A' — same as
  ShuttleSet's "A = match winner", so config players[1] keeps naming 'A'.
- events trail their rallies (the overlay updates 2-15+ s late), so each event is
  assigned to the LATEST already-ended unassigned rally; rallies left without an
  event (missed OCR reading or a spurious segment) get winner=None and are simply
  excluded from win/loss stats.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import pandas as pd

from . import analytics, config, contact, court, db, score_seq

SNAP_DIR = config.REPO_ROOT / "data" / "labelfree"
CLUTCH_FROM = 18          # keep in sync with insights.CLUTCH_FROM
W, L = court.COURT_WIDTH_M, court.COURT_LENGTH_M


def snapshot_path(match_id: str):
    return SNAP_DIR / f"{match_id}.json"


def available(match_id: str) -> bool:
    return snapshot_path(match_id).exists()


def _clean_winner(val) -> str | None:
    return val if isinstance(val, str) and val in ("top", "bot") else None


def _repair_events(ev: pd.DataFrame) -> pd.DataFrame:
    """Drop 0/8 OCR spikes before assigning events to rallies, recomputing jump/winner."""
    if ev.empty:
        return ev.copy()
    reads = [(int(e["set_no"]), int(e["top"]), int(e["bot"]), pos)
             for pos, (_, e) in enumerate(ev.iterrows())]
    kept_pos = [pos for *_, pos in score_seq.repair(reads)]
    clean = ev.iloc[kept_pos].copy().reset_index(drop=True)
    jumps: list[int | None] = []
    winners: list[str | None] = []
    prev = None
    for _, e in clean.iterrows():
        cur = (int(e["set_no"]), int(e["top"]), int(e["bot"]))
        if prev is None or cur[0] != prev[0]:
            jumps.append(None)
            winners.append(None)
        else:
            dt_, db_ = cur[1] - prev[1], cur[2] - prev[2]
            jumps.append(max(dt_, db_))
            winners.append("top" if dt_ > 0 and db_ == 0 else
                           "bot" if db_ > 0 and dt_ == 0 else None)
        prev = cur
    clean["jump"] = jumps
    clean["winner"] = winners
    return clean


def _fill_unassigned_sets(rows: list[dict], default_set: int) -> None:
    """Assign set_no to unassigned rallies, splitting set transitions at the largest gap."""
    assigned_idx = [i for i, r in enumerate(rows) if r["set_no"] is not None]
    if not assigned_idx:
        for r in rows:
            r["set_no"] = default_set
        return
    for i in range(0, assigned_idx[0]):
        rows[i]["set_no"] = rows[assigned_idx[0]]["set_no"]
    for i in range(assigned_idx[-1] + 1, len(rows)):
        rows[i]["set_no"] = rows[assigned_idx[-1]]["set_no"]
    for lo, hi in zip(assigned_idx, assigned_idx[1:]):
        if hi == lo + 1:
            continue
        if rows[lo]["set_no"] == rows[hi]["set_no"]:
            for i in range(lo + 1, hi):
                rows[i]["set_no"] = rows[lo]["set_no"]
        else:
            split = max(range(lo + 1, hi + 1),
                        key=lambda k: rows[k]["f0"] - rows[k - 1]["f1"])
            for i in range(lo + 1, split):
                rows[i]["set_no"] = rows[lo]["set_no"]
            for i in range(split, hi):
                rows[i]["set_no"] = rows[hi]["set_no"]


def _write_json(path: Path, obj: dict) -> None:
    payload = json.dumps(obj, indent=1, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(payload)
            tmp.close()
            tmp_path.replace(path)
        finally:
            tmp_path.unlink(missing_ok=True)


# ------------------------------------------------------------------ build

def _pipeline_rallies(con, match_id: str) -> pd.DataFrame:
    """One row per label-free pipeline rally (set_no=0 keyed), ordered by start."""
    df = con.execute(
        "SELECT rally_id AS rally_key, MIN(frame_num) AS f0, MAX(frame_num) AS f1,"
        " COUNT(*) AS shots,"
        " MIN_BY(hitter, ball_round) AS serve_side,"
        " MIN_BY(hitter_x, ball_round) AS serve_x,"
        " MIN_BY(receiver_x, ball_round) AS serve_rx"
        " FROM strokes WHERE match_id=? AND source='pipeline' AND set_no=0"
        " GROUP BY rally_id ORDER BY f0", [match_id]).df()
    # rule 9.1: the server's court is fixed by their own score's parity — one
    # free, OCR-independent bit per rally (score_seq.serve_court_parity)
    df["parity_even"] = [
        score_seq.serve_court_parity(sx, rx, side == "near")
        if pd.notna(sx) and pd.notna(rx) and side in ("near", "far") else None
        for sx, rx, side in zip(df["serve_x"], df["serve_rx"], df["serve_side"])]
    return df


def hole_intervals(match_id: str, max_len: int = 3600) -> list[tuple[int, int]]:
    """Frame windows that MUST hold an undetected rally (score-driven repair).

    An OCR score event that finds no rally to bind to is an orphan: the score
    moved, so a rally happened, and the segmenter missed it. The window runs
    from just after the last detected rally to the orphan event's frame (the
    overlay only lags, never leads). segment.rescue_windows re-searches these
    with relaxed thresholds; pipeline --label-free consumes both."""
    if not available(match_id):
        return []
    snap = json.loads(snapshot_path(match_id).read_text())
    raw_ev = snap.get("events") or []
    reads = [(int(e["set_no"]), int(e["top"]), int(e["bot"]), pos)
             for pos, e in enumerate(raw_ev)]
    kept = [pos for *_, pos in score_seq.repair(reads)]
    ev = [raw_ev[pos] for pos in kept]
    # Budget rescues by the DEFICIT the decoder measured per set. Orphan events
    # also arise from event-binding greed with no rally actually missing —
    # un-budgeted rescue turned denmark's {0,+1} into {-2,-2} (5 spurious
    # rallies invented from relaxed-threshold junk kinks).
    budget = {int(sn): int(n) for sn, n in (snap.get("rallies_missing") or {}).items()}
    con = db.connect(read_only=True)
    ral = _pipeline_rallies(con, match_id)
    con.close()
    unassigned = list(ral.index)
    out: list[tuple[int, int]] = []
    last_end = 0
    for e in ev:
        f = int(e["frame"])
        cands = [i for i in unassigned if ral.loc[i, "f1"] <= f]
        if cands:
            last_end = max(last_end, max(int(ral.loc[i, "f1"]) for i in cands))
            unassigned = [j for j in unassigned if j not in cands]
        else:
            if budget.get(int(e["set_no"]), 0) > 0:
                budget[int(e["set_no"])] -= 1
                out.append((max(last_end + 30, f - max_len), f))
            last_end = max(last_end, f - 150)   # the next orphan's rally follows
    return out


def build(match_id: str, verbose: bool = True, rescan: bool = False,
          from_snapshot: bool = False) -> dict:
    """Run the OCR, align events to pipeline rallies, snapshot to JSON.
    OCR events are reused from an existing snapshot unless rescan=True (the
    video scan is by far the slow part; alignment logic is cheap to iterate).

    from_snapshot rebuilds the SCORE layer from the committed snapshot alone — no
    DuckDB, no video, no OpenCV. The rally windows and the side map are carried
    through from the cache; everything the scoring rules touch (per-rally scores,
    winners, set finals, rallies_missing) is recomputed. That makes a scoreline
    reproducible on a machine that has never tracked the match, and in CI."""
    snap_cached = (json.loads(snapshot_path(match_id).read_text())
                   if snapshot_path(match_id).exists() else None)

    if from_snapshot:
        if not snap_cached or not snap_cached.get("rallies"):
            raise RuntimeError(
                f"--from-snapshot needs an existing snapshot at "
                f"{snapshot_path(match_id)} — run a full build once with the DB first")
        ral = pd.DataFrame(snap_cached["rallies"])
        for c in ("serve_side", "parity_even"):   # DB-only signals; older snapshots
            if c not in ral.columns:              # predate them — side map is carried below
                ral[c] = None
    else:
        con = db.connect(read_only=True)
        ral = _pipeline_rallies(con, match_id)
        con.close()
    if not len(ral):
        raise RuntimeError(
            f"no label-free pipeline strokes for {match_id} — run "
            f"`python -m badminton.pipeline {match_id} --label-free --write` first")

    ev = None
    if not rescan and snap_cached:
        cached = snap_cached.get("events")
        if cached:
            ev = pd.DataFrame(cached).rename(columns={})
            if "jump" not in ev.columns:   # older snapshots: reconstruct
                jumps = []
                prev = None
                for e in ev.itertuples():
                    if prev is None or e.new_set or e.set_no != prev.set_no:
                        jumps.append(None)
                    else:
                        jumps.append(max(e.top - prev.top, e.bot - prev.bot))
                    prev = e
                ev["jump"] = jumps
    if ev is None:
        from . import scoreboard       # imports cv2 — only needed to actually scan video
        ev = scoreboard.events(match_id)
    if not len(ev):
        raise RuntimeError("score OCR produced no events for this match")

    # Filter transient OCR spikes (e.g. 0/8 confusion) before rally assignment so
    # bogus readings never bind to a rally score or trigger rescue windows.
    ev_clean = _repair_events(ev)

    # --- assign each score event to the latest already-ended unassigned rally
    assigned: dict[int, dict] = {}        # rally index -> event row
    unassigned = list(ral.index)
    for _, e in ev_clean.iterrows():
        cands = [i for i in unassigned if ral.loc[i, "f1"] <= int(e["frame"])]
        if not cands:
            continue
        i = cands[-1]
        assigned[i] = e
        # earlier unmatched rallies will never get an older event — drop them
        unassigned = [j for j in unassigned if j not in cands]

    # --- which row wins the match -> that row is 'A' (ShuttleSet convention)
    set_final: dict[int, tuple[int, int]] = {}
    for _, e in ev_clean.iterrows():
        set_final[int(e["set_no"])] = (int(e["top"]), int(e["bot"]))
    top_sets = sum(t > b for t, b in set_final.values())
    bot_sets = sum(b > t for t, b in set_final.values())
    if top_sets == bot_sets:              # OCR missed a set end — last set decides
        t, b = set_final[max(set_final)]
        row_a = "top" if t > b else "bot"
    else:
        row_a = "top" if top_sets > bot_sets else "bot"

    all_sets = sorted(set_final)

    # --- per-rally rows: set, scores, winner
    rows = []
    for i in ral.index:
        e = assigned.get(i)
        par = ral.loc[i, "parity_even"]
        w = None if e is None else _clean_winner(e["winner"])
        rows.append(dict(
            rally_key=int(ral.loc[i, "rally_key"]),
            f0=int(ral.loc[i, "f0"]), f1=int(ral.loc[i, "f1"]),
            set_no=int(e["set_no"]) if e is not None else None,
            winner=(None if w is None else ("A" if w == row_a else "B")),
            score_a=int(e["top"] if row_a == "top" else e["bot"]) if e is not None else None,
            score_b=int(e["bot"] if row_a == "top" else e["top"]) if e is not None else None,
            ocr=e is not None,
            serve_side=(ral.loc[i, "serve_side"]
                        if ral.loc[i, "serve_side"] in ("near", "far") else None),
            parity_even=None if pd.isna(par) else bool(par),
        ))
    # rallies without an event inherit across gaps, splitting set transitions at
    # the largest inter-rally time gap (the game break)
    _fill_unassigned_sets(rows, max(set_final))
    # sequential display rally_id per set + forward-filled scores
    counter: dict[int, int] = {}
    prev = {sn: (0, 0) for sn in all_sets + [rows[0]["set_no"]]}
    for r in rows:
        sn = r["set_no"]
        counter[sn] = counter.get(sn, 0) + 1
        r["rally_id"] = counter[sn]
        pa, pb = prev.get(sn, (0, 0))
        r["prev_a"], r["prev_b"] = pa, pb
        if r["score_a"] is None:
            r["score_a"], r["score_b"] = pa, pb
        prev[sn] = (r["score_a"], r["score_b"])
        # the OCR event's winner (row comparison) is corrupt across set
        # boundaries (20-13 -> 1-0 reads as a negative jump); the score delta
        # within the set is the same source but always oriented right
        da, db_ = r["score_a"] - pa, r["score_b"] - pb
        if (da, db_) == (1, 0):
            r["winner"] = "A"
        elif (da, db_) == (0, 1):
            r["winner"] = "B"

    # --- close out each game on the scoring RULES.
    # The broadcast cuts to the crowd on set point, so the overlay's winning
    # reading is routinely never sampled and a 21-17 set gets reported as 19-17
    # (measured: 0/4 labeled matches had every scoreline right without this).
    # score_seq rebuilds the legal point log — misreads dropped, skipped readings
    # split back into the rallies they belong to, the tail finished by rule — and
    # the last DETECTED rally of each game carries that game's true final.
    plog = score_seq.point_log(
        [(int(e["set_no"]), int(e["top"]), int(e["bot"]), i)
         for i, (_, e) in enumerate(ev_clean.iterrows())])
    n_points: dict[int, int] = {}
    for sn, *_ in plog:
        n_points[sn] = n_points.get(sn, 0) + 1
    # (the finals are applied to the last rally of each game AFTER the serve-parity
    # winner fill below — the fill needs the per-rally side map first)

    # --- side of player A per RALLY ("winner serves next" votes, flip-aware).
    # Each winner event constrains which side the winning ROW serves the NEXT
    # rally from. Per set we fit top's side as a step function with at most ONE
    # changepoint — the deciding-game end change when the leader reaches 11.
    votes: dict[int, list[tuple[int, str]]] = {}    # set -> [(rally_id, top_side)]
    for i, e in assigned.items():
        w = _clean_winner(e["winner"])
        if w is None or e.get("jump") != 1:
            continue
        j = i + 1                                    # the rally served next
        if j >= len(rows) or rows[j]["set_no"] != rows[i]["set_no"]:
            continue                                 # set point — next serve is next set
        serve_side = ral.loc[j, "serve_side"]
        if serve_side not in ("near", "far"):
            continue
        top_side = serve_side if w == "top" else \
            ("far" if serve_side == "near" else "near")
        votes.setdefault(rows[j]["set_no"], []).append((rows[j]["rally_id"], top_side))

    flipped = {"near": "far", "far": "near"}
    top_fn: dict[int, tuple[str, int | None]] = {}   # set -> (start side, flip rally_id|None)
    sets_in_rows = sorted({r["set_no"] for r in rows})

    # The rules pin everything except ONE bit: ends alternate between sets, and
    # the deciding game's end change at leader-11 always happens. So the flip
    # rally comes from the scores, and the single free parameter — set 1's
    # start side — is fit on ALL sets' votes pooled (per-set fits are too
    # noisy: serve-side detection bias can tie or invert a single set).
    flip_at: dict[int, int] = {}
    last = sets_in_rows[-1]
    if last >= 3:
        cands = [r["rally_id"] for r in rows if r["set_no"] == last
                 and max(r["prev_a"], r["prev_b"]) == 11]
        if not cands:                        # OCR missed the point at 11
            cands = [r["rally_id"] for r in rows if r["set_no"] == last
                     and max(r["prev_a"], r["prev_b"]) in (10, 12)]
        if cands:
            flip_at[last] = min(cands)

    def _start(sn: int, s1: str) -> str:
        return s1 if sets_in_rows.index(sn) % 2 == 0 else flipped[s1]

    if votes:
        best = None                                  # (pooled vote score, s1)
        for s1 in ("near", "far"):
            score = 0
            for sn, vs in votes.items():
                start, k = _start(sn, s1), flip_at.get(sn)
                score += sum((start if k is None or rid < k else flipped[start]) == s
                             for rid, s in vs)
            if best is None or score > best[0]:
                best = (score, s1)
        for sn in sets_in_rows:
            top_fn[sn] = (_start(sn, best[1]), flip_at.get(sn))

    for r in rows:
        fn = top_fn.get(r["set_no"])
        if fn is None:
            r["side_a"] = None
            continue
        start, k = fn
        top_side = start if (k is None or r["rally_id"] < k) else flipped[start]
        r["side_a"] = top_side if row_a == "top" else flipped[top_side]

    if from_snapshot and not top_fn:
        # Serve-side detection reads the DB, so the votes above are empty here. None of
        # the scoring rules touch the side map — carry the cached one through unchanged
        # rather than silently dropping every rally's side to None.
        cached_side = {int(c["rally_key"]): c.get("side_a")
                       for c in snap_cached["rallies"] if c.get("rally_key") is not None}
        for r in rows:
            r["side_a"] = cached_side.get(r["rally_key"])
        top_fn = {int(sn): (None, int(k))
                  for sn, k in (snap_cached.get("flips") or {}).items()}

    # --- OCR-less rally winners: "winner serves next" × serve-court parity.
    # A rally the overlay never updated for still leaves two geometric traces on
    # the NEXT rally: WHO serves it (rule 11.2 — the winner) and WHICH court they
    # serve from (rule 9.1 — the server's own score's parity, read off the stance
    # by score_seq.serve_court_parity at 96.3% vs labels). The two are
    # independent; a winner is filled only where BOTH agree (confirm_winner).
    # One forward pass re-chains the scores as it fills, so a filled +1 also
    # turns the next OCR event's 2-point "jump" back into the single point it
    # really was — resolving THAT rally's winner from the score delta too.
    # Two guards keep a false fill (~5% of fills: serve side wrong AND parity
    # coincidentally matching) from corrupting the score worm: a fill may never
    # push a side past its decoded set final, and when the next real OCR
    # reading contradicts the chain (negative delta), every fill since the
    # previous reading is reverted and the span re-walked without filling.
    finals_ab = {sn: ((t, b) if row_a == "top" else (b, t))
                 for sn, (t, b) in score_seq.set_finals(plog).items()}
    prev = {}
    span_fills: dict[int, list[int]] = {}     # set -> rows filled since last event
    i = 0
    while i < len(rows):
        r = rows[i]
        sn = r["set_no"]
        pa, pb = prev.get(sn, (0, 0))
        r["prev_a"], r["prev_b"] = pa, pb
        if not r.get("ocr"):
            if r["winner"] is None and r.get("side_a") is not None \
                    and not r.get("_nofill"):
                j = i + 1
                nxt = rows[j] if j < len(rows) and rows[j]["set_no"] == sn else None
                if nxt and nxt.get("side_a") and nxt.get("serve_side"):
                    cand = "x" if nxt["serve_side"] == nxt["side_a"] else "y"
                    w = score_seq.confirm_winner(pa, pb, cand, nxt.get("parity_even"))
                    fa, fb = finals_ab.get(sn, (99, 99))
                    if w == "x" and pa + 1 <= fa:
                        r["winner"] = "A"
                        span_fills.setdefault(sn, []).append(i)
                    elif w == "y" and pb + 1 <= fb:
                        r["winner"] = "B"
                        span_fills.setdefault(sn, []).append(i)
            if r["winner"] == "A":
                r["score_a"], r["score_b"] = pa + 1, pb
            elif r["winner"] == "B":
                r["score_a"], r["score_b"] = pa, pb + 1
            else:
                r["score_a"], r["score_b"] = pa, pb
        else:
            da, db_ = r["score_a"] - pa, r["score_b"] - pb
            if (da < 0 or db_ < 0 or (da == 0 and db_ == 0)) and span_fills.get(sn):
                k0 = span_fills[sn][0]
                for k in span_fills[sn]:
                    rows[k]["winner"] = None
                    rows[k]["_nofill"] = True
                span_fills[sn] = []
                prev[sn] = (rows[k0]["prev_a"], rows[k0]["prev_b"])
                i = k0
                continue
            if da == 0 and db_ == 0:
                r["winner"] = None
            elif r["winner"] is None:
                if (da, db_) == (1, 0):
                    r["winner"] = "A"
                elif (da, db_) == (0, 1):
                    r["winner"] = "B"
            span_fills[sn] = []
        prev[sn] = (r["score_a"], r["score_b"])
        i += 1
    for r in rows:
        r.pop("_nofill", None)

    # --- close out each game on the scoring rules: the last DETECTED rally of a
    # game carries that game's true final (see plog above).
    for sn, (t, b) in score_seq.set_finals(plog).items():
        fa, fb = (t, b) if row_a == "top" else (b, t)
        in_set = [r for r in rows if r["set_no"] == sn]
        if not in_set or (in_set[-1]["score_a"], in_set[-1]["score_b"]) == (fa, fb):
            continue
        r = in_set[-1]
        r["score_a"], r["score_b"] = fa, fb
        da, db_ = fa - r["prev_a"], fb - r["prev_b"]
        if (da, db_) == (1, 0):
            r["winner"] = "A"
        elif (da, db_) == (0, 1):
            r["winner"] = "B"
        elif da > 0 or db_ > 0:
            if score_seq.is_final(fa, fb) and fa != fb:
                r["winner"] = "A" if fa > fb else "B"
            else:
                r["winner"] = "A" if da >= db_ else "B"

    # Per-set summary kept for set-level consumers + the verbose print. This is the side
    # A STARTED the set on, not a majority: the deciding game changes ends at 11, so its
    # majority is an exact tie about as often as not (All England SF set 3 is 21-21), and
    # `max(set(...), key=...)` broke that tie in hash order — the same snapshot rebuilt
    # twice could disagree with itself. Anything needing within-set precision uses the
    # flip-aware per-rally sides (rally_side_map), which are unaffected.
    side_a: dict[int, str] = {}
    for sn in sets_in_rows:
        ss = [r["side_a"] for r in rows if r["set_no"] == sn and r["side_a"]]
        if ss:
            side_a[sn] = ss[0]

    # points the rules say were played vs rallies the segmenter found: a positive
    # gap is missed rallies, and it is the honest bound on per-rally attribution
    # (a point whose rally was never detected cannot be attributed to it).
    n_rallies: dict[int, int] = {}
    for r in rows:
        n_rallies[r["set_no"]] = n_rallies.get(r["set_no"], 0) + 1
    missing = {str(sn): n_points.get(sn, 0) - n_rallies.get(sn, 0)
               for sn in sorted(set(n_points) | set(n_rallies))}

    snap = dict(match_id=match_id, row_a=row_a,
                side_a={str(sn): s for sn, s in side_a.items()},
                flips={str(sn): k for sn, (_, k) in top_fn.items() if k is not None},
                # oriented A-B (not top/bot) like every other score in the snapshot
                set_finals={str(sn): ([t, b] if row_a == "top" else [b, t])
                            for sn, (t, b) in score_seq.set_finals(plog).items()},
                rallies_missing=missing,
                rallies=rows,
                # raw OCR readings, kept for the dashboard's OCR demo + fast rebuilds
                events=[dict(frame=int(e["frame"]), set_no=int(e["set_no"]),
                             top=int(e["top"]), bot=int(e["bot"]),
                             winner=_clean_winner(e["winner"]), new_set=bool(e["new_set"]),
                             jump=None if pd.isna(e.get("jump")) else int(e["jump"]))
                        for _, e in ev.iterrows()])
    _write_json(snapshot_path(match_id), snap)
    if verbose:
        n_w = sum(r["winner"] is not None for r in rows)
        finals = {sn: max((r["score_a"], r["score_b"]) for r in rows
                          if r["set_no"] == sn) for sn in sorted({r["set_no"] for r in rows})}
        print(f"{match_id}: {len(rows)} rallies, {len(ev)} OCR events, "
              f"{n_w} rally winners assigned; row_a={row_a}; side_a={side_a}")
        print(f"set finals (A-B): {finals}")
        print(f"wrote {snapshot_path(match_id)}")
    return snap


def _load(match_id: str) -> dict:
    return json.loads(snapshot_path(match_id).read_text())


def side_map(match_id: str) -> dict:
    """(set_no, 'A'|'B') -> 'near'|'far', from the snapshot."""
    snap = _load(match_id)
    out = {}
    for sn, side in snap["side_a"].items():
        out[(int(sn), "A")] = side
        out[(int(sn), "B")] = "far" if side == "near" else "near"
    return out


def rally_side_map(match_id: str) -> dict:
    """(set_no, rally_id) -> {'A': side, 'B': side} — rally-level, flip-aware
    (the deciding-game end change at 11 is encoded in the snapshot)."""
    out = {}
    for r in _load(match_id)["rallies"]:
        sa = r.get("side_a")
        if sa:
            out[(int(r["set_no"]), int(r["rally_id"]))] = \
                {"A": sa, "B": "far" if sa == "near" else "near"}
    return out


# ------------------------------------------------------------------ data frames

def stroke_df(match_id: str) -> pd.DataFrame:
    """sdf-compatible frame from pipeline strokes (coords already court metres).
    frame_num is the VIDEO frame; hitter/receiver are mapped to 'A'/'B'."""
    snap = _load(match_id)
    key = {r["rally_key"]: r for r in snap["rallies"]}

    con = db.connect(read_only=True)
    df = con.execute(
        "SELECT rally_id AS rally_key, ball_round, frame_num, hitter AS hitter_side,"
        " receiver AS recv_side, shot_type, shot_type_conf, contact_height_m,"
        " hitter_x AS hitter_mx, hitter_y AS hitter_my,"
        " receiver_x AS recv_mx, receiver_y AS recv_my,"
        " landing_x AS land_mx, landing_y AS land_my, hit_x, hit_y"
        " FROM strokes WHERE match_id=? AND source='pipeline' AND set_no=0"
        " ORDER BY frame_num", [match_id]).df()
    con.close()

    df["set_no"] = df["rally_key"].map(lambda k: key[k]["set_no"])
    df["rally_id"] = df["rally_key"].map(lambda k: key[k]["rally_id"])
    df["score_a"] = df["rally_key"].map(lambda k: key[k]["score_a"])
    df["score_b"] = df["rally_key"].map(lambda k: key[k]["score_b"])

    # hitter/receiver -> 'A'/'B' via the per-RALLY side (flip-aware for deciding sets)
    side_a_of = {r["rally_key"]: r.get("side_a") for r in snap["rallies"]}
    def to_player(rk, side):
        sa = side_a_of.get(int(rk))
        if sa is None:
            return "A" if side == "near" else "B"
        return "A" if side == sa else "B"
    df["hitter"] = [to_player(rk, s) for rk, s in zip(df["rally_key"], df["hitter_side"])]
    df["receiver"] = [to_player(rk, s) for rk, s in zip(df["rally_key"], df["recv_side"])]

    df["shot"] = df["shot_type"].fillna("—")
    # labeled-sdf columns that have no label-free source yet
    df["shot_type_raw"] = None
    df["aroundhead"] = False
    df["backhand"] = False
    # CV contact height -> the same binary band ShuttleSet labels use
    # (1 = above the net tape, 2 = below; see contact.py for the validation)
    df["hit_height"] = np.where(df["contact_height_m"].notna(),
                                np.where(df["contact_height_m"] > contact.HIGH_M,
                                         1.0, 2.0), np.nan)
    df["landing_area"] = np.nan
    df["lose_reason"] = None
    df["win_reason"] = None
    df["getpoint_player"] = None
    df["time"] = np.nan
    # normalized orientation: hitter at the bottom (the side IS known per stroke)
    flip = (df["hitter_side"] == "far").to_numpy()
    for mx, my, nx, ny in [("hitter_mx", "hitter_my", "hitter_nx", "hitter_ny"),
                           ("recv_mx", "recv_my", "recv_nx", "recv_ny"),
                           ("land_mx", "land_my", "land_nx", "land_ny")]:
        df[nx] = np.where(flip, W - df[mx], df[mx])
        df[ny] = np.where(flip, L - df[my], df[my])
    return df.sort_values(["set_no", "rally_id", "ball_round"]).reset_index(drop=True)


def _end_category(end_row, winner) -> str:
    """Winner/Net/Out/Error from who hit last + the CV landing point."""
    if winner is None:
        return "—"
    if end_row["hitter"] == winner:
        return "Winner"
    lx, ly = end_row["land_mx"], end_row["land_my"]
    if pd.notna(lx):
        if not (0 <= lx <= W and 0 <= ly <= L):
            return "Out"
        hy = end_row["hitter_my"]
        if pd.notna(hy) and ((hy < court.NET_Y_M) == (ly < court.NET_Y_M)):
            return "Net"          # landed on the hitter's own side
    return "Error"


def rally_df(match_id: str, sdf: pd.DataFrame | None = None) -> pd.DataFrame:
    """rdf-compatible frame; winner/scores come from the OCR snapshot."""
    if sdf is None:
        sdf = stroke_df(match_id)
    snap = _load(match_id)
    key = {r["rally_key"]: r for r in snap["rallies"]}
    fps = float(config.get_match(match_id)["fps"])
    rows = []
    for rk, g in sdf.groupby("rally_key", sort=False):
        g = g.sort_values("ball_round")
        meta = key[int(rk)]
        first, end = g.iloc[0], g.iloc[-1]
        winner = meta["winner"]
        cat = _end_category(end, winner)
        f0, f1 = int(g["frame_num"].min()), int(g["frame_num"].max())
        shots = g["shot"].tolist()
        rows.append(dict(
            set_no=int(meta["set_no"]), rally_id=int(meta["rally_id"]),
            rally_key=int(rk), f0=f0, f1=f1, shots=len(g),
            duration_s=round((f1 - f0) / fps, 1),
            server=first["hitter"],
            serve_type=first["shot"] if first["ball_round"] == 1 else None,
            end_hitter=end["hitter"], end_shot=end["shot"],
            end_round=int(end["ball_round"]), end_backhand=False,
            lose_reason=None, winner=winner, category=cat,
            score_a=meta["score_a"], score_b=meta["score_b"],
            prev_a=meta["prev_a"], prev_b=meta["prev_b"],
            clutch=max(meta["prev_a"], meta["prev_b"]) >= CLUTCH_FROM,
            bucket="short (≤4)" if len(g) <= 4 else ("mid (5–9)" if len(g) <= 9 else "long (10+)"),
            pat2=" → ".join(shots[-2:]) if len(shots) >= 2 else None,
            pat3=" → ".join(shots[-3:]) if len(shots) >= 3 else None,
        ))
    df = pd.DataFrame(rows).sort_values(["set_no", "rally_id"]).reset_index(drop=True)
    return df


# ------------------------------------------------------------------ pressure / movement

def pressure_strokes(sdf: pd.DataFrame, fps: float) -> list[dict]:
    """tactics.pressure_strokes equivalent from label-free metre coords:
    required speed = dist(my contact position, my position at opponent's hit) / dt."""
    out = []
    for _, g in sdf.groupby(["set_no", "rally_id"], sort=False):
        g = g.sort_values("ball_round")
        prev = None
        for _, c in g.iterrows():
            if prev is not None:
                dt = (c["frame_num"] - prev["frame_num"]) / fps
                if dt > 0 and pd.notna(c["hitter_mx"]) and pd.notna(prev["recv_mx"]):
                    spd = float(np.hypot(c["hitter_mx"] - prev["recv_mx"],
                                         c["hitter_my"] - prev["recv_my"]) / dt)
                    out.append(dict(set=int(c["set_no"]), rally=int(c["rally_id"]),
                                    shot_no=int(c["ball_round"]), hitter=c["hitter"],
                                    prev_hitter=prev["hitter"], req_speed=spd,
                                    low_contact=bool(c["hit_height"] == 2.0),
                                    prev_shot=prev["shot"]))
            prev = c
    return out


def pressure_summary(sdf: pd.DataFrame, fps: float,
                     strokes: list[dict] | None = None) -> dict:
    s = pressure_strokes(sdf, fps) if strokes is None else strokes
    faced = {"A": [], "B": []}
    applied = {"A": [], "B": []}
    for x in s:
        faced[x["hitter"]].append(x["req_speed"])
        applied[x["prev_hitter"]].append(x["req_speed"])
    return {p: dict(faced=round(float(np.mean(faced[p])), 2) if faced[p] else 0.0,
                    applied=round(float(np.mean(applied[p])), 2) if applied[p] else 0.0,
                    n=len(faced[p])) for p in ("A", "B")}


def pressure_by_shot(sdf: pd.DataFrame, fps: float, min_n: int = 5,
                     strokes: list[dict] | None = None) -> dict:
    d: dict[str, list] = {}
    s = pressure_strokes(sdf, fps) if strokes is None else strokes
    for x in s:
        d.setdefault(x["prev_shot"], []).append(x["req_speed"])
    return {k: round(float(np.mean(v)), 2) for k, v in d.items() if len(v) >= min_n}


def rally_detail(sdf: pd.DataFrame, fps: float, set_no: int, rally_id: int) -> list[dict]:
    """tactics.rally_detail equivalent (no hit-height/zone labels)."""
    g = sdf[(sdf["set_no"] == set_no) & (sdf["rally_id"] == rally_id)] \
        .sort_values("ball_round")
    out, prev = [], None
    for _, c in g.iterrows():
        req = None
        if prev is not None and pd.notna(c["hitter_mx"]) and pd.notna(prev["recv_mx"]):
            dt = (c["frame_num"] - prev["frame_num"]) / fps
            if dt > 0:
                req = round(float(np.hypot(c["hitter_mx"] - prev["recv_mx"],
                                           c["hitter_my"] - prev["recv_my"]) / dt), 1)
        out.append(dict(shot=int(c["ball_round"]), hitter=c["hitter"], type=c["shot"],
                        low_contact=bool(c["hit_height"] == 2.0), zone=None,
                        pressure_mps=req))
        prev = c
    return out


def movement_by_player(match_id: str, rdf: pd.DataFrame, rmap: dict) -> dict:
    """insights.movement_by_player with label-free rally windows (video frames,
    offset 0) and the OCR-derived per-RALLY side map (rally_side_map)."""
    fps = float(config.get_match(match_id)["fps"])
    dist = {"A": 0.0, "B": 0.0}
    secs = {"A": 0.0, "B": 0.0}
    pos = {"A": [], "B": []}
    rallies = list(rdf.itertuples())
    windows = [(int(r.f0), int(r.f1)) for r in rallies]
    for r, series in zip(rallies, analytics.player_series_for_windows(match_id, windows)):
        rs = rmap.get((int(r.set_no), int(r.rally_id)), {})
        for side, arr in series.items():
            who = next((p for p in ("A", "B") if rs.get(p) == side), None)
            if who is None or len(arr) < 3:
                continue
            mt = analytics.player_metrics(arr, fps)
            dist[who] += mt["distance_m"]
            secs[who] += mt["duration_s"]
            P = arr[:, 1:3].copy()
            if side == "far":
                P[:, 0], P[:, 1] = W - P[:, 0], L - P[:, 1]
            pos[who].append(P)

    out = {}
    for p in ("A", "B"):
        if not pos[p]:
            continue
        P = np.vstack(pos[p])
        x, y = P[:, 0], P[:, 1]
        hl = court.NET_Y_M
        d_net = np.abs(y - hl)
        front = round(float(np.mean(d_net < hl / 3) * 100))
        back = round(float(np.mean(d_net > 2 * hl / 3) * 100))
        out[p] = dict(distance_m=round(dist[p]), rally_time_s=round(secs[p]),
                      mean_speed=round(dist[p] / secs[p], 2) if secs[p] else 0.0,
                      coverage_m2=round(float(np.pi * 2 * x.std() * 2 * y.std()), 1),
                      recovery_m=round(float(np.hypot(x - W / 2, y - hl / 2).mean()), 2),
                      front_pct=front, mid_pct=100 - front - back, back_pct=back,
                      positions=P)
    return out


# ------------------------------------------------------------------ validation

def validate(match_id: str) -> None:
    """Compare label-free winners / set scores / side map against ShuttleSet
    (only possible on a labeled match — sanity check of the whole chain)."""
    from . import insights
    sdf_lab = insights.stroke_df(match_id)
    rdf_lab = insights.rally_df(match_id, sdf_lab)
    rdf_lf = rally_df(match_id)

    lab_final = rdf_lab.groupby("set_no")[["score_a", "score_b"]].max()
    lf_final = rdf_lf.groupby("set_no")[["score_a", "score_b"]].max()
    print("set finals  labels:", lab_final.to_dict("index"))
    print("set finals  label-free:", lf_final.to_dict("index"))

    # rally winners: align by order within set (keys don't correspond)
    ok = tot = 0
    for sn in sorted(rdf_lab["set_no"].unique()):
        a = rdf_lab[rdf_lab["set_no"] == sn]["winner"].tolist()
        b = rdf_lf[rdf_lf["set_no"] == sn]["winner"].tolist()
        for x, y in zip(a, b):
            if x is not None and y is not None:
                tot += 1
                ok += x == y
    print(f"rally winners (order-aligned): {ok}/{tot} agree "
          f"({ok / tot:.1%})" if tot else "no comparable winners")

    # score-aligned winners: score pairs are unique within a set, so this is
    # robust to rally-segmentation drift (order alignment decays toward 50%
    # when the pipeline splits rallies differently than the labels)
    lab_w = {(int(r.set_no), int(r.score_a), int(r.score_b)): r.winner
             for r in rdf_lab.itertuples()
             if r.winner and r.score_a is not None}
    ok = tot = 0
    for r in rdf_lf.itertuples():
        if r.score_a is None or not r.winner:
            continue
        w = lab_w.get((int(r.set_no), int(r.score_a), int(r.score_b)))
        if w:
            tot += 1
            ok += w == r.winner
    print(f"rally winners (score-aligned): {ok}/{tot} agree"
          + (f" ({ok / tot:.1%})" if tot else ""))

    lab_sm = insights.side_map_from(sdf_lab)
    lf_sm = side_map(match_id)
    agree = [lab_sm.get(k) == v for k, v in lf_sm.items() if k in lab_sm]
    print(f"side map (per set): {sum(agree)}/{len(agree)} entries agree")

    # per-rally sides (the 3-set-critical granularity), order-aligned within set
    lab_rm = insights.rally_side_map(sdf_lab)
    lf_rm = rally_side_map(match_id)
    ok = tot = 0
    for sn in sorted(rdf_lab["set_no"].unique()):
        la = [lab_rm.get((sn, int(r))) for r in
              rdf_lab[rdf_lab["set_no"] == sn]["rally_id"]]
        lf = [lf_rm.get((sn, int(r))) for r in
              rdf_lf[rdf_lf["set_no"] == sn]["rally_id"]]
        for x, y in zip(la, lf):
            if x and y:
                tot += 1
                ok += x["A"] == y["A"]
    print(f"per-rally sides (order-aligned): {ok}/{tot} agree"
          + (f" ({ok / tot:.1%})" if tot else ""))
    snap = _load(match_id)
    if snap.get("flips"):
        print(f"deciding-set end-change detected at rally: {snap['flips']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Label-free coach-view snapshot")
    ap.add_argument("match_id")
    ap.add_argument("--build", action="store_true",
                    help="run score OCR + alignment, write the snapshot")
    ap.add_argument("--validate", action="store_true",
                    help="compare against ShuttleSet labels (labeled matches only)")
    ap.add_argument("--from-snapshot", action="store_true",
                    help="rebuild the score layer from the committed snapshot only "
                         "(no DuckDB, no video, no OpenCV); side map carried through")
    args = ap.parse_args()
    if args.build:
        build(args.match_id, from_snapshot=args.from_snapshot)
    if args.validate:
        validate(args.match_id)
    if not args.build and not args.validate:
        snap = _load(args.match_id)
        print(f"{args.match_id}: {len(snap['rallies'])} rallies, row_a={snap['row_a']}, "
              f"side_a={snap['side_a']}")
