"""Tests for db.py migration from version 2."""

from __future__ import annotations

import pathlib
import sqlite3

from mediahub.db import connection, init_db


def _make_phase2_db(tmp_path: pathlib.Path) -> pathlib.Path:
    """Create a version-2 database (no people/search columns)."""
    db = tmp_path / "phase2.db"
    conn = sqlite3.connect(str(db))
    conn.executescript("""\
CREATE TABLE assets (
    id INTEGER PRIMARY KEY,
    fingerprint TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('photo', 'video')),
    size_bytes INTEGER NOT NULL,
    mime_type TEXT,
    width INTEGER,
    height INTEGER,
    duration_s REAL,
    container TEXT,
    video_codec TEXT,
    audio_codec TEXT,
    pixel_format TEXT,
    taken_at TEXT,
    taken_at_source TEXT CHECK (taken_at_source IN ('exif', 'container', 'mtime')),
    latitude REAL,
    longitude REAL,
    camera TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE files (
    id INTEGER PRIMARY KEY,
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    root TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    size_bytes INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    last_seen_at TEXT NOT NULL,
    missing_since TEXT
);
CREATE INDEX files_asset ON files(asset_id);
CREATE INDEX files_root ON files(root);
CREATE TABLE previews (
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    frame INTEGER NOT NULL,
    time_s REAL,
    path TEXT NOT NULL,
    PRIMARY KEY (asset_id, frame)
);
CREATE TABLE embeddings (
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    model TEXT NOT NULL,
    frame INTEGER NOT NULL,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY (asset_id, model, frame)
);
CREATE TABLE descriptions (
    asset_id INTEGER PRIMARY KEY REFERENCES assets(id),
    model TEXT NOT NULL,
    prompt_version INTEGER NOT NULL,
    caption TEXT NOT NULL,
    tags TEXT NOT NULL,
    visible_text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE search USING fts5(
    caption, tags, visible_text,
    tokenize = 'porter unicode61'
);
CREATE TABLE stage_status (
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    stage TEXT NOT NULL CHECK (stage IN ('prepare', 'embed', 'describe')),
    status TEXT NOT NULL CHECK (status IN ('done', 'error')),
    version TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 1,
    error TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (asset_id, stage)
);
""")
    conn.execute("PRAGMA user_version = 2")
    conn.execute(
        "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) VALUES (1, 'fp1', 'photo', 100, 'x')"
    )
    conn.execute(
        "INSERT INTO files (id, asset_id, root, path, size_bytes, mtime_ns, last_seen_at) VALUES (1, 1, '/root', '/root/p.jpg', 100, 1, 'x')"
    )
    conn.execute("INSERT INTO search (rowid, caption, tags, visible_text) VALUES (1, 'test', '', '')")
    conn.commit()
    conn.close()
    return db


def test_v2_migration_preserves_rows(tmp_path: pathlib.Path):
    """A version 2 database keeps its rows after migration."""
    db = _make_phase2_db(tmp_path)
    init_db(db)
    with connection(db) as conn:
        asset = conn.execute("SELECT id FROM assets WHERE id = 1").fetchone()
        assert asset is not None
        assert asset[0] == 1
        search_row = conn.execute("SELECT caption FROM search WHERE rowid = 1").fetchone()
        assert search_row is not None
        assert search_row[0] == "test"


def test_v2_migration_adds_people_to_search(tmp_path: pathlib.Path):
    """After migration a v2 DB gets the people column in search."""
    db = _make_phase2_db(tmp_path)
    init_db(db)
    with connection(db) as conn:
        rows = conn.execute("PRAGMA table_info(search)").fetchall()
        names = [row[1] for row in rows]
        assert "people" in names
