"""What the library includes, and the themes."""

import json

import pytest

from mediahub import choices
from mediahub.graph import build_graph
from mediahub.library import list_clusters, matching_ids
from mediahub.people import Problem
from tests.test_private import _ask
from tests.test_server import server  # noqa: F401 (a fixture)


def _describe(conn, asset_id, caption):
    conn.execute("UPDATE descriptions SET caption = ? WHERE asset_id = ?", (caption, asset_id))


def test_rules_apply_to_the_library_or_only_to_the_tv(conn):
    choices.choose(conn, "kind", "video", "none")
    choices.choose(conn, "word", "  flower ", "here")
    assert choices.left_out(conn) == {2} and choices.left_out(conn, tv=True) == {2, 4}
    assert matching_ids(conn, "", "") == [1, 3, 4, 5]
    assert list_clusters(conn, "", "")["total"] == build_graph(conn, "m")["total"] == 4
    choices.choose(conn, "kind", "video", "all")
    assert len(matching_ids(conn, "", "")) == 5


@pytest.mark.parametrize("caption, kind", [
    ("A pencil drawing of a dog", "art"), ("Close-up of a colorful painting on a wall", "art"), ("A child holding a drawing", None),
    ("A family in front of a mural", None), ("A screenshot of a chat", "screens"), ("The mobile phone screen showing a map", "screens"),
    ("A woman looking at a computer screen", None), ("A playground slide", None),
])
def test_kinds_go_by_the_subject_of_the_caption(conn, caption, kind):
    _describe(conn, 1, caption)
    assert [k for k in ("art", "screens") if 1 in choices._of_kind(conn, k)] == ([kind] if kind else [])


def test_small_folder_and_person(conn):
    conn.execute("UPDATE assets SET width = 1000, height = 399 WHERE id IN (1, 2)")
    conn.execute("UPDATE assets SET width = 1000, height = 400 WHERE id = 3")
    assert choices._of_kind(conn, "small") == {1}
    conn.execute("INSERT INTO folders (path, added_at) VALUES ('/a', 'x')")
    conn.execute("UPDATE files SET path = '/a/' || id WHERE asset_id IN (3, 4)")
    conn.execute("UPDATE files SET path = '/ab/1' WHERE asset_id = 5")
    conn.execute("INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at) VALUES (4, '/b', '/b/copy', 1, 1, 'x')")
    choices.choose(conn, "folder", "/a", "none")
    assert choices.left_out(conn) == {3}  # 4 has a copy elsewhere
    conn.execute("INSERT INTO people (id, name, created_at) VALUES (7, 'Ada', 'x')")
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector, person_id, source) VALUES (5, 0, 0, 0, 1, 1, 9, 1, x'00', 7, 'user')")
    choices.choose(conn, "person", "7", "none")
    assert choices.left_out(conn) == {3, 5}
    shown = choices.listed(conn)
    assert shown["total"] == 5 and shown["left_out"] == 2
    assert [(row["label"], row["count"], row["mode"]) for row in shown["person"]] == [("Ada", 1, "none")]


def test_wrong_rules(conn):
    for rule in (("kind", "cats", "none"), ("kind", "art", "maybe"), ("folder", "/nowhere", "none"), ("person", "1", "none"),
                 ("word", "!!", "none"), ("word", "x" * 61, "here"), ("word", 3, "none"), (None, "art", "none"), ("kind", ["art"], "none")):
        with pytest.raises(Problem):
            choices.choose(conn, *rule)
    choices.choose(conn, "word", 'a "quoted" word', "none")
    assert choices.left_out(conn) == set()


def test_settings_over_http(server):  # noqa: F811
    srv, port, _ = server
    asked, dropped = [], []
    srv.caster.shuffle = lambda device, slides: asked.append(sorted(slides._ids))
    srv.caster.leave_out = dropped.append
    post = lambda **body: _ask(port, "POST", "/api/action", body)
    include = lambda value, mode: post(do="include", what="word", value=value, mode=mode)[0]
    assert include("cat", "none") == 200 and include("flower", "here") == 200 and dropped == [[3], [3, 4]]
    assert post(do="shuffle", device="tv")[0] == 200 and asked == [[1, 5]]
    page = _ask(port, "GET", "/api/clusters")[1]
    assert page["total"] == 4 and page["left_out"] == 1 and _ask(port, "GET", "/api/graph")[1]["left_out"] == 1
    assert post(do="shuffle", device="tv", q="flower") == (409, {"error": "Your settings keep all photos here out of random play."})
    assert [(w["label"], w["mode"]) for w in _ask(port, "GET", "/api/settings")[1]["word"]] == [("cat", "none"), ("flower", "here")]
    assert include("cat", "all") == 200 and _ask(port, "GET", "/api/clusters")[1]["left_out"] == 0
    assert post(do="include", what="kind")[0] == 409


def test_look_over_http(server):  # noqa: F811
    _, port, _ = server
    look = lambda: _ask(port, "GET", "/api/settings?look=1")[1]["look"]
    assert look() == {"theme": "auto", "own": []}
    mine = {"id": "own-1", "name": "Mine", "colours": ["#000000", "#111111", "#ffffff", "#ffb000"]}
    assert _ask(port, "POST", "/api/action", {"do": "look", "theme": "own-1", "own": [mine]})[0] == 200
    assert look() == {"theme": "own-1", "own": [mine]}
    for wrong in ({"colours": ["red"] * 4}, {"name": " "}, {"colours": ["#000000"]}, {"extra": 1}):
        assert _ask(port, "POST", "/api/action", {"do": "look", "theme": "x", "own": [mine | wrong]})[0] == 409
    assert look()["theme"] == "own-1"
    assert json.dumps(look())


def test_ask_leaves_them_out_too(conn):
    from types import SimpleNamespace
    from mediahub.assistant import Assistant
    choices.choose(conn, "word", "dog", "none")
    seen = []
    def model(url, name, messages, tools):
        seen.append(messages)
        return {"content": "ok"}
    settings = SimpleNamespace(ollama_url="", describe_model="", embed_model="m")
    list(Assistant(settings, model).reply(conn, None, "how many?", matching_ids(conn, "", "")))
    assert "3 photos and 0 videos" in seen[0][0]["content"] and "3 of 3 items" in seen[0][1]["content"]
