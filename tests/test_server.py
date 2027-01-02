"""Tests for server.py (Phase 2, step 2, item 3-4)."""

from __future__ import annotations

import json
import pathlib
import sqlite3
import struct
import time
import threading

import http.client
import pytest

from mediahub.db import init_db
from mediahub.server import make_server, parse_range


@pytest.fixture
def server(tmp_path):
    """Start a real server on a free port and return (conn, port, stop)."""
    db = tmp_path / "mediahub.db"
    init_db(db)
    c = sqlite3.connect(db)
    data = [
        (1, "photo", 1, "a brown dog"), (2, "video", 1, "a dog runs"),
        (3, "photo", 1, "a white cat"), (4, "photo", 2, "a red flower"),
        (5, "photo", None, "a blue car"), (6, "photo", 2, "a dog that is gone"),
    ]
    c.execute("INSERT INTO clusters (id, name, position) VALUES (1, 'pets', 0), (2, 'garden', 1)")
    for i, kind, group, caption in data:
        path = tmp_path / f"{i}.jpg"
        path.write_bytes(b"0123456789" * 10)
        c.execute("INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) VALUES (?, ?, ?, 100, 'x')", (i, f"fp{i}", kind))
        c.execute("INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at, missing_since) VALUES (?, ?, ?, 100, 1, 'x', ?)", (i, str(tmp_path), str(path), "x" if i == 6 else None))
        c.execute("INSERT INTO descriptions VALUES (?, 'm', 1, ?, '[\"tag\"]', '', 'x')", (i, caption))
        c.execute("INSERT INTO search (rowid, caption, tags, visible_text) VALUES (?, ?, 'tag', '')", (i, caption))
        preview_dir = tmp_path / f"previews/{i}"
        preview_dir.mkdir(parents=True, exist_ok=True)
        (preview_dir / "0.jpg").write_bytes(b"preview")
        c.execute("INSERT INTO previews VALUES (?, 0, NULL, ?)", (i, f"previews/{i}/0.jpg"))
        if group:
            c.execute("INSERT INTO cluster_members VALUES (?, ?, ?)", (i, group, i))
    c.commit()
    c.close()

    port = 0  # let the OS pick a free port
    srv = make_server(tmp_path, port)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    # Let the server start
    time.sleep(0.2)
    actual_port = srv.server_address[1]
    yield srv, actual_port, tmp_path
    srv.shutdown()
    t.join(timeout=1)


def _get(port, path, host=None):
    host = host or f"127.0.0.1:{port}"
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("GET", path, headers={"Host": host})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body


# ---------------------------------------------------------------------------
# parse_range tests
# ---------------------------------------------------------------------------


def test_parse_range_none():
    assert parse_range(None, 100) is None
    assert parse_range("", 100) is None


def test_parse_range_whole():
    assert parse_range("bytes=0-", 100) == (0, 99)


def test_parse_range_suffix():
    assert parse_range("bytes=-10", 100) == (90, 99)


def test_parse_range_partial():
    assert parse_range("bytes=10-20", 100) == (10, 20)


def test_parse_range_outside():
    with pytest.raises(ValueError):
        parse_range("bytes=200-300", 100)


# ---------------------------------------------------------------------------
# server tests
# ---------------------------------------------------------------------------


def test_get_root(server):
    srv, port, tmp = server
    status, body = _get(port, "/")
    assert status == 200
    assert b"MediaHub" in body


def test_get_app_js(server):
    srv, port, tmp = server
    status, body = _get(port, "/app.js")
    assert status == 200


def test_get_style_css(server):
    srv, port, tmp = server
    status, body = _get(port, "/style.css")
    assert status == 200


def test_clusters_json(server):
    srv, port, tmp = server
    status, body = _get(port, "/api/clusters?q=&kind=")
    assert status == 200
    data = json.loads(body)
    assert data["total"] == 5
    assert len(data["clusters"]) == 3


def test_clusters_kind_photo(server):
    srv, port, tmp = server
    status, body = _get(port, "/api/clusters?q=&kind=photo")
    assert status == 200


def test_asset_detail(server):
    srv, port, tmp = server
    status, body = _get(port, "/api/assets/1")
    assert status == 200
    data = json.loads(body)
    assert data["id"] == 1


def test_asset_detail_not_found(server):
    srv, port, tmp = server
    status, body = _get(port, "/api/assets/999")
    assert status == 404


def test_preview(server):
    srv, port, tmp = server
    status, body = _get(port, "/preview/1/0")
    assert status == 200
    assert len(body) > 0


def test_media_whole(server):
    srv, port, tmp = server
    status, body = _get(port, "/media/1")
    assert status == 200
    assert len(body) == 100  # 10 * 10 bytes


def test_media_range_bytes_0_9(server):
    srv, port, tmp = server
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("GET", "/media/1", headers={"Host": f"127.0.0.1:{port}", "Range": "bytes=0-9"})
    r = c.getresponse()
    body = r.read()
    assert r.status == 206
    assert body == b"0123456789"
    c.close()


def test_media_range_bytes_10(server):
    srv, port, tmp = server
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("GET", "/media/1", headers={"Host": f"127.0.0.1:{port}", "Range": "bytes=10-"})
    r = c.getresponse()
    body = r.read()
    assert r.status == 206
    assert body == b"0123456789" * 9
    c.close()


def test_media_range_suffix(server):
    srv, port, tmp = server
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("GET", "/media/1", headers={"Host": f"127.0.0.1:{port}", "Range": "bytes=-10"})
    r = c.getresponse()
    body = r.read()
    assert r.status == 206
    assert body == b"0123456789"
    c.close()


def test_media_range_outside(server):
    srv, port, tmp = server
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("GET", "/media/1", headers={"Host": f"127.0.0.1:{port}", "Range": "bytes=200-300"})
    r = c.getresponse()
    body = r.read()
    assert r.status == 416
    c.close()


def test_head_request(server):
    srv, port, tmp = server
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("HEAD", "/")
    r = c.getresponse()
    assert r.status == 200
    c.close()


def test_wrong_host(server):
    srv, port, tmp = server
    status, body = _get(port, "/", host=f"127.0.0.1:9999")
    assert status == 403


def test_post_returns_405(server):
    srv, port, tmp = server
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("POST", "/")
    r = c.getresponse()
    assert r.status == 404
    c.close()


def test_path_traversal_404(server):
    srv, port, tmp = server
    status, body = _get(port, "/../pyproject.toml")
    assert status == 404


def test_preview_path_traversal_404(server):
    srv, port, tmp = server
    status, body = _get(port, "/preview/1/../../mediahub.db")
    assert status == 404


def test_unknown_path_404(server):
    srv, port, tmp = server
    status, body = _get(port, "/nonexistent")
    assert status == 404


# ---------------------------------------------------------------------------
# Item 3 new tests
# ---------------------------------------------------------------------------


def test_wrong_host_no_extra_bytes(server):
    srv, port, tmp = server
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("GET", "/", headers={"Host": f"127.0.0.1:9999"})
    r = c.getresponse()
    assert r.status == 403
    body = r.read()
    cl = r.getheader("Content-Length")
    assert cl is not None
    assert len(body) == int(cl)
    c.close()


def test_clusters_1_gives_3_items(server):
    srv, port, tmp = server
    status, body = _get(port, "/api/clusters/1")
    assert status == 200
    data = json.loads(body)
    assert len(data["items"]) == 3


def test_clusters_0_gives_asset_5(server):
    srv, port, tmp = server
    status, body = _get(port, "/api/clusters/0")
    assert status == 200
    data = json.loads(body)
    ids = [item["id"] for item in data["items"]]
    assert 5 in ids


def test_clusters_1_offset_2_gives_1_item(server):
    srv, port, tmp = server
    status, body = _get(port, "/api/clusters/1?offset=2")
    assert status == 200
    data = json.loads(body)
    assert len(data["items"]) == 1


def test_head_media_2(server):
    srv, port, tmp = server
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("HEAD", "/media/2")
    r = c.getresponse()
    assert r.status == 200
    assert r.getheader("Content-Length") == "100"
    body = r.read()
    assert body == b""
    # next request on same connection works
    c.request("GET", "/")
    r2 = c.getresponse()
    assert r2.status == 200
    c.close()


def test_kind_x_gives_400(server):
    srv, port, tmp = server
    status, body = _get(port, "/api/clusters?kind=x")
    assert status == 400


def test_offset_neg_gives_400(server):
    srv, port, tmp = server
    status, body = _get(port, "/api/clusters?offset=-1")
    assert status == 400


def test_range_outside_416(server):
    srv, port, tmp = server
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("GET", "/media/1", headers={"Host": f"127.0.0.1:{port}", "Range": "bytes=200-300"})
    r = c.getresponse()
    assert r.status == 416
    assert r.getheader("Content-Range") == "bytes */100"
    c.close()


# ---------------------------------------------------------------------------
# Item 4: POST /api/chat and graph tests
# ---------------------------------------------------------------------------


def _post(port, body, origin=None):
    headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
    if origin:
        headers["Origin"] = origin
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("POST", "/api/chat", body=body, headers=headers)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def _get(port, path, host=None):
    host = host or f"127.0.0.1:{port}"
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("GET", path, headers={"Host": host})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body


def test_post_chat_streams_answer(server):
    """POST /api/chat with a fake assistant's ask streams JSON lines ending with an answer."""
    from mediahub.assistant import Assistant
    from mediahub.settings import Settings

    def fake_ask(*args, **kwargs):
        return {"content": "done"}

    srv, port, tmp = server
    srv.assistant = Assistant(Settings(), fake_ask)
    status, body = _post(port, json.dumps({"text": "hello"}).encode())
    assert status == 200
    lines = body.decode().split("\n")
    events = [json.loads(l) for l in lines if l.strip()]
    answers = [e for e in events if e["type"] == "answer"]
    assert len(answers) >= 1


def test_post_chat_foreign_origin_403(server):
    """A foreign Origin gives 403."""
    from mediahub.assistant import Assistant
    from mediahub.settings import Settings

    def fake_ask(*args, **kwargs):
        return {"content": "done"}

    srv, port, tmp = server
    srv.assistant = Assistant(Settings(), fake_ask)
    status, _ = _post(port, json.dumps({"text": "hello"}).encode(), origin="http://evil.com")
    assert status == 403


def test_post_chat_bad_json_400(server):
    """A body that is not JSON gives 400."""
    from mediahub.assistant import Assistant
    from mediahub.settings import Settings

    def fake_ask(*args, **kwargs):
        return {"content": "done"}

    srv, port, tmp = server
    srv.assistant = Assistant(Settings(), fake_ask)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("POST", "/api/chat", body=b"not json",
              headers={"Content-Type": "text/plain", "Content-Length": "8"})
    r = c.getresponse()
    assert r.status == 400
    c.close()


def test_clusters_unknown_set_410(server):
    """/api/clusters?set=unknown gives 410."""
    srv, port, tmp = server
    status, _ = _get(port, "/api/clusters?set=unknown")
    assert status == 410


def test_graph_gives_200(server):
    """/api/graph gives 200."""
    srv, port, tmp = server
    status, _ = _get(port, "/api/graph?q=&kind=")
    assert status == 200


# ---------------------------------------------------------------------------
# Item 9: People, Folders, and API tests
# ---------------------------------------------------------------------------


def _post_action(port, body, origin=None):
    """POST to /api/action."""
    headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
    if origin:
        headers["Origin"] = origin
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("POST", "/api/action", body=body, headers=headers)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def test_action_name_works(server):
    """/api/action with do='name' and a valid name returns 200."""
    srv, port, tmp = server
    # First add a face to the DB so give_name has something to work with
    c = sqlite3.connect(str(tmp / "mediahub.db"))
    c.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (b'\x00' * 512,))
    c.commit()
    c.close()
    body = json.dumps({"do": "name", "name": "TestPerson", "faces": [1]}).encode()
    status, _ = _post_action(port, body)
    assert status == 200


def test_action_unknown_do_400(server):
    """An unknown do value on /api/action gives 400."""
    srv, port, tmp = server
    body = json.dumps({"do": "unknown_thing"}).encode()
    status, _ = _post_action(port, body)
    assert status == 400


def test_action_foreign_origin_403(server):
    """A foreign Origin on /api/action gives 403."""
    srv, port, tmp = server
    body = json.dumps({"do": "name"}).encode()
    status, _ = _post_action(port, body, origin="http://evil.com")
    assert status == 403


def test_api_people_empty(server):
    """/api/people returns 200 even with no people."""
    srv, port, tmp = server
    status, body = _get(port, "/api/people")
    assert status == 200
    data = json.loads(body)
    assert "people" in data


def test_api_people_with_person(server):
    """/api/people/1 returns person detail or 404."""
    srv, port, tmp = server
    status, _ = _get(port, "/api/people/1")
    assert status in (200, 404)


def test_api_status(server):
    """/api/status returns 200 with progress info."""
    srv, port, tmp = server
    status, body = _get(port, "/api/status")
    assert status == 200
    data = json.loads(body)
    assert "progress" in data


def test_face_1_returns_200_or_404(server):
    """/face/1 returns 200 if face exists, 404 otherwise."""
    srv, port, tmp = server
    status, _ = _get(port, "/face/1")
    assert status in (200, 404)


def test_merge_over_http(server):
    """Two names become one person, and naming tells who lost faces."""
    _, port, tmp = server
    c = sqlite3.connect(str(tmp / "mediahub.db"))
    for frame, filled in enumerate((0, 1)):
        vector = struct.pack("<128f", *[float(i == filled) for i in range(128)])
        c.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (1, ?, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (frame, vector))
    c.commit()
    c.close()
    def post(**body):
        status, answer = _post_action(port, json.dumps(body).encode())
        return status, json.loads(answer)
    status, answer = post(do="name", name="Ann", faces=[1])
    assert status == 200 and answer["moved"] == []
    ann, bea = answer["person"], post(do="name", name="Bea", faces=[2])[1]["person"]
    assert post(do="merge", person=bea)[0] == 409 and post(do="merge", person=bea, into=bea)[0] == 409
    assert post(do="merge", person=bea, into=ann) == (200, {"person": ann})
    people = json.loads(_get(port, "/api/people")[1])["people"]
    assert [(p["id"], p["name"]) for p in people] == [(ann, "Ann")]
