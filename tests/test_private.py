"""Marking items and groups private, and undoing it."""

import http.client
import json

import pytest

from mediahub import private
from mediahub.library import list_clusters, matching_ids
from mediahub.people import Problem
from tests.test_server import server  # noqa: F401 (a fixture)


def test_mark_and_unmark(conn):
    private.mark(conn, [1, 2], "pets")
    private.mark(conn, [4])
    assert len(matching_ids(conn, "", "")) == 5  # they stay visible
    assert [g["private"] for g in list_clusters(conn, "", "")["clusters"]] == [2, 1, 0]
    assert [(e["name"], e["group"], e["count"]) for e in private.listed(conn)] == [("a red flower", False, 1), ("pets", True, 2)]
    with pytest.raises(Problem):
        private.mark(conn, [1])
    private.unmark(conn, [1])
    assert private.all_ids(conn) == {2, 4}
    private.unmark(conn, [2, 4])
    assert private.listed(conn) == [] and conn.execute("SELECT count(*) FROM private_entries").fetchone()[0] == 0


def _ask(port, method, path, body=None):
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    link.request(method, path, json.dumps(body) if body else None, {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
    answer = link.getresponse()
    return answer.status, json.loads(answer.read())


def test_random_photos_leave_private_items_out(server):  # noqa: F811
    """The page leaves the person out, or sends a number. Both must reach the TV code."""
    srv, port, _ = server
    asked = []
    srv.caster.shuffle = lambda device, slides: asked.append(sorted(slides._ids))
    shuffle = {"do": "shuffle", "device": "tv", "q": "", "set": ""}
    assert _ask(port, "POST", "/api/action", shuffle)[0] == 200
    # only what the page shows of the group: here the photos and videos with a dog
    assert _ask(port, "POST", "/api/action", {"do": "private", "on": True, "group": 1, "q": "dog", "kind": "", "set": ""})[0] == 200
    assert _ask(port, "POST", "/api/action", shuffle)[0] == 200
    assert _ask(port, "POST", "/api/action", shuffle | {"q": "dog"}) == (409, {"error": "All photos here are private."})
    assert _ask(port, "POST", "/api/action", shuffle | {"person": 1})[0] == 200
    assert asked == [[1, 3, 4, 5], [3, 4, 5], []]
    page = _ask(port, "GET", "/api/clusters")[1]
    assert page["private"] == 2 and page["total"] == 5 and [i["private"] for i in page["clusters"][0]["items"]] == [True, True, False]
    entry = _ask(port, "GET", "/api/private")[1]["entries"][0]
    assert entry["name"] == "pets" and entry["count"] == 2
    assert _ask(port, "POST", "/api/action", {"do": "private", "on": False, "entry": entry["id"]})[0] == 200
    assert _ask(port, "GET", "/api/graph")[1]["private"] == 0


def test_bad_requests(server):  # noqa: F811
    _, port, _ = server
    for body in ({}, {"on": True, "entry": 1}, {"on": True, "group": 1, "set": "gone"}, {"on": True, "item": 99}):
        assert _ask(port, "POST", "/api/action", {"do": "private", **body})[0] == 409
