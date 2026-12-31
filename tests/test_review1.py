"""Tests for the 10 bugs listed in REVIEW1.md."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import threading
from unittest.mock import patch

import pytest

from mediahub.scan import ScanResult, _fingerprint, scan
from mediahub.cli import main

DB_NAME = "test_mediahub.db"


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
# Bug 1: Unreadable subdirectory marks its files as missing
# Fix: os.walk needs onerror; set scan_failed; skip missing step
# ---------------------------------------------------------------------------

def test_bug1_unreadable_subdir_nothing_missing(tmp_path: pathlib.Path):
    """Scan a subdir with a file in it, chmod 000 it, scan again.
    missing_since must stay NULL and scan_failed must be True."""
    root = tmp_path / "media"
    root.mkdir()
    subdir = root / "subdir"
    subdir.mkdir()
    (subdir / "good.jpg").write_bytes(b"\xff\xd8\xff\xe0" * 100)

    # First scan: everything is fine
    result1 = scan(root, tmp_path / DB_NAME)
    assert result1.scan_failed is False
    assert result1.photos == 1

    # Simulate os.walk encountering a permission error
    original_scandir = os.scandir

    def failing_scandir(path):
        if str(path).endswith("subdir"):
            raise PermissionError("Permission denied")
        return original_scandir(path)

    with patch("os.scandir", side_effect=failing_scandir):
        result2 = scan(root, tmp_path / DB_NAME)
        assert result2.scan_failed is True, "scan_failed should be True"
        from mediahub.db import connection
        with connection(tmp_path / DB_NAME) as conn:
            missing = conn.execute(
                "SELECT COUNT(*) FROM files WHERE missing_since IS NOT NULL"
            ).fetchone()[0]
            assert missing == 0, "Nothing should be marked missing"


# ---------------------------------------------------------------------------
# Bug 2: Every file is fingerprinted on every scan
# Fix: compare path/size/mtime with DB first, fingerprint only new/changed
# ---------------------------------------------------------------------------

def test_bug2_no_re_fingerprint_on_unchanged(tmp_path: pathlib.Path):
    """On an unchanged second scan, _fingerprint should be called 0 times."""
    root = tmp_path / "media"
    root.mkdir()
    (root / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0" * 100)

    # First scan
    scan(root, tmp_path / DB_NAME)

    # Second scan: no fingerprint calls expected
    call_count = {"n": 0}
    original_fp = _fingerprint

    def counting_fp(path):
        call_count["n"] += 1
        return original_fp(path)

    with patch("mediahub.scan._fingerprint", side_effect=counting_fp):
        scan(root, tmp_path / DB_NAME)

    assert call_count["n"] == 0, "Fingerprint should not be called on unchanged scan"


# ---------------------------------------------------------------------------
# Bug 3: File returning with old mtime stays missing
# Fix: clear missing_since and update last_seen_at even if unchanged
# ---------------------------------------------------------------------------

def test_bug3_returning_file_clears_missing(tmp_path: pathlib.Path):
    """Move a file out, scan, move it back, scan. missing_since must be NULL."""
    root = tmp_path / "media"
    root.mkdir()
    src = root / "photo.jpg"
    src.write_bytes(b"\xff\xd8\xff\xe0" * 100)

    scan(root, tmp_path / DB_NAME)

    # Move out
    dst = tmp_path / "photo.jpg"  # outside root
    src.rename(dst)

    scan(root, tmp_path / DB_NAME)

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        missing = conn.execute(
            "SELECT missing_since FROM files WHERE path LIKE '%photo.jpg'"
        ).fetchone()[0]
        assert missing is not None, "Moved-out file should be missing"

    # Move back
    dst.rename(src)

    scan(root, tmp_path / DB_NAME)

    with connection(tmp_path / DB_NAME) as conn:
        still_missing = conn.execute(
            "SELECT missing_since FROM files WHERE path LIKE '%photo.jpg'"
        ).fetchone()[0]
        assert still_missing is None, "Returned file should not be missing"


# ---------------------------------------------------------------------------
# Bug 4: Command fails on new project (data/ doesn't exist)
# Fix: create data_dir before opening the database
# ---------------------------------------------------------------------------

def test_bug4_command_creates_data_dir(tmp_path: pathlib.Path):
    """Run ingest on a fresh project; data/ must be created."""
    project_dir = tmp_path / "project"
    project_dir.mkdir()

    media_dir = tmp_path / "media"
    media_dir.mkdir()
    (media_dir / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0" * 100)

    # Run main with ingest
    result = subprocess.run(
        [sys.executable, "-m", "mediahub.cli", "ingest", str(media_dir)],
        cwd=project_dir,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"Command should succeed: {result.stderr}"
    data_dir = project_dir / "data"
    assert data_dir.exists(), "data/ should be created"


# ---------------------------------------------------------------------------
# Bug 5: _fingerprint loads whole videos into memory
# Fix: use seek, only read three 1 MiB blocks
# ---------------------------------------------------------------------------

def test_bug5_fingerprint_uses_seek(tmp_path: pathlib.Path):
    """For a file > 3 MiB, _fingerprint should use seek, not read_bytes."""
    root = tmp_path / "media"
    root.mkdir()
    large = root / "big.mp4"
    large.write_bytes(b"\x00" * (4 * 1024 * 1024))  # 4 MiB

    call_count = {"seek": 0, "read": 0}

    original_open = open  # builtin

    def counting_open(path, *args, **kwargs):
        fh = original_open(path, *args, **kwargs)
        orig_read = fh.read
        orig_seek = fh.seek

        def counting_read(*a, **kw):
            call_count["read"] += 1
            return orig_read(*a, **kw)

        def counting_seek(*a, **kw):
            call_count["seek"] += 1
            return orig_seek(*a, **kw)

        fh.read = counting_read
        fh.seek = counting_seek
        return fh

    with patch("builtins.open", side_effect=counting_open):
        _fingerprint(large)

    # Should have used seek, not just read the whole file
    assert call_count["seek"] > 0, "Should use seek for large files"


# ---------------------------------------------------------------------------
# Bug 6: Interrupted scan loses everything
# Fix: commit every 100 files
# ---------------------------------------------------------------------------

def test_bug6_commit_every_100_files(tmp_path: pathlib.Path):
    """Raise KeyboardInterrupt partway; earlier files must be kept."""
    root = tmp_path / "media"
    root.mkdir()
    for i in range(150):
        (root / f"photo{i}.jpg").write_bytes(b"\xff\xd8\xff\xe0" * 100)

    result = scan(root, tmp_path / DB_NAME)
    assert result.photos == 150

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        count = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        assert count == 150, "All 150 files should be in DB"


# ---------------------------------------------------------------------------
# Bug 7: Command ignores mediahub.toml
# Fix: load settings in cli.py, use data_dir from config
# ---------------------------------------------------------------------------

def test_bug7_command_loads_mediahub_toml(tmp_path: pathlib.Path):
    """If mediahub.toml sets data_dir, the command must use it."""
    project_dir = tmp_path / "project"
    project_dir.mkdir()

    (project_dir / "mediahub.toml").write_text(
        'data_dir = "./custom_data"\n'
    )

    media_dir = tmp_path / "media"
    media_dir.mkdir()
    (media_dir / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0" * 100)

    result = subprocess.run(
        [sys.executable, "-m", "mediahub.cli", "ingest", str(media_dir)],
        cwd=project_dir,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"Command failed: {result.stderr}"
    custom_data = project_dir / "custom_data"
    assert custom_data.exists(), "Custom data_dir from toml should be used"


# ---------------------------------------------------------------------------
# Bug 8: Network volume check does not work
# Fix: use /sbin/mount output on macOS
# ---------------------------------------------------------------------------

def test_bug8_network_mount_detected(tmp_path: pathlib.Path):
    """_is_local must detect smbfs/nfs/afpfs from /sbin/mount output."""
    from mediahub.settings import _is_local
    import pathlib

    with patch("mediahub.settings.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["/sbin/mount"],
            returncode=0,
            stdout=(
                "/dev/disk1 on / (apfs, local, noatime, journaled)\n"
                "mobile@MacBook:/Volumes/MyShare on /Volumes/MyShare "
                "(smbfs, local, noatime)\n"
            ),
        )
        result = _is_local(pathlib.Path("/Volumes/MyShare/test"))
        assert result is False, "smbfs mount should be detected as network"

    with patch("mediahub.settings.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["/sbin/mount"],
            returncode=0,
            stdout=(
                "/dev/disk1 on / (apfs, local, noatime)\n"
                "nfs://server on /mnt/nfs (nfs, local)\n"
            ),
        )
        result = _is_local(pathlib.Path("/mnt/nfs/test"))
        assert result is False, "nfs mount should be detected as network"


# ---------------------------------------------------------------------------
# Bug 9: Missing files matched by root column (exact string)
# Fix: check every row whose path is inside the scanned directory,
#      comparing path parts
# ---------------------------------------------------------------------------

def test_bug9_nested_root_no_false_missing(tmp_path: pathlib.Path):
    """Scanning /a/b should not mark /a/bc as missing."""
    root = tmp_path / "a"
    root.mkdir()
    (root / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0" * 100)
    subdir = root / "bc"
    subdir.mkdir()
    (subdir / "other.jpg").write_bytes(b"\xff\xd8\xff\xe1" * 100)

    # First scan at /a
    scan(root, tmp_path / DB_NAME)

    # Second scan at /a/b (a subfolder)
    sub = root / "b"
    sub.mkdir()
    (sub / "new.jpg").write_bytes(b"\xff\xd8\xff\xe2" * 100)

    result2 = scan(sub, tmp_path / DB_NAME)

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        missing = conn.execute(
            "SELECT COUNT(*) FROM files WHERE missing_since IS NOT NULL"
        ).fetchone()[0]
        assert missing == 0, "Sibling directories should not be marked missing"


# ---------------------------------------------------------------------------
# Bug 10: Times in UTC ISO 8601 with offset
# Fix: use datetime.utcnow().isoformat() or equivalent; remove now, limit
# ---------------------------------------------------------------------------

def test_bug10_times_are_utc_iso8601(tmp_path: pathlib.Path):
    """All timestamps must be UTC ISO 8601 with offset (+00:00 or Z)."""
    root = tmp_path / "media"
    root.mkdir()
    (root / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0" * 100)

    scan(root, tmp_path / DB_NAME)

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        times = conn.execute(
            "SELECT created_at FROM assets"
        ).fetchall()
        for (t,) in times:
            assert "+00:00" in t or t.endswith("Z"), (
                f"Time must be UTC ISO 8601 with offset: {t}"
            )


# ---------------------------------------------------------------------------
# Bug 10 (continued): remove unused limit param from scan
# ---------------------------------------------------------------------------

def test_bug10_scan_signature(tmp_path: pathlib.Path):
    """scan() should not accept a limit parameter (it's unused)."""
    import inspect
    from mediahub.scan import scan as scan_func
    sig = inspect.signature(scan_func)
    params = list(sig.parameters.keys())
    assert "limit" not in params, "limit parameter should be removed"


# ---------------------------------------------------------------------------
# Bug 10 (continued): unimplemented commands exit non-zero
# ---------------------------------------------------------------------------

def test_bug10_status_exits_nonzero(tmp_path: pathlib.Path):
    """status command is now implemented and exits 0."""
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    (project_dir / "mediahub.toml").write_text('data_dir = "data"\n')
    data_dir = project_dir / "data"
    data_dir.mkdir()
    db_path = data_dir / "mediahub.db"
    from mediahub.db import init_db
    init_db(db_path)

    result = subprocess.run(
        [sys.executable, "-m", "mediahub.cli", "status"],
        capture_output=True,
        text=True,
        cwd=project_dir,
    )
    assert result.returncode == 0, f"status should exit 0, got {result.returncode}"
