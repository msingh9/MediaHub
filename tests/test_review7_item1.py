"""Test for REVIEW7 item 1: KeyboardInterrupt handling in run_describe."""

from __future__ import annotations

import json
import pathlib
import types

import pytest

from mediahub.db import connection, init_db
from mediahub.describe import run_describe


DB_NAME = "test_review7_item1.db"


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


def test_keyboardinterrupt_stops_run(tmp_path):
    """An ask that raises KeyboardInterrupt makes run_describe raise it,
    and there is no 'describe' row in stage_status."""
    db = tmp_path / DB_NAME
    init_db(db)

    with connection(db) as conn:
        for i in range(3):
            aid = i + 1
            conn.execute(
                "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) "
                "VALUES (?, 'fp' || ?, 'photo', 1, 'x')",
                (aid, aid),
            )
            conn.execute(
                "INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at) "
                "VALUES (?, '/r', '/r/p" + str(aid) + ".jpg', 1, 1, 'x')",
                (aid,),
            )
            conn.execute(
                "INSERT INTO previews VALUES (?, 0, NULL, 'previews/" + str(aid) + "/0.jpg')",
                (aid,),
            )
            conn.execute(
                "INSERT INTO stage_status (asset_id, stage, status, version, updated_at) "
                "VALUES (?, 'prepare', 'done', 'v', 'x')",
                (aid,),
            )

    preview_base = tmp_path / "previews"
    for i in range(3):
        d = preview_base / str(i + 1)
        d.mkdir(parents=True, exist_ok=True)
        (d / "0.jpg").write_bytes(b"\xff\xd8\xff\xe0")

    def ask_that_kicb(*a, **k):
        raise KeyboardInterrupt("user interrupt")

    with connection(db) as conn:
        settings = types.SimpleNamespace(
            ollama_url="http://x",
            describe_model="test-model",
        )
        with pytest.raises(KeyboardInterrupt):
            run_describe(conn, tmp_path, settings, None, ask_that_kicb)

    with connection(db) as conn:
        describe_rows = conn.execute(
            "SELECT COUNT(*) FROM stage_status "
            "WHERE stage='describe' AND status='done'"
        ).fetchone()[0]
        assert describe_rows == 0
