"""Label-free Tier-1: assemble the CV outputs into `strokes` rows (source='pipeline').

Per rally: detected hits (hits.py) → hitter/receiver court positions (tracks at the
hit frame) → landing = next contact's shuttle position (final stroke: find_landing)
→ geometry shot classifier (shotclass.py) trained on the OTHER match's labels.

Rally windows come from ShuttleSet labels by default, or from the label-free
segmenter (segment.py) with --label-free: that path has NO ShuttleSet dependency
at inference time (labels are only consulted to SCORE the result). Label-free
rallies are keyed set_no=0, rally_id=rally_key — set boundaries (and hence the
per-set side map / player names) still need score OCR or manual entry.

CLI:
  PYTHONPATH=src python -m badminton.pipeline <match_id>          # build + evaluate
  PYTHONPATH=src python -m badminton.pipeline <match_id> --label-free
  PYTHONPATH=src python -m badminton.pipeline <match_id> --write  # also persist to DB
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import config, court, db, hits, insights, shotclass

W, L = court.COURT_WIDTH_M, court.COURT_LENGTH_M


def _track_pos(con, match_id: str, frame: int, player: str, img: bool = False):
    row = con.execute(
        "SELECT court_x, court_y, img_y FROM tracks WHERE match_id=? AND player_id=? "
        "AND frame_num BETWEEN ? AND ? ORDER BY ABS(frame_num - ?) LIMIT 1",
        [match_id, player, frame - 3, frame + 3, frame]).fetchone()
    if row is None:
        return (None, None, None) if img else (None, None)
    return (float(row[0]), float(row[1]), float(row[2])) if img \
        else (float(row[0]), float(row[1]))


def rally_windows(match_id: str, label_free: bool = False,
                  rescue: bool = True) -> list[tuple]:
    """[(set_no, rally_id, f0, f1)] hit-detection windows, one per rally.
    Labeled: stroke frames ± 20. Label-free: segment.py windows (set_no=0),
    plus score-driven hole rescue unless rescue=False (run --no-rescue + a
    labelfree build first to measure the deficit CLEANLY, then rescue)."""
    if label_free:
        from . import labelfree, segment
        seg = segment.segments(match_id)
        wins = [(0, int(r.rally_key), int(r.start) - 8, int(r.last_hit) + 8)
                for r in seg.itertuples()]
        if rescue and labelfree.available(match_id):
            # score-driven repair: re-search the holes the score says exist
            holes = labelfree.hole_intervals(match_id)
            spans = [(int(r.start), int(r.end)) for r in seg.itertuples()]
            base = int(seg["rally_key"].max()) if len(seg) else 0
            resc = segment.rescue_windows(match_id, holes, exclude=spans)
            for k, r in enumerate(resc, 1):
                wins.append((0, base + k, int(r["start"]) - 8, int(r["last_hit"]) + 8))
            if resc:
                print(f"[pipeline] rescued {len(resc)} rally windows "
                      f"from {len(holes)} score-certified holes")
        return wins
    sdf = insights.stroke_df(match_id)
    off = hits.shuttle_offset(match_id)
    out = []
    for (sn, rid), g in sdf.groupby(["set_no", "rally_id"]):
        lab_f = g["frame_num"].astype(int) + off
        out.append((int(sn), int(rid), int(lab_f.min() - 20), int(lab_f.max() + 20)))
    return out


def build_strokes(match_id: str, label_free: bool = False,
                  rescue: bool = True) -> pd.DataFrame:
    """One row per DETECTED stroke, with court coords + geometry features."""
    H = np.array(config.get_match(match_id)["homography"], np.float32).reshape(3, 3)
    con = db.connect(read_only=True)

    rows = []
    for sn, rid, f0, f1 in rally_windows(match_id, label_free, rescue=rescue):
        dh = hits.detect_hits(match_id, f0, f1)
        hits.attribute_hits(match_id, dh)
        dh = [h for h in dh if h.get("player") in ("near", "far")]
        if not dh:
            continue

        # Landing of stroke i ≈ where the NEXT hitter stands at contact i+1. Player
        # feet are ON the floor plane (homography-valid, tracked to ~0.57 m); the
        # shuttle's image position at contact is MID-AIR and projects metres deep.
        # The final stroke uses the real floor landing from the trajectory.
        land_xy = [_track_pos(con, match_id, dh[i + 1]["frame"], dh[i + 1]["player"])
                   for i in range(len(dh) - 1)]
        fin = hits.find_landing(match_id, dh[-1]["frame"])
        land_xy.append((fin["court_x"], fin["court_y"]) if fin else (None, None))

        for i, h in enumerate(dh):
            hitter = h["player"]
            recv = "far" if hitter == "near" else "near"
            hx, hy, h_img_y = _track_pos(con, match_id, h["frame"], hitter, img=True)
            rx, ry = _track_pos(con, match_id, h["frame"], recv)
            lx, ly = land_xy[i]
            rows.append(dict(
                match_id=match_id, set_no=sn, rally_id=rid,
                ball_round=i + 1, frame_num=h["frame"], hitter=hitter, receiver=recv,
                hitter_x=hx, hitter_y=hy, receiver_x=rx, receiver_y=ry,
                hit_img_x=h["x"], hit_img_y=h["y"], landing_x=lx, landing_y=ly,
                contact_rel_px=(h["y"] - h_img_y) if h_img_y is not None else np.nan,
                hit_score=h["score"], is_serve=bool(h.get("serve")),
                dt_prev=h["frame"] - dh[i - 1]["frame"] if i else np.nan,
                dt_next=dh[i + 1]["frame"] - h["frame"] if i + 1 < len(dh) else np.nan,
            ))
    con.close()
    df = pd.DataFrame(rows)

    # normalized geometry features (hitter at the bottom), mirroring shotclass
    flip = (df["hitter"] == "far").to_numpy()
    for src_x, src_y, nx, ny in [("hitter_x", "hitter_y", "hitter_nx", "hitter_ny"),
                                 ("receiver_x", "receiver_y", "recv_nx", "recv_ny"),
                                 ("landing_x", "landing_y", "land_nx", "land_ny")]:
        df[nx] = np.where(flip, W - df[src_x], df[src_x])
        df[ny] = np.where(flip, L - df[src_y], df[src_y])
    df["depth_delta"] = df["land_ny"] - df["hitter_ny"]
    df["lat_delta"] = (df["land_nx"] - df["hitter_nx"]).abs()
    dist = np.hypot(df["land_nx"] - df["hitter_nx"], df["land_ny"] - df["hitter_ny"])
    df["speed_proxy"] = dist / df["dt_next"]
    df["opp_depth_delta"] = df["land_ny"] - df["recv_ny"]

    # Plausibility gates: a MISSED next hit poisons landing/dt (the landing then
    # points at the hit-after, on the wrong side). NaN degrades gracefully in the
    # NaN-native classifier; garbage values do not.
    land_cols = ["landing_x", "landing_y", "land_nx", "land_ny",
                 "depth_delta", "lat_delta", "speed_proxy", "opp_depth_delta"]
    bad = (df["dt_next"] > 60) | (df["land_ny"] < 5.5)   # >2 s flight / didn't cross
    df.loc[bad, land_cols] = np.nan
    df.loc[df["dt_next"] > 60, "dt_next"] = np.nan
    df.loc[df["dt_prev"] > 60, "dt_prev"] = np.nan
    return df


def _stack_cache_path(match_id: str) -> Path:
    """Invalidate deploy-style features when their code, calibration or model changes."""
    digest = hashlib.sha256(json.dumps(config.get_match(match_id), sort_keys=True, default=str).encode())
    for name in ("pipeline", "hits", "shotclass", "contact", "bst_eval", "insights", "court",
                 "shuttleset"):
        digest.update(Path(__file__).with_name(f"{name}.py").read_bytes())
    weights = config.REPO_ROOT / "third_party/BST/bst_weights/bst_0_JnB_bone_merged.pt"
    if weights.exists():
        stat = weights.stat()
        digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    return config.REPO_ROOT / "data/cache" / f"stack_train_{match_id}_{digest.hexdigest()[:16]}.parquet"


def stack_training_frame(match_id: str) -> pd.DataFrame:
    """Deploy-style stack training rows for a LABELED match (cached in data/cache).

    The stacked classifier must train on features computed EXACTLY the way
    inference computes them — at DETECTED hits, with detection noise and NaN
    landings — not on labeled-frame features. (Measured: a labeled-frame-trained
    stack scored 85.7% on labeled frames but only 67% deployed on detected hits,
    UNDER the 72.5% BST-argmax it replaced. Domain gap, not model quality.)
    Rows: build_strokes at the labeled rally windows + BST probs + contact height
    at those detected frames, labeled by the ±6-frame-matched human stroke."""
    cache = _stack_cache_path(match_id)
    if cache.exists():
        return pd.read_parquet(cache)
    from . import bst_eval, contact
    df = build_strokes(match_id, label_free=False)
    feats = bst_eval.canonical_prob_frame(
        bst_eval.probs_centers(match_id, df["frame_num"].tolist()))
    prob_cols = [c for c in feats.columns if c.startswith("p_") or c == "bst_conf"]
    for c in prob_cols:
        df[c] = feats[c].to_numpy()
    df["est_h"] = contact.estimate_df(
        match_id, df.rename(columns={"hit_img_y": "hit_y"}))

    sdf = insights.stroke_df(match_id)
    off = hits.shuttle_offset(match_id)
    lab_shot: dict = {}
    for (sn, rid), g in sdf.groupby(["set_no", "rally_id"]):
        ours = df[(df["set_no"] == sn) & (df["rally_id"] == rid)]
        used: set = set()
        for _, lab in g.iterrows():
            lf = int(lab["frame_num"]) + off
            cands = [(abs(int(f) - lf), i) for i, f in
                     zip(ours.index, ours["frame_num"])
                     if i not in used and abs(int(f) - lf) <= 6]
            if cands and lab["shot"] in shotclass.CLASSES:
                _, i = min(cands)
                used.add(i)
                lab_shot[i] = lab["shot"]
    df["shot"] = pd.Series(lab_shot)
    out = df.loc[df["shot"].notna(),
                 shotclass.CV_FEATURES + ["est_h"] + prob_cols + ["shot"]]
    cache.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(cache)
    return out


def classify(df: pd.DataFrame, train_match: str, use_bst: bool = True) -> pd.DataFrame:
    """Predict shot_type for pipeline strokes.

    Primary: a STACKED classifier — geometry features + estimated contact height
    + the pretrained BST-0's canonical class probabilities — trained on every
    OTHER labeled match (leave-this-match-out; measured mean held-out 85.7% vs
    76.8% BST-argmax and 80.9% geometry-only). BST's side prediction (98%) still
    overrides wrist attribution: hitter/receiver + positions swap on disagreement.
    Fallbacks: BST argmax when the stack can't train; the geometry classifier
    trained on `train_match` when the BST weights/deps are missing entirely.
    """
    from . import contact
    match_id = df["match_id"].iloc[0]
    tr = shotclass.build_features(train_match, feet_landing=True)
    clf = shotclass._model().fit(tr[shotclass.CV_FEATURES], tr["shot"])
    X = df[shotclass.CV_FEATURES]
    df = df.copy()
    df["shot_type"] = clf.predict(X)
    df["shot_type_conf"] = clf.predict_proba(X).max(axis=1)
    df["classifier"] = "geometry"

    if not use_bst:
        return df
    try:
        from . import bst_eval
        if not bst_eval.WEIGHTS.exists():
            raise FileNotFoundError(bst_eval.WEIGHTS)
        feats = bst_eval.canonical_prob_frame(
            bst_eval.probs_centers(match_id, df["frame_num"].tolist()))
    except Exception as e:                                  # missing weights/deps
        print(f"[pipeline] BST unavailable ({e}); geometry only")
        return df

    swap = {"hitter": "receiver", "receiver": "hitter",
            "hitter_x": "receiver_x", "receiver_x": "hitter_x",
            "hitter_y": "receiver_y", "receiver_y": "hitter_y"}
    for i, side in zip(df.index, feats["bst_side"]):
        if side is not None and side != df.at[i, "hitter"]:
            df.loc[i, list(swap)] = df.loc[i, list(swap.values())].to_numpy()

    try:
        con = db.connect(read_only=True)
        labeled = [r[0] for r in con.execute(
            "SELECT DISTINCT match_id FROM strokes WHERE source='shuttleset'"
            " AND match_id != ?", [match_id]).fetchall()]
        con.close()
        if not labeled:
            raise RuntimeError("no other labeled matches to train the stack on")
        trs = pd.concat([stack_training_frame(m) for m in labeled],
                        ignore_index=True)
        prob_cols = [c for c in feats.columns
                     if c.startswith("p_") or c == "bst_conf"]
        cols = shotclass.CV_FEATURES + ["est_h"] + prob_cols
        sclf = shotclass._model().fit(trs[cols], trs["shot"])

        df["est_h"] = contact.estimate_df(
            match_id, df.rename(columns={"hit_img_y": "hit_y"}))
        for c in prob_cols:
            df[c] = feats[c].to_numpy()
        df["shot_type"] = sclf.predict(df[cols])
        df["shot_type_conf"] = sclf.predict_proba(df[cols]).max(axis=1)
        df["classifier"] = "stack"
        df = df.drop(columns=prob_cols)
    except Exception as e:
        print(f"[pipeline] stack unavailable ({e}); BST argmax over geometry")
        for i, (shot, conf) in zip(df.index, zip(feats["bst_shot"], feats["bst_conf"])):
            if shot is not None:
                df.loc[i, ["shot_type", "shot_type_conf", "classifier"]] = \
                    (shot, conf, "bst")
    return df


def write_strokes(match_id: str, df: pd.DataFrame) -> int:
    """Persist as source='pipeline' rows (idempotent per match)."""
    with db.transaction() as con:
        con.execute("DELETE FROM strokes WHERE match_id=? AND source='pipeline'",
                    [match_id])
        base = con.execute("SELECT COALESCE(MAX(stroke_id), 0) + 1 FROM strokes"
                           ).fetchone()[0]
        recs = [(int(base + i), match_id, int(r.set_no), int(r.rally_id),
                 int(r.ball_round), int(r.frame_num), r.hitter, r.receiver,
                 r.shot_type, "court_m",
                 r.hitter_x, r.hitter_y, r.receiver_x, r.receiver_y,
                 float(r.hit_img_x), float(r.hit_img_y),
                 r.landing_x, r.landing_y,
                 float(r.shot_type_conf), "pipeline")
                for i, r in enumerate(df.itertuples())]
        if recs:
            con.executemany(
                "INSERT INTO strokes (stroke_id, match_id, set_no, rally_id, ball_round,"
                " frame_num, hitter, receiver, shot_type, coord_space,"
                " hitter_x, hitter_y, receiver_x, receiver_y, hit_x, hit_y,"
                " landing_x, landing_y, shot_type_conf, source)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", recs)
    from . import contact
    contact.backfill(match_id)      # fills contact_height_m from tracks + shuttle
    return len(df)


def evaluate(match_id: str, train_match: str, verbose: bool = True,
             use_bst: bool = True, label_free: bool = False,
             rescue: bool = True) -> dict:
    """End-to-end agreement of pipeline strokes vs ShuttleSet labels.
    With label_free=True the rally keys don't correspond to labels, so strokes
    are matched GLOBALLY by frame instead of within each labeled rally."""
    df = classify(build_strokes(match_id, label_free=label_free, rescue=rescue),
                  train_match, use_bst=use_bst)
    sdf = insights.stroke_df(match_id)
    if sdf.empty:               # an unlabeled match has nothing to be scored against
        if verbose:
            print(f"pipeline strokes: {len(df)} (no labels, so no agreement scores)")
        return dict(n_label=0, n_pipeline=len(df), n_matched=0, coverage=None, hitter_acc=None,
                    shot_acc_matched=None, end_to_end_shot=None, df=df)
    smap = insights.rally_side_map(sdf)

    off = hits.shuttle_offset(match_id)
    n_match = hit_ok = shot_ok = shot_n = 0
    global_used = np.zeros(len(df), bool)
    for (sn, rid), g in sdf.groupby(["set_no", "rally_id"]):
        if label_free:
            ours, used = df, global_used  # one-to-one across the whole match
        else:
            ours = df[(df["set_no"] == sn) & (df["rally_id"] == rid)]
            used = np.zeros(len(ours), bool)
        of = ours["frame_num"].to_numpy()
        for _, lab in g.iterrows():
            lf = int(lab["frame_num"]) + off
            cands = [(abs(int(of[j]) - lf), j) for j in range(len(ours))
                     if not used[j] and abs(int(of[j]) - lf) <= 6]
            if not cands:
                continue
            _, j = min(cands)
            used[j] = True
            n_match += 1
            mine = ours.iloc[j]
            if smap.get((int(sn), int(rid)), {}).get(lab["hitter"]) == mine["hitter"]:
                hit_ok += 1
            if lab["shot"] in shotclass.CLASSES:
                shot_n += 1
                shot_ok += int(mine["shot_type"] == lab["shot"])

    out = dict(
        n_label=len(sdf), n_pipeline=len(df), n_matched=n_match,
        coverage=round(n_match / len(sdf), 4),
        hitter_acc=round(hit_ok / n_match, 4) if n_match else None,
        shot_acc_matched=round(shot_ok / shot_n, 4) if shot_n else None,
        end_to_end_shot=round(shot_ok / len(sdf), 4),
        df=df,
    )
    if verbose:
        print(f"pipeline strokes: {len(df)} (labels: {len(sdf)})")
        print(f"matched within ±6: {n_match} ({out['coverage']:.1%} of labels)")
        print(f"hitter agreement on matched: {out['hitter_acc']:.1%}")
        print(f"shot type on matched: {out['shot_acc_matched']:.1%}"
              f"  → end-to-end (× coverage): {out['end_to_end_shot']:.1%}")
    return out


OTHER = {"india_open_2022_final": "denmark_open_2022_sf",
         "denmark_open_2022_sf": "india_open_2022_final"}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Label-free pipeline strokes + evaluation")
    ap.add_argument("match_id")
    ap.add_argument("--train-match", default=None,
                    help="match whose LABELS train the shot classifier "
                         "(default: the other wired match)")
    ap.add_argument("--write", action="store_true", help="persist to the strokes table")
    ap.add_argument("--no-bst", action="store_true", help="geometry classifier only")
    ap.add_argument("--label-free", action="store_true",
                    help="rally windows from segment.py instead of ShuttleSet")
    ap.add_argument("--no-rescue", action="store_true",
                    help="skip the score-driven hole rescue (clean baseline pass)")
    args = ap.parse_args()
    train = args.train_match or OTHER.get(args.match_id, args.match_id)
    res = evaluate(args.match_id, train, use_bst=not args.no_bst,
                   label_free=args.label_free, rescue=not args.no_rescue)
    if args.write:
        n = write_strokes(args.match_id, res["df"])
        print(f"wrote {n} source='pipeline' rows")
