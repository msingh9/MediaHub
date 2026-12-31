"""Tests for src/mediahub/stages.py (Milestone 2)."""

from __future__ import annotations

import pathlib

import pytest

from mediahub.db import connection, init_db
from mediahub.stages import assets_needing, mark_done, mark_error

DB_NAME = "test_stages.db"


@pytest.fixture
def db(tmp_path: pathlib.Path):
    """Create a fresh database with assets and files tables."""
    db_path = tmp_path / DB_NAME
    init_db(db_path)

    with connection(db_path) as conn:
        conn.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) "
            "VALUES (1, 'fp1', 'photo', 100, '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) "
            "VALUES (2, 'fp2', 'photo', 200, '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) "
            "VALUES (3, 'fp3', 'video', 300, '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO files (id, asset_id, root, path, size_bytes, mtime_ns, last_seen_at) "
            "VALUES (1, 1, '/root', '/root/p1.jpg', 100, 0, '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO files (id, asset_id, root, path, size_bytes, mtime_ns, last_seen_at) "
            "VALUES (2, 2, '/root', '/root/p2.jpg', 200, 0, '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO files (id, asset_id, root, path, size_bytes, mtime_ns, last_seen_at) "
            "VALUES (3, 3, '/root', '/root/v1.mp4', 300, 0, '2026-01-01T00:00:00+00:00')"
        )

    yield db_path

    if db_path.exists():
        db_path.unlink()
    for ext in ("-wal", "-shm"):
        w = tmp_path / (DB_NAME + ext)
        if w.exists():
            w.unlink()


# ---------------------------------------------------------------------------
# assets_needing tests
# ---------------------------------------------------------------------------


def test_no_status_rows_all_need(db: pathlib.Path):
    """When no stage_status rows exist, all assets are returned."""
    with connection(db) as conn:
        ids = assets_needing(conn, "prepare", "edge=1024;frames=8")
    assert ids == [1, 2, 3]


def test_done_asset_excluded(db: pathlib.Path):
    """An asset already marked done is not returned."""
    with connection(db) as conn:
        mark_done(conn, 1, "prepare", "edge=1024;frames=8")
    with connection(db) as conn:
        ids = assets_needing(conn, "prepare", "edge=1024;frames=8")
    assert ids == [2, 3]


def test_different_version_included(db: pathlib.Path):
    """An asset with a different version is returned."""
    with connection(db) as conn:
        mark_done(conn, 1, "prepare", "edge=512;frames=4")
    with connection(db) as conn:
        ids = assets_needing(conn, "prepare", "edge=1024;frames=8")
    assert ids == [1, 2, 3]


def test_error_with_few_attempts_included(db: pathlib.Path):
    """An error with < 3 attempts is returned."""
    with connection(db) as conn:
        mark_error(conn, 1, "prepare", "edge=1024;frames=8", "bad file")
    with connection(db) as conn:
        ids = assets_needing(conn, "prepare", "edge=1024;frames=8")
    assert ids == [1, 2, 3]


def test_error_with_three_attempts_excluded(db: pathlib.Path):
    """An error with >= 3 attempts is not returned."""
    with connection(db) as conn:
        mark_error(conn, 1, "prepare", "edge=1024;frames=8", "bad")
    with connection(db) as conn:
        mark_error(conn, 1, "prepare", "edge=1024;frames=8", "bad")
    with connection(db) as conn:
        mark_error(conn, 1, "prepare", "edge=1024;frames=8", "bad")
    with connection(db) as conn:
        ids = assets_needing(conn, "prepare", "edge=1024;frames=8")
    assert 1 not in ids


def test_limit_cuts_results(db: pathlib.Path):
    """A limit caps the returned asset IDs."""
    with connection(db) as conn:
        ids = assets_needing(conn, "prepare", "edge=1024;frames=8", limit=2)
    assert ids == [1, 2]


def test_missing_asset_excluded(db: pathlib.Path):
    """An asset whose file is missing is not returned."""
    with connection(db) as conn:
        conn.execute(
            "UPDATE files SET missing_since = '2026-01-02' WHERE id = 1"
        )
    with connection(db) as conn:
        ids = assets_needing(conn, "prepare", "edge=1024;frames=8")
    assert 1 not in ids
    assert 2 in ids
    assert 3 in ids


def test_missing_asset_with_old_version_excluded(db: pathlib.Path):
    """A missing asset with an old version is not returned.

    The parentheses around the OR part ensure the missing-assets
    filter applies to the whole condition, not just the second
    disjunct.
    """
    with connection(db) as conn:
        # Set version to old value
        mark_done(conn, 1, "prepare", "edge=512;frames=4")
        # Then make the file missing
        conn.execute(
            "UPDATE files SET missing_since = '2026-01-02' WHERE id = 1"
        )
    with connection(db) as conn:
        ids = assets_needing(conn, "prepare", "edge=1024;frames=8")
    assert 1 not in ids, "Missing asset with old version must be excluded"
    assert 2 in ids
    assert 3 in ids


# ---------------------------------------------------------------------------
# mark_done tests
# ---------------------------------------------------------------------------


def test_mark_done_inserts_row(db: pathlib.Path):
    """mark_done inserts a stage_status row when none exists."""
    with connection(db) as conn:
        mark_done(conn, 1, "prepare", "edge=1024;frames=8")
    with connection(db) as conn:
        row = conn.execute(
            "SELECT status, version FROM stage_status WHERE asset_id = 1"
        ).fetchone()
    assert row == ("done", "edge=1024;frames=8")


def test_mark_done_updates_existing(db: pathlib.Path):
    """mark_done updates an existing row when status is not done."""
    with connection(db) as conn:
        mark_error(conn, 1, "prepare", "edge=1024;frames=8", "old error")
    with connection(db) as conn:
        mark_done(conn, 1, "prepare", "edge=512;frames=4")
    with connection(db) as conn:
        row = conn.execute(
            "SELECT status, version FROM stage_status WHERE asset_id = 1"
        ).fetchone()
    assert row == ("done", "edge=512;frames=4")


# ---------------------------------------------------------------------------
# mark_error tests
# ---------------------------------------------------------------------------


def test_mark_error_same_version_increments(db: pathlib.Path):
    """Same version increments attempts; different version starts at 1."""
    with connection(db) as conn:
        mark_error(conn, 1, "prepare", "edge=1024;frames=8", "err1")
    with connection(db) as conn:
        mark_error(conn, 1, "prepare", "edge=1024;frames=8", "err2")
    with connection(db) as conn:
        row = conn.execute(
            "SELECT attempts, error FROM stage_status WHERE asset_id = 1"
        ).fetchone()
    assert row[0] == 2, "Attempts should be 2 for same version"
    assert "err2" in row[1]


def test_mark_error_different_version_resets(db: pathlib.Path):
    """Different version resets attempts to 1."""
    with connection(db) as conn:
        mark_error(conn, 1, "prepare", "edge=1024;frames=8", "err1")
    with connection(db) as conn:
        mark_error(conn, 1, "prepare", "edge=512;frames=4", "err2")
    with connection(db) as conn:
        row = conn.execute(
            "SELECT attempts, version FROM stage_status WHERE asset_id = 1"
        ).fetchone()
    assert row[0] == 1, "Attempts should be 1 for different version"
    assert row[1] == "edge=512;frames=4"


# ---------------------------------------------------------------------------
# assets_needing: prepare-status filter for non-prepare stages
# ---------------------------------------------------------------------------


def test_unprepared_asset_excluded_from_embed(db: pathlib.Path):
    """An asset whose prepare row does not exist is not returned for embed."""
    with connection(db) as conn:
        mark_done(conn, 3, "prepare", "edge=1024;frames=8")
    with connection(db) as conn:
        ids = assets_needing(conn, "embed", "model=v1")
    assert 1 not in ids
    assert 2 not in ids
    assert 3 in ids


def test_failed_prepare_asset_excluded_from_embed(db: pathlib.Path):
    """An asset whose prepare failed is not returned for embed."""
    with connection(db) as conn:
        mark_error(conn, 2, "prepare", "edge=1024;frames=8", "bad file")
        mark_done(conn, 3, "prepare", "edge=1024;frames=8")
    with connection(db) as conn:
        ids = assets_needing(conn, "embed", "model=v1")
    assert 1 not in ids
    assert 2 not in ids
    assert 3 in ids
