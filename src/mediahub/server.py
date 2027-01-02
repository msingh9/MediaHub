"""Local HTTP server for the page. It only answers this Mac, and never changes the media files."""

from __future__ import annotations

import json
import pathlib
import re
import sqlite3
import traceback
import urllib.parse
from contextlib import closing
from http.server import ThreadingHTTPServer
from typing import Any

from mediahub import choices, faces, folders, people, private
from mediahub.assistant import MAX_TEXT, Assistant
from mediahub.db import connection
from mediahub.graph import build_graph
from mediahub.cast import Caster, Slides, cast_item
from mediahub.jobs import Jobs
from mediahub.library import asset_detail, cluster_items, face_crop, list_clusters, matching_ids, media_path, preview_path
from mediahub.sending import Sender, parse_range  # noqa: F401 (parse_range is used by the tests)
from mediahub.settings import Settings
from mediahub.stages import progress

_WEB = pathlib.Path(__file__).parent / "web"
_PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/graph.js": ("graph.js", "text/javascript; charset=utf-8"),
    "/chat.js": ("chat.js", "text/javascript; charset=utf-8"),
    "/cast.js": ("cast.js", "text/javascript; charset=utf-8"),
    "/people.js": ("people.js", "text/javascript; charset=utf-8"),
    "/settings.js": ("settings.js", "text/javascript; charset=utf-8"),
    "/folders.js": ("folders.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


def make_server(data_dir: pathlib.Path, port: int, assistant: Assistant | None = None) -> ThreadingHTTPServer:
    """A server on 127.0.0.1 only. Port 0 picks a free port."""
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    server.daemon_threads = True
    server.data_dir = pathlib.Path(data_dir)
    server.assistant = assistant or Assistant(Settings())
    server.jobs = Jobs(server.data_dir)
    server.caster = Caster(server.data_dir)
    return server


def _both(a: list[int] | None, b: list[int] | None) -> list[int] | None:
    """The ids in both lists. None means no limit."""
    if a is None or b is None:
        return b if a is None else a
    keep = set(b)
    return [i for i in a if i in keep]


class _Handler(Sender):
    def do_GET(self):
        self._sent = False
        port = self.server.server_address[1]
        try:
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                self._json(403, {"error": "forbidden"})
                return
            url = urllib.parse.urlsplit(self.path)
            query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            self._route(url.path, query)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            self.close_connection = True
            if not self._sent:
                self._json(500, {"error": "something went wrong"})

    do_HEAD = do_GET

    def do_POST(self):
        """/api/chat answers one JSON event per line while the model works. /api/action changes names and folders."""
        self._sent = False
        self.close_connection = True
        port = self.server.server_address[1]
        hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
        try:
            origin = self.headers.get("Origin")
            if self.headers.get("Host") not in hosts or (origin and origin not in [f"http://{h}" for h in hosts]):
                self._json(403, {"error": "forbidden"})
                return
            if self.path not in ("/api/chat", "/api/action"):
                self._json(404, {"error": "not found"})
                return
            size = self.headers.get("Content-Length") or ""
            if self.headers.get_content_type() != "application/json" or not re.fullmatch(r"[0-9]{1,5}", size):
                self._json(400, {"error": "bad request"})
                return
            body = self.rfile.read(int(size))
            if self.path == "/api/chat":
                self._chat(body)
            else:
                self._action(body)
        except (ConnectionError, TimeoutError):
            pass
        except Exception:
            traceback.print_exc()
            if not self._sent:
                self._json(500, {"error": "something went wrong"})
            else:
                self._event({"type": "error", "text": "Something went wrong in MediaHub."})

    def _chat(self, body: bytes) -> None:
        try:
            ask = json.loads(body)
            text, key, q, kind, token, who = (ask.get(k) or "" for k in ("text", "conversation", "q", "kind", "set", "person"))
            good = all(isinstance(v, str) for v in (text, key, q, kind, token, who)) and re.fullmatch(r"[0-9]{0,15}", who) and 0 < len(text.strip()) <= MAX_TEXT
        except (ValueError, AttributeError):
            good = False
        if not good or kind not in ("", "photo", "video"):
            self._json(400, {"error": "bad request"})
            return
        assistant = self.server.assistant
        with closing(self._open_db()) as conn:
            current = matching_ids(conn, q, kind, _both(assistant.result(token) if token else None, people.items_of(conn, int(who)) if who else None))
            self._sent = True
            self.send_response(200)
            for name, value in (("Content-Type", "application/x-ndjson"), ("Cache-Control", "no-store"),
                                ("X-Content-Type-Options", "nosniff"), ("Connection", "close")):
                self.send_header(name, value)
            self.end_headers()
            for event in assistant.reply(conn, key, text.strip(), current):
                self._event(event)

    def _action(self, body: bytes) -> None:
        try:
            ask = json.loads(body)
            number = ask.get("person")
            chosen, without = ask.get("faces") or [], ask.get("without") or []
            good = (number is None or type(number) is int) and all(type(f) is int for f in [*chosen, *without])
        except (ValueError, AttributeError, TypeError):
            good = False
        if not good:
            self._json(400, {"error": "bad request"})
            return
        what, jobs, data_dir = ask.get("do"), self.server.jobs, self.server.data_dir
        answer: dict[str, Any] = {}
        try:
            with connection(data_dir / "mediahub.db") as conn:
                conn.execute("PRAGMA busy_timeout = 30000")
                if what == "name":
                    before = dict(conn.execute("SELECT id, person_id FROM faces WHERE source = 'auto'"))
                    answer["person"] = people.give_name(conn, ask.get("name"), chosen, without)
                    answer["moved"] = people.moved(conn, before, answer["person"])
                elif what == "not" and number:
                    people.not_this(conn, number, chosen)
                elif what == "ignore":
                    people.ignore(conn, chosen)
                elif what == "rename" and number:
                    people.rename(conn, number, ask.get("name"))
                elif what == "merge" and number:
                    into = ask.get("into")
                    if type(into) is not int:
                        raise people.Problem("That did not work.")
                    people.merge(conn, number, into)
                    choices.forget(conn, "person", number)
                    answer["person"] = into
                elif what == "forget" and number:
                    people.forget(conn, number)
                    choices.forget(conn, "person", number)
                elif what == "add_folder":
                    folder = folders.check(ask.get("path"), data_dir)
                    folders.add(conn, folder)
                elif what == "scan_folder":
                    folder = folders.check(ask.get("path"), data_dir)
                elif what == "remove_folder":
                    folders.remove(conn, str(ask.get("path")))
                    choices.forget(conn, "folder", ask.get("path"))
                elif what == "include":
                    choices.choose(conn, ask.get("what"), ask.get("value"), ask.get("mode"))
                    self.server.caster.leave_out(sorted(choices.left_out(conn, tv=True)))
                elif what == "look":
                    choices.set_look(conn, ask.get("theme"), ask.get("own"))
                elif what == "cast":
                    item = cast_item(conn, ask.get("item"))
                elif what == "private":
                    leave_out = self._private(conn, ask)
                elif what == "shuffle":
                    slides = self._slides(conn, ask)
                elif what not in ("cast_control", "release_tv", "choose_folder", "find_faces", "stop"):
                    self._json(400, {"error": "bad request"})
                    return
                counts = progress(conn)
            if what == "cast":
                self.server.caster.cast(ask.get("device"), item, ask.get("at"))
            elif what == "private":
                self.server.caster.leave_out(leave_out)
            elif what == "shuffle":
                self.server.caster.shuffle(ask.get("device"), slides)
            elif what == "cast_control":
                self.server.caster.control(ask.get("command"), ask.get("value"))
            elif what == "release_tv":
                self.server.caster.release(ask.get("device"))
            elif what == "choose_folder":
                answer["path"] = folders.choose()
            elif what in ("add_folder", "scan_folder"):
                jobs.add("ingest", str(folder))
            elif what == "stop":
                jobs.stop()
            elif what == "find_faces":
                jobs.add("faces", "--install")
            elif what == "name" and faces.installed(data_dir) and counts["faces"] < counts["prepare"]:
                jobs.add("faces")
        except people.Problem as exc:
            self._json(409, {"error": str(exc)})
            return
        self._json(200, answer)

    def _seen(self, conn: sqlite3.Connection, ask: dict[str, Any]) -> tuple[str, list[int] | None]:
        """The search words, and the ids that a chat result or a person leaves (None: no limit), from a request of the page."""
        q, token, who = ask.get("q") or "", ask.get("set") or "", ask.get("person")
        if not isinstance(q, str) or not isinstance(token, str):
            raise people.Problem("That did not work.")
        chosen = self.server.assistant.result(token) if token else None
        if token and chosen is None:
            raise people.Problem("The result of that chat is gone. Ask again, or clear it.")
        return q, _both(chosen, people.items_of(conn, who) if who else None)

    def _private(self, conn: sqlite3.Connection, ask: dict[str, Any]) -> list[int]:
        """Mark an item or a group as the page shows it, or undo that. An entry of the list can be undone too."""
        item, group, entry, kind, on = ask.get("item"), ask.get("group"), ask.get("entry"), ask.get("kind") or "", ask.get("on") is True
        name = None
        if type(item) is int:
            ids = [item]
        elif type(entry) is int and not on:
            ids = private.of_entry(conn, entry)
        elif type(group) is int and kind in ("", "photo", "video"):
            q, only = self._seen(conn, ask)
            ids = [i["id"] for i in cluster_items(conn, group, q, kind, 0, 10**9, only)["items"]]
            name = (conn.execute("SELECT name FROM clusters WHERE id = ?", (group,)).fetchone() or ["Not grouped yet"])[0]
        else:
            raise people.Problem("That did not work.")
        if on:
            private.mark(conn, ids, name)
            return ids
        private.unmark(conn, ids)
        return []

    def _slides(self, conn: sqlite3.Connection, ask: dict[str, Any]) -> Slides:
        """The photos the page shows now, without the private ones and what the settings leave out."""
        q, only = self._seen(conn, ask)
        marked, kept_back = private.all_ids(conn), choices.left_out(conn, tv=True)
        found = matching_ids(conn, q, "photo", only)
        ids = [i for i in found if i not in marked and i not in kept_back]
        if found and not ids:
            raise people.Problem("All photos here are private." if marked.issuperset(found)
                                 else "Your settings keep all photos here out of random play.")
        open_db = self._open_db

        def fetch(asset_id: int) -> dict[str, Any]:
            with closing(open_db()) as reader:
                return cast_item(reader, asset_id)
        return Slides(ids, fetch)

    def _event(self, event: dict[str, Any]) -> None:
        self.wfile.write(json.dumps(event).encode() + b"\n")

    def _route(self, path: str, query: dict[str, str]) -> None:
        if path in _PAGES:
            name, content_type = _PAGES[path]
            self._bytes(200, (_WEB / name).read_bytes(), content_type)
            return
        match = re.fullmatch(
            r"/(api/clusters|api/graph|api/assets|api/people|api/status|api/cast|api/private|api/settings|face|preview|media)(?:/([0-9]{1,15}))?(?:/([0-9]{1,6}))?", path)
        if not match:
            self._json(404, {"error": "not found"})
            return
        area, number, frame = match.groups()
        q, kind, offset = query.get("q", ""), query.get("kind", ""), query.get("offset", "0")
        if kind not in ("", "photo", "video") or not re.fullmatch(r"[0-9]{1,9}", offset) or not re.fullmatch(r"[0-9]{0,15}", query.get("person", "")):
            self._json(400, {"error": "bad request"})
            return
        only = None
        if query.get("set"):
            only = self.server.assistant.result(query["set"])
            if only is None:
                self._json(410, {"error": "this result is gone"})
                return
        file = None
        answer = None
        with closing(self._open_db()) as conn:
            name = None
            if query.get("person"):
                who = int(query["person"])
                name = dict(people.names(conn)).get(who)
                only = _both(only, people.items_of(conn, who))
            if area == "api/clusters" and frame is None:
                if number is None:
                    answer = list_clusters(conn, q, kind, only=only)
                else:
                    answer = cluster_items(conn, int(number), q, kind, int(offset), only=only)
            elif area == "api/graph" and number is None:
                answer = build_graph(conn, self.server.assistant.settings.embed_model, q, kind, only)
            elif area == "api/people":
                answer = people.overview(conn, int(offset) + 30) if number is None else people.person(conn, int(number))
            elif area == "api/status" and number is None:
                answer = {"folders": folders.listed(conn), "progress": progress(conn), "job": self.server.jobs.status(),
                          "faces_installed": faces.installed(self.server.data_dir)}
            elif area == "api/cast" and number is None:
                caster = self.server.caster
                answer = {"screens": caster.screens()} if query.get("screens") == "1" else caster.status(look=query.get("look") == "1")
            elif area == "api/private" and number is None:
                answer = {"entries": private.listed(conn)}
            elif area == "api/settings" and number is None:
                answer = {"look": choices.look(conn)} | ({} if query.get("look") == "1" else choices.listed(conn))
            elif area == "face" and number and frame is None:
                picture = face_crop(conn, self.server.data_dir, int(number))
                if picture:
                    self._bytes(200, picture, "image/jpeg", {"Cache-Control": "private, max-age=86400"})
                    return
            elif area == "api/assets" and number and frame is None:
                answer = asset_detail(conn, int(number))
            elif area == "preview" and number and frame:
                file = preview_path(conn, self.server.data_dir, int(number), int(frame))
            elif area == "media" and number and frame is None:
                file = media_path(conn, int(number))
            if area in ("api/clusters", "api/graph") and answer is not None:
                answer["private"] = len(private.all_ids(conn))
                if number is None:
                    answer["left_out"] = choices.count_left_out(conn)
        if answer is not None:
            if name and area in ("api/clusters", "api/graph"):
                answer["person"] = name
            self._json(200, answer)
        elif file is not None and pathlib.Path(file).is_file():
            self._file(pathlib.Path(file), cache=area == "preview")
        else:
            self._json(404, {"error": "not found"})

    def _open_db(self) -> sqlite3.Connection:
        path = urllib.parse.quote(str((self.server.data_dir / "mediahub.db").resolve()))
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True)
