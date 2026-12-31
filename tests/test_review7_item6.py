"""Test for REVIEW7 item 6: search excludes missing files in SQL."""

from __future__ import annotations

import pathlib
import sys

import pytest

from mediahub.db import connection, init_db


DB_NAME = "test_review7_item6.db"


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


def test_search_excludes_missing_in_sql(tmp_path):
    """Search excludes assets whose files are all missing, via EXISTS."""
    from mediahub.cli import main
    import subprocess

    project_dir = tmp_path / "project"
    project_dir.mkdir()
    data_dir = project_dir / "data"
    data_dir.mkdir()
    (project_dir / "mediahub.toml").write_text('data_dir = "data"\n')
    db = data_dir / "mediahub.db"
    init_db(db)

    test_file = data_dir / "p.jpg"
    test_file.write_bytes(b"\xff\xd8\xff\xe0")

    with connection(db) as conn:
        # Asset 1: file present
        conn.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) "
            "VALUES (1, 'fp1', 'photo', 100, 'x')",
        )
        conn.execute(
            "INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at) "
            "VALUES (1, '/r', ?, 100, 1, 'x')",
            (str(test_file.resolve()),),
        )
        conn.execute(
            "INSERT INTO search (rowid, caption, tags, visible_text) "
            "VALUES (1, 'A present asset', 'present', '')",
        )

        # Asset 2: file missing
        conn.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) "
            "VALUES (2, 'fp2', 'photo', 100, 'x')",
        )
        conn.execute(
            "INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at, missing_since) "
            "VALUES (2, '/r', '/r/missing.jpg', 100, 1, 'x', 'x')",
        )
        conn.execute(
            "INSERT INTO search (rowid, caption, tags, visible_text) "
            "VALUES (2, 'A missing asset', 'missing', '')",
        )

    result = subprocess.run(
        [sys.executable, "-m", "mediahub.cli", "search", "asset"],
        capture_output=True, text=True, cwd=project_dir,
    )
    assert result.returncode == 0
    assert "A present asset" in result.stdout
    assert "A missing asset" not in result.stdout
