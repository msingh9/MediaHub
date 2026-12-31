# Milestone 1: what is left

REVIEW2.md items 2, 3, 5, 6 and 7 are fixed in the code. Do these in order. Change only what each item names.

1. In `scan.py`, the call `fi.fingerprint = _fingerprint(fi.path)` can raise `OSError` and stop the whole scan. Wrap it: add the file to `result.errors`, set `result.scan_failed` and `walk_failed` to True, and `continue`.
2. In `scan.py`, the duplicate count is 0 on a second scan, because unchanged files have no fingerprint in memory. Collect the `asset_id` of every file seen, including unchanged ones (`ex["asset_id"]`). Then `result.duplicates = files recorded - distinct asset ids`.
3. In `scan.py`, move the `conn.commit()` block to after the file row is inserted or updated. Unchanged files must count towards the 100 as well.
4. In `settings.py`, remove the `tomli` fallback and import `tomllib` at the top. Remove `tomli` from `pyproject.toml` if it is still there.
5. Create `tests/test_review2.py` with one test for each of these: an unreadable file among good files; a directory error, checking `scan_failed`, `errors` and `missing_since`; stored times are real UTC when `TZ` is `America/Los_Angeles`; the duplicate count is 1 on both of two scans; `last_seen_at` changes for an unchanged file; and `ingest DIR --limit 5` is accepted.
6. Run `uv run pytest`, and fix the code until every test passes.
7. Run `uv run mediahub ingest ~/Downloads` twice. Only read from that directory. Report the photos, videos, duplicates, total size and errors from both runs. Then stop. Do not start milestone 2.
