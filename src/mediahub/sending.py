"""Sending files and JSON over HTTP, with byte ranges. Shared by the page's server and the one for the TV."""

from __future__ import annotations

import json
import mimetypes
import os
import pathlib
import re
from http.server import BaseHTTPRequestHandler
from typing import Any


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


class Sender(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass

    def log_message(self, fmt, *args):
        pass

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
