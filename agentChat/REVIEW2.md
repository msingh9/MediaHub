# Second review of milestone 1

Most of REVIEW1.md is fixed. These remain. As before, write a test that fails first, then fix the code.

1. **One unreadable file stops the whole scan.** `_fingerprint` is now called outside any `try`. Catch `OSError`, add the file to `errors`, continue, and skip the missing step for that run. Test: one unreadable file (`chmod 000`) among good files. The good files are recorded and nothing raises.
2. **Directory errors are silent.** `onerror` sets `walk_failed`, but `scan_failed` stays false and nothing is added to `errors`. Set both. A failed `stat` must also set `scan_failed`. Test all three outcomes: `scan_failed` true, an entry in `errors`, and `missing_since` NULL.
3. **Times are local but labelled `+00:00`.** `time.strftime` uses local time by default. Use one helper that returns `datetime.now(timezone.utc).isoformat(timespec="seconds")`. Test: parse the stored value and check it is within a few seconds of the real UTC time, with `TZ` set to `America/Los_Angeles` and `time.tzset()` called.
4. **The duplicate count is wrong on a second scan**, because unchanged files have no fingerprint in memory. Count files and distinct asset ids instead. Test: scan a directory with one duplicate twice, and expect 1 both times.
5. **`last_seen_at` is not updated for unchanged files.** Update it for every file seen.
6. **`ingest --limit N` was removed from the command.** PHASE1.md requires it. Put it back in `cli.py`. It does not affect the scan.
7. When settings fail to load, print the actual reason. In `_path_under`, compare with `PurePath.is_relative_to` and do not call `resolve()` for every row, because that is slow on a network drive.
8. Commit after an asset and its file row are both written, not between them. Remove the "Bug N" comments from the code, and the `tomli` fallback.
