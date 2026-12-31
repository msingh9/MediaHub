"""Tests for library.py (Phase 2, step 2, item 2-5)."""

from __future__ import annotations

import json
import pathlib
import sqlite3

import pytest

from mediahub.db import init_db
from mediahub.library import (
    asset_detail,
    cluster_items,
    fts_query,
    list_clusters,
    media_path,
    preview_path,
)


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


# ---------------------------------------------------------------------------
# fts_query tests
# ---------------------------------------------------------------------------


def test_fts_query_basic():
    assert fts_query("dog run") == '"dog" "run"*'


def test_fts_query_single_word():
    assert fts_query("dog") == '"dog"*'


def test_fts_query_empty():
    assert fts_query("") is None


def test_fts_query_whitespace():
    assert fts_query("   ") is None


def test_fts_query_no_alnum():
    assert fts_query(" !@# ") is None


# ---------------------------------------------------------------------------
# list_clusters tests
# ---------------------------------------------------------------------------


def test_list_clusters_total(conn):
    result = list_clusters(conn, "", "")
    assert result["total"] == 5


def test_list_clusters_group_ids(conn):
    result = list_clusters(conn, "", "")
    ids = [g["id"] for g in result["clusters"]]
    assert ids == [1, 2, 0]


def test_list_clusters_counts(conn):
    result = list_clusters(conn, "", "")
    counts = [g["count"] for g in result["clusters"]]
    assert counts == [3, 1, 1]


def test_list_clusters_search_dog(conn):
    result = list_clusters(conn, "dog", "")
    assert result["total"] == 2
    ids = [item["id"] for g in result["clusters"] for item in g["items"]]
    assert ids == [1, 2]


def test_list_clusters_search_do(conn):
    result = list_clusters(conn, "do", "")
    assert result["total"] == 2
    ids = [item["id"] for g in result["clusters"] for item in g["items"]]
    assert ids == [1, 2]


def test_list_clusters_kind_video(conn):
    result = list_clusters(conn, "", "video")
    assert result["total"] == 1
    ids = [item["id"] for g in result["clusters"] for item in g["items"]]
    assert ids == [2]


def test_list_clusters_special_chars(conn):
    for q in ['"', "*", " "]:
        result = list_clusters(conn, q, "")
        assert result["total"] == 5


def test_list_clusters_and_no_error(conn):
    result = list_clusters(conn, "AND", "")
    assert result["total"] == 0


def test_list_clusters_paging(conn):
    result = list_clusters(conn, "", "", per_cluster=2)
    assert result["clusters"][0]["count"] == 3
    ids = [item["id"] for item in result["clusters"][0]["items"]]
    assert ids == [1, 2]


def test_list_clusters_paging_second_page(conn):
    result = list_clusters(conn, "", "", per_cluster=2)
    # second group has 1 item (id 4), third group has 1 item (id 5)
    assert len(result["clusters"]) == 3


# ---------------------------------------------------------------------------
# cluster_items tests
# ---------------------------------------------------------------------------


def test_cluster_items_group1(conn):
    result = cluster_items(conn, 1, "", "", 0, 2)
    assert result["count"] == 3
    ids = [item["id"] for item in result["items"]]
    assert ids == [1, 2]


def test_cluster_items_group1_page2(conn):
    result = cluster_items(conn, 1, "", "", 2, 100)
    ids = [item["id"] for item in result["items"]]
    assert ids == [3]


def test_cluster_items_group0(conn):
    result = cluster_items(conn, 0, "", "", 0, 100)
    assert result["count"] == 1
    ids = [item["id"] for item in result["items"]]
    assert ids == [5]


# ---------------------------------------------------------------------------
# asset_detail tests
# ---------------------------------------------------------------------------


def test_asset_detail_6(conn):
    result = asset_detail(conn, 6)
    assert result is None


def test_asset_detail_99(conn):
    result = asset_detail(conn, 99)
    assert result is None


def test_asset_detail_1(conn):
    result = asset_detail(conn, 1)
    assert result is not None
    assert result["id"] == 1
    assert result["name"] == "1.jpg"
    assert result["tags"] == ["tag"]


# ---------------------------------------------------------------------------
# media_path tests
# ---------------------------------------------------------------------------


def test_media_path_exists(conn, tmp_path):
    result = media_path(conn, 1)
    assert result is not None
    assert pathlib.Path(result).exists()


def test_media_path_missing(conn, tmp_path):
    conn.execute("UPDATE files SET missing_since = 'x' WHERE asset_id = 1")
    conn.commit()
    result = media_path(conn, 1)
    assert result is None


# ---------------------------------------------------------------------------
# preview_path tests
# ---------------------------------------------------------------------------


def test_preview_path(conn, tmp_path):
    result = preview_path(conn, tmp_path, 1, 0)
    assert result is not None
    assert "previews/1/0.jpg" in result
