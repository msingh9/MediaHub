# Review of milestone 2: rewrite prepare.py

`src/mediahub/prepare.py` must be written again. It does not store its results, and one function breaks standing rule 1. Do not run it on real media.

What is wrong now:

- `_prepare_photo_file` saves a preview **next to the user's original**. Nothing may ever be written in the media directory.
- `prepare` stores `"placeholder", 0, 0` instead of the real values and never adds rows to `previews`.
- `prepare` deletes the whole `previews` folder on every run, so earlier previews are lost.
- Most of the code exists twice.
- EXIF date and GPS are read from the wrong place, HEIC support is never registered, the pixel format key is misspelled, and every video is stored as `video/mp4`.
- Settings are loaded from `data/` instead of the project folder.

## Step 1. stages.py

In the second query of `assets_needing`, put parentheses around the `OR` part. Without them, missing assets with an old version are included. Add a test for exactly that case.

## Step 2. New prepare.py

Delete the old file and its tests, if any. Write these functions one at a time, each with one job and no database access except in the last two:

1. `read_exif(image) -> dict`. Use this, because the date and GPS are in sub-directories:

   ```python
   exif = image.getexif()
   details = exif.get_ifd(0x8769)          # 36867 date, 36881 offset
   gps = exif.get_ifd(0x8825)              # 1 N/S, 2 lat, 3 E/W, 4 lon
   degrees = float(d) + float(m) / 60 + float(s) / 3600   # d, m, s = gps[2]
   ```
   Date text is `YYYY:MM:DD HH:MM:SS`. Parse it with `datetime.strptime` and store ISO 8601, adding the offset only if tag 36881 exists. Read make (271) and model (272) from `exif`. Put each of the three parts in its own `try`, so one bad value does not lose the others.
2. `prepare_photo(path, out_dir, max_edge) -> (details, previews)`. Writes `out_dir/0.jpg`. Call `pillow_heif.register_heif_opener()` once at the top of the module. Use `with Image.open(path) as image`.
3. `probe_video(path) -> dict`. Pass `check=True` to `subprocess.run`. The pixel format key is `pix_fmt`. No video stream is an error. Rotation can be negative, so use `% 180 == 90` to decide on swapping width and height. Take `mime_type` from the file extension with a small table, such as `.mov` `video/quicktime`, `.mkv` `video/x-matroska`, `.webm` `video/webm`.
4. `prepare_video(path, out_dir, max_edge, max_frames) -> (details, previews)`. Writes `0.jpg`, `1.jpg` and so on. Let `ffmpeg` scale the frame: `-vf scale='min(E,iw)':'min(E,ih)':force_original_aspect_ratio=decrease`, with the number in place of `E`. If the length is unknown, take one frame at 0 seconds. No frames at all is an error.
5. `save_result(conn, data_dir, asset_id, work_dir, details, previews, version)`. Moves `work_dir` to `data_dir/previews/<asset_id>`, replacing only that one folder. Updates every column in `details`, replaces the asset's rows in `previews` (`frame`, `time_s`, and `path` relative to `data_dir`), deletes its `embed` and `describe` status rows, and calls `mark_done`.
6. `run_prepare(conn, data_dir, settings, limit) -> (done, failed)`. The command passes in the settings it has already loaded. For each asset, make a folder with `tempfile.mkdtemp(dir=data_dir)`, do the work, save, and commit. On `Exception`, roll back, `mark_error`, commit and continue. Always remove the temporary folder.

`details` for both kinds includes `taken_at` and `taken_at_source` (`exif`, `container` or `mtime`).

## Step 3. Tests

Write the tests in step 6 of TASK2.md, and also check that:

- every column in `assets` holds the right value after `run_prepare`, for one photo with a known EXIF date and GPS position and for one video
- the rows in `previews` point to files that exist
- preparing a second asset leaves the first asset's previews in place
- **the media folder has exactly the same files, sizes and modification times before and after**

Run the full suite and show the output. Do not read `~/Downloads`, and do not touch `sample-media`, where the user is copying their own photos. Then stop.
