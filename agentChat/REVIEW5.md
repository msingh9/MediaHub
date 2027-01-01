# Milestone 2: corrections to prepare.py

The new structure is right. Make these edits in order. For items marked (test), add or fix a test in `tests/test_prepare.py` that fails first.

1. **HEIC** (test). `import pillow_heif` does nothing by itself. At the top of `prepare.py`, replace the `try` block with:
   ```python
   import pillow_heif
   pillow_heif.register_heif_opener()
   ```
   In the HEIC test, make the file with `Image.new("RGB", (64, 48), "red").save(path)` where the path ends in `.heic`, after importing `mediahub.prepare`.
2. **Photos without GPS get a false location** (test). The defaults `[0, 1, 0]` turn into 0.0167 degrees. Remove the defaults, and set latitude and longitude only when the reference and the values are all present. Test a photo that has an EXIF date but no GPS: both columns must be NULL.
3. **Preview paths in the database point to the deleted temporary folder** (test). In `save_result`, store `f"previews/{asset_id}/{pathlib.Path(fpath).name}"`. Test that `data_dir / path` exists for every row in `previews`, for a photo and a video.
4. **Photos without an EXIF date have no `taken_at`** (test). Use the file's modification time in UTC with source `mtime`, as `prepare_video` does.
5. **`video_codec` is never set** (test). In `probe_video`, set it from `codec_name`. Raise `ValueError("no video stream")` when there is no video stream.
6. **Number of frames.** Use `math.ceil(duration / 5)`, not `int`. A 7-second video has 2 frames (test).
7. **Very short videos** (test). If no frame was produced, or the length is unknown, take one frame at 0 seconds before giving up. The one-second test must use a one-second video at 1 frame per second again.
8. **Each asset must be saved on its own** (test). In `run_prepare`, call `conn.commit()` after `save_result`. On `Exception`, call `conn.rollback()`, then `mark_error`, then `conn.commit()`. Test: two good photos, with `prepare_photo` patched to raise `KeyboardInterrupt` on the second. The first must be saved when read through a new connection.
9. Add `timeout=60` to `ffprobe`. Photos have `time_s` NULL. Import `json` and `timezone` normally instead of `__import__`. Remove the second Pillow resize of video frames, because `ffmpeg` has already scaled them.
10. **`cli.py` still calls the old `prepare` function** (test). Open a connection, call `run_prepare(conn, data_dir, settings, limit)`, and print how many were done and failed. Print progress as `Prepare 3/20`. Test through `main(["ingest", ...])` with a temporary project folder and `monkeypatch.chdir`: exit status 0, one photo prepared.
11. Test that the media folder has the same files, sizes and modification times before and after `run_prepare`, with a photo, a video and a corrupt file in it.

Run the full suite. Then run `uv run mediahub ingest sample-media --limit 20` and show the output. Only read from `sample-media`. Then stop.
