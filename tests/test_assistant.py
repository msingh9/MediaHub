"""Tests for assistant.py (Phase 2, step 2, item 7)."""

from __future__ import annotations

import json
import pathlib
import sqlite3
import threading
import time

import http.client
import pytest

from mediahub.assistant import Assistant, AssistantUnavailable
from mediahub.db import init_db


def _make_conn(tmp_path: pathlib.Path) -> sqlite3.Connection:
    db = tmp_path / "m.db"
    init_db(db)
    c = sqlite3.connect(db)
    for i in range(1, 4):
        c.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) VALUES (?, ?, 'photo', 100, 'x')",
            (i, f"fp{i}"),
        )
        c.execute(
            "INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at, missing_since) VALUES (?, ?, ?, 100, 1, 'x', ?)",
            (i, str(tmp_path), str(tmp_path / f"{i}.jpg"), None),
        )
        c.execute(
            "INSERT INTO descriptions (asset_id, model, prompt_version, caption, tags, visible_text, created_at) VALUES (?, 'm', 1, 'desc', '[]', '', 'x')",
            (i,),
        )
        c.execute(
            "INSERT INTO search (rowid, caption, tags, visible_text) VALUES (?, 'desc', '[]', '')",
            (i,),
        )
    c.commit()
    return c


def _settings():
    class S:
        describe_model = "qwen3.6"
        embed_model = "embed"
        ollama_url = "http://localhost:11434"
    return S()


class _FakeAsk:
    """A callable that returns items from a list in order."""

    def __init__(self, items: list) -> None:
        self._items = items
        self._i = 0

    def __call__(self, *args, **kwargs):
        item = self._items[self._i]
        self._i += 1
        return item


# ---------------------------------------------------------------------------


def test_keyword_search_then_show(tmp_path):
    """keyword_search then show gives a show event whose set works with result()."""
    conn = _make_conn(tmp_path)
    # Add "dog" to descriptions so keyword_search finds items
    conn.execute("UPDATE descriptions SET caption = 'a dog' WHERE asset_id = 1")
    conn.execute("UPDATE search SET caption = 'a dog' WHERE rowid = 1")
    conn.commit()
    # Model returns keyword_search first, then show
    ask = _FakeAsk([
        {"content": "", "tool_calls": [
            {"function": {"name": "keyword_search", "arguments": {"words": "dog"}}},
        ]},
        {"content": "", "tool_calls": [
            {"function": {"name": "show", "arguments": {"set": "s1"}}},
        ]},
        {"content": "Here you go."},
    ])
    a = Assistant(_settings(), ask)
    events = list(a.reply(conn, None, "dog", []))
    show_ev = [e for e in events if e["type"] == "show"]
    assert len(show_ev) == 1
    token = show_ev[0]["set"]
    ids = a.result(token)
    assert ids is not None
    assert len(ids) > 0
    conn.close()


def test_narrow(tmp_path):
    """narrow keeps only part of a set."""
    conn = _make_conn(tmp_path)
    ask = _FakeAsk([
        {"content": "", "tool_calls": [
            {"function": {"name": "keyword_search", "arguments": {"words": "test"}}},
        ]},
        {"content": "", "tool_calls": [
            {"function": {"name": "narrow", "arguments": {"set": "s1", "kind": "photo"}}},
        ]},
        {"content": "Done.", "tool_calls": [
            {"function": {"name": "show", "arguments": {"set": "s2"}}},
        ]},
        {"content": "Narrowed."},
    ])
    a = Assistant(_settings(), ask)
    events = list(a.reply(conn, None, "narrow", []))
    steps = [e for e in events if e["type"] == "step"]
    assert len(steps) >= 2
    conn.close()


def test_combine_and(tmp_path):
    """combine with and keeps items in both sets."""
    conn = _make_conn(tmp_path)
    ask = _FakeAsk([
        {"content": "", "tool_calls": [
            {"function": {"name": "keyword_search", "arguments": {"words": "a"}}},
        ]},
        {"content": "", "tool_calls": [
            {"function": {"name": "keyword_search", "arguments": {"words": "b"}}},
        ]},
        {"content": "", "tool_calls": [
            {"function": {"name": "combine", "arguments": {"a": "s1", "b": "s2", "how": "and"}}},
        ]},
        {"content": "Done.", "tool_calls": [
            {"function": {"name": "show", "arguments": {"set": "s3"}}},
        ]},
        {"content": "Combined."},
    ])
    a = Assistant(_settings(), ask)
    events = list(a.reply(conn, None, "combine", []))
    steps = [e for e in events if e["type"] == "step"]
    assert len(steps) >= 3
    conn.close()


def test_pick_ignores_unknown(tmp_path):
    """pick ignores unknown ids."""
    conn = _make_conn(tmp_path)
    ask = _FakeAsk([
        {"content": "", "tool_calls": [
            {"function": {"name": "keyword_search", "arguments": {"words": "a"}}},
        ]},
        {"content": "", "tool_calls": [
            {"function": {"name": "pick", "arguments": {"ids": [1, 999, 3]}}},
        ]},
        {"content": "Done.", "tool_calls": [
            {"function": {"name": "show", "arguments": {"set": "s2"}}},
        ]},
        {"content": "Picked."},
    ])
    a = Assistant(_settings(), ask)
    events = list(a.reply(conn, None, "pick", []))
    assert any(e["type"] == "show" for e in events)
    conn.close()


def test_unknown_set_does_not_end_turn(tmp_path):
    """An unknown set name does not end the turn."""
    conn = _make_conn(tmp_path)
    ask = _FakeAsk([
        {"content": "", "tool_calls": [
            {"function": {"name": "show", "arguments": {"set": "nonexistent"}}},
        ]},
        {"content": "Nothing found.", "tool_calls": [
            {"function": {"name": "show", "arguments": {"set": "all"}}},
        ]},
        {"content": "Shown."},
    ])
    a = Assistant(_settings(), ask)
    events = list(a.reply(conn, None, "bad set", []))
    answers = [e for e in events if e["type"] == "answer"]
    assert len(answers) == 1
    conn.close()


def test_empty_set_not_shown(tmp_path):
    """An empty set is not shown."""
    conn = _make_conn(tmp_path)
    ask = _FakeAsk([
        {"content": "", "tool_calls": [
            {"function": {"name": "keyword_search", "arguments": {"words": "zzzzz"}}},
        ]},
        {"content": "Nothing found.", "tool_calls": [
            {"function": {"name": "show", "arguments": {"set": "s1"}}},
        ]},
        {"content": "Empty."},
    ])
    a = Assistant(_settings(), ask)
    events = list(a.reply(conn, None, "nothing", []))
    shows = [e for e in events if e["type"] == "show"]
    assert len(shows) == 0
    conn.close()


def test_second_message_uses_same_conversation(tmp_path):
    """A second message with the same conversation can use s1."""
    conn = _make_conn(tmp_path)
    ask = _FakeAsk([
        {"content": "", "tool_calls": [
            {"function": {"name": "keyword_search", "arguments": {"words": "dog"}}},
        ]},
        {"content": "", "tool_calls": [
            {"function": {"name": "show", "arguments": {"set": "s1"}}},
        ]},
        {"content": "Shown."},
        {"content": "", "tool_calls": [
            {"function": {"name": "narrow", "arguments": {"set": "s1", "kind": "photo"}}},
        ]},
        {"content": "Done.", "tool_calls": [
            {"function": {"name": "show", "arguments": {"set": "s2"}}},
        ]},
        {"content": "Narrowed."},
    ])
    a = Assistant(_settings(), ask)
    key = "myconv"
    events1 = list(a.reply(conn, key, "dog", []))
    events2 = list(a.reply(conn, key, "narrow", []))
    answers = [e for e in events2 if e["type"] == "answer"]
    assert len(answers) == 1
    conn.close()


def test_assistant_unavailable_gives_error(tmp_path):
    """AssistantUnavailable from ask gives an error event."""
    conn = _make_conn(tmp_path)
    def bad_ask(*args, **kwargs):
        raise AssistantUnavailable("Ollama not running")
    a = Assistant(_settings(), bad_ask)
    events = list(a.reply(conn, None, "hello", []))
    errors = [e for e in events if e["type"] == "error"]
    assert len(errors) == 1
    assert "Ollama" in errors[0]["text"]
    conn.close()


def test_endless_tool_calls_gives_error(tmp_path):
    """Endless tool calls end with an error event."""
    conn = _make_conn(tmp_path)
    def loop_ask(*args, **kwargs):
        return {"content": "", "tool_calls": [
            {"function": {"name": "keyword_search", "arguments": {"words": "x"}}},
        ]}
    a = Assistant(_settings(), loop_ask)
    events = list(a.reply(conn, None, "loop", []))
    errors = [e for e in events if e["type"] == "error"]
    assert len(errors) == 1
    conn.close()


# ---------------------------------------------------------------------------
# Server-level tests for POST /api/chat
# ---------------------------------------------------------------------------


def _make_test_db(data_dir: pathlib.Path) -> sqlite3.Connection:
    db = data_dir / "mediahub.db"
    init_db(db)
    c = sqlite3.connect(db)
    for i in range(1, 4):
        c.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) VALUES (?, ?, 'photo', 100, 'x')",
            (i, f"fp{i}"),
        )
        c.execute(
            "INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at, missing_since) VALUES (?, ?, ?, 100, 1, 'x', ?)",
            (i, str(data_dir), str(data_dir / f"{i}.jpg"), None),
        )
        c.execute(
            "INSERT INTO descriptions (asset_id, model, prompt_version, caption, tags, visible_text, created_at) VALUES (?, 'm', 1, 'desc', '[]', '', 'x')",
            (i,),
        )
        c.execute(
            "INSERT INTO search (rowid, caption, tags, visible_text) VALUES (?, 'desc', '[]', '')",
            (i,),
        )
    c.commit()
    return c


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


def test_post_chat_streams_answer(tmp_path):
    """POST /api/chat with a fake assistant's ask streams JSON lines ending with an answer."""
    # Create DB at the path the server expects: data_dir / "mediahub.db"
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    conn = _make_test_db(data_dir)
    conn.close()

    def fake_ask(*args, **kwargs):
        return {"content": "done"}

    from mediahub.server import make_server
    s = make_server(data_dir, 0, assistant=Assistant(_settings(), fake_ask))
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    time.sleep(0.2)
    port = s.server_address[1]
    try:
        status, body = _post(port, json.dumps({"text": "hello"}).encode())
        assert status == 200
        lines = body.decode().split("\n")
        events = [json.loads(l) for l in lines if l.strip()]
        answers = [e for e in events if e["type"] == "answer"]
        assert len(answers) >= 1
    finally:
        s.shutdown()
        t.join(timeout=1)


def test_post_chat_foreign_origin_403(tmp_path):
    """A foreign Origin gives 403."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    conn = _make_test_db(data_dir)
    conn.close()

    def fake_ask(*args, **kwargs):
        return {"content": "done"}

    from mediahub.server import make_server
    s = make_server(data_dir, 0, assistant=Assistant(_settings(), fake_ask))
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    time.sleep(0.2)
    port = s.server_address[1]
    try:
        status, _ = _post(port, json.dumps({"text": "hello"}).encode(), origin="http://evil.com")
        assert status == 403
    finally:
        s.shutdown()
        t.join(timeout=1)


def test_post_chat_bad_json_400(tmp_path):
    """A body that is not JSON gives 400."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    conn = _make_test_db(data_dir)
    conn.close()

    def fake_ask(*args, **kwargs):
        return {"content": "done"}

    from mediahub.server import make_server
    s = make_server(data_dir, 0, assistant=Assistant(_settings(), fake_ask))
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    time.sleep(0.2)
    port = s.server_address[1]
    try:
        status, _ = _post(port, b"not json")
        assert status == 400
    finally:
        s.shutdown()
        t.join(timeout=1)


def _call(name, **args):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def _events(tmp_path, *answers, text="only the photos"):
    conn, ask = _make_conn(tmp_path), _FakeAsk(list(answers))
    helper = Assistant(_settings(), ask=ask)
    return helper, list(helper.reply(conn, None, text, [1, 2, 3]))


def test_a_forgotten_show_is_reminded(tmp_path):
    """The model counts but forgets to show: after a reminder the page still changes."""
    helper, events = _events(tmp_path, _call("narrow", set="all", kind="photo"), {"content": "There are 3."},
                             _call("show", set="s1"), {"content": "Here are 3 photos."})
    assert [e["type"] for e in events] == ["step", "step", "show", "answer"]
    assert helper.result(events[2]["set"]) == [1, 2, 3] and events[-1]["text"] == "Here are 3 photos."


def test_a_request_changes_the_page_even_when_the_model_never_shows(tmp_path):
    helper, events = _events(tmp_path, _call("narrow", set="all", kind="photo"), {"content": "There are 3."}, {"content": "As I said."})
    assert [e["type"] for e in events] == ["step", "step", "show", "answer"]
    assert helper.result(events[2]["set"]) == [1, 2, 3] and events[3]["text"] == "There are 3."


def test_rejected_items_are_not_forced_on_the_page(tmp_path):
    _, events = _events(tmp_path, _call("narrow", set="all", kind="photo"), _call("read", set="s1"), {"content": "None fits."}, {"content": "None fits."})
    assert "show" not in [e["type"] for e in events]


def test_video_length_may_have_decimals(tmp_path):
    from mediahub.assistant import _narrow
    conn = _make_conn(tmp_path)
    conn.executemany("UPDATE assets SET kind = 'video', duration_s = ? WHERE id = ?", [(2.0, 1), (2.9, 2), (3.1, 3)])
    assert _narrow(conn, [1, 2, 3], {"max_seconds": 3}) == [1, 2]
    assert _narrow(conn, [1, 2, 3], {"min_seconds": 2.5}) == [2, 3]


def test_the_result_of_a_question_is_offered(tmp_path):
    helper, events = _events(tmp_path, _call("narrow", set="all", kind="photo"), {"content": "There are 3."}, {"content": "As I said."},
                             text="How many photos are there?")
    assert [e["type"] for e in events] == ["step", "step", "answer", "offer"]
    assert events[2]["text"] == "There are 3." and helper.result(events[3]["set"]) == [1, 2, 3]


def test_nothing_found_needs_no_reminder(tmp_path):
    _, events = _events(tmp_path, _call("narrow", set="all", kind="video"), {"content": "None."})
    assert [e["type"] for e in events] == ["step", "step", "answer"]
