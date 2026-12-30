# Automatic court calibration, and what it found

Every position in this project passes through one homography per match. Until now a person
clicked four corners to make it. `badminton.auto_calibrate` replaces the clicks, and comparing
the two showed that **the stored calibration is wrong on two of the four singles matches**.

![Stored and automatic calibration drawn over the paint](img/calibration_audit.jpg)

- **India Open final:** the near-right corner was picked at x = 1010, beside the *singles*
  sideline. The outer corner is at x = 1073.
- **All England WS final:** the far corners were picked on the *net tape* (y = 366). The far
  baseline is at y = 393.

ShuttleSet22's own corner picks (`data/shuttleset/homography_ss22.csv`) are a third opinion,
and side with the automatic fit on both: 1078 and 393 respectively.

## Results

| Match | Paint hit by model lines, stored → auto | Largest corner gap | Positions move by (median / p90) | Tracking error, stored → corrected |
|---|---:|---:|---:|---:|
| India Open final | 24% → 99% | 63 px | 0.49 / 0.59 m | 0.57 → 0.55 m |
| Denmark Open SF | 66% → 100% | 12 px | 0.18 / 0.25 m | 0.66 → 0.66 m |
| All England SF | 100% → 100% | 3 px | 0.05 / 0.08 m | 0.64 → 0.64 m |
| All England WS final | 47% → 100% | 55 px | 0.29 / 1.11 m | 0.45 → 0.50 m |

"Paint hit" is the share of model line samples within 3 px of detected paint. Fitting on two
disjoint halves of the frames moves no corner by more than 0.1 px. On 57 single frames, players
included, the fit was right 47 times, refused 10 times and was never wrong ("right" = every
corner within 10 px of the main-view fit).

Reproduce from a fresh clone, no match video or database needed:

```bash
pip install opencv-python-headless numpy pyyaml duckdb
PYTHONPATH=src python scripts/calibration_audit.py      # about a minute
```

## Why validation missed it

`validate.py` compares tracked feet with labeled feet *after projecting both through the same
homography*. A wrong homography moves both together, so the error barely changes. The WS final
had the best tracking score in the README and one of the two worst calibrations. Tracking error
measures the detector; only the paint can check the calibration.

## Method

1. Sample frames across the match; keep the largest group sharing one camera view.
2. Take the per-pixel median, which removes players and the shuttle.
3. Find thin bright ridges, then try each pairing of two cross-court and two lengthwise lines
   against the court model. Score by distance to paint.
4. Refine all eight homography parameters against sub-pixel line centres (robust Gauss-Newton).
5. Refuse a weak fit instead of saving it.

## Limits

- Tested on four matches, using the 540p rally clips in this repo upscaled to 720p. **Not yet run
  on a full broadcast**, where adverts and replays take a larger share of the sampled frames.
- It assumes the standard behind-the-baseline camera and white lines.
- The refusal thresholds and the method were developed on these same four matches.
- The doubles match is left out: its clips have the stored court drawn on them.

## Applying the correction

`config/matches.yaml` now holds the automatic corners (`calibration: auto`), with the old ones kept
as `court_corners_hand_px`. Never edit them by hand: labels are projected live from
that file while tracks keep their stored metres, so editing it alone would make them disagree.
`badminton.reproject` moves both together from the stored pixel positions, with no re-tracking.
On the machine with the database:

```bash
PYTHONPATH=src .venv/bin/python scripts/apply_calibration.py            # dry run
PYTHONPATH=src .venv/bin/python scripts/apply_calibration.py --write
```

It backs up first, moves all four matches, rebuilds strokes and scores, and prints accuracy
before and after. If pooled shot recovery drops by more than 0.5 points, or any set final
changes, it restores the backup. Otherwise it re-renders the clips and exports the web data.

### Applied 2026-12-27

Run on the four matches (backup and `result.json` in `data/db/backup-20261227-134113/`). Set
finals unchanged on all four; hit F1, hitter attribution and rally F1 unchanged.

| Match | End to end, before → after | Shot accuracy | Tracking error | Landing error |
|---|---:|---:|---:|---:|
| India Open final | 67.0% → 69.4% | 75.7% → 78.3% | 0.57 → 0.55 m | 0.55 → 0.53 m |
| Denmark Open SF | 75.1% → 74.7% | 88.3% → 87.8% | 0.67 → 0.66 m | 1.12 → 1.12 m |
| All England SF | 71.0% → 71.0% | 80.6% → 80.6% | 0.64 → 0.64 m | 0.69 → 0.69 m |
| All England WS final | 69.7% → 73.7% | 77.4% → 81.9% | 0.45 → 0.50 m | 0.40 → 0.52 m |
| **Pooled (3,907 strokes)** | **70.4% → 71.7%** | | | |

The two matches with bad corners gained the most. The WS final's tracking and landing errors got
worse, as predicted above: the wrong homography had been flattering them. Denmark's −0.4 points
is within the gate; its corners moved little, so that change is mostly the leave-one-out shot
classifier retraining on three re-projected matches.
