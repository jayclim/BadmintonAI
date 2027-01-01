# ShuttleSet22 singles benchmark

The four existing matches are the reference group. Their predictions used leave-one-match-out training. The benchmark uses 22 additional matches and keeps the same four training matches for every new prediction. Report these groups separately. This tests generalization to new matches. Players and tournaments can overlap, and the pretrained BST model's exposure to individual matches is unknown.

## Reproduce the scorecard

Run from the repository root on the machine with DuckDB.

```sh
PYTHONPATH=src .venv/bin/python scripts/benchmark.py --fetch
PYTHONPATH=src .venv/bin/python scripts/benchmark.py --json > data/cache/benchmark/report.json
PYTHONPATH=src .venv/bin/python scripts/benchmark.py --markdown > data/cache/benchmark/report.md
PYTHONPATH=src .venv/bin/python tests/test_benchmark.py
PYTHONPATH=src .venv/bin/python tests/test_audit_run.py
PYTHONPATH=src .venv/bin/python tests/test_audit_labels.py
PYTHONPATH=src .venv/bin/python tests/test_audit_rallies.py
```

The first command caches missing set CSVs from a [fixed ShuttleSet22 revision](https://github.com/wywyWang/CoachAI-Projects/tree/45517f7d4cb936b03f3eabf939cc7959d39226fe/CoachAI-Challenge-IJCAI2023/ShuttleSet22/set). Subsequent runs work offline. The scorer opens DuckDB read-only. Keep these CSVs under the ignored `data/cache/benchmark/` directory. **Do not import them into the training database.** The stack trains on every other match with ShuttleSet rows, so importing earlier test matches would change the model for later ones. The scorer checks the current training roster. It cannot reconstruct the training history of saved predictions.

## Cohort and metric

The fixed selection uses IDs from [match_ss22.csv](../data/shuttleset/match_ss22.csv). It covers finals and semifinals from 2022, with two and three games, and excludes trimmed broadcasts. The selection was made before computing new predictions.

| Group | ShuttleSet22 IDs |
| --- | --- |
| Reference | 8, 10, 38, 46 |
| Men's singles | 9, 11, 16, 19, 22, 25, 30, 39, 42, 44, 56 |
| Women's singles | 12, 13, 17, 18, 23, 27, 33, 35, 37, 49, 57 |

For each labeled stroke in annotation order, find the nearest unused pipeline contact within six frames of the aligned video frame. Break ties in favor of the earlier prediction. Count one success when the canonical shot type matches. Every row stays in the denominator, including misses and unknown types. Hitter correctness is a separate question. The new cohort contains 20,127 rows across 53 sets, including 322 without a canonical type.

Report the sum of correct predictions divided by the sum of labeled strokes, plus the unweighted mean of match recoveries. Both use only scored matches. Keep the completed count visible. A completed run with zero predictions scores zero. Missing labels, incomplete inference and unverified offsets stay pending. Retain failures in the roster and disclose any excluded matches.

The Markdown report ranks shot types by recovery and lists the three most common wrong calls for each. The JSON report preserves all confusion counts for each match. The four reference matches have 2,803 correct calls, 641 wrong types, 449 missed contacts and 14 matched contacts with no known label. These add up to 3,907. Of the 70 unknown labels, 56 are already counted as misses.

## Label quality and rally checks

Run `PYTHONPATH=src .venv/bin/python scripts/audit_labels.py --json` on the cached files. Add `--match ss22_022` to inspect the pilot. Across 53 CSVs the last recorded scores imply 1,886 points. Only 1,867 distinct game and rally pairs appear. Of those, 37 lack an explicit winner. The files also contain 66 repeated frame entries and 50 backward frame steps. All strokes remain in annotation order for scoring. The last recorded score is not always a reliable game final. For example, game one of `ss22_056` ends at 19-13 in the file. Check those cases against footage before attributing discrepancies to OCR.

For Malaysia, game one omits rally 15. Game two omits rallies 5 and 24 and has no winner field filled in for rally 9. There are 534 annotated strokes (10 unknown types), 50 annotated rallies and 49 explicit rally winners. The two final score pairs imply 53 points. A detected rally without a label may be real.

After rescore and offset verification, run `PYTHONPATH=src .venv/bin/python scripts/audit_rallies.py ss22_022 --json`. This pairs the saved pipeline rally windows to annotated spans by longest overlap, padding the annotations by 15 frames on both sides. Each window can be used once. Scores and winners play no part in pairing. Exact score counts require the correct game and both point totals. Winner recovery uses all explicit winner labels, including missed rallies in the denominator. The comparable count shows how often both sides supplied a winner. Use the discrepancy list for film review.

The reference matches make the distinction useful. All nine game finals agree, while only 296 of 333 annotated rallies have both a matching window and an exact post-rally score. This check uses the final saved contact windows, including rescues. The segmentation F1 shown on the dashboard measures an earlier stage.

## Check the local pilot

Run `PYTHONPATH=src .venv/bin/python scripts/audit_run.py ss22_022 --json` to inspect the checkpointed Malaysia run. This reads the local launcher's state, fingerprints, log and DuckDB without starting a job. It expects the pilot's `singles_pose_checkpoints` table and `runner.pid`. A standard `add_match` run alone does not produce those files and records.

- Exit 0 means the checks passed. Check the status field to distinguish pending from complete.
- Exit 1 means a consistency check failed. Inspect the listed errors before resuming.
- Exit 2 means a warning needs attention. Retry a busy database after the write. Investigate any classifier fallback before reporting accuracy.

Player checkpoints cover consecutive 4,000-frame ranges, including intervals with zero detections. Shuttle rows must cover every frame, including invisible samples, in consecutive 1,500-frame ranges. The last range of each stage can be shorter. After export, the audit checks the AI-only entry, the existing reference entries, rally files, and both decoded and exported game scores against cached labels. Readiness and accuracy are separate checks.

## Malaysia pilot result

On December 30 the Mac finished the Malaysia Open final on MPS. The four-match reference rate remains **71.7%** (2,803/3,907). The new cohort has **1/22 matches scored**. Malaysia recovered **72.7%** (388/534), with 75 wrong types and 71 misses. All 10 unknown labels were misses. The 678 predictions include 215 outside the one-to-one matches. Some real rallies have no annotations, so unmatched predictions alone cannot establish a false-positive count.

| Game | Correct / labels | Wrong type | Missed | Visible samples at best offset | Median distance | Decoded final | Exact post-rally scores |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 200/256 | 36 | 20 | 226/227 | 110.9 px | 21-4 | 22/24 |
| 2 | 188/278 | 39 | 51 | 247/247 | 103.2 px | 21-7 | 22/26 |

Both games independently selected -3 frames. The next-best offset was -4 in each game, at 120.3 px and 108.4 px. The recorded offset was set after rescore. The runner detected 51 windows for 53 points. Of 50 annotated rallies, 47 matched by time. Of 49 explicit winners, 44 could be compared and 43 were correct. Game one's final annotated rally overlaps a window assigned to game two. Review that boundary when improving scoring.

The original score locator failed. A video-only fallback accepted a more fragmented name strip only with stable geometry across samples and readable score cells. Existing templates read 52 of 65 stable samples out of 120. The local launcher also ran the final 48 shuttle chunks in separate processes to control swap. Both changes are local to the pilot. No Malaysia label was used for training, calibration or inference. A single match does not establish generalization across the cohort.

## Procedure for a new match

The example ID `ss22_022` refers to the completed [Malaysia Open final on BWF TV](https://www.youtube.com/watch?v=pQpYiyFMg2c). Use the stored results for this match. The next candidate is `ss22_011`, the [All England men's final](https://www.youtube.com/watch?v=qkhmuCNrsNI).

1. Verify the full broadcast is 1280 by 720 at 30 fps. Check for any existing tracks or shuttle data before registration. Resume existing runner state if present.
2. Follow [the match runbook](ADD_A_MATCH.md) with the virtual environment on PATH so subprocesses can find yt-dlp. Use the full broadcast and keep annotations out of calibration and inference. Record any changes to the analysis window. Inspect the automatic court overlay on both games. Capture the runner output and check for classifier fallback warnings.
3. After shuttle tracking completes, run `PYTHONPATH=src .venv/bin/python scripts/benchmark.py --alignment ss22_022`. It ranks offsets from -10 through +10 frames separately for each game by the median pixel distance between visible shuttle samples and labeled hit coordinates. Use `--json` for all candidates. Check that each game has enough visible samples and the same clear minimum. If the games disagree, the minimum sits at a search boundary or visibility is sparse, inspect the video timeline before scoring. Only after inference finishes, record the verified integer `ss_shuttle_offset` in the match registry. Never choose an offset by maximizing shot accuracy.
4. Run the scorecard again. The runner must have completed every stage through `rescore`. Clip rendering and dashboard publication are independent of benchmark scoring.
5. After checking the exported match, run `PYTHONPATH=src .venv/bin/python scripts/benchmark.py --dashboard > data/cache/benchmark/validated.json`. On success, copy this aggregate file to `web/public/data/benchmark.json` and rebuild the site. The generator checks for a corresponding AI-only index entry with the expected prediction count. The reference explorer still depends on paired label and AI exports for its example clips.
