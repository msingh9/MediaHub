# Milestone 2: prepare

Read the "Prepare" and "Database" sections of PHASE1.md first. Do these steps in order, in small edits. Run the related tests after each step. Do not read `~/Downloads`: macOS access to it is not ready yet.

## Step 1. Stop tests from writing to the real database

`test_ingest_limit_accepted` runs the command in the project folder, so it put fake photos into `data/mediahub.db`. Run it with `cwd=tmp_path`. Check every other test for the same mistake. Then delete `data/mediahub.db`, `data/mediahub.db-wal` and `data/mediahub.db-shm` if present (they hold only test rows), run all tests, and show that `data/mediahub.db` is not created again.

## Step 2. `src/mediahub/stages.py`

- `assets_needing(conn, stage, version, limit)` returns the asset ids that need a stage: no `stage_status` row, or a different `version`, or status `error` with fewer than 3 attempts. Leave out assets whose files are all missing. Order by asset id.
- `mark_done(conn, asset_id, stage, version)` and `mark_error(conn, asset_id, stage, version, message)`. An error adds 1 to `attempts` when the version is the same, and starts again at 1 when it is not.
- These functions do not commit. The caller commits once per asset.

## Step 3. `src/mediahub/prepare.py`, photos

- Open with Pillow. Register `pillow_heif` once. Use a present, not missing, file of the asset.
- Read EXIF from the original before converting: original date, GPS as decimal degrees with the sign from N/S and E/W, camera make and model. Bad or missing EXIF must not fail the photo.
- Apply `ImageOps.exif_transpose`, convert to RGB, shrink with `thumbnail` to `preview_max_edge`, and save as JPEG quality 85.
- `width` and `height` are the full size after rotation, not the preview's size.
- Set `mime_type`.
- `taken_at`: EXIF date as ISO 8601 without a zone unless EXIF gives an offset; otherwise the file's modification time in UTC.

## Step 4. `src/mediahub/prepare.py`, videos

- One `ffprobe -v error -show_format -show_streams -of json` call per video. Ignore streams with `disposition.attached_pic` = 1, which are cover art.
- Fill in `duration_s`, `container`, `video_codec`, `audio_codec`, `pixel_format` and `mime_type`. Swap `width` and `height` when rotation is 90 or 270 degrees. Rotation can be in `side_data_list` or in the `rotate` tag.
- `taken_at` is the `creation_time` tag, otherwise the modification time.
- Take the frames PHASE1.md describes, with `ffmpeg -ss TIME -i FILE -frames:v 1`, scaled to fit `preview_max_edge` without enlarging. Give every `ffmpeg` and `ffprobe` call a timeout of 60 seconds.
- A frame that produces no file is skipped. If no frame is produced, that is an error.

## Step 5. Join it together

- Write previews to a temporary folder in `data_dir`, then move it to `previews/<asset_id>/`, replacing an old one. Then, in one transaction, update the asset, replace its `previews` rows, delete its `embed` and `describe` status rows, and mark `prepare` done.
- Any exception for one asset is recorded with `mark_error`, and the run continues. `KeyboardInterrupt` must stop the run.
- `version` is `preview_max_edge` and `max_video_frames`, for example `edge=1024;frames=8`.
- `mediahub ingest` runs prepare after scan and respects `--limit`. If the scan could not read the root, print the error, exit with status 1 and do not run prepare. Print progress and a summary.

## Step 6. Tests

`tests/test_stages.py` for step 2. `tests/test_prepare.py` covers: a photo with EXIF orientation 6, a HEIC file made with `pillow_heif`, a photo without EXIF, a small photo that is not enlarged, a 20-second video made with `ffmpeg` (4 frames), a one-second video (1 frame), a corrupt photo and a corrupt video that are recorded as errors while good files still finish, a second run that prepares nothing, and a changed `preview_max_edge` that prepares again and clears the later stages.

Then run the full suite, show the output, and stop.
