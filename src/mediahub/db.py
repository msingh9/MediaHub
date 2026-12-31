"""Database helpers for MediaHub."""

from __future__ import annotations

import pathlib
import sqlite3
from contextlib import contextmanager

SCHEMA_VERSION = 2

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
    caption, tags, visible_text,
    tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS stage_status (
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    stage TEXT NOT NULL CHECK (stage IN ('prepare', 'embed', 'describe')),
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
    """Create the schema if it does not exist; migrate from phase 1."""
    conn = sqlite3.connect(str(db_path))
    try:
        existing = conn.execute("PRAGMA user_version").fetchone()[0]
        if existing == 1:
            conn.executescript(_SCHEMA)
            conn.execute("PRAGMA user_version = 2")
        else:
            conn.executescript(_SCHEMA)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    finally:
        conn.close()


__all__ = ["SCHEMA_VERSION", "connection", "init_db"]
