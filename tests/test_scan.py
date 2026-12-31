"""Tests for the scan stage (Milestone 1)."""

from __future__ import annotations

import os
import pathlib
import time

import pytest

from mediahub.scan import FileInfo, ScanResult, scan

DB_NAME = "test_mediahub.db"


@pytest.fixture(autouse=True)
def _clean_db(tmp_path: pathlib.Path):
    """Remove test DB before and after each test."""
    db = tmp_path / DB_NAME
    if db.exists():
        db.unlink()
    yield
    if db.exists():
        db.unlink()
    # Also clean up WAL/SHM files
    for ext in ("-wal", "-shm"):
        w = tmp_path / (DB_NAME + ext)
        if w.exists():
            w.unlink()


# Unique content per file so duplicates == 0 unless intentional
_PHOTO_CONTENT_A = b"\xff\xd8\xff\xe0" * 100
_PHOTO_CONTENT_B = b"\xff\xd8\xff\xe1" * 100
_PHOTO_CONTENT_C = b"\xff\xd8\xff\xe2" * 100
_VIDEO_CONTENT_A = b"\x00\x00\x00\x1cftypmp42" * 100


def _make_file(dir_path: pathlib.Path, name: str, content: bytes) -> pathlib.Path:
    """Create a file with given content."""
    p = dir_path / name
    p.write_bytes(content)
    return p


# ---------------------------------------------------------------------------
# Helpers to create known test files
# ---------------------------------------------------------------------------


@pytest.fixture
def media_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    """A directory with a mix of photos, videos, and edge cases."""
    root = tmp_path / "media"
    root.mkdir()

    # Regular photos (each unique content)
    _make_file(root, "photo1.jpg", _PHOTO_CONTENT_A)
    _make_file(root, "photo2.png", _PHOTO_CONTENT_B)
    _make_file(root, "photo3.heic", _PHOTO_CONTENT_C)
    # Video
    _make_file(root, "video1.mp4", _VIDEO_CONTENT_A)
    # Hidden file (should be skipped)
    _make_file(root, ".hidden.jpg", _PHOTO_CONTENT_A)
    # macOS metadata file (should be skipped)
    _make_file(root, "._photo1.jpg", _PHOTO_CONTENT_A)
    # NAS thumb dir (should be skipped)
    thumb_dir = root / "@eaDir"
    thumb_dir.mkdir()
    _make_file(thumb_dir, "thumb.jpg", _PHOTO_CONTENT_A)
    # .photoslibrary dir
    lib_dir = root / "Photos.photoslibrary"
    lib_dir.mkdir()
    _make_file(lib_dir, "master.jpg", _PHOTO_CONTENT_A)
    # @Recycle dir
    rec_dir = root / "@Recycle"
    rec_dir.mkdir()
    _make_file(rec_dir, "recycled.jpg", _PHOTO_CONTENT_A)
    # @.__thumb dir
    thumb2 = root / ".@__thumb"
    thumb2.mkdir()
    _make_file(thumb2, "thumb2.jpg", _PHOTO_CONTENT_A)

    return root


# ---------------------------------------------------------------------------
# Test 1: Skipped names
# ---------------------------------------------------------------------------

def test_skips_hidden_and_nas_directories(media_dir: pathlib.Path, tmp_path: pathlib.Path):
    """Hidden files, .photoslibrary, and NAS dirs must be skipped."""
    result = scan(media_dir, tmp_path / DB_NAME)

    # Should have found: photo1.jpg, photo2.png, photo3.heic, video1.mp4
    assert result.photos == 3
    assert result.videos == 1
    assert result.duplicates == 0

    # None of the skipped files should be in the DB
    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        rows = conn.execute("SELECT path FROM files").fetchall()
        paths = [r[0] for r in rows]
        for p in paths:
            assert ".hidden" not in p
            assert "._photo" not in p
            assert "@eaDir" not in p
            assert "Photos.photoslibrary" not in p
            assert "@Recycle" not in p
            assert ".@__thumb" not in p


# ---------------------------------------------------------------------------
# Test 2: Duplicate detection
# ---------------------------------------------------------------------------

def test_duplicate_same_fingerprint(media_dir: pathlib.Path, tmp_path: pathlib.Path):
    """Files with the same content share one asset."""
    # Add a duplicate (same content as photo1.jpg, different name)
    _make_file(media_dir, "photo1_copy.jpg", _PHOTO_CONTENT_A)

    result = scan(media_dir, tmp_path / DB_NAME)

    # 4 photos + 1 duplicate = 5 photo rows, but only 4 unique assets
    assert result.photos == 4
    assert result.duplicates == 1

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        dups = conn.execute(
            "SELECT asset_id, COUNT(*) FROM files "
            "GROUP BY asset_id HAVING COUNT(*) > 1"
        ).fetchall()
        assert len(dups) == 1, "Exactly one asset should have multiple files"


# ---------------------------------------------------------------------------
# Test 3: Moved file keeps its results
# ---------------------------------------------------------------------------

def test_moved_file_keeps_asset(media_dir: pathlib.Path, tmp_path: pathlib.Path):
    """A file moved to a new path shares the same asset via fingerprint."""
    # First scan: record the file
    result1 = scan(media_dir, tmp_path / DB_NAME)
    assert result1.photos >= 1

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        old_asset_id = conn.execute(
            "SELECT a.id FROM assets a JOIN files f ON a.id = f.asset_id "
            "WHERE f.path LIKE '%photo1.jpg'"
        ).fetchone()[0]

    # Move the file (rename)
    src = media_dir / "photo1.jpg"
    dst = media_dir / "photo1_moved.jpg"
    src.rename(dst)

    # Second scan
    result2 = scan(media_dir, tmp_path / DB_NAME)

    with connection(tmp_path / DB_NAME) as conn:
        new_asset_id = conn.execute(
            "SELECT a.id FROM assets a JOIN files f ON a.id = f.asset_id "
            "WHERE f.path LIKE '%photo1_moved.jpg'"
        ).fetchone()[0]
        assert new_asset_id == old_asset_id, "Moved file should keep same asset"


# ---------------------------------------------------------------------------
# Test 4: Changed file gets new fingerprint
# ---------------------------------------------------------------------------

def test_changed_file_gets_new_fingerprint(media_dir: pathlib.Path, tmp_path: pathlib.Path):
    """A file whose content changed gets a new fingerprint and new asset."""
    result1 = scan(media_dir, tmp_path / DB_NAME)

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        old_fp = conn.execute(
            "SELECT fingerprint FROM assets WHERE id = "
            "(SELECT asset_id FROM files WHERE path LIKE '%photo1.jpg')"
        ).fetchone()[0]

    # Modify the file
    p = media_dir / "photo1.jpg"
    p.write_bytes(_VIDEO_CONTENT_A + b"CHANGED")

    result2 = scan(media_dir, tmp_path / DB_NAME)

    with connection(tmp_path / DB_NAME) as conn:
        new_fp = conn.execute(
            "SELECT fingerprint FROM assets WHERE id = "
            "(SELECT asset_id FROM files WHERE path LIKE '%photo1.jpg')"
        ).fetchone()[0]
        assert new_fp != old_fp, "Changed file should have new fingerprint"


# ---------------------------------------------------------------------------
# Test 5: File disappears and returns
# ---------------------------------------------------------------------------

def test_file_disappears_and_returns(media_dir: pathlib.Path, tmp_path: pathlib.Path):
    """A missing file gets missing_since; a returning file clears it."""
    result1 = scan(media_dir, tmp_path / DB_NAME)

    # Delete a file
    (media_dir / "photo2.png").unlink()

    # Second scan: photo2 should be marked missing
    result2 = scan(media_dir, tmp_path / DB_NAME)
    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        missing = conn.execute(
            "SELECT missing_since FROM files WHERE path LIKE '%photo2.png'"
        ).fetchone()[0]
        assert missing is not None, "Deleted file should have missing_since"

    # Return the file
    _make_file(media_dir, "photo2.png", _PHOTO_CONTENT_B)
    result3 = scan(media_dir, tmp_path / DB_NAME)

    with connection(tmp_path / DB_NAME) as conn:
        still_missing = conn.execute(
            "SELECT missing_since FROM files WHERE path LIKE '%photo2.png'"
        ).fetchone()[0]
        assert still_missing is None, "Returned file should not be missing"


# ---------------------------------------------------------------------------
# Test 6: Unreadable directory must not mark anything missing
# ---------------------------------------------------------------------------

def test_unreadable_directory_nothing_marked_missing(tmp_path: pathlib.Path):
    """If root is unreadable, nothing should be marked missing."""
    # Create a root that doesn't exist
    bad_root = tmp_path / "nonexistent_root"
    result = scan(bad_root, tmp_path / DB_NAME)
    assert result.scan_failed is True
    assert result.photos == 0
    assert result.videos == 0


def test_partial_unreadable_dir_nothing_marked_missing(tmp_path: pathlib.Path):
    """If a subdirectory errors, nothing is marked missing."""
    root = tmp_path / "media"
    root.mkdir()
    _make_file(root, "good.jpg", _PHOTO_CONTENT_A)

    # Create a subdirectory we can't read
    bad_sub = root / "bad_dir"
    bad_sub.mkdir()
    os.chmod(bad_sub, 0o000)

    try:
        result = scan(root, tmp_path / DB_NAME)
        # Even with a bad subdirectory, good.jpg should be found
        assert result.photos == 1
        # Nothing should be marked missing
        from mediahub.db import connection
        with connection(tmp_path / DB_NAME) as conn:
            missing = conn.execute(
                "SELECT COUNT(*) FROM files WHERE missing_since IS NOT NULL"
            ).fetchone()[0]
            assert missing == 0, "Nothing should be marked missing on partial error"
    finally:
        os.chmod(bad_sub, 0o755)  # restore for cleanup


# ---------------------------------------------------------------------------
# Additional: case-insensitive extension matching
# ---------------------------------------------------------------------------

def test_case_insensitive_extensions(tmp_path: pathlib.Path):
    """Extensions are matched case-insensitively."""
    root = tmp_path / "media"
    root.mkdir()
    _make_file(root, "upper.JPG", _PHOTO_CONTENT_A)
    _make_file(root, "mixed.JpEg", _PHOTO_CONTENT_B)
    _make_file(root, "video.MP4", _VIDEO_CONTENT_A)

    result = scan(root, tmp_path / DB_NAME)
    assert result.photos == 2
    assert result.videos == 1


# ---------------------------------------------------------------------------
# Additional: symlinks not followed
# ---------------------------------------------------------------------------

def test_symlinks_not_followed(tmp_path: pathlib.Path):
    """Symlinks to files/dirs are not followed."""
    root = tmp_path / "media"
    root.mkdir()
    real_file = _make_file(root, "real.jpg", _PHOTO_CONTENT_A)

    # Create a symlink
    os.symlink(real_file, root / "link.jpg")

    result = scan(root, tmp_path / DB_NAME)
    # Only the real file should be counted (symlink is skipped)
    assert result.photos == 1


# ---------------------------------------------------------------------------
# Additional: empty directory
# ---------------------------------------------------------------------------

def test_empty_directory(tmp_path: pathlib.Path):
    """An empty directory produces zero counts."""
    root = tmp_path / "media"
    root.mkdir()
    result = scan(root, tmp_path / DB_NAME)
    assert result.photos == 0
    assert result.videos == 0
    assert result.duplicates == 0
    assert result.total_size == 0


# ---------------------------------------------------------------------------
# Additional: total size calculation
# ---------------------------------------------------------------------------

def test_total_size(media_dir: pathlib.Path, tmp_path: pathlib.Path):
    """Total size sums all file sizes."""
    result = scan(media_dir, tmp_path / DB_NAME)
    assert result.total_size > 0

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        total = conn.execute(
            "SELECT COALESCE(SUM(size_bytes), 0) FROM files"
        ).fetchone()[0]
        assert total == result.total_size
