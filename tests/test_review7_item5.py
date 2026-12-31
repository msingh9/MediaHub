"""Test for REVIEW7 item 5: show column indices and video dimensions."""

from __future__ import annotations

import pathlib
import sys
import types

import pytest

from mediahub.db import connection, init_db


DB_NAME = "test_review7_item5.db"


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


def test_show_prints_date_location_camera_visible_text(tmp_path):
    """show prints correct date, location, camera, visible_text."""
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
        conn.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at, "
            "taken_at, taken_at_source, latitude, longitude, camera) "
            "VALUES (1, 'fp1', 'photo', 100, 'x', "
            "'2024-06-15T10:30:00', 'exif', 48.8566, 2.3522, 'Canon EOS')",
        )
        conn.execute(
            "INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at) "
            "VALUES (1, '/r', ?, 100, 1, 'x')",
            (str(test_file.resolve()),),
        )
        conn.execute(
            "INSERT INTO descriptions (asset_id, model, prompt_version, caption, tags, visible_text, created_at) "
            "VALUES (1, 'm', 1, 'A sunset.', '[\"sunset\"]', 'Hello World', 'x')",
        )
        conn.execute(
            "INSERT INTO search (rowid, caption, tags, visible_text) "
            "VALUES (1, 'A sunset.', 'sunset', 'Hello World')",
        )

    result = subprocess.run(
        [sys.executable, "-m", "mediahub.cli", "show", str(test_file.resolve())],
        capture_output=True, text=True, cwd=project_dir,
    )
    assert result.returncode == 0
    assert "2024-06-15" in result.stdout
    assert "48.8566" in result.stdout
    assert "2.3522" in result.stdout
    assert "Canon EOS" in result.stdout
    assert "Hello World" in result.stdout
