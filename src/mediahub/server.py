"""Local HTTP server for the page. It only answers this Mac, and never changes the media files."""

from __future__ import annotations

import json
import mimetypes
import os
import pathlib
import re
import sqlite3
import traceback
import urllib.parse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from mediahub import faces, folders, people
from mediahub.assistant import MAX_TEXT, Assistant
from mediahub.db import connection
from mediahub.graph import build_graph
from mediahub.jobs import Jobs
from mediahub.library import asset_detail, cluster_items, face_crop, list_clusters, matching_ids, media_path, preview_path
from mediahub.settings import Settings
from mediahub.stages import progress

_WEB = pathlib.Path(__file__).parent / "web"
_PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/graph.js": ("graph.js", "text/javascript; charset=utf-8"),
    "/chat.js": ("chat.js", "text/javascript; charset=utf-8"),
    "/people.js": ("people.js", "text/javascript; charset=utf-8"),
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
    return server


def _both(a: list[int] | None, b: list[int] | None) -> list[int] | None:
    """The ids in both lists. None means no limit."""
    if a is None or b is None:
        return b if a is None else a
    keep = set(b)
    return [i for i in a if i in keep]


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """(first, last) for one byte range, None to send the whole file. ValueError means 416."""
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
    if not match or match.groups() == ("", ""):
        return None
    first, last = match.groups()
    if first == "":
        start, end = max(size - int(last), 0), size - 1
        if int(last) == 0:
            raise ValueError
    else:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
        if last and int(last) < start:
            return None
    if start >= size:
        raise ValueError
    return start, end


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass

    def log_message(self, fmt, *args):
        pass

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
                    answer["person"] = people.give_name(conn, ask.get("name"), chosen, without)
                elif what == "not" and number:
                    people.not_this(conn, number, chosen)
                elif what == "ignore":
                    people.ignore(conn, chosen)
                elif what == "rename" and number:
                    people.rename(conn, number, ask.get("name"))
                elif what == "forget" and number:
                    people.forget(conn, number)
                elif what == "add_folder":
                    folder = folders.check(ask.get("path"), data_dir)
                    folders.add(conn, folder)
                elif what == "scan_folder":
                    folder = folders.check(ask.get("path"), data_dir)
                elif what == "remove_folder":
                    folders.remove(conn, str(ask.get("path")))
                elif what not in ("choose_folder", "find_faces", "stop"):
                    self._json(400, {"error": "bad request"})
                    return
                counts = progress(conn)
            if what == "choose_folder":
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

    def _event(self, event: dict[str, Any]) -> None:
        self.wfile.write(json.dumps(event).encode() + b"\n")

    def _route(self, path: str, query: dict[str, str]) -> None:
        if path in _PAGES:
            name, content_type = _PAGES[path]
            self._bytes(200, (_WEB / name).read_bytes(), content_type)
            return
        match = re.fullmatch(
            r"/(api/clusters|api/graph|api/assets|api/people|api/status|face|preview|media)(?:/([0-9]{1,15}))?(?:/([0-9]{1,6}))?", path)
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

    def _head(self, status: int, content_type: str, length: int, extra: dict[str, str] | None = None) -> None:
        self._sent = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()

    def _bytes(self, status: int, data: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self._head(status, content_type, len(data), {"Cache-Control": "no-store", **(extra or {})})
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, status: int, body: Any, extra: dict[str, str] | None = None) -> None:
        self._bytes(status, json.dumps(body).encode(), "application/json", extra)

    def _file(self, path: pathlib.Path, cache: bool) -> None:
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        with path.open("rb") as source:
            size = os.fstat(source.fileno()).st_size
            try:
                part = parse_range(self.headers.get("Range"), size)
            except ValueError:
                self._json(416, {"error": "range outside the file"}, {"Content-Range": f"bytes */{size}"})
                return
            first, last = part or (0, size - 1)
            extra = {"Accept-Ranges": "bytes"}
            if cache:
                extra["Cache-Control"] = "private, max-age=86400"
            if part:
                extra["Content-Range"] = f"bytes {first}-{last}/{size}"
            left = last - first + 1
            self._head(206 if part else 200, content_type, left, extra)
            if self.command == "HEAD":
                return
            source.seek(first)
            while left > 0:
                block = source.read(min(left, 256 * 1024))
                if not block:
                    self.close_connection = True
                    return
                self.wfile.write(block)
                left -= len(block)
