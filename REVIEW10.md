# Server: corrections

`server.py` has serious mistakes that the tests did not notice. After a wrong `Host` it sends 403 and then the data as well. `/api/clusters/ID` always gives 404. `HEAD` works for `/media/1` only. Whole videos are loaded into memory, one request blocks all others, and connections to the database stay open.

1. Replace all of `src/mediahub/server.py` with exactly this. It was tested on a copy of the real database.

```python
"""Local HTTP server for the media view. It only reads, and only answers this Mac."""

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

from mediahub.library import asset_detail, cluster_items, list_clusters, media_path, preview_path

_WEB = pathlib.Path(__file__).parent / "web"
_PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


def make_server(data_dir: pathlib.Path, port: int) -> ThreadingHTTPServer:
    """A server on 127.0.0.1 only. Port 0 picks a free port."""
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    server.daemon_threads = True
    server.data_dir = pathlib.Path(data_dir)
    return server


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

    def _route(self, path: str, query: dict[str, str]) -> None:
        if path in _PAGES:
            name, content_type = _PAGES[path]
            self._bytes(200, (_WEB / name).read_bytes(), content_type)
            return
        match = re.fullmatch(
            r"/(api/clusters|api/assets|preview|media)(?:/([0-9]{1,15}))?(?:/([0-9]{1,6}))?", path)
        if not match:
            self._json(404, {"error": "not found"})
            return
        area, number, frame = match.groups()
        q, kind, offset = query.get("q", ""), query.get("kind", ""), query.get("offset", "0")
        if kind not in ("", "photo", "video") or not re.fullmatch(r"[0-9]{1,9}", offset):
            self._json(400, {"error": "bad request"})
            return
        file = None
        answer = None
        with closing(self._open_db()) as conn:
            if area == "api/clusters" and frame is None:
                if number is None:
                    answer = list_clusters(conn, q, kind)
                else:
                    answer = cluster_items(conn, int(number), q, kind, int(offset))
            elif area == "api/assets" and number and frame is None:
                answer = asset_detail(conn, int(number))
            elif area == "preview" and number and frame:
                file = preview_path(conn, self.server.data_dir, int(number), int(frame))
            elif area == "media" and number and frame is None:
                file = media_path(conn, int(number))
        if answer is not None:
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
```

2. In `cli.py`, `serve` must check that `data/mediahub.db` exists (if not: a clear message and status 1). Print `Open http://127.0.0.1:PORT in your browser. Press Ctrl+C to stop.` with `flush=True`. Then only `try: server.serve_forever()`, `except KeyboardInterrupt: pass`, `finally: server.server_close()`. No thread and no sleep loop.
3. `tests/test_server.py`: start the server's thread in the fixture itself, and shut it down after the test. Add these tests, and run them:
   - wrong `Host`: status 403, and after the response's `Content-Length` bytes **nothing more** arrives on the socket.
   - `/api/clusters/1` gives 3 items, `/api/clusters/0` gives asset 5, `/api/clusters/1?offset=2` gives 1 item.
   - `HEAD /media/2` gives status 200, length 100 and an empty body, and the next request on the same connection works.
   - `kind=x` and `offset=-1` give 400.
   - range outside the file: 416 with `Content-Range: bytes */100`.
4. Run the full suite. Commit locally with the message `Add local server for the media view`. Never push.

Then stop.
