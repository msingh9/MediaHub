"""Test for REVIEW7 item 4: num_predict, done_reason, second-ask prompt."""

from __future__ import annotations

import json
import pathlib
import types

import pytest

from mediahub.db import connection, init_db
from mediahub.describe import ask_ollama, describe_asset, parse_answer


DB_NAME = "test_review7_item4.db"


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
# 4a: done_reason == "length" raises ValueError
# ---------------------------------------------------------------------------


def test_done_reason_length_raises_value_error(tmp_path):
    """A reply with done_reason 'length' raises ValueError."""
    from http.server import HTTPServer, BaseHTTPRequestHandler
    from threading import Thread

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            resp = {
                "message": {"role": "assistant", "content": '{"caption":"x","tags":["x"],"visible_text":""}'},
                "done_reason": "length",
            }
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode())
        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 19995), Handler)
    t = Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with pytest.raises(ValueError) as exc_info:
            ask_ollama("http://127.0.0.1:19995", "test", "hi", [])
        assert "cut off" in str(exc_info.value).lower()
    finally:
        server.shutdown()


# ---------------------------------------------------------------------------
# 4b: second ask includes the extra sentence
# ---------------------------------------------------------------------------


def test_second_ask_has_length_limit_sentence(tmp_path):
    """When parse_answer fails, the retry prompt includes the length hint."""
    db = tmp_path / DB_NAME
    init_db(db)

    with connection(db) as conn:
        conn.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) "
            "VALUES (1, 'fp1', 'photo', 1, 'x')",
        )
        conn.execute(
            "INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at) "
            "VALUES (1, '/r', '/r/p.jpg', 1, 1, 'x')",
        )
        conn.execute(
            "INSERT INTO previews VALUES (1, 0, NULL, 'previews/1/0.jpg')",
        )
        conn.execute(
            "INSERT INTO stage_status (asset_id, stage, status, version, updated_at) "
            "VALUES (1, 'prepare', 'done', 'v', 'x')",
        )

    preview_dir = tmp_path / "previews" / "1"
    preview_dir.mkdir(parents=True)
    (preview_dir / "0.jpg").write_bytes(b"\xff\xd8\xff\xe0")

    prompts_captured = []

    def capture_ask(url, model, prompt, image_paths, **k):
        prompts_captured.append(prompt)
        if len(prompts_captured) == 1:
            return "not json"
        return json.dumps({
            "caption": "ok",
            "tags": ["ok"],
            "visible_text": "",
        })

    with connection(db) as conn:
        settings = types.SimpleNamespace(
            ollama_url="http://x",
            describe_model="test-model",
        )
        describe_asset(conn, tmp_path, settings, 1, capture_ask)

    assert len(prompts_captured) == 2
    assert "Keep visible_text under 500 characters." in prompts_captured[1]
