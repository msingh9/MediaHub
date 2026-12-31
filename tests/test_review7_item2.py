"""Test for REVIEW7 item 2: TimeoutError handling."""

from __future__ import annotations

import json
import pathlib
import socket
import threading
import types

import pytest

from mediahub.db import connection, init_db
from mediahub.describe import OllamaUnavailable, ask_ollama, run_describe


DB_NAME = "test_review7_item2.db"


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
# 2a: a slow server gives TimeoutError, not OllamaUnavailable
# ---------------------------------------------------------------------------


def test_slow_server_is_not_ollama_unavailable():
    """A local server that waits longer than timeout raises TimeoutError."""

    def slow_handler(sock):
        # Read the request but never respond
        sock.recv(4096)
        import time
        time.sleep(10)
        sock.close()

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 19996))
    sock.listen(1)
    sock.settimeout(5)

    def serve():
        try:
            conn, _ = sock.accept()
        except socket.timeout:
            return
        slow_handler(conn)

    t = threading.Thread(target=serve, daemon=True)
    t.start()

    try:
        with pytest.raises(TimeoutError):
            ask_ollama(
                "http://127.0.0.1:19996", "test", "hi", [], timeout=1
            )
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# 2b: three TimeoutErrors in a row delete rows and raise RuntimeError
# ---------------------------------------------------------------------------


def test_three_timeouts_delete_and_raise(tmp_path):
    """Three consecutive TimeoutErrors delete error rows and raise RuntimeError."""
    db = tmp_path / DB_NAME
    init_db(db)

    with connection(db) as conn:
        for i in range(5):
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
    for i in range(5):
        d = preview_base / str(i + 1)
        d.mkdir(parents=True, exist_ok=True)
        (d / "0.jpg").write_bytes(b"\xff\xd8\xff\xe0")

    call_count = [0]

    def ask_timeout(*a, **k):
        call_count[0] += 1
        raise TimeoutError("timed out")

    with connection(db) as conn:
        settings = types.SimpleNamespace(
            ollama_url="http://x",
            describe_model="test-model",
        )
        with pytest.raises(RuntimeError) as exc_info:
            run_describe(conn, tmp_path, settings, None, ask_timeout)
        assert "Ollama has stopped answering" in str(exc_info.value)

    with connection(db) as conn:
        error_rows = conn.execute(
            "SELECT COUNT(*) FROM stage_status "
            "WHERE stage = 'describe' AND status = 'error'"
        ).fetchone()[0]
        assert error_rows == 0


# ---------------------------------------------------------------------------
# 2c: non-TimeoutError resets the count
# ---------------------------------------------------------------------------


def test_non_timeout_resets_count(tmp_path):
    """A non-TimeoutError resets the timeout counter."""
    db = tmp_path / DB_NAME
    init_db(db)

    with connection(db) as conn:
        for i in range(5):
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
    for i in range(5):
        d = preview_base / str(i + 1)
        d.mkdir(parents=True, exist_ok=True)
        (d / "0.jpg").write_bytes(b"\xff\xd8\xff\xe0")

    call_count = [0]

    def ask_mixed(*a, **k):
        call_count[0] += 1
        if call_count[0] <= 2:
            raise TimeoutError("timed out")
        elif call_count[0] <= 4:
            raise ValueError("bad json")
        raise TimeoutError("timed out")

    with connection(db) as conn:
        settings = types.SimpleNamespace(
            ollama_url="http://x",
            describe_model="test-model",
        )
        done, failed = run_describe(conn, tmp_path, settings, None, ask_mixed)
        assert done == 0
        assert failed == 5

    # The reset worked: assets 4,5 are TimeoutErrors but count never
    # reached 3 (reset by asset 3's ValueError), so no RuntimeError.
    with connection(db) as conn:
        error_rows = conn.execute(
            "SELECT COUNT(*) FROM stage_status "
            "WHERE stage = 'describe' AND status = 'error'"
        ).fetchone()[0]
        assert error_rows == 5
