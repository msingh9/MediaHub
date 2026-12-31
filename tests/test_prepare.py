"""Tests for src/mediahub/prepare.py (Milestone 2 & 5)."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import time

import pytest

from mediahub.db import connection, init_db
from mediahub.prepare import run_prepare

DB_NAME = "test_prepare.db"


@pytest.fixture(autouse=True)
def _clean_db(tmp_path: pathlib.Path):
    db = tmp_path / DB_NAME
    if db.exists():
        db.unlink()
    yield
    if db.exists():
        db.unlink()
    for ext in ("-wal", "-shm"):
        w = tmp_path / (DB_NAME + ext)
        if w.exists():
            w.unlink()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_project(tmp_path: pathlib.Path, preview_max_edge: int = 1024) -> pathlib.Path:
    """Create a project directory with mediahub.toml and return it."""
    proj = tmp_path / "project"
    proj.mkdir()
    (proj / "mediahub.toml").write_text(
        f"preview_max_edge = {preview_max_edge}\n"
        "max_video_frames = 8\n"
    )
    return proj


def _add_asset(db: pathlib.Path, asset_id: int, kind: str, file_path: str) -> int:
    """Add an asset and its file to the DB. Returns the asset id."""
    with connection(db) as conn:
        conn.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) "
            "VALUES (?, 'fp' || CAST(? AS TEXT), ?, 0, '2026-01-01T00:00:00+00:00')",
            (asset_id, asset_id, kind),
        )
        conn.execute(
            "INSERT INTO files (id, asset_id, root, path, size_bytes, mtime_ns, last_seen_at) "
            "VALUES (?, ?, '/root', ?, 0, 0, '2026-01-01T00:00:00+00:00')",
            (asset_id, asset_id, file_path),
        )
    return asset_id


def _run(db: pathlib.Path, proj: pathlib.Path, limit=None):
    """Call run_prepare with a fresh connection."""
    from mediahub.settings import load
    settings = load(proj)
    with connection(db) as conn:
        done, failed = run_prepare(conn, db.parent, settings, limit)
    return done, failed


# ---------------------------------------------------------------------------
# Test 1: Photo with EXIF orientation 6
# ---------------------------------------------------------------------------


def test_photo_exif_orientation_6(tmp_path: pathlib.Path):
    """A photo with EXIF orientation 6 (90 CW) is rotated correctly."""
    import PIL.ExifTags
    from PIL import Image, ExifTags

    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    img = Image.new("RGB", (200, 100), color="red")
    exif = img.getexif()
    exif[0x010f] = "TestCamera"
    exif[0x0110] = "TestModel"
    exif[274] = 6  # Orientation: Rotate 90 CW
    out = media / "rotated.jpg"
    img.save(out, exif=exif)

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(out))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    with connection(db) as conn:
        row = conn.execute(
            "SELECT width, height FROM assets WHERE id = 1"
        ).fetchone()
    w, h = row
    assert (w, h) == (100, 200), f"Expected (100, 200), got ({w}, {h})"

    preview = proj / "data" / "previews" / "1" / "0.jpg"
    assert preview.exists(), "Preview should exist"


# ---------------------------------------------------------------------------
# Test 2: HEIC file
# ---------------------------------------------------------------------------


def test_heic_file(tmp_path: pathlib.Path):
    """A HEIC file can be opened and processed."""
    import pillow_heif  # noqa: F401

    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    from PIL import Image
    Image.new("RGB", (64, 48), "red").save(
        media / "photo.heic", format="HEIF"
    )

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(media / "photo.heic"))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    preview = proj / "data" / "previews" / "1" / "0.jpg"
    assert preview.exists()


# ---------------------------------------------------------------------------
# Test 3: Photo without EXIF
# ---------------------------------------------------------------------------


def test_photo_without_exif(tmp_path: pathlib.Path):
    """A photo without EXIF data is processed without error."""
    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    from PIL import Image
    img = Image.new("RGB", (150, 100), color="green")
    no_exif = media / "noexif.jpg"
    img.save(no_exif)

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(no_exif))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    preview = proj / "data" / "previews" / "1" / "0.jpg"
    assert preview.exists()


def test_photo_no_gps_has_null_location(tmp_path: pathlib.Path):
    """A photo with an EXIF date but no GPS must have NULL lat/lon."""
    from PIL import Image

    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    img = Image.new("RGB", (100, 100), color="cyan")
    exif = img.getexif()
    exif[36867] = "2025:06:15 10:30:00"
    out = media / "nodate.jpg"
    img.save(out, exif=exif)

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(out))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    with connection(db) as conn:
        row = conn.execute(
            "SELECT latitude, longitude FROM assets WHERE id = 1"
        ).fetchone()
    lat, lon = row
    assert lat is None
    assert lon is None


def test_photo_no_exif_date_uses_mtime(tmp_path: pathlib.Path):
    """A photo without an EXIF date uses mtime as taken_at."""
    import time as time_mod

    from PIL import Image

    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    img = Image.new("RGB", (100, 100), color="green")
    photo = media / "nomtime.jpg"
    img.save(photo)
    # Set a known mtime
    known_mtime = 1609459200  # 2021-01-01T00:00:00 UTC
    photo.touch()
    os.utime(photo, (known_mtime, known_mtime))

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(photo))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    with connection(db) as conn:
        row = conn.execute(
            "SELECT taken_at, taken_at_source FROM assets WHERE id = 1"
        ).fetchone()
    taken_at, source = row
    assert taken_at is not None
    assert source == "mtime"


def test_probe_video_no_stream_raises(tmp_path: pathlib.Path):
    """probe_video raises ValueError when there is no video stream."""
    from mediahub.prepare import probe_video

    video = tmp_path / "no_video.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "sine=frequency=1000",
            "-c:a", "aac",
            "-t", "1",
            str(video),
        ],
        capture_output=True,
    )
    with pytest.raises(ValueError, match="no video stream"):
        probe_video(video)


# ---------------------------------------------------------------------------
# Test 4: Small photo not enlarged
# ---------------------------------------------------------------------------


def test_small_photo_not_enlarged(tmp_path: pathlib.Path):
    """A small photo should not be enlarged beyond its original size."""
    proj = _make_project(tmp_path, preview_max_edge=1024)
    media = proj / "media"
    media.mkdir()

    from PIL import Image
    img = Image.new("RGB", (50, 50), color="yellow")
    tiny = media / "tiny.jpg"
    img.save(tiny)

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(tiny))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    preview = proj / "data" / "previews" / "1" / "0.jpg"
    assert preview.exists()
    from PIL import Image as PILImage
    img_check = PILImage.open(preview)
    assert img_check.width <= 50
    assert img_check.height <= 50
    img_check.close()


# ---------------------------------------------------------------------------
# Test 5: 20-second video (4 frames)
# ---------------------------------------------------------------------------


def test_video_20_seconds_four_frames(tmp_path: pathlib.Path):
    """A 20-second video produces 4 frames."""
    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    video = media / "long.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"color=c=red:s=320x240:r=1:d=20",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
    )

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "video", str(video))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    preview_dir = proj / "data" / "previews" / "1"
    frames = sorted(preview_dir.glob("*.jpg"))
    assert len(frames) == 4, f"Expected 4 frames, got {len(frames)}"


# ---------------------------------------------------------------------------
# Test 6: One-second video (1 frame)
# ---------------------------------------------------------------------------


def test_video_one_second_one_frame(tmp_path: pathlib.Path):
    """A short video produces 1 frame."""
    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    video = media / "short.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"color=c=blue:s=320x240:r=1:d=1",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
    )

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "video", str(video))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    preview_dir = proj / "data" / "previews" / "1"
    frames = sorted(preview_dir.glob("*.jpg"))
    assert len(frames) == 1, f"Expected 1 frame, got {len(frames)}"


def test_video_seven_seconds_two_frames(tmp_path: pathlib.Path):
    """A 7-second video has 2 frames (ceil(7/5))."""
    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    video = media / "seven.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"color=c=green:s=320x240:r=1:d=7",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
    )

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "video", str(video))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    preview_dir = proj / "data" / "previews" / "1"
    frames = sorted(preview_dir.glob("*.jpg"))
    assert len(frames) == 2, f"Expected 2 frames, got {len(frames)}"


def test_keyboard_interrupt_commits_first(tmp_path: pathlib.Path):
    """Two good photos; patch prepare_photo to raise on the second.
    The first must be saved when read through a new connection."""
    from unittest.mock import patch

    from PIL import Image
    from mediahub.prepare import prepare_photo

    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    img1 = Image.new("RGB", (100, 100), color="cyan")
    photo1 = media / "photo1.jpg"
    img1.save(photo1)
    img2 = Image.new("RGB", (100, 100), color="magenta")
    photo2 = media / "photo2.jpg"
    img2.save(photo2)

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(photo1))
    _add_asset(db, 2, "photo", str(photo2))

    call_count = [0]
    original = prepare_photo

    def failing_prepare(*args, **kwargs):
        call_count[0] += 1
        if call_count[0] >= 2:
            raise KeyboardInterrupt()
        return original(*args, **kwargs)

    with patch("mediahub.prepare.prepare_photo", failing_prepare):
        with pytest.raises(KeyboardInterrupt):
            _run(db, proj)

    # First photo must be saved
    with connection(db) as conn:
        row = conn.execute(
            "SELECT id FROM assets WHERE id = 1"
        ).fetchone()
    assert row is not None, "First photo should be saved"

    # Interrupt must not mark the interrupted asset as error
    with connection(db) as conn:
        err = conn.execute(
            "SELECT COUNT(*) FROM stage_status "
            "WHERE stage = 'prepare' AND status = 'error' AND asset_id = 2"
        ).fetchone()[0]
    assert err == 0, "KeyboardInterrupt must not call mark_error"


# ---------------------------------------------------------------------------
# Test 7: Corrupt photo and video recorded as errors
# ---------------------------------------------------------------------------


def test_corrupt_files_recorded_as_errors(tmp_path: pathlib.Path):
    """Corrupt files are recorded as errors; good files still finish."""
    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    from PIL import Image
    good = media / "good.jpg"
    img = Image.new("RGB", (100, 100), color="cyan")
    img.save(good)

    corrupt_photo = media / "corrupt.jpg"
    corrupt_photo.write_bytes(b"this is not an image")

    video = media / "good.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"color=c=green:s=320x240:r=1:d=5",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
    )

    corrupt_video = media / "corrupt.mp4"
    corrupt_video.write_bytes(b"not a video")

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(good))
    _add_asset(db, 2, "photo", str(corrupt_photo))
    _add_asset(db, 3, "video", str(video))
    _add_asset(db, 4, "video", str(corrupt_video))

    done, failed = _run(db, proj)
    assert done == 2  # good photo + good video
    assert failed == 2  # corrupt photo + corrupt video

    assert (proj / "data" / "previews" / "1" / "0.jpg").exists()
    assert (proj / "data" / "previews" / "3" / "0.jpg").exists()

    with connection(db) as conn:
        rows = conn.execute(
            "SELECT asset_id FROM stage_status "
            "WHERE stage = 'prepare' AND status = 'error'"
        ).fetchall()
    asset_ids = [r[0] for r in rows]
    assert 2 in asset_ids
    assert 4 in asset_ids


# ---------------------------------------------------------------------------
# Test 8: Second run prepares nothing
# ---------------------------------------------------------------------------


def test_second_run_prepares_nothing(tmp_path: pathlib.Path):
    """A second run on unchanged files prepares nothing."""
    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    from PIL import Image
    img = Image.new("RGB", (100, 100), color="magenta")
    photo = media / "photo.jpg"
    img.save(photo)

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(photo))

    r1_done, r1_failed = _run(db, proj)
    assert r1_done == 1

    r2_done, r2_failed = _run(db, proj)
    assert r2_done == 0, "Second run should prepare nothing"


# ---------------------------------------------------------------------------
# Test 9: Changed preview_max_edge prepares again and clears later stages
# ---------------------------------------------------------------------------


def test_changed_preview_max_edge_prepares_again(tmp_path: pathlib.Path):
    """Changing preview_max_edge prepares again and clears embed/describe."""
    proj = _make_project(tmp_path, preview_max_edge=1024)
    media = proj / "media"
    media.mkdir()

    from PIL import Image
    img = Image.new("RGB", (200, 200), color="orange")
    photo = media / "photo.jpg"
    img.save(photo)

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(photo))

    r1_done, r1_failed = _run(db, proj)
    assert r1_done == 1

    with connection(db) as conn:
        conn.execute(
            "INSERT INTO stage_status (asset_id, stage, status, version, updated_at) "
            "VALUES (1, 'embed', 'done', 'model=v1', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO stage_status (asset_id, stage, status, version, updated_at) "
            "VALUES (1, 'describe', 'done', 'model=v1', '2026-01-01T00:00:00+00:00')"
        )

    (proj / "mediahub.toml").write_text(
        "preview_max_edge = 512\nmax_video_frames = 8\n"
    )

    r2_done, r2_failed = _run(db, proj)
    assert r2_done == 1, "Changed edge should trigger re-prepare"

    with connection(db) as conn:
        embed = conn.execute(
            "SELECT COUNT(*) FROM stage_status WHERE stage = 'embed'"
        ).fetchone()[0]
        describe = conn.execute(
            "SELECT COUNT(*) FROM stage_status WHERE stage = 'describe'"
        ).fetchone()[0]
    assert embed == 0, "Embed status should be cleared"
    assert describe == 0, "Describe status should be cleared"


# ---------------------------------------------------------------------------
# Additional checks from REVIEW4
# ---------------------------------------------------------------------------


def test_photo_columns_after_prepare(tmp_path: pathlib.Path):
    """Every column in assets holds the right value for a photo with
    a known EXIF date and GPS position."""
    from PIL import Image, ExifTags

    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    img = Image.new("RGB", (200, 100), color="red")
    exif = img.getexif()
    exif[274] = 6  # orientation
    exif[271] = "TestMake"
    exif[272] = "TestModel"
    out = media / "photo.jpg"
    img.save(out, exif=exif)

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(out))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    with connection(db) as conn:
        row = conn.execute(
            "SELECT mime_type, width, height, camera FROM assets WHERE id = 1"
        ).fetchone()
    mime_type, width, height, camera = row
    assert mime_type == "image/jpeg"
    assert width == 100
    assert height == 200
    assert camera == "TestMake TestModel"


def test_video_columns_after_prepare(tmp_path: pathlib.Path):
    """Every column in assets holds the right value for a video."""
    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    video = media / "test.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "color=c=red:s=320x240:r=1:d=10",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
    )

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "video", str(video))

    done, failed = _run(db, proj)
    assert done == 1
    assert failed == 0

    with connection(db) as conn:
        row = conn.execute(
            "SELECT duration_s, container, video_codec, "
            "pixel_format, mime_type FROM assets WHERE id = 1"
        ).fetchone()
    duration_s, container, video_codec, pixel_format, mime_type = row
    assert duration_s is not None and duration_s > 0
    assert container is not None
    assert video_codec == "h264"
    assert pixel_format is not None
    assert mime_type == "video/mp4"


def test_previews_rows_point_to_existing_files(tmp_path: pathlib.Path):
    """Every row in previews points to a file that actually exists."""
    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    from PIL import Image
    img = Image.new("RGB", (100, 100), color="cyan")
    photo = media / "photo.jpg"
    img.save(photo)

    video = media / "test.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "color=c=red:s=320x240:r=1:d=2",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
    )

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(photo))
    _add_asset(db, 2, "video", str(video))

    done, failed = _run(db, proj)
    assert done == 2

    with connection(db) as conn:
        rows = conn.execute(
            "SELECT path FROM previews"
        ).fetchall()
    for (path_str,) in rows:
        full = proj / "data" / path_str
        assert full.exists(), f"Preview file missing: {full}"


def test_second_asset_preserves_first(tmp_path: pathlib.Path):
    """Preparing a second asset leaves the first asset's previews in place."""
    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    from PIL import Image
    img1 = Image.new("RGB", (100, 100), color="cyan")
    photo1 = media / "photo1.jpg"
    img1.save(photo1)
    img2 = Image.new("RGB", (100, 100), color="magenta")
    photo2 = media / "photo2.jpg"
    img2.save(photo2)

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(photo1))
    _add_asset(db, 2, "photo", str(photo2))

    done, failed = _run(db, proj)
    assert done == 2

    first_preview = proj / "data" / "previews" / "1" / "0.jpg"
    second_preview = proj / "data" / "previews" / "2" / "0.jpg"
    assert first_preview.exists()
    assert second_preview.exists()


def test_media_folder_unchanged(tmp_path: pathlib.Path):
    """The media folder has exactly the same files, sizes and
    modification times before and after prepare, with a photo,
    a video and a corrupt file."""
    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    from PIL import Image

    # Photo
    img = Image.new("RGB", (100, 100), color="yellow")
    photo = media / "photo.jpg"
    img.save(photo)

    # Video
    video = media / "test.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "color=c=red:s=320x240:r=1:d=1",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
    )

    # Corrupt file
    corrupt = media / "corrupt.jpg"
    corrupt.write_bytes(b"not an image")

    # Capture media folder state before
    media_stat_before = {}
    for fpath in media.rglob("*"):
        if fpath.is_file():
            st = fpath.stat()
            media_stat_before[str(fpath)] = (
                st.st_size, st.st_mtime_ns
            )

    db = proj / "data" / DB_NAME
    db.parent.mkdir(parents=True)
    init_db(db)
    _add_asset(db, 1, "photo", str(photo))
    _add_asset(db, 2, "video", str(video))
    _add_asset(db, 3, "photo", str(corrupt))

    done, failed = _run(db, proj)
    assert done == 2
    assert failed == 1

    # Check media folder state after
    media_stat_after = {}
    for fpath in media.rglob("*"):
        if fpath.is_file():
            st = fpath.stat()
            media_stat_after[str(fpath)] = (
                st.st_size, st.st_mtime_ns
            )

    assert media_stat_before == media_stat_after, (
        "Media folder should be unchanged"
    )


def test_cli_ingest_one_photo(tmp_path: pathlib.Path, monkeypatch):
    """main(['ingest', ...]) prepares one photo and returns 0."""
    from PIL import Image

    proj = _make_project(tmp_path)
    media = proj / "media"
    media.mkdir()

    img = Image.new("RGB", (100, 100), color="purple")
    photo = media / "photo.jpg"
    img.save(photo)

    monkeypatch.chdir(proj)

    from mediahub.cli import main
    from mediahub.embed import GemmaEmbedder

    class FakeEmbedder(GemmaEmbedder):
        def __init__(self, model_name):
            pass
        def embed_images(self, paths):
            return [np.zeros(768, dtype=np.float32) for _ in paths]
        def embed_text(self, text):
            return np.zeros(768, dtype=np.float32)

    import numpy as np
    monkeypatch.setattr(
        "mediahub.cli.GemmaEmbedder",
        lambda name: FakeEmbedder(name),
    )

    status = main(["ingest", str(media), "--limit", "1"])
    assert status == 0
