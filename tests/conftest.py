"""Shared test fixtures for MediaHub."""

from __future__ import annotations

import pathlib
import sqlite3

import pytest

from mediahub.db import init_db


@pytest.fixture
def conn(tmp_path):
    db = tmp_path / "m.db"
    init_db(db)
    c = sqlite3.connect(db)
    data = [  # id, kind, group, caption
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
        c.execute("INSERT INTO previews VALUES (?, 0, NULL, ?)", (i, f"previews/{i}/0.jpg"))
        if group:
            c.execute("INSERT INTO cluster_members VALUES (?, ?, ?)", (i, group, i))
    c.commit()
    yield c
    c.close()
