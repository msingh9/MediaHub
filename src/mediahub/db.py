"""Database helpers for MediaHub."""

from __future__ import annotations

import pathlib
import sqlite3
from contextlib import contextmanager

SCHEMA_VERSION = 6

_SCHEMA = """\
CREATE TABLE IF NOT EXISTS assets (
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

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    root TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    size_bytes INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    last_seen_at TEXT NOT NULL,
    missing_since TEXT
);
CREATE INDEX IF NOT EXISTS files_asset ON files(asset_id);
CREATE INDEX IF NOT EXISTS files_root ON files(root);

CREATE TABLE IF NOT EXISTS previews (
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    frame INTEGER NOT NULL,
    time_s REAL,
    path TEXT NOT NULL,
    PRIMARY KEY (asset_id, frame)
);

CREATE TABLE IF NOT EXISTS embeddings (
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    model TEXT NOT NULL,
    frame INTEGER NOT NULL,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY (asset_id, model, frame)
);

CREATE TABLE IF NOT EXISTS descriptions (
    asset_id INTEGER PRIMARY KEY REFERENCES assets(id),
    model TEXT NOT NULL,
    prompt_version INTEGER NOT NULL,
    caption TEXT NOT NULL,
    tags TEXT NOT NULL,
    visible_text TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
    caption, tags, visible_text, people,
    tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS stage_status (
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    stage TEXT NOT NULL CHECK (stage IN ('prepare', 'embed', 'describe', 'faces')),
    status TEXT NOT NULL CHECK (status IN ('done', 'error')),
    version TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 1,
    error TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (asset_id, stage)
);

CREATE TABLE IF NOT EXISTS clusters (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    position INTEGER NOT NULL             -- 0 is shown first
);

CREATE TABLE IF NOT EXISTS cluster_members (
    asset_id INTEGER PRIMARY KEY REFERENCES assets(id),
    cluster_id INTEGER NOT NULL REFERENCES clusters(id),
    position INTEGER NOT NULL             -- 0 is closest to the average
);
CREATE INDEX IF NOT EXISTS cluster_members_cluster ON cluster_members(cluster_id, position);

CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS faces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    frame INTEGER NOT NULL,
    x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,  -- shares of the preview
    size_px INTEGER NOT NULL,
    score REAL NOT NULL,
    vector BLOB NOT NULL,
    person_id INTEGER REFERENCES people(id),
    source TEXT CHECK (source IN ('user', 'auto')),    -- who gave the name
    ignored INTEGER NOT NULL DEFAULT 0,
    group_id INTEGER,                                  -- unnamed faces that look alike
    look INTEGER NOT NULL DEFAULT 0                    -- a merged person has several sets of confirmed faces
);
CREATE INDEX IF NOT EXISTS faces_asset ON faces(asset_id);
CREATE INDEX IF NOT EXISTS faces_person ON faces(person_id);

CREATE TABLE IF NOT EXISTS face_rejections (             -- "this is not that person"
    face_id INTEGER NOT NULL,
    person_id INTEGER NOT NULL,
    PRIMARY KEY (face_id, person_id)
);

CREATE TABLE IF NOT EXISTS folders (
    path TEXT PRIMARY KEY,
    added_at TEXT NOT NULL,
    last_scan_at TEXT
);

CREATE TABLE IF NOT EXISTS private_entries (             -- one item or one group, marked together
    id INTEGER PRIMARY KEY,
    name TEXT,                                         -- of a group; NULL for a single item
    marked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS private (                     -- left out of random photos on the TV
    asset_id INTEGER PRIMARY KEY REFERENCES assets(id),
    entry_id INTEGER NOT NULL REFERENCES private_entries(id)
);

CREATE TABLE IF NOT EXISTS choices (                     -- what the library leaves out, see choices.py
    what TEXT NOT NULL CHECK (what IN ('kind', 'folder', 'person', 'word')),
    value TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('none', 'here')), -- left out everywhere, or only of random photos on the TV
    PRIMARY KEY (what, value)
);

CREATE TABLE IF NOT EXISTS look (value TEXT NOT NULL);   -- one row of JSON: the theme, and the themes the user made
"""


@contextmanager
def connection(db_path: pathlib.Path):
    """Yield a connection with foreign_keys=ON and journal_mode=WAL."""
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: pathlib.Path) -> None:
    """Create the schema, or bring an older database up to date. A copy of the old one is kept."""
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        existing = conn.execute("PRAGMA user_version").fetchone()[0]
        if existing == SCHEMA_VERSION:
            return
        if existing:
            copy = sqlite3.connect(str(db_path.with_name(f"{db_path.stem}-before-v{SCHEMA_VERSION}.db")))
            with copy:
                conn.backup(copy)
            copy.close()
        conn.executescript(_SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        if "people" not in [row[1] for row in conn.execute("PRAGMA table_info(search)")]:
            rows = conn.execute("SELECT rowid, caption, tags, visible_text FROM search").fetchall()
            conn.execute("DROP TABLE search")
            conn.execute(_statement("CREATE VIRTUAL TABLE IF NOT EXISTS search"))
            conn.executemany("INSERT INTO search (rowid, caption, tags, visible_text, people) VALUES (?, ?, ?, ?, '')", rows)
        if "look" not in [row[1] for row in conn.execute("PRAGMA table_info(faces)")]:
            conn.execute("ALTER TABLE faces ADD COLUMN look INTEGER NOT NULL DEFAULT 0")
        if "'faces'" not in conn.execute("SELECT sql FROM sqlite_master WHERE name = 'stage_status'").fetchone()[0]:
            conn.execute("ALTER TABLE stage_status RENAME TO old_stage_status")
            conn.execute(_statement("CREATE TABLE IF NOT EXISTS stage_status"))
            columns = "asset_id, stage, status, version, attempts, error, updated_at"
            conn.execute(f"INSERT INTO stage_status ({columns}) SELECT {columns} FROM old_stage_status")
            conn.execute("DROP TABLE old_stage_status")
        conn.execute("INSERT OR IGNORE INTO folders (path, added_at, last_scan_at) SELECT root, min(last_seen_at), max(last_seen_at) FROM files GROUP BY root")
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    finally:
        conn.close()


def _statement(start: str) -> str:
    """One statement of the schema."""
    begin = _SCHEMA.index(start)
    return _SCHEMA[begin:_SCHEMA.index("\n);", begin) + 2]


__all__ = ["SCHEMA_VERSION", "connection", "init_db"]
