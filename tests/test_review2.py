"""Tests for REVIEW3.md items 1–7."""

from __future__ import annotations

import os
import pathlib
import stat
import subprocess
import sys
import time

import pytest

from mediahub.scan import ScanResult, scan

DB_NAME = "test_review2.db"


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
# Test 1: Unreadable file among good files (REVIEW3 item 1)
# ---------------------------------------------------------------------------

def test_unreadable_file_among_good(tmp_path: pathlib.Path):
    """An unreadable file should be recorded as error, not stop the scan."""
    root = tmp_path / "media"
    root.mkdir()

    good = root / "good.jpg"
    good.write_bytes(b"\xff\xd8\xff\xe0" * 100)

    bad = root / "bad.jpg"
    bad.write_bytes(b"secret")
    os.chmod(bad, 0o000)

    try:
        result = scan(root, tmp_path / DB_NAME)
        assert result.photos == 2
        assert result.scan_failed is True
        assert any("bad.jpg" in str(p) for p, _ in result.errors)
    finally:
        os.chmod(bad, 0o644)


# ---------------------------------------------------------------------------
# Test 2: Directory error – check scan_failed, errors, and missing_since
# (REVIEW3 item 2)
# ---------------------------------------------------------------------------

def test_directory_error_nothing_marked_missing(tmp_path: pathlib.Path):
    """A subdirectory error must set scan_failed, record an error, and
    prevent any file from being marked missing."""
    root = tmp_path / "media"
    root.mkdir()

    good = root / "good.jpg"
    good.write_bytes(b"\xff\xd8\xff\xe0" * 100)

    # First scan: everything is fine
    result1 = scan(root, tmp_path / DB_NAME)
    assert result1.photos == 1

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        missing1 = conn.execute(
            "SELECT COUNT(*) FROM files WHERE missing_since IS NOT NULL"
        ).fetchone()[0]
        assert missing1 == 0

    # Delete the good file and add an unreadable subdir
    good.unlink()
    bad_dir = root / "noperm"
    bad_dir.mkdir()
    os.chmod(bad_dir, 0o000)

    try:
        result2 = scan(root, tmp_path / DB_NAME)
        assert result2.scan_failed is True
        assert len(result2.errors) > 0
        with connection(tmp_path / DB_NAME) as conn:
            missing2 = conn.execute(
                "SELECT COUNT(*) FROM files WHERE missing_since IS NOT NULL"
            ).fetchone()[0]
            assert missing2 == 0
    finally:
        os.chmod(bad_dir, 0o755)


# ---------------------------------------------------------------------------
# Test 3: Stored times are real UTC even when TZ != UTC
# (REVIEW3 item 3)
# ---------------------------------------------------------------------------

def test_stored_times_are_real_utc(tmp_path: pathlib.Path, monkeypatch):
    """Times stored in the DB must end in '+00:00' (UTC)
    regardless of the process TZ env var."""
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    root = tmp_path / "media"
    root.mkdir()
    good = root / "photo.jpg"
    good.write_bytes(b"\xff\xd8\xff\xe0" * 100)

    result = scan(root, tmp_path / DB_NAME)
    assert result.photos == 1

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        row = conn.execute(
            "SELECT last_seen_at FROM files WHERE path=?",
            (str(good),),
        ).fetchone()
        last_seen = row[0]
        assert last_seen.endswith("+00:00") or last_seen.endswith("Z"), \
            f"Expected UTC time, got: {last_seen}"


# ---------------------------------------------------------------------------
# Test 4: Duplicate count is 1 on both scans
# (REVIEW3 item 4)
# ---------------------------------------------------------------------------

def test_duplicate_count_on_two_scans(tmp_path: pathlib.Path):
    """Two identical scans of the same files must both report duplicates == 1."""
    root = tmp_path / "media"
    root.mkdir()
    content = b"\xff\xd8\xff\xe0" * 100
    (root / "a.jpg").write_bytes(content)
    (root / "b.jpg").write_bytes(content)  # same content → 1 dup

    r1 = scan(root, tmp_path / DB_NAME)
    assert r1.duplicates == 1

    r2 = scan(root, tmp_path / DB_NAME)
    assert r2.duplicates == 1


# ---------------------------------------------------------------------------
# Test 5: last_seen_at changes for an unchanged file
# (REVIEW3 item 5)
# ---------------------------------------------------------------------------

def test_last_seen_at_changes_for_unchanged(tmp_path: pathlib.Path):
    """Scanning an unchanged file twice must update last_seen_at each time."""
    root = tmp_path / "media"
    root.mkdir()
    good = root / "photo.jpg"
    good.write_bytes(b"\xff\xd8\xff\xe0" * 100)

    scan(root, tmp_path / DB_NAME)

    from mediahub.db import connection
    with connection(tmp_path / DB_NAME) as conn:
        first = conn.execute(
            "SELECT last_seen_at FROM files WHERE path=?",
            (str(good),),
        ).fetchone()[0]
        assert first is not None

    time.sleep(1.1)  # ensure a real time difference

    scan(root, tmp_path / DB_NAME)

    with connection(tmp_path / DB_NAME) as conn:
        second = conn.execute(
            "SELECT last_seen_at FROM files WHERE path=?",
            (str(good),),
        ).fetchone()[0]
        assert second > first


# ---------------------------------------------------------------------------
# Test 6: ingest DIR --limit 5 is accepted
# (REVIEW3 item 6)
# ---------------------------------------------------------------------------

def test_ingest_limit_accepted(tmp_path: pathlib.Path):
    """The CLI must accept 'ingest DIR --limit N' without error."""
    root = tmp_path / "media"
    root.mkdir()
    (root / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0" * 100)

    result = subprocess.run(
        [sys.executable, "-m", "mediahub.cli", "ingest", str(root), "--limit", "5"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
