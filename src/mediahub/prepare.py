"""Prepare stage: extract technical details and write previews."""

from __future__ import annotations

import json
import math
import pathlib
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone

from PIL import Image, ImageOps

from mediahub.stages import mark_done, mark_error

import pillow_heif
pillow_heif.register_heif_opener()


# ---------------------------------------------------------------------------
# 1. read_exif
# ---------------------------------------------------------------------------

def read_exif(image: Image.Image) -> dict:
    """Read EXIF date, GPS, make and model from *image*.

    Date / GPS live in sub-IFDs:
      0x8769 = ExifIFD (date 36867, GPS offset 36881)
      0x8825 = GPSIFD

    Each field is read in its own try block so one bad value
    does not lose the others.

    Returns a dict with keys:
      taken_at (ISO 8601, offset only if tag 36881 exists),
      latitude, longitude, camera.
    """
    exif = image.getexif()
    if not exif:
        return {}

    details: dict = {}

    # --- Date (tag 36867 in ExifIFD 0x8769) ---
    try:
        details_ifd = exif.get_ifd(0x8769)  # 36867 date, 36881 offset
        offset_tag = details_ifd.get(36881)
        dt_raw = details_ifd.get(36867)
        if dt_raw is not None:
            dt = datetime.strptime(str(dt_raw), "%Y:%m:%d %H:%M:%S")
            iso = dt.isoformat(timespec="seconds")
            if offset_tag is not None:
                iso = iso + offset_tag
            details["taken_at"] = iso
    except Exception:
        pass

    # --- GPS (tag 0x8825) ---
    try:
        gps = exif.get_ifd(0x8825)  # 1 N/S, 2 lat, 3 E/W, 4 lon
        if gps is not None:
            lat_ref = gps.get(1)
            lat_vals = gps.get(2)
            lon_ref = gps.get(3)
            lon_vals = gps.get(4)
            if lat_vals is not None and lat_ref is not None:
                def _to_decimal(vals: list, ref: str | None) -> float | None:
                    d, m, s = vals
                    deg = float(d) + float(m) / 60 + float(s) / 3600
                    if ref in ("S", "W"):
                        deg = -deg
                    return deg
                details["latitude"] = _to_decimal(lat_vals, lat_ref)
            if lon_vals is not None and lon_ref is not None:
                details["longitude"] = _to_decimal(lon_vals, lon_ref)
    except Exception:
        pass

    # --- Make / Model (271 / 272 in main IFD) ---
    try:
        make = exif.get(271)
        model = exif.get(272)
        if make or model:
            details["camera"] = f"{make or ''} {model or ''}".strip()
    except Exception:
        pass

    return details


# ---------------------------------------------------------------------------
# 2. prepare_photo
# ---------------------------------------------------------------------------

def prepare_photo(
    path: pathlib.Path,
    out_dir: pathlib.Path,
    max_edge: int,
) -> tuple[dict, list[tuple[int, float, str]]]:
    """Open a photo, extract EXIF, write preview, return (details, previews).

    Writes ``out_dir/0.jpg``.
    """
    with Image.open(path) as image:
        exif = read_exif(image)

        image = ImageOps.exif_transpose(image)
        if image.mode != "RGB":
            image = image.convert("RGB")

        width, height = image.size

        ext = path.suffix.lower()
        mime_map = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".heic": "image/heic",
            ".heif": "image/heif",
            ".webp": "image/webp",
            ".gif": "image/gif",
            ".tif": "image/tiff",
            ".tiff": "image/tiff",
            ".bmp": "image/bmp",
        }
        mime_type = mime_map.get(ext, "image/jpeg")

        image.thumbnail((max_edge, max_edge))

        preview_path = out_dir / "0.jpg"
        image.save(preview_path, format="JPEG", quality=85)

    details: dict = {
        "mime_type": mime_type,
        "width": width,
        "height": height,
    }
    details.update(exif)

    if "taken_at" in exif:
        details["taken_at_source"] = "exif"
    else:
        details["taken_at"] = datetime.fromtimestamp(
            path.stat().st_mtime,
            tz=timezone.utc,
        ).isoformat(timespec="seconds")
        details["taken_at_source"] = "mtime"

    previews: list[tuple[int, float | None, str]] = [
        (0, None, str(preview_path)),
    ]

    return details, previews


# ---------------------------------------------------------------------------
# 3. probe_video
# ---------------------------------------------------------------------------

_MIME_TABLE: dict[str, str] = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
}


def probe_video(path: pathlib.Path) -> dict:
    """Run ffprobe on *path* and return metadata dict.

    Uses ``pix_fmt`` key.  Rotation check: ``rot % 180 == 90``.
    """
    result = subprocess.run(
        [
            "ffprobe",
            "-v", "error",
            "-show_format",
            "-show_streams",
            "-of", "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    data = json.loads(result.stdout)

    info: dict = {}

    video_stream = None
    audio_stream = None
    for stream in data.get("streams", []):
        disp = stream.get("disposition", {})
        if disp.get("attached_pic") == 1:
            continue
        codec_type = stream.get("codec_type")
        if codec_type == "video" and video_stream is None:
            video_stream = stream
        elif codec_type == "audio" and audio_stream is None:
            audio_stream = stream

    if not video_stream:
        raise ValueError("no video stream")

    if video_stream:
        info["video_codec"] = video_stream.get("codec_name")
        info["pixel_format"] = video_stream.get("pix_fmt")
        info["width"] = video_stream.get("width")
        info["height"] = video_stream.get("height")

        rot = None
        for sd in video_stream.get("side_data_list", []):
            if sd.get("rotation") is not None:
                rot = int(sd["rotation"]) % 360
                break
        if rot is None:
            rot_tag = video_stream.get("tags", {}).get("rotate")
            if rot_tag is not None:
                rot = int(rot_tag) % 360
        if rot is not None:
            info["rotation"] = rot

    if audio_stream:
        info["audio_codec"] = audio_stream.get("codec_name")

    fmt = data.get("format", {})
    info["container"] = fmt.get("format_name") or fmt.get("format_long_name")
    info["mime_type"] = _MIME_TABLE.get(path.suffix.lower(), "video/mp4")

    dur_str = fmt.get("duration")
    if dur_str is not None:
        try:
            info["duration_s"] = float(dur_str)
        except ValueError:
            pass

    if "duration_s" not in info and video_stream:
        ds = video_stream.get("duration")
        if ds is not None:
            try:
                info["duration_s"] = float(ds)
            except ValueError:
                pass

    ct = (
        fmt.get("tags", {}).get("creation_time")
        or video_stream.get("tags", {}).get("creation_time")
    )
    if ct:
        info["creation_time"] = ct

    return info


# ---------------------------------------------------------------------------
# 4. prepare_video
# ---------------------------------------------------------------------------

def prepare_video(
    path: pathlib.Path,
    out_dir: pathlib.Path,
    max_edge: int,
    max_frames: int,
) -> tuple[dict, list[tuple[int, float, str]]]:
    """Probe, extract frames, return (details, previews).

    Writes ``out_dir/0.jpg``, ``out_dir/1.jpg``, etc.
    """
    info = probe_video(path)

    width = info.get("width")
    height = info.get("height")
    rotation = info.get("rotation")

    if rotation is not None and rotation % 180 == 90:
        width, height = height, width

    duration = info.get("duration_s", 0)
    if duration and duration > 0:
        n = min(max_frames, max(1, math.ceil(duration / 5)))
    else:
        n = 1

    frame_times: list[float] = []
    if duration and duration > 0:
        segment = duration / n
        for i in range(n):
            frame_times.append(segment * (i + 0.5))

    previews: list[tuple[int, float, str]] = []
    for i, time_s in enumerate(frame_times):
        frame_path = out_dir / f"{i}.jpg"
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-ss", str(time_s),
                "-i", str(path),
                "-frames:v", "1",
                "-vf",
                f"scale='min({max_edge},iw)':'min({max_edge},ih)':force_original_aspect_ratio=decrease",
                str(frame_path),
            ],
            capture_output=True,
            timeout=60,
        )
        if not frame_path.exists():
            continue
        try:
            with Image.open(frame_path) as img:
                img.save(frame_path, format="JPEG", quality=85)
        except Exception:
            frame_path.unlink(missing_ok=True)
            continue
        rel = (out_dir / frame_path.name).relative_to(out_dir)
        previews.append((i, time_s, str(frame_path)))

    if not previews:
        if duration and duration > 0:
            frame_times = [0.0]
        else:
            frame_times = [0.0]
        for i, time_s in enumerate(frame_times):
            frame_path = out_dir / f"{i}.jpg"
            subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-ss", str(time_s),
                    "-i", str(path),
                    "-frames:v", "1",
                    "-vf",
                    f"scale='min({max_edge},iw)':'min({max_edge},ih)':force_original_aspect_ratio=decrease",
                    str(frame_path),
                ],
                capture_output=True,
                timeout=60,
            )
            if frame_path.exists():
                try:
                    with Image.open(frame_path) as img:
                        img.save(frame_path, format="JPEG", quality=85)
                except Exception:
                    frame_path.unlink(missing_ok=True)
                    continue
                rel = (out_dir / frame_path.name).relative_to(out_dir)
                previews.append((i, time_s, str(frame_path)))
        if not previews:
            raise ValueError("No frames produced")

    details: dict = {
        "duration_s": duration,
        "container": info.get("container"),
        "video_codec": info.get("video_codec"),
        "audio_codec": info.get("audio_codec"),
        "pixel_format": info.get("pixel_format"),
        "mime_type": info.get("mime_type", "video/mp4"),
        "width": width,
        "height": height,
    }

    creation_time = info.get("creation_time")
    if creation_time:
        details["taken_at"] = creation_time
        details["taken_at_source"] = "container"
    else:
        details["taken_at"] = datetime.fromtimestamp(
            path.stat().st_mtime,
            tz=__import__("datetime").timezone.utc,
        ).isoformat(timespec="seconds")
        details["taken_at_source"] = "mtime"

    return details, previews


# ---------------------------------------------------------------------------
# 5. save_result
# ---------------------------------------------------------------------------

def save_result(
    conn,
    data_dir: pathlib.Path,
    asset_id: int,
    work_dir: pathlib.Path,
    details: dict,
    previews: list[tuple[int, float, str]],
    version: str,
) -> None:
    """Move *work_dir* to ``data_dir/previews/<asset_id>`` and update DB.

    Updates every column in *details*, replaces previews rows,
    deletes embed/describe status rows, marks prepare done.
    """
    final_dir = data_dir / "previews" / str(asset_id)
    final_dir.parent.mkdir(parents=True, exist_ok=True)
    if final_dir.exists():
        shutil.rmtree(final_dir)
    work_dir.rename(final_dir)

    asset_cols = [
        "mime_type", "width", "height", "duration_s",
        "container", "video_codec", "audio_codec",
        "pixel_format", "taken_at", "taken_at_source",
        "latitude", "longitude", "camera",
    ]
    values = [details.get(col) for col in asset_cols]
    conn.execute(
        f"""
        UPDATE assets SET
            {asset_cols[0]} = ?,
            {asset_cols[1]} = ?,
            {asset_cols[2]} = ?,
            {asset_cols[3]} = ?,
            {asset_cols[4]} = ?,
            {asset_cols[5]} = ?,
            {asset_cols[6]} = ?,
            {asset_cols[7]} = ?,
            {asset_cols[8]} = ?,
            {asset_cols[9]} = ?,
            {asset_cols[10]} = ?,
            {asset_cols[11]} = ?,
            {asset_cols[12]} = ?
        WHERE id = ?
        """,
        values + [asset_id],
    )

    conn.execute(
        "DELETE FROM previews WHERE asset_id = ?",
        (asset_id,),
    )
    for frame, time_s, fpath in previews:
        rel = f"previews/{asset_id}/{pathlib.Path(fpath).name}"
        conn.execute(
            "INSERT INTO previews (asset_id, frame, time_s, path) "
            "VALUES (?, ?, ?, ?)",
            (asset_id, frame, time_s, rel),
        )

    conn.execute(
        "DELETE FROM stage_status WHERE asset_id = ? AND stage IN ('embed', 'describe', 'faces')",
        (asset_id,),
    )

    mark_done(conn, asset_id, "prepare", version)


# ---------------------------------------------------------------------------
# 6. run_prepare
# ---------------------------------------------------------------------------

def _rmdir(path: pathlib.Path) -> None:
    """Remove directory tree *path*."""
    if path.exists():
        shutil.rmtree(path)


def run_prepare(
    conn,
    data_dir: pathlib.Path,
    settings,
    limit: int | None,
) -> tuple[int, int]:
    """Prepare assets.  Returns ``(done, failed)``."""
    from mediahub.stages import assets_needing

    preview_max_edge = settings.preview_max_edge
    max_video_frames = settings.max_video_frames
    version = f"edge={preview_max_edge};frames={max_video_frames}"

    asset_ids = assets_needing(conn, "prepare", version, limit)
    if not asset_ids:
        return 0, 0

    done = 0
    failed = 0

    for asset_id in asset_ids:
        print(f"  Prepare {asset_id}")
        work_dir = pathlib.Path(
            tempfile.mkdtemp(dir=str(data_dir)),
        )
        try:
            cur = conn.execute(
                "SELECT f.path FROM files f "
                "WHERE f.asset_id = ? AND f.missing_since IS NULL "
                "LIMIT 1",
                (asset_id,),
            )
            row = cur.fetchone()
            if row is None:
                continue
            file_path = pathlib.Path(row[0])

            cur = conn.execute(
                "SELECT kind FROM assets WHERE id = ?",
                (asset_id,),
            )
            kind = cur.fetchone()[0]

            if kind == "photo":
                details, previews = prepare_photo(
                    file_path, work_dir, preview_max_edge,
                )
            elif kind == "video":
                details, previews = prepare_video(
                    file_path, work_dir, preview_max_edge, max_video_frames,
                )
            else:
                continue

            save_result(
                conn, data_dir, asset_id,
                work_dir, details, previews, version,
            )
            conn.commit()
            done += 1

        except (KeyboardInterrupt, Exception) as e:
            if isinstance(e, KeyboardInterrupt):
                conn.rollback()
                raise
            failed += 1
            conn.rollback()
            mark_error(conn, asset_id, "prepare", version, str(e))
            conn.commit()
        finally:
            _rmdir(work_dir)

    return done, failed
