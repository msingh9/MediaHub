"""Test for REVIEW7 item 7: run_describe prints average seconds."""

from __future__ import annotations

import json
import pathlib
import types
import time

import pytest

from mediahub.db import connection, init_db
from mediahub.describe import run_describe


DB_NAME = "test_review7_item7.db"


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


def test_run_describe_prints_average(tmp_path, capsys):
    """run_describe prints 'Average: X.Xs/asset' at the end."""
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

    def fake_ask(*a, **k):
        return json.dumps({
            "caption": "desc",
            "tags": ["tag1"],
            "visible_text": "",
        })

    with connection(db) as conn:
        settings = types.SimpleNamespace(
            ollama_url="http://x",
            describe_model="test-model",
        )
        done, failed = run_describe(
            conn, tmp_path, settings, None, fake_ask
        )
    assert (done, failed) == (3, 0)

    captured = capsys.readouterr()
    assert "Average:" in captured.out
    assert "s/asset" in captured.out
