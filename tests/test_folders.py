"""Tests for folders.py and Jobs."""

from __future__ import annotations

import pathlib
import sqlite3
import time

import pytest

from mediahub.db import connection, init_db
from mediahub.folders import check, add, remove, listed
from mediahub.jobs import Jobs
from mediahub.people import Problem


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_db(tmp_path: pathlib.Path) -> tuple[pathlib.Path, sqlite3.Connection]:
    db = tmp_path / "folders.db"
    init_db(db)
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) VALUES (1, 'fp1', 'photo', 100, 'x')")
    conn.execute("INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at) VALUES (1, '/root', '/root/p.jpg', 100, 1, 'x')")
    conn.commit()
    return db, conn


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------


def test_check_valid_path(tmp_path: pathlib.Path):
    """check returns the resolved path for a valid folder outside data_dir."""
    # Create a sibling directory that is NOT inside tmp_path
    outside = tmp_path.parent / "mediahub_test_valid"
    outside.mkdir(exist_ok=True)
    result = check(str(outside), tmp_path)
    assert result == outside.resolve()
    # Cleanup
    import shutil
    shutil.rmtree(str(outside), ignore_errors=True)


def test_check_empty_raises(tmp_path: pathlib.Path):
    """check raises Problem for empty string."""
    with pytest.raises(Problem):
        check("", tmp_path)


def test_check_relative_raises(tmp_path: pathlib.Path):
    """check raises Problem for a relative path."""
    with pytest.raises(Problem):
        check("relative/path", tmp_path)


def test_check_not_a_directory_raises(tmp_path: pathlib.Path):
    """check raises Problem for a file path."""
    file = tmp_path / "notadir"
    file.write_text("x")
    with pytest.raises(Problem):
        check(str(file), tmp_path)


def test_check_no_permission_raises(tmp_path: pathlib.Path):
    """check raises Problem for a folder without read permission."""
    outside = tmp_path.parent / "mediahub_test_noperm"
    outside.mkdir(exist_ok=True)
    outside.chmod(0o000)
    try:
        with pytest.raises(Problem):
            check(str(outside), tmp_path)
    finally:
        outside.chmod(0o755)
        import shutil
        shutil.rmtree(str(outside), ignore_errors=True)


def test_check_self_data_raises(tmp_path: pathlib.Path):
    """check raises Problem if folder holds MediaHub's data."""
    # tmp_path itself should raise because it IS the data dir
    with pytest.raises(Problem):
        check(str(tmp_path), tmp_path)


# ---------------------------------------------------------------------------
# add
# ---------------------------------------------------------------------------


def test_add_creates_entry(tmp_path: pathlib.Path):
    """add inserts a folder into the list."""
    db, conn = _make_db(tmp_path)
    outside = tmp_path.parent / "mediahub_test_add"
    outside.mkdir(exist_ok=True)
    add(conn, outside)
    conn.commit()
    row = conn.execute("SELECT path FROM folders WHERE path = ?", (str(outside),)).fetchone()
    assert row is not None
    import shutil
    shutil.rmtree(str(outside), ignore_errors=True)


def test_add_duplicate_raises(tmp_path: pathlib.Path):
    """add raises Problem for an already-listed folder."""
    db, conn = _make_db(tmp_path)
    outside = tmp_path.parent / "mediahub_test_dup"
    outside.mkdir(exist_ok=True)
    add(conn, outside)
    conn.commit()
    with pytest.raises(Problem):
        add(conn, outside)
    import shutil
    shutil.rmtree(str(outside), ignore_errors=True)


# ---------------------------------------------------------------------------
# remove
# ---------------------------------------------------------------------------


def test_remove_works(tmp_path: pathlib.Path):
    """remove takes a folder off the list."""
    db, conn = _make_db(tmp_path)
    outside = tmp_path.parent / "mediahub_test_rem"
    outside.mkdir(exist_ok=True)
    add(conn, outside)
    conn.commit()
    remove(conn, str(outside))
    conn.commit()
    row = conn.execute("SELECT path FROM folders WHERE path = ?", (str(outside),)).fetchone()
    assert row is None
    import shutil
    shutil.rmtree(str(outside), ignore_errors=True)


def test_remove_unknown_raises(tmp_path: pathlib.Path):
    """remove raises Problem for an unknown folder."""
    db, conn = _make_db(tmp_path)
    with pytest.raises(Problem):
        remove(conn, "/nonexistent/folder_xyz")


# ---------------------------------------------------------------------------
# listed
# ---------------------------------------------------------------------------


def test_listed_returns_folders(tmp_path: pathlib.Path):
    """listed returns all folders with counts."""
    db, conn = _make_db(tmp_path)
    outside = tmp_path.parent / "mediahub_test_listed"
    outside.mkdir(exist_ok=True)
    add(conn, outside)
    conn.commit()
    result = listed(conn)
    assert len(result) == 1
    assert result[0]["path"] == str(outside)
    import shutil
    shutil.rmtree(str(outside), ignore_errors=True)


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


def _wait(jobs: Jobs) -> dict:
    for _ in range(100):
        if jobs.status()["running"] is None:
            break
        time.sleep(0.05)
    return jobs.status()


def test_jobs_run_one_after_another(tmp_path: pathlib.Path):
    jobs = Jobs(tmp_path, command=["bash", "-c"])
    jobs.add("sleep 0.3; echo one >> " + str(tmp_path / "out"))
    jobs.add("echo two >> " + str(tmp_path / "out"))
    jobs.add("echo two >> " + str(tmp_path / "out"))  # already waiting, so it runs once
    assert len(jobs.status()["waiting"]) == 1
    assert _wait(jobs)["last"]["result"] == "done"
    assert (tmp_path / "out").read_text() == "one\ntwo\n"


def test_jobs_failure_keeps_the_error(tmp_path: pathlib.Path):
    jobs = Jobs(tmp_path, command=["bash", "-c"])
    jobs.add("echo Error: no luck; echo more; exit 1")
    last = _wait(jobs)["last"]
    assert (last["result"], last["text"]) == ("failed", "Error: no luck")


def test_jobs_stop(tmp_path: pathlib.Path):
    jobs = Jobs(tmp_path, command=["bash", "-c"])
    jobs.add("exec sleep 20")
    jobs.add("echo never > " + str(tmp_path / "never"))
    time.sleep(0.3)
    jobs.stop()
    assert _wait(jobs)["last"]["result"] == "stopped"
    assert not (tmp_path / "never").exists()


def test_remove_hides_items_but_keeps_shared_ones(tmp_path: pathlib.Path):
    db, conn = _make_db(tmp_path)
    add(conn, pathlib.Path("/root"))
    assert listed(conn)[0]["photos"] == 1
    remove(conn, "/root")
    assert conn.execute("SELECT missing_since IS NOT NULL FROM files").fetchone()[0] == 1
