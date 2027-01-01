# HANDOFF — Badminton CV Match Tracker & Analytics

Read this first. It's the single entry point for picking up this project. Deeper detail
lives in `docs/` and the inline docstrings; this file is the map + the hard-won gotchas.

## 2026-12-31 status on `main` (hardened & audited)

- **Branch cleanup & overnight landing:** Fast-forwarded `main` through calibration PR #2
  (`a7c0adc`), pruned merged local branches and the stale Aug 2026 stash, removed obsolete
  untracked artifacts, gitignored `logs/` and `data/models/bst_ft/*.npz`, applied both
  staged patches (`review-ai-only.patch` and `scoreboard-consensus.patch`), and committed
  the overnight Malaysia pilot (`ss22_022`, 72.7% = 388/534) + `/validation/` explorer.
- **Label-free OCR & game-break fixes (`src/badminton/labelfree.py`):**
  1. Sanitized `winner` values (stopped `float("nan") != None` from fabricating `"B"` wins)
     and switched snapshots to atomic `allow_nan=False` JSON writes.
  2. Applied `score_seq.repair()` before rally assignment and in `hole_intervals()` so 0/8
     OCR spikes (e.g. Denmark G2 `8-3`) never bind to rallies or trigger bogus rescues.
  3. Replaced backward set fill with `_fill_unassigned_sets()`, splitting set transitions at
     the largest inter-rally gap (game break). Keeps set-point rallies in their own game
     (`ss22_022` `rally_key=25`, `all_england_2022_sf` `rally_key=29` & `63`).
  4. Fixed game-closing winner tie-break so `da == db` closes in favor of the game winner.
  5. Reverted `confirm_winner` fills on zero-delta duplicate collisions (`da == 0, db == 0`).
  - **Audit impact (`scripts/audit_rallies.py`):** all 5 matches keep exact decoded finals
    (11/11 games). Exact post-rally scores improved across the board: `all_england_2022_sf`
    G1 26/29→28/29 (+1 winner) & G2 29/33→30/33, `denmark_open_2022_sf` G2 29/36→30/36
    (no bogus `8-3`; one `NaN` guess honestly became `null`), `ss22_022` G1 22/24→23/24 &
    G2 explicit winners 20/25→21/25 (21/21 comparable).
- **Pipeline efficiency & hardening:**
  - `shuttle.py`: `track_window` skips only *complete* chunks (re-runs partial ones) and
    defaults to subprocess-per-chunk isolation on MPS (`--isolate` / `--in-process`).
  - `analytics.py`, `labelfree.py`, `tactics.py`: vectorized `_smooth()` via
    `sliding_window_view`, added bulk `player_series_for_windows()` (1 query vs ~100),
    batched `image_to_court`, and reused precomputed `pressure_strokes`.
  - `export_web.py`: parameterized `IN (SELECT unnest(?))`, reused `pressure`, bulk-fetched
    replay tracks/shuttle in 2 queries, and pruned stale `s*r*.json` replay files.
  - `scoreboard.py`: integrated fragmented-strip consensus fallback + `_prepare_templates()`.
  - `web/`: shared `lib/server-index.ts`, updated stale scope copy on `/matches` and `/how`
    (live match counts, `~916k` track rows, seven views), wired new Python/JS tests into CI.
- **Next:** Ready to run the next held-out benchmark match (`ss22_011`, All England men's
  final) via `docs/BENCHMARK.md` using the hardened `shuttle.py` and `scoreboard.py`.

## 2026-12-30 singles benchmark

- **Goal** Evaluate 22 new singles broadcasts separately from the four reference matches.
  The overnight Malaysia pilot finished on this Mac at 08:02 PST. The watcher reported
  complete and exited. Scheduled check-ins stopped. No second match was launched.
  All overnight changes are local. Calibration commit `a7c0adc` remains on
  [PR #2](https://github.com/jayclim/BadmintonAI/pull/2). Leave it unmerged. Do not
  rerun the calibration refresh, tracking, or the pilot launcher.
- **Results** The reference score remains 2,803/3,907 (71.7%). Malaysia is the first of
  22 new matches scored. Correct type on 388/534 strokes (72.7%), 75 wrong types,
  71 misses. The two games scored 200/256 and 188/278. There were 678 predictions,
  of which 463 matched labels. Both games independently aligned at -3 frames. This
  was set via `config.update_match` after rescore. Only the four reference matches
  have ShuttleSet rows in DuckDB. No classifier fallback warnings across all attempts.
- **Coverage** Both trackers covered 93,450 frames. The read-only audit checked
  24 player chunks (88,173 track rows), 63 shuttle chunks and both game finals
  (21-4 and 21-7). The pipeline detected 51 rally windows for 53 points. The CSVs
  contain 50 annotated rallies and 49 explicit winners. Time matching found 47
  overlapping windows, 44 exact post-rally scores and 43 correct explicit winners.
  Use [the benchmark protocol](docs/BENCHMARK.md) for definitions and commands.
- **Artifacts** See `data/cache/benchmark/report.md`, `report.json`, `label-audit.json`,
  `ss22_022_alignment.json` and `ss22_022_rallies.json`. The 53 evaluation CSVs live
  under the revision in that cache (20,127 rows, 322 unmapped). Keep them out of
  DuckDB and training. The static site reads `web/public/data/benchmark.json` for
  aggregate pilot results and remains AI-only for Malaysia. All 51 clips passed
  frame-count checks. All 678 contacts were present in the matching replays.
- **Operational notes** The video-only `data/raw/ss22_022.mp4` is 1280 by 720 at 30 fps.
  The project downloader returned 403. A temporary yt-dlp 2026.12.12 installation
  with Node worked. The automatic fit found 12 segments, 96% support and a 0.18 px
  median residual. Two overlays are under `data/cache/benchmark/ss22_022_{15931,44936}.jpg`.
  The Mac ran MPS from 01:07 to 08:02. Check `data/logs/ss22_022/{run.log,run.json,health.json}`.
  The score graphic locator and process isolation are local adaptations, so the stock
  one-command runner has not yet passed this broadcast unassisted. CUDA remains untested.
  - The deliberate 05:19 interrupt after shuttle chunk 15 released memory as swap
    reached 45 GiB. Free disk recovered from 9.6 to 36 GiB. The gitignored local
    `shuttle_chunks.py` verified and skipped the first 22,500 frames. It launched
    fresh TrackNet processes for each remaining 1,500-frame chunk, with unchanged
    inference settings. The player wrapper stored `singles_pose_checkpoints` atomically
    with detections so zero-row windows could be resumed safely.
  - At 07:54 the standard OCR locator failed. The local `scorebox_stage.py` and
    `box_probe.py` found a consistent box in 65/120 samples. Existing templates read
    52 of these. The job resumed at scores with no re-tracking. A separate proposed
    `data/cache/benchmark/scoreboard-consensus.patch` preserved all four reference
    boxes at 40 samples, found Malaysia at 40 and 120, and rejected unreadable input.
- **Dashboard** The home chart and singles Validation view link to `/validation/`.
  Match, shot, prediction, missed contact and example survive reload and Back.
  The mobile view selector and source controls stay visible, and the video respects
  reduced motion. All 14 Python suites and the 78-page build passed. Four browser
  suites passed, plus all seven Malaysia views at phone and desktop widths in both
  themes. Seven of eight web unit suites pass on the five-match index.
- **Next** The original `web/tests/review.cjs` assumes every index entry has labels.
  With approval, apply `data/cache/benchmark/review-ai-only.patch` and rerun
  `node web/tests/review.cjs`. A temporary copy passed on all 678 Malaysia contacts
  and all original comparisons. Both proposed patches pass `git apply --check`
  and remain unapplied pending confirmation. Also confirm updates to stale scope
  copy on How it works, the match picker and Review. The next technical priority
  is separating OCR assignment errors from missed video windows at the game break.
  No new match, commit, push or merge was authorized for this overnight work.

> **Picking up work in progress?** See [`docs/NEXT_SESSION.md`](docs/NEXT_SESSION.md) —
> the score decoder, the doubles identity fixes and CI are shipped on
> `claude/badminton-analytics-improvements-svr9p2`, and it lists what still has to be run
> on a machine that has the DuckDB (the web bundles are a `export_web` behind the fix).

**2026-12-25 court calibration:** `auto_calibrate.py` finds the court from its painted lines.
It showed that the stored corners for India (singles sideline) and AE WS final (net tape) are
WRONG; see [`docs/CALIBRATION.md`](docs/CALIBRATION.md). **Applied 2026-12-27** with
`scripts/apply_calibration.py --write` (backup: `data/db/backup-20261227-134113/`, with
`result.json`): pooled end to end 70.4% → 71.7%, all set finals unchanged. Never edit a tracked match's homography in
`matches.yaml` directly; use `reproject.py`. `add_match.py` runs the whole chain; `device.py`
picks cuda/mps/cpu. Unlabeled matches previously failed on the first `tracks` insert (no
`matches` row) and in `pipeline.evaluate` (divide by zero); both fixed.

**2026-09-07 local improvements (uncommitted):** See
[`docs/ACCURACY_IMPROVEMENTS.md`](docs/ACCURACY_IMPROVEMENTS.md) and
[`docs/RELIABILITY_IMPROVEMENTS.md`](docs/RELIABILITY_IMPROVEMENTS.md).
Deciding-set evaluation now uses per-rally sides; SF's old 77.8% hitter score was
a measurement bug (96.1% with unchanged predictions). Wrist recovery and refreshed
leave-one-match-out stacks improve pooled shot recovery 69.82% → 70.36%; all final
scores remain exact. Database replacements are atomic, sparse validation preserves
continuous tracks, and doubles roles run ~117× faster with exact output parity.
Doubles web scores are refreshed to 17–21 / 21–16 / 27–25. Film room URLs now carry
filters/selections with history and retryable replay loading; Validation exposes
missing/extra rallies and joint hitter-plus-shot accuracy. Node 22 is pinned in
`web/.nvmrc`; Python safety/accuracy tests and web checks are included in CI.
Stack caches now fingerprint source/config/weight metadata (old files remain);
track/label data corrections still require explicit cache removal. To refresh
annotated clips after inference changes, use `scripts/render_web_clips.py --force`.

**2026-09-07 coaching features (uncommitted):** Singles Film adds consecutive-shot
search anywhere in a rally (`sequence`, `starter`, `contact`, `through` URL parameters),
contact seeking, playback rates and exchange loops. `RallyInspector` owns the native
video clock; `Replay2D` optionally consumes it. Clip filenames supply the padded frame
origin. Raw YouTube keeps separate court controls. `/players/` pools exact player
identities across singles matches, with weighted counts, source isolation, missing-data
coverage and evidence links. Pure feature checks live in `web/tests/`; see
[`web/README.md`](web/README.md) for browser checks and URL details.

**2026-09-07 accuracy review (uncommitted):** Singles `/review/` reuses synchronized
playback and adds an uncertainty/disagreement queue, browser-local corrections,
validated import/export, cross-tab locks, and recoverable drafts. Review JSON retains
original predictions and roster identities; no DB or model writes. Labels now export
`meta.contactFrameOffset` because their Stroke.f is player-track time (+6), while
contact comparison needs per-match shuttle timing (−1/−3). Review aligns with that
explicit correction; older exports without it cannot produce reference comparisons.
`python -m badminton.review_eval` compares candidate exports against explicitly
held-out reviewed samples and rejects declared training overlap. See `web/README.md`
for commands and the sample/coverage limitations. Review, storage, evaluator and
browser regressions are under `web/tests/` and `tests/test_review_eval.py`.

---

## 1. What this is
An end-to-end system that turns badminton video into structured tactical data and a
coaching dashboard. It detects players (pose), maps them to real court metres via a
homography, validates that tracking against human-labeled ground truth (ShuttleSet), and
surfaces movement + tactics + pressure analytics, plus rally video clips (raw & annotated).

**Direction (locked):** controlled-capture eventually (any decent camera) · analytics
dashboard first → tactical commentary later · singles first → doubles later.

## 2. Current status (as of 2026-08-30)

- **PHASE-2 ACCURACY STEP-CHANGE SHIPPED (2026-08-30 pm): stacked shot classifier +
  wrist-fused hit detection; BST fine-tune validated (not deployed).** End-to-end shot
  accuracy: **india 61.1→66.6, denmark 65.8→75.4, ae_sf 64.1→69.6, ws_final 67.8→69.8**
  (coverage 85–89%, all snapshots/exports/web rebuilt, showcase.json refreshed, tests
  19/19 + 48/48).
  - **Wrist-fused hits (`hits._wrist_hits`, 4th pass in detect_hits):** 86–89% of missed
    hits were far-side (soft kinks: drop/net/block) or serves, and 79–87% of them show a
    wrist-speed peak. A ≥`WRIST_PK` px/f wrist peak with the raw shuttle track within
    `WRIST_SH_PX` is a contact. Recall india 86.7→89.9, denmark 81.7→87.5 (F1 88.5/87.2);
    attribution + segmentation F1 unchanged. NOTE: doubles segmentation shares
    detect_hits — its rally windows may shift on the next doubles refresh.
  - **Stacked classifier (`pipeline.classify` + `pipeline.stack_training_frame`):**
    HistGB over geometry features + estimated contact height + PRETRAINED BST-0 canonical
    class probs, trained leave-this-match-out. **THE LESSON THAT COST A DAY-PART: train
    on DEPLOY-STYLE features** — at detected hits with detection noise — not on
    labeled-frame features (labeled-frame training scored 85.7% on labeled frames yet
    67% deployed, UNDER the 72.5% BST argmax it replaced). Deploy-style training rows are
    cached at `data/cache/stack_train_<match>.parquet` — **DELETE those caches whenever
    detect_hits/thresholds/features change**, they bake the old behavior in.
  - **BST fine-tune (validated upgrade, parked):** fresh 20-class head (2 sides × 10 EN)
    on the pretrained backbone, trained on OUR CV inputs. Held-out per fold: india 85.6 /
    denmark 89.2 / ae 80.1 / ws 78.4 (mean 83.3 vs 76.8 pretrained argmax) — but feeding
    FT probs into the stack adds only +0.4 over pretrained probs, so the stack ships with
    pretrained. Weights + fold probs + scripts + README: `data/models/bst_ft/`.
  - **Doubles re-track relaunched** (`caffeinate -i scripts/run_doubles_track.sh`) with
    the slot-identity fixes — resumable 20k chunks; after it lands, verify teleport
    counts in showcase and run `scripts/refresh_doubles.sh wtf_2024_md_sf`.
  - Known remaining: ae_sf hitter/side accuracy 77.8% (tight camera framing — BST side
    fails there; NEXT_SESSION §5.5), ae_sf sets 2–3 still carry 3 spurious segments.

- **PHASE-1 QUICK WINS SHIPPED (2026-08-30): score-driven segmentation rescue, serve-parity
  winner fusion, CV contact height, pose lateness.** Four coupled upgrades, all validated:
  - **Contact height (`contact.py`, NEW):** metric shuttle height at every pipeline contact
    with NO 3D — the hitter is the ruler (`(ground_py − shuttle_py) × 1.78 m /
    standing_bbox_px(depth)`, standing = 80th-pct bbox height binned by bbox-bottom y).
    **81.9% agreement with ShuttleSet's binary hit_height @ 1.55 m** (per match 79/81/82/87),
    by-shot medians perfectly ordered (lob 0.71 → net 0.96 → drive 1.46 → drop 1.94 → clear
    1.98 → smash 2.18 m). Backfilled into `strokes.contact_height_m` (pipeline rows, singles);
    `labelfree.stroke_df` now emits real `hit_height` bands + real `low_contact` in pressure.
    DON'T relearn: ShuttleSet `hit_x/hit_y` is a floor-plane click (≈ prev landing) with NO
    height signal; window-max shuttle sampling grabs the incoming arc's apex (67%).
  - **Serve-parity fusion (`score_seq.confirm_winner` + labelfree fill pass):** an OCR-less
    rally's winner is filled when TWO independent geometric signals agree — who serves next
    (rule 11.2) and which court they serve from (rule 9.1 parity, 96.3%). Guards: a fill may
    never exceed the decoded set final, and a negative delta at the next real reading reverts
    the whole span (an unguarded fill shipped india set 2 as 21-18 — caught by validate).
    Winners assigned: india 83/84, ae_sf 103/105; score-aligned winner agreement 94–97%.
  - **Score-driven segmentation rescue (`labelfree.hole_intervals` +
    `segment.rescue_windows`, wired into `pipeline --label-free`):** an orphan OCR event (no
    rally to bind to) certifies a missed rally in a known window; re-search it with relaxed
    gates, BUDGETED by each set's `rallies_missing` deficit (un-budgeted rescue invented 5
    spurious denmark rallies from binding-greed orphans — the budget is load-bearing).
    Workflow per match: `pipeline --label-free --no-rescue --write` → `labelfree --build`
    (clean deficit) → `pipeline --label-free --write` → `labelfree --build`. **Deficit went
    16 missing rallies → 2** (denmark {0,0}, ws_final 10→{1,0} with 9 rescued, ae_sf set 1
    5→1). Remaining: ae_sf sets 2-3 carry 3 pre-existing SPURIOUS segments (negative
    missing) — a drop pass is future work.
  - **Lateness (`insights.lateness_stats`) + contact bands (`insights.contact_stats`):**
    arrival margin = when the hitter settled within 0.75 m of the contact (track's own
    endpoint — measuring vs the labeled position injects its ~0.5 m error and goes negative).
    Finding: these players' error-enders carry LARGER margins than winners (0.9 vs 0.3 s
    ai-india) — errors are mostly comfortable misses, consistent with the forced/unforced
    split. Both stats export per source (labels = human bands, ai = CV) into two new
    Patterns cards ("Contact height", "Late to the shot"); headless-verified on both toggles.
  - Tests **19/19** (`test_score_seq`, +confirm_winner) + **48/48** doubles; snapshots
    regenerated (all set finals still exact 4/4); `export_web --skip-slow` + `next build` run.

- **SCORELINES FIXED — RULE-CONSTRAINED SCORE DECODING (2026-08-13, `score_seq.py`).**
  Every AI scoreline on the dashboard was wrong. The score was being read per rally and
  used as-is, which throws away the fact that a badminton score is a *rule-constrained
  monotone path* (+1 to exactly one side per rally; 21, win by 2, cap 30). Three failure
  modes followed: (a) the broadcast cuts to the crowd on set point so the winning reading
  is never sampled — a 21-17 set displayed as **19-17**; (b) a reading lost behind a replay
  made every later rally in the set carry the PREVIOUS rally's score; (c) the template
  matcher's 0/8 confusion spiked a single sample. **Measured: 0 of 4 labeled matches had
  every set final right; now 4/4 exact.** New pure, shared, discipline-agnostic decoder
  `score_seq.py` (`repair` → `expand` → `complete`): drops self-contradicting samples,
  splits a multi-point jump back into the one-point rallies it actually was, and closes a
  cut-away game out on the rules (capped at 3 fabricated points so a truncated scan is left
  alone). Wired into `labelfree.build` (the last detected rally of each game now carries
  that game's true final; snapshot gained `set_finals` + `rallies_missing`) and into
  `doubles.points.clean_set_scores`. **Doubles was worse:** the old cleaner accepted ANY
  forward move and credited the whole jump to one team — it lost **46 of 127 points** and
  left **24 illegal transitions** in the score worm; the decoder reproduces
  **17-21 / 21-16 / 27-25 exactly, 0 illegal transitions**. Also new: `serve_court_parity`
  — the server's service court is fixed by their own score parity and the receiver stands
  diagonally opposite, so the serve stance is a **free, OCR-independent parity bit on the
  server's score** (comparing server-vs-RECEIVER, not server-vs-centre-line: 96.3% across
  the four labeled matches vs 74–94% for the centre-line test, which loses to homography
  error because servers hug the line). Not yet fused into the decoder — that is the next
  step. Tests: `tests/test_score_seq.py` **16/16** (runs anywhere — both the OCR snapshots
  and the ShuttleSet labels are checked in, so no video/DB/weights needed), doubles
  **42/42**. NOTE: `data/labelfree/*.json` and `web/public/data/**` in git are still the
  OLD values — re-run `labelfree --build` + `export_web` on the machine with the DuckDB.
  **Known remaining:** per-rally score attribution is ~93% and is bounded by SEGMENTATION
  RECALL, not by the decoder — `rallies_missing` now reports the gap per set (india 0/0,
  denmark 0/1, all_england_sf 5/-1/-2, ws_final 7/3; negative = spurious windows).

- **DOUBLES — DEAD-TIME SEGMENTATION FIX + FULL SHUTTLE OVERLAY (2026-07-01).** The scoreboard
  gate couldn't catch between-point dead time (wide shot, all 4 on court, graphic still up), so
  short fragments counted as rallies. `segment.rally_windows` now also MERGES windows <5 s apart
  (fragments reunite with their parent rally; dropout-split rallies are repaired — measured
  bimodal: fragments <3 s from a neighbour, real consecutive points ≥5.2 s) and CONTACT-TRIMS
  each window to its shuttle-contact span with dead-shuttle restart truncation (>2.5 s pause) —
  the same refinement path singles took. 163 candidates → **101 rallies** (29/29/43). Slow OCR
  layers (gate + per-rally scores) are disk-cached per window in `data/cache/` (gitignored),
  saved as they go, with live progress counters — interrupted runs resume. `doubles/render.py`
  now draws the shuttle trail + contact ring + shot call per CV hit (full singles-style overlay);
  clips re-rendered (stale ones auto-deleted). **`scripts/refresh_doubles.sh <id>`** = the whole
  resumable refresh chain. NOTE: never attribute the server from the first detected stroke — the
  contact detector misses far-side serves (window-edge extremum); `shots.rally_server` derives it
  from the score (winner serves next). Tests 39/39.

- **DOUBLES — STROKE LAYER ON THE WEB (2026-07-01, commit c7b0153).** `shots.py` grew
  `player_mix` (keyed (set,team,idx) like movement), score-derived `rally_server`/`serve_receive`
  and `finishers`; exporter emits them in `doubles.json` `shots` + per-rally stroke sequences in
  dreplay; web gained serve/receive + finishing-shots panels (Points), TOP SHOTS chips per player
  (Court), shot-sequence card + contact ticks (Film); commentary prompt un-gagged and its dossier
  now carries the shot tables.

- **DOUBLES — SCOREBOARD-GATED RALLY SEGMENTATION (2026-06-18).** Fixed false rallies: the
  tracks-only `doubles/segment.py` was tagging intro/crowd/warm-up footage AND mid-match
  replays/celebrations as rallies (no court-line detector exists — every detection is projected
  through one hand-calibrated homography regardless of camera), inflating to 163 windows incl.
  pre-match B-roll. `rally_windows` now GATES on scoreboard presence (keep a window only if the
  live BWF score overlay reads in ≥1 of 6 sampled frames; measured cleanly bimodal — 43 B-roll
  windows read 0, every real rally reads a plausible live score) → **120 live rallies**. Kept
  windows keep identical frame bounds, so the 120 surviving clips were reused as-is (43 orphan
  B-roll clips deleted, dreplay regenerated, doubles.json re-exported). OCR cached per
  (match,params); degrades to ungated if the score box can't be calibrated. Tests 35/35.

- **DOUBLES — ANNOTATED VIDEO + POINTS TAB + PER-PLAYER COURT (2026-06-18).** The doubles
  surface now matches the singles dashboard's shape and has AI-annotated footage.
  - **Annotated clips (NEW):** `doubles/render.py` bakes the reprojected court + 4 pose
    skeletons/boxes + name/front-back role labels + the attack/defence formation banner +
    the machine-read score into a 540p H.264 clip — the doubles analogue of
    `render_overlay.render(ai_only=True)` (no shuttle/shot calls). `scripts/render_doubles_clips.py`
    rendered all 163 rallies → `web/public/clips/wtf_2024_md_sf/f<a>-<b>.mp4` (176 MB, git-tracked
    like singles). A shared **AI-overlay navbar toggle** (`useOverlayPref`, same hook as singles)
    swaps Film + Lab footage between the annotated MP4 and the YouTube embed.
  - **Six views now** (added **Points**): per-set score worms + sets-won + longest momentum run +
    short/mid/long win splits, all from the per-rally scoreboard OCR (`doubles/points.py`, pure +
    unit-tested). Route slugs overview/points/court/patterns/film/lab.
  - **Court view is now PER-PLAYER (4 cards, was 2):** `movement.player_movement` emits one
    heatmap + distance/speed/coverage/zone card per person, keyed by (set, team, within-pair idx)
    so it's swap-safe; a SET selector picks the game. **Set 1 carries roster athlete names**; sets
    2-3 show the pair label + P1/P2 (only set 1 is identity-anchored — no guessed names).
  - **Perf fix:** `roles.roles_df` gained optional `start`/`end` (windowed) — it was scanning all
    405k track rows per clip; scoping it to the rally window cut per-clip render ~13× (21s→1.6s).
    The export OCRs per-rally scores ONCE and feeds both set detection and Points.
  - **Verified:** `next build` emits all 6 routes; 163/163 clips mapped; headless-Chrome screenshots
    of points/court/film/lab all render real data; `tests/test_doubles.py` **35/35** (added points
    cases). **Isolation held** — all changes under `doubles/` + the doubles web surface + new files;
    singles dashboard untouched. Still deferred: LLM coach notes (notes are rule-based); shot-level
    features (shot mix/response matrix/openings) still need 4-slot hit attribution.

- **DOUBLES — FULL-MATCH, MULTI-SET DASHBOARD SHIPPED (2026-06-18).** The whole doubles
  broadcast (`wtf_2024_md_sf`, 92.6 min) is now tracked end to end and the COURTSIDE doubles
  surface (`/d/<id>`) covers the **full 3-set match**, per team, across the end-swaps.
  - **Tracking:** `scripts/run_doubles_track.sh <id> 0 166650 20000` ran `doubles.track` over
    all 166,650 frames in resumable 20k chunks (~4.5 h MPS @ ~10.5 fps → ~405k rows / 162k
    frames). Each chunk writes at its end, so it's crash-resumable (re-run with the last
    chunk's start; `process_video` DELETEs then INSERTs its range).
  - **Multi-set correctness (the real work):** a match resets score + the pairs **swap ends**
    each game (and again mid-decider at 11). `doubles/sets.py` (NEW, pure + unit-tested) reads
    set boundaries from scoreboard-OCR score *totals* (order-invariant → survives swaps + the
    8↔0 OCR confusion) and applies a deterministic side→pair map anchored on the set-1 roster
    (pair **A** = set-1 near pair, **B** = far; swap per game, +1 at the decider's 11). Every
    stat aggregates **per fixed team A/B**, not per court side.
  - **Verified:** 3 sets detected (47/47/69 rallies, 163 total, 28.4 min rally time); decider
    11-pt swap located at the right rally (set-3 near-pair flips A→B at rally 117); set-1 attack
    split B 72% / A 39% matches who won set 1 (INA 21-17); coverage 93.5%. **Tests 33/33.**
  - **Doubles views** (all under `web/components/doubles/`; now six — see the newer bullet
    above for Points + per-player Court + annotated video): Overview (+ rule-based scouting notes), Court (per-team
    movement heatmaps), Patterns (formation flow), Film room (4-player 2D replay + rotation
    markers), AI Lab (label-free validation showcase). Web is fully team-keyed
    (`lib/doubles.ts` `Team="A"|"B"`, `TEAM_COLOR`); dot/timeline colours follow each team
    through end-swaps. New backend: `doubles/{sets,movement,validate}.py`; `doubles/insights.py`
    gained `formation_flow`.
  - **Open / caveats:** rally segmentation is now **scoreboard-gated** (drops intro/crowd/replay
    B-roll — see the newest bullet) → 120 live rallies, not the old 163; a few real rallies are
    still missed where tracking loses all 4 players (120 vs ~127); per-player net-hunter only for
    roster-named sets (set 1 — add set 2/3 rosters to `matches.yaml` to extend); LLM coach notes
    deferred (Points/momentum view now SHIPPED — see the newer bullet); shot-level features still
    blocked on 4-slot hit attribution. Full detail: `docs/DOUBLES.md`.
  - **Isolation held:** all changes under `doubles/` + tests/docs; singles dashboard untouched.
    The working tree still carries pre-existing **unstaged singles edits that are not part of
    this work** (`web/components/views/*`, `court.tsx`, `ui.tsx`, `fmt.ts`, `globals.css`,
    `layout.tsx`, `Dashboard.tsx`, `charts.tsx`, `fetch_video.py`, `Dockerfile`/`.dockerignore`)
    — leave them alone unless asked.

- **LABEL-FREE COACH VIEW SHIPPED + NEW WEB APP (2026-06-11).** `labelfree.py` glues the
  whole CV chain (pipeline strokes `set_no=0` + scoreboard OCR events) into
  stroke_df/rally_df-compatible frames: snapshot at `data/labelfree/<id>.json` (built via
  `python -m badminton.labelfree <id> --build --validate`). Validated: set finals correct
  (OCR misses only the final points where the broadcast cuts away), side map 4/4 + 4/4,
  rally winners 87%/76% under pessimistic order-alignment. AND the dashboard was
  **redesigned as a static Next.js app in `web/`** (deployable on Vercel, root dir =
  `web`): 6 views (Overview/Points/Court/Patterns/Film room/AI Lab) × 2 data sources
  (GROUND TRUTH / AI VISION toggle) × 2 matches, all data precomputed by
  `python -m badminton.export_web` into `web/public/data` (7.7 MB incl. per-rally replay
  payloads + OCR crop demos). Video = YouTube embeds at frame timestamps (zero hosting).
  See `docs/WEBAPP_DESIGN.md` and `web/README.md`. The Streamlit app remains as the
  internal lab tool (unchanged this round).
- **Web app round 2 (2026-06-11 pm):** minimalist restyle (Archivo + IBM Plex Mono,
  ornament stripped); LLM commentary markdown rendered (`components/md.tsx`);
  **AI-annotated rally clips for EVERY rally** (`scripts/render_web_clips.py` →
  `web/public/clips/<match>/f<start>-<end>.mp4`, 540p ~0.7 MB each, 105 MB total,
  ~3 s/rally to render; `render_overlay.render(ai_only=True)` adds BST shot calls +
  OCR score readout, drops the ShuttleSet layer) behind a **persistent navbar
  toggle** (localStorage, default ON; rallies map to clips by frame-window overlap
  at export time so both sources share one clip set); two new coach analytics in
  Patterns: **response matrix** ("vs X he plays Y n%, wins z%") and **opening
  playbook** (serve type → hold% → returns → server win% vs each). NOTE root
  `.gitignore` un-ignores `web/public/clips/**/*.mp4` — Vercel builds from git.
- **Two matches fully wired end-to-end** (multi-match proven): the India Open 2022 final
  AND **denmark_open_2022_sf** (Lee Zii Jia def. Loh Kean Yew 21-18 21-15, Denmark Open
  2022 SF): 663 strokes imported, 93,375 track rows parsed (yolo11x@1280, 120 min),
  validated **median 0.643 m** (658/661 strokes; best frame offset −4, but the error
  curve is flat — the global +6 costs only ~2 cm, so no per-match offset plumbing yet).
- **Phase 0 (court + feet tracking): DONE & validated.** Median position error **0.566 m**
  vs ShuttleSet, match-wide (1,059/1,063 strokes). Lateral excellent; residual is mostly
  far-court depth + annotation noise. See `docs/PHASE0_RESULTS.md`.
- **Full match parsed:** the India Open 2022 final is fully parsed — **93,078 continuous
  track rows** across all 54 min, persisted in DuckDB. Every rally is instantly annotatable.
- **Phase 1 (analytics): substantially done.** Per-player & per-rally movement (distance,
  speed, coverage, recovery, court-zone time), shot-type tactics (winners/errors by shot),
  a **pressure** metric, rally-pattern analysis, and rally auto-clipping (raw + annotated).
- **Dashboard: redesigned coach-first (2026-06-09).** Six sidebar pages: 📖 Match story
  (score worm + auto **Coach's notes** whose "Watch" buttons deep-link into video),
  🎯 Points won & lost (weapons/leaks, rally-length win rates, serve/receive, clutch),
  🗺️ Court maps (shot placement + side-swap-corrected movement), 🧠 Patterns & pressure
  (ending sequences w/ watch buttons, forced/unforced errors, backhand vulnerability),
  🎞️ Film room (filterable rally clips + rally map + per-shot pressure), 🔬 Lab (the old
  CV diagnostics). Derived data lives in `src/badminton/insights.py` (pure pandas, no
  Streamlit). Multi-match ready.

## 3. Quick start
```bash
cd /Users/jaydenl/Dev/AI/badminton
# env already exists at .venv (Python 3.12, arm64, torch 2.12 + MPS, ultralytics, streamlit…)
PYTHONPATH=src .venv/bin/streamlit run app.py        # the dashboard
# modules run as:  PYTHONPATH=src .venv/bin/python -m badminton.<module>
```
The DuckDB database is `data/db/badminton.duckdb` (gitignored; it's the durable cache).
The match video is `data/raw/india_open_2022_final.mp4` (720p, 30fps, gitignored).

## 4. The validation match & key constants
- **Loh Kean Yew vs Lakshya Sen, India Open 2022 Final** (Lakshya won 24–22, 21–17).
  Chosen because it's labeled in **ShuttleSet22** AND a great Loh match. Video: official
  BWF upload `https://youtu.be/7_O5r9CLOVw`.
- **Coordinate frame:** origin at one outer court corner, X across 6.10 m width, Y along
  13.40 m length, net at Y=6.70 m, metres. (`src/badminton/court.py`)
- **Homography:** automatic fit (`calibration: auto` in `config/matches.yaml`) since
  2026-12-27; the old hand corners were wrong for this match (`docs/CALIBRATION.md`) and are kept
  as `court_corners_hand_px`. Corners px: nL(192,655) nR(1073,656) fR(848,274) fL(400,272).
- **Frame offset:** our video frame = ShuttleSet frame + 6 (validation uses offset −6/−7).
- **Foot/ground point:** `ankle_y + 0.65*(bbox_bottom_y − ankle_y)`, lateral x from ankles
  (`FOOT_BLEND=0.65` in `detect.py`) — minimizes the ankle-above-ground depth bias.
- **Detection config (validated):** yolo11x-pose @ imgsz 1280 on MPS, in-court margin 0.7.

## 5. Data model (two tiers, superset of ShuttleSet) — see `schema/schema.sql`, `docs/SCHEMA.md`
- `matches` — registry (players, homography, video, fps). Mirrors `config/matches.yaml`.
- `strokes` — **Tier 1**, one row per stroke. ShuttleSet import (`source='shuttleset'`,
  `coord_space='pixel'`) + our pipeline rows. Carries hitter/receiver feet, shuttle
  **hit** and **landing**, shot type (10 canonical EN, mapped from Chinese), outcomes.
- `tracks` — **Tier 2**, per-frame player court positions + 17 COCO keypoints + bbox.
- `shuttle` — per-frame shuttle (unused so far; Phase 2).
Everything is partitioned by `match_id`. The dashboard reads a **Match** from the sidebar.

## 6. Module map (`src/badminton/`)
| File | Role |
|---|---|
| `court.py` | coordinate frame, homography apply, `which_half`, `in_court` |
| `score_seq.py` | **rule-constrained score decoder** (pure; shared by singles + doubles, like `court`/`config`). `repair` drops self-contradicting readings (the 0/8 spike), `expand` splits a multi-point jump into the one-point rallies it really was, `complete` finishes a game the broadcast cut away from (21 / win by 2 / cap 30, ≤3 fabricated points). `point_log` = all three; `set_finals`/`sets_won` read it off. `serve_court_parity` = the free geometric parity bit on the server's score (server vs RECEIVER, 96.3% vs labels — never server vs centre line, 74%). |
| `contact.py` | **contact-height estimation** — metric shuttle height at contact via the person-ruler (no 3D). 81.9% vs ShuttleSet hit_height bands @1.55 m; fills `strokes.contact_height_m` (`backfill`, called by `pipeline.write_strokes`); `HIGH_M` = the above/below-tape threshold. ShuttleSet hit_x/y has NO height signal (floor click). |
| `db.py` | DuckDB connect (`read_only` param), `init_db` from schema |
| `config.py` | load/save `config/matches.yaml` |
| `fetch_video.py` | yt-dlp download + frame grab |
| `calibrate_court.py` | interactive 4-corner picker (GUI) → homography; fallback for `auto_calibrate.py` |
| `auto_calibrate.py` | court lines → homography, no clicks; refuses weak fits |
| `reproject.py` | move stored tracks + config onto corrected corners, no re-tracking |
| `add_match.py` | resumable, timed URL → dashboard runner |
| `device.py` | cuda → mps → cpu selection |
| `shuttleset.py` | import ShuttleSet22 CSVs → `strokes` (CN→EN shot map) |
| `detect.py` | YOLO pose + ByteTrack → `tracks`; `process_video` (continuous, `--stride`), `process_frames` (sparse). `ground_point`/`FOOT_BLEND`. |
| `validate.py` | compare our tracks vs ShuttleSet labels → median error (m) |
| `analytics.py` | movement metrics: `player_metrics`, `summary`, `rallies`, `match_aggregate` |
| `tactics.py` | `shot_outcomes`, `pressure_*`, `pressure_by_shot`, `rally_patterns`, `rally_detail` |
| `insights.py` | coach-facing derived data: `stroke_df`/`rally_df` (court-metre + normalized coords, winner from score deltas), `side_map` (per-set near/far↔A/B), placement/serve/clutch/pattern/error-pressure stats, `movement_by_player` (side-swap aware), `coach_notes` (rule-based insight cards w/ supporting rally keys). `SHOT_ORDER` = the 10 canonical DB class strings (do NOT rename); `SHOT_DISPLAY` maps them to coach-facing terms (lob→lift, short/long service→short/high serve, push/rush→push, defensive shot→block), applied only at presentation boundaries (export_web `_disp*`). |
| `commentary.py` | LLM tactical match report: `build_dossier` (~6 KB JSON from insights/tactics, real names) → provider-pluggable `generate` (gemini = REST + JSON mode, claude = `messages.parse` structured output; both pydantic-validated) → cached at `data/commentary/<id>.<provider>.json`. Keys in repo-root `.env` (gitignored): `GEMINI_API_KEY` (default provider, free tier; `GEMINI_MODEL` overrides gemini-2.5-flash) / `ANTHROPIC_API_KEY`. CLI: `python -m badminton.commentary <id> [--provider g\|c] [--force\|--dossier-only]`. |
| `clip.py` | `list_rallies`, `clip_rally` (raw), `annotated_rally` (detect+render, skips detect if parsed), `reason_en` |
| `render_overlay.py` | annotated overlay video (boxes + pose skeletons + minimap + SS labels) |
| `viz.py` | top-down court minimap (cv2) + `mpl_court` (matplotlib) |
| `shuttle.py` | Phase 2: TrackNetV3 shuttle tracking → `shuttle` table. Runs the vendored `third_party/TrackNetV3` predict.py unmodified via runpy with `.cuda()`→MPS + `torch.load`→CPU monkeypatches. `--window F0 F1` = frame-accurate cv2 cut of the match video; full-match mode uses `--large_video`. ~12–18 fps on MPS. Setup: `git clone qaz812345/TrackNetV3 third_party/TrackNetV3` + `gdown 1CfzE87a0f6LhBp0kniSl1-89zaLCZ8cA` → unzip to its `ckpts/`. |
| `hits.py` | Phase 2: hit detection + landing points from the shuttle track. Hits = union of two per-frame signals over ±4-frame velocities — \|Δv\| ≥ 30 px/f (accelerations; a smash off a descending lob has NO 2D direction turn, this was the key insight) and (1−cosθ)·speed ≥ 20 (reversals, slow net play) — plus a raw-series gap-boundary pass (blur hides contact) and a motion-onset serve detector (serves have v_in≈0, can't kink). **India Open: P 89.2% / R 86.7% / F1 87.9 (tol ±6), attribution 90.0%** (nearest wrist from `tracks` keypoints — NOTE tracks & shuttle share the video timeline, no offset between them). Landing = lowest screen point of the continuous post-hit track (gap-chained, jump-gated) → homography: **median 0.548 m, p90 2.34 m (n=52)** vs labeled landings. Thresholds tuned on India Open — Denmark is a clean held-out test. |
| `bst_eval.py` | Phase 2: **pretrained BST-0** (CVPRW'26 SOTA, `third_party/BST` + `bst_weights/bst_0_JnB_bone_merged.pt`) evaluated on OUR CV inputs (YOLO pose bbox-normalized their way + TrackNetV3 shuttle/(1280,720), ±15-frame window at contact, m-order [far=Top, near=Bottom]): **71.8% shot class (10 EN), 98.2% side, 69.6% end-to-end** with zero fine-tuning — ≈ its published accuracy on its own preprocessing, and +15 pts over geometry-on-CV (56.6%). BST-0 takes (JnB, shuttle, video_len) — no court pos. Next: swap into `pipeline.py` at DETECTED hit frames (this eval centers on label frames); deps: positional-encodings, torchinfo. |
| `pipeline.py` | Phase 2: **label-free Tier-1 writer** — detected hits + tracked positions + landings + **BST-0 shot classes** (`classify --no-bst` for geometry-only) → `strokes` `source='pipeline'` rows, written for BOTH matches. End-to-end vs labels with BST at detected hit frames: **india 85.1% coverage / 96.3% hitter / 72.6% shot on matched (61.5% e2e); denmark 81.6% / 96.9% / 83.4% (67.3% e2e)**. BST's side prediction overrides wrist attribution (hitter/receiver + positions swapped on disagreement: +6 pts hitter); geometry classifier (trains on the OTHER match, `feet_landing=True`) is the fallback for unknown/missing-weights. Key conventions: landing(i) = NEXT hitter's tracked feet (floor-plane-valid; the mid-air shuttle projects metres deep), implausible features gated to NaN. **`--label-free` swaps in segment.py rally windows (set_no=0, rally_id=rally_key) — costs only ~0.5–2 pts: india 84.5%/96.4%/72.5% (61.1% e2e), denmark 79.5%/96.8%/83.5% (65.8% e2e).** Side map (player NAMES per set) still needs labels or score OCR. |
| `segment.py` | Phase 2: **label-free rally segmentation** (the last inference-time label dependency, now dropped). Camera runs = frames where BOTH players have in-court tracks (98% of rally frames vs 7–18% of gaps; shuttle visibility is USELESS — TrackNet fires on replays: 83–94% vs 77–82%) → bbox-height bands self-calibrated off the dominant run cluster (kills close-ups/zoom replays) → detect_hits per run, grouped at >90-frame gaps, split at dead-shuttle restarts (non-first hit with v_in < 2.5 px/f = pickup tap/knock-back; the real serve is itself a restart when pre-serve kinks precede it — SPLIT, don't truncate), wrist-distance gates (group median ≤ 150 px, trailing hits ≤ 130 px — floor/net impacts kink too), structural keep rules (hitter must alternate in 3+-hit groups; 2-hit groups need ≥13-frame spacing), fragments re-merged within 120 frames. **India (tuned): R 97.6 / P 97.6 / F1 97.6; Denmark (held-out, untouched): R 93.3 / P 94.6 / F1 94.0.** Start −2 median; end +38 (trailing real-but-post-label contacts). Misses are 1-stroke service faults with no camera run. Failed ideas (don't relearn): pixel court-line check (corners sit on line OUTER edge, 2–5 px per-line offsets), serve-stance gate (tracks missing 0.5 s pre-serve in 56/84 rallies), invisible/static rest spells (lobs leave the frame top ≤62 frames mid-rally). |
| `shotclass.py` | Phase 2: geometry-only shot classifier (sklearn HistGB, NaN-native). CV-deployable features (normalized positions, landing, dt, derived speed/deltas): **87.8% / 84.0% cross-match, 87.2% pooled 5-fold** on the 10 canonical classes. Labeled contact-height adds only ~1 pt. Weak classes: drive, push/rush (pose needed — BST's job). |
| `scoreboard.py` | Phase 2: **score-overlay OCR** — scores/winners/set boundaries/side map, label-free. BWF graphic = 2 gray name rows + dark score cells (completed sets first, current points LAST; digits ~12 px — tesseract fails, template matching works). Templates **auto-bootstrapped from a labeled match** (`--harvest`, sample just BEFORE the NEXT serve — the overlay updates 2–5 s late and sampling at +3.5 s contaminated digits 5/7/8 with off-by-one labels) → `data/scoreboard_digits.npz`, **transfers across tournaments** (harvested on india, 97.3% on denmark untouched). `events()` = debounced score-change events (2 consecutive identical samples; align to rallies by ORDER per set — overlay can lag 15+ s behind replays, and score pairs recur across sets). `side_map()` = winner row ↔ next-rally serve side (winner serves next), majority per set. **Validated: trajectory india 80/84 (95.2%), denmark 73/75 (97.3%); side map 4/4 + 4/4.** With segment.py this completes the label-free chain: windows + scores + winners + sets + side map. |
| `labelfree.py` | **Label-free coach view assembly**: aligns scoreboard OCR events to pipeline rallies (each event → LATEST already-ended unassigned rally; overlay lags 2–15+ s), maps the match-winning OCR row to 'A' (ShuttleSet convention), derives the per-set side map from "winner serves next" (seg synthesized from pipeline strokes — no segment.py rerun). Snapshot (incl. raw OCR events) at `data/labelfree/<id>.json`; then `stroke_df`/`rally_df`/`side_map`/`pressure_*`/`movement_by_player`/`rally_detail` mirror the labeled API but on VIDEO frames (offset 0 — labeled sdf is SS frames +6). Rally winner categories Net/Out inferred from the CV landing. CLI: `--build --validate`. |
| `export_web.py` | Static-data exporter for `web/`: per (match, source∈labels\|ai) one JSON bundle (rallies, slim strokes incl. per-stroke pressure, full insights, movement heat bins, cached LLM commentary) + per-rally replay payloads (tracks/shuttle/hits/refHits/arcs, lazy-loaded) + `showcase.json` (tracking/hit/segmentation validation, labels-vs-AI agreement + confusion, OCR events + scoreboard crop JPEGs). All exported frames are VIDEO frames. `--skip-slow` skips hit/segment validation reruns but preserves previous values. |
| `scripts/parse_match.py` | chunked/resumable full-match parse |
| `app.py` | Streamlit dashboard (7 tabs) — now the internal lab tool; the coach-facing app is `web/` |
| `web/` | **COURTSIDE** Next.js 16 static app (TypeScript, Tailwind 4, custom SVG charts, no chart lib). Routes `/m/<id>/<labels\|ai>/<view>` prerendered via generateStaticParams. Notable: score worm, placement maps, movement heat, animated 2D rally replay (RAF over track payloads), AI Lab (pipeline stepper + rally X-ray + OCR demo + confusion matrix). Build `cd web && npm run build` → `out/`. Deploy: Vercel root dir `web`. Gotcha: CSS `transform` in an animation OVERRIDES an SVG element's `transform` attribute — nest animated `<g>` inside the positioned `<g>`. |

## 7. Key results (India Open 2022 final)
- Validation: **0.566 m** median (near 0.53, far 0.59), p90 1.06.
- Movement: Lakshya ran **~1,831 m**, Loh **~1,782 m** over ~912 s rally time.
  (Earlier "1,928 vs 1,685" figures were keyed by raw near/far and MIXED the players —
  see gotcha 7. The side-swap-corrected numbers come from `insights.movement_by_player`.)
- Tactics: smash wins most points (12); block (12) & lift (11) cause most errors.
  `lift → smash` is the top winning pattern; `smash → block` the top losing one.
- Pressure (required speed to reach a shot): Loh applied slightly more (2.42 vs 2.31 m/s)
  but lost on errors. A *block* makes the opponent cover the most ground (3.34).

## 8. CRITICAL GOTCHAS (these cost real time — don't relearn them)
1. **DuckDB concurrency:** one read-write (exclusive) OR many read-only (shared) across
   processes. Readers (dashboard, analytics, tactics, clip, render_overlay) MUST use
   `db.connect(read_only=True)`. Writers (`detect`) **defer** the DB open+write to the END
   so the lock is held seconds, not the whole run. **Same-process rule:** never mix
   read_only and read-write connections in one process → "different configuration" error.
2. **Streamlit testing:** `curl`/health checks do NOT execute the script body. Use
   `streamlit.testing.v1.AppTest.from_file('app.py').run()` then `assert not at.exception`.
3. **Streamlit magic:** never write a bare ternary `st.x(...) if c else st.y(...)` as a
   statement — magic-display tries to AST-parse it and can crash. Use `if/else`.
4. **Module reload:** `app.py` runs `importlib.reload` on the `badminton` submodules each
   rerun, because Streamlit only hot-reloads the main script, not imports. Without it,
   edits to `analytics.py` etc. are silently ignored → stale-attribute crashes.
5. **Background jobs:** do NOT put `&` inside a `run_in_background` command — it orphans the
   real work and the harness falsely reports "completed". Let the tool background it.
6. **ShuttleSet coords are pixels** (no homography shipped); shot types are **Chinese**
   (mapped in `shuttleset.py`/`tactics.py`); `player` A/B where **A = match winner**
   (we keep A/B on import; near/far comes from the homography). The importer stores
   roundscore_A/B in the `roundscore_near/far` columns — they're the score AFTER the rally.
7. **Players swap court ends between sets.** Track rows are keyed `near`/`far`, so any
   match-wide aggregation by raw near/far MIXES the two players. Always go through
   `insights.side_map()` ((set_no, 'A'|'B') -> side) / `insights.movement_by_player()`.
   (A deciding-set mid-game end change at 11 is not yet modeled.)
8. **Streamlit widget-key writes:** you cannot set `st.session_state[key]` for a widget
   already instantiated this run. The dashboard's insight→Film-room deep links stage the
   jump in `nav_jump` and apply it at the TOP of the next run, before the nav radio exists.
9. **The +6 frame offset is NOT right for the shuttle.** Phase 0's `+6` was fit on player
   feet, whose error curve is flat over ±10 frames. The shuttle moves 20+ px/frame and
   pins the true contact sharply — AND it's **per match**: the offset-sweep minimum is
   −1 for india_open (median 115.5 px, 99.8% detected, 980 strokes) but **−3 for
   denmark_open** (85.2 px, 586 strokes). Stored as `ss_shuttle_offset` in
   `config/matches.yaml`; always go through `hits.shuttle_offset(match_id)`. Keep +6
   for the (insensitive) player tracks. The ~115 px residual is the same scale as ShuttleSet's
   once-per-stroke click noise (~100 px ≈ Phase 0's 0.566 m); visually TrackNet is dead-on
   (~15–20 px) for normal shots and the p90 tail is smash motion-blur. Also: serves
   (ball_round 1) have EMPTY hit_x/hit_y, and stroke N's hit point ≈ stroke N−1's landing.
10. **`ffmpeg -ss` second-based cuts are NOT frame-exact** for validation purposes — use
   `shuttle.cut_exact()` (cv2 seek by frame index) when frame numbers must line up.

## 9. Add a new match (multi-match is supported; done twice now)
1. Find the match folder in ShuttleSet22 (`CoachAI-Projects/CoachAI-Challenge-IJCAI2023/
   ShuttleSet22/set/` on GitHub; original 2018–21 ShuttleSet is at `ShuttleSet/set/`).
   `match.csv` there gives winner/loser/date/sets (dir name = winner first). Download the
   `set*.csv` into `data/shuttleset/<match_id>/`.
2. Add an entry to `config/matches.yaml` — players list = [loser, winner] so that
   players[1] = ShuttleSet 'A' (the app's NAME mapping relies on this).
3. `python -m badminton.shuttleset <match_id>` — import labels; sanity-check that A wins
   the final scores.
4. Video: find the official BWF TV YouTube upload (ShuttleSet `time`/`frame_num` are
   consistent with it at 30 fps — first stroke time ≈ frame/30). **Download 720p**
   (`-f "bv*[height=720][ext=mp4]"`) — label pixels assume the 1280×720 frame. Avoid
   matches whose ShuttleSet dir ends in `_Trim` (frame numbers won't match full uploads).
5. Homography: ShuttleSet22 DOES ship `set/homography.csv` (matrix → their ~49.2 px/m viz
   canvas + 4 corner picks) — their corners turned out within ~10 px of the painted court on
   India and AE WS; it was OUR picks that were off (`docs/CALIBRATION.md`). Prefer
   `auto_calibrate`. Otherwise: Read true outer-corner px off gridded zoom crops (no GUI
   needed), build H with `cv2.getPerspectiveTransform`, save via `config.update_match`,
   then verify by projecting `viz._segments()` onto frames from BOTH sets (also catches
   camera moves).
6. `python scripts/parse_match.py --match <match_id> --model yolo11x-pose.pt --start <first
   labeled frame> --end <last+128> --resume` (~100 ms/frame on MPS), then
   `python -m badminton.validate <match_id> --search -10 10 1` to pin the frame offset.
It then appears in the dashboard's Match selector automatically (uncalibrated matches get
a friendly setup notice instead of a crash).

## 10. Suggested next steps
- **Phase 2 IN PROGRESS (2026-06-10).** TrackNetV3 integrated AND full India-Open match
  tracked: 128,400 frames in `shuttle` table (79.4% visible — includes non-rally broadcast
  footage), validated vs all 980 labeled hit points: **99.8% detected, median 115.5 px at
  offset −1** (≈ label-noise floor; see gotcha 9). 3h50m wall on MPS (~12 fps with the
  sliding-window ensemble; `--eval-mode nonoverlap` is ~8× faster if a match needs a quick
  pass). Geometry shot baseline done (`shotclass.py`, 84–88% cross-match). Hit detection
  + landings DONE (`hits.py`: F1 87.9, attribution 90%, landings 0.548 m median — see
  module map). **HELD-OUT TEST PASSED (denmark, all thresholds untouched, 2026-06-10):**
  hits P 90.2 / R 81.7 / F1 85.8 (india: 87.9), attribution 94.5%, landings median
  1.12 m; **BST 82.8% shot class / 82.0% end-to-end (india: 71.8/69.6)** — no overfit,
  and BST beats geometry-on-CV by ~15–26 pts on both matches.
  **RALLY SEGMENTATION DONE (2026-06-10, `segment.py` — see module map):** india
  F1 97.6, denmark held-out F1 94.0; `pipeline.py --label-free` now runs with NO
  ShuttleSet input at inference (india 61.1% e2e vs 61.5% labeled; denmark 65.8% vs
  67.3%).
  **SCORE OCR DONE (2026-06-11, `scoreboard.py` — see module map):** label-free
  scores, per-rally winners, set boundaries AND the per-set side map (4/4 + 4/4
  vs labels). ShuttleSet is now needed only for evaluation and for harvesting
  the digit templates once (done, in repo at `data/scoreboard_digits.npz`).
  **(a) DONE 2026-06-11:** the label-free coach view is live — `labelfree.py`
  assembles it and the new `web/` app renders it (AI VISION toggle). Remaining
  candidates: (a2) add-a-match ergonomics: a single CLI that runs parse →
  shuttle → pipeline --label-free --write → labelfree --build → export_web for
  a brand-new unlabeled match (every piece exists; it's sequencing + docs);
  (b) wire scoreboard winners into segment.py validation to kill the remaining
  shuttle-test false positives (a segment with no score change after it is not
  a rally); (c) deciding-set mid-game end change at 11 in `side_map` (labels)
  — note scoreboard.side_map votes per set and would catch it as a mid-set
  flip if modeled; (d) overlay name-strip OCR (tesseract on the larger name
  text) to map rows → player names with zero config.
- **Tactical commentary layer: WORKING (2026-06-10).** `commentary.py` + the 🎙️ Commentary
  dashboard page, generated end-to-end with Gemini (free tier, key in `.env`) for both
  matches. Multi-provider: add `ANTHROPIC_API_KEY` to `.env` to enable the Claude option
  (better model; untested path — verify on first use). Possible refinements: per-set
  commentary, rally-level evidence links (reuse coach-note keys → Film room deep links),
  prompt tuning in `SYSTEM`.
  Note: a stray `/opt/homebrew/bin/ant` exists but it's **Apache Ant**, not the Anthropic
  CLI — don't suggest `ant auth login` on this machine.
- **Phase 2 shuttle tracking** (TrackNetV3 → MonoTrack) for landing points / shot classes
  from video rather than relying on ShuttleSet labels.
- **Far-court accuracy / robustness**: small-target pose is the weak spot (see PHASE0_RESULTS).

## 11. Pointers
- Plan/architecture: `docs/DESIGN.md` · Schema: `docs/SCHEMA.md` · Datasets: `docs/DATASETS.md`
- Phase 0 results: `docs/PHASE0_RESULTS.md` · This repo's README has run/usage details.
