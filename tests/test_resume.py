"""Tests for resume behaviour after KeyboardInterrupt (Milestone 5)."""

from __future__ import annotations

import json
import pathlib
import sqlite3
import types

import pytest

import numpy as np
from PIL import Image

from mediahub.db import connection, init_db
from mediahub.describe import run_describe
from mediahub.embed import run_embed
from mediahub.prepare import run_prepare
from mediahub.scan import scan

DB_NAME = "test_resume.db"


@pytest.fixture(autouse=True)
def _clean_db(tmp_path: pathlib.Path):
    """Remove test DB before and after each test."""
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


def _setup_assets(tmp_path: pathlib.Path, count: int) -> pathlib.Path:
    """Create *count* photo assets that have passed prepare and embed."""
    db = tmp_path / DB_NAME
    init_db(db)

    preview_base = tmp_path / "previews"

    with connection(db) as conn:
        for i in range(count):
            aid = i + 1
            fp = "fp" + str(aid)
            conn.execute(
                "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) "
                "VALUES (?, ?, 'photo', 1, 'x')",
                (aid, fp),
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

            preview_dir = preview_base / str(aid)
            preview_dir.mkdir(parents=True, exist_ok=True)
            (preview_dir / "0.jpg").write_bytes(b"\xff\xd8\xff\xe0")

    return db


# ---------------------------------------------------------------------------
# Test 1: KeyboardInterrupt mid-run, second run resumes correctly
# ---------------------------------------------------------------------------


def test_keyboard_interrupt_resume(tmp_path):
    """ask raises KeyboardInterrupt on the 3rd asset. Two are described.

    A second run describes exactly the other three, and ask is not
    called again for the first two.
    """
    db = _setup_assets(tmp_path, 5)

    call_count = [0]

    def interrupt_on_three(*a, **k):
        call_count[0] += 1
        if call_count[0] == 3:
            raise KeyboardInterrupt("user cancelled")
        return json.dumps({
            "caption": "desc",
            "tags": ["tag1"],
            "visible_text": "",
        })

    # First run: interrupts on the 3rd asset
    with connection(db) as conn:
        settings = types.SimpleNamespace(
            ollama_url="http://x",
            describe_model="test-model",
        )
        caught = False
        try:
            run_describe(conn, tmp_path, settings, None, interrupt_on_three)
        except KeyboardInterrupt:
            caught = True
        assert caught

    # After first run: assets 1 and 2 should be done
    with connection(db) as conn:
        done = conn.execute(
            "SELECT COUNT(*) FROM stage_status "
            "WHERE stage='describe' AND status='done'"
        ).fetchone()[0]
        assert done == 2

    # Second run: only assets 3, 4, 5 are described
    ask_ok_count = [0]

    def ask_ok(*a, **k):
        ask_ok_count[0] += 1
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
            conn, tmp_path, settings, None, ask_ok
        )

    assert (done, failed) == (3, 0)
    assert ask_ok_count[0] == 3  # only 3 calls for the remaining assets


# ---------------------------------------------------------------------------
# Test 2: second run is a no-op, new photo gets processed
# ---------------------------------------------------------------------------

GOOD = json.dumps({"caption": "desc", "tags": ["tag1"], "visible_text": ""})


class CountingEmbedder:
    calls = 0
    def __init__(self, name="x"): pass
    def embed_images(self, paths):
        CountingEmbedder.calls += len(paths)
        v = np.zeros(768, dtype=np.float32); v[0] = 1.0
        return [v for _ in paths]


def ingest(media, db, data_dir, asked):
    s = types.SimpleNamespace(ollama_url="x", describe_model="m", embed_model="e",
                              preview_max_edge=256, max_video_frames=8)
    def ask(*a, **k):
        asked.append(1)
        return GOOD
    scan(media, db)
    with connection(db) as conn:
        run_prepare(conn, data_dir, s, None)
        run_embed(conn, data_dir, s, None, CountingEmbedder)
        run_describe(conn, data_dir, s, None, ask)
        return conn.execute("SELECT asset_id, stage, status, updated_at FROM stage_status ORDER BY 1, 2").fetchall()


def photo(path, color):
    Image.new("RGB", (64, 64), color).save(path)


def test_second_run_does_nothing_and_new_photo_is_added(tmp_path):
    media = tmp_path / "media"; media.mkdir()
    data = tmp_path / "data"; data.mkdir()
    db = data / "m.db"
    photo(media / "a.jpg", "red"); photo(media / "b.jpg", "blue")
    CountingEmbedder.calls = 0
    asked = []
    first = ingest(media, db, data, asked)
    assert len(first) == 6 and {r[2] for r in first} == {"done"}
    assert (CountingEmbedder.calls, len(asked)) == (2, 2)
    assert ingest(media, db, data, asked) == first
    assert (CountingEmbedder.calls, len(asked)) == (2, 2)
    photo(media / "c.jpg", "green")
    third = ingest(media, db, data, asked)
    assert len(third) == 9 and third[:6] == first
    assert (CountingEmbedder.calls, len(asked)) == (3, 3)
