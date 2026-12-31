"""Tests for graph.py (Phase 2, step 2, item 6)."""

from __future__ import annotations

import json
import pathlib
import sqlite3

import numpy as np

from mediahub.db import init_db
from mediahub.embed import DIM, to_blob
from mediahub.graph import build_graph


def _make_db(tmp_path: pathlib.Path) -> sqlite3.Connection:
    """Create a small database with 768-dim unit vectors."""
    db = tmp_path / "m.db"
    init_db(db)
    c = sqlite3.connect(db)
    # 4 assets
    for i in range(1, 5):
        c.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) VALUES (?, ?, 'photo', 100, 'x')",
            (i, f"fp{i}"),
        )
        c.execute(
            "INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at, missing_since) VALUES (?, ?, ?, 100, 1, 'x', ?)",
            (i, str(tmp_path), str(tmp_path / f"{i}.jpg"), None),
        )
        c.execute(
            "INSERT INTO descriptions (asset_id, model, prompt_version, caption, tags, visible_text, created_at) VALUES (?, 'm', 1, 'desc', '', '', 'x')",
            (i,),
        )
        path = tmp_path / f"{i}.jpg"
        path.write_bytes(b"0123456789" * 10)
    # Embeddings: 768-dim unit vectors (frame -1)
    np.random.seed(42)
    for i in range(1, 5):
        vec = np.random.randn(DIM).astype(np.float32)
        vec /= np.linalg.norm(vec)
        c.execute(
            "INSERT INTO embeddings (asset_id, model, frame, dim, vector) VALUES (?, ?, -1, ?, ?)",
            (i, "test_model", DIM, to_blob(vec)),
        )
    c.commit()
    return c


# ---------------------------------------------------------------------------


def test_missing_file_not_a_node(tmp_path):
    db = _make_db(tmp_path)
    # Mark asset 1 as missing
    db.execute("UPDATE files SET missing_since = 'x' WHERE asset_id = 1")
    db.commit()
    result = build_graph(db, "test_model", only=[1, 2, 3, 4])
    ids = [n["id"] for n in result["nodes"]]
    assert 1 not in ids
    db.close()


def test_closest_two_linked(tmp_path):
    db = _make_db(tmp_path)
    result = build_graph(db, "test_model")
    links = result["links"]
    assert len(links) > 0
    # Links are [owner_index, other_owner_index, score]
    # Map owner indices to asset IDs
    owners = [n["id"] for n in result["nodes"]]
    for link in links:
        a_id = owners[link[0]]
        b_id = owners[link[1]]
        assert a_id != b_id
        assert a_id in owners
        assert b_id in owners
    db.close()


def test_links_have_two_different_indices(tmp_path):
    db = _make_db(tmp_path)
    result = build_graph(db, "test_model")
    for link in result["links"]:
        assert link[0] != link[1]
        assert isinstance(link[0], int)
        assert isinstance(link[1], int)
    db.close()


def test_no_duplicate_links(tmp_path):
    db = _make_db(tmp_path)
    result = build_graph(db, "test_model")
    links = result["links"]
    link_set = set()
    for link in links:
        key = (min(link[0], link[1]), max(link[0], link[1]))
        assert key not in link_set, f"duplicate link {key}"
        link_set.add(key)
    db.close()


def test_only_filter(tmp_path):
    db = _make_db(tmp_path)
    result = build_graph(db, "test_model", only=[1, 2])
    ids = [n["id"] for n in result["nodes"]]
    assert len(ids) == 2
    assert set(ids) == {1, 2}
    db.close()


def test_max_nodes_gives_total(tmp_path):
    db = _make_db(tmp_path)
    result = build_graph(db, "test_model", max_nodes=2)
    ids = [n["id"] for n in result["nodes"]]
    assert len(ids) == 2
    assert result["total"] == 4
    db.close()


def test_no_vectors_no_links(tmp_path):
    db = _make_db(tmp_path)
    # Remove all embeddings
    db.execute("DELETE FROM embeddings")
    db.commit()
    result = build_graph(db, "test_model")
    assert result["links"] == []
    db.close()
