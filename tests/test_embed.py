"""Tests for src/mediahub/embed.py (Milestone 3)."""

from __future__ import annotations

import sqlite3
import types

import numpy as np
import pytest

from mediahub.db import connection, init_db
from mediahub.stages import mark_done
from mediahub.embed import (
    DIM,
    embed_asset,
    from_blob,
    most_similar,
    normalize,
    run_embed,
    to_blob,
)


def unit(i):
    v = np.zeros(768, dtype=np.float32)
    v[i] = 1.0
    return v


class FakeEmbedder:
    def __init__(self, vectors):
        self.vectors = list(vectors)

    def embed_images(self, paths):
        return [self.vectors.pop(0) for _ in paths]


def make_db(tmp_path, frames_per_asset):
    """One asset per entry, with that many previews and prepare marked done."""
    db = tmp_path / "m.db"
    init_db(db)
    conn = sqlite3.connect(db)
    for i, frames in enumerate(frames_per_asset, 1):
        conn.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) "
            "VALUES (?, ?, 'photo', 1, 'x')",
            (i, f"fp{i}"),
        )
        conn.execute(
            "INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at) "
            "VALUES (?, '/r', ?, 1, 1, 'x')",
            (i, f"/r/{i}.jpg"),
        )
        for n in range(frames):
            conn.execute(
                "INSERT INTO previews VALUES (?, ?, NULL, ?)",
                (i, n, f"previews/{i}/{n}.jpg"),
            )
        mark_done(conn, i, "prepare", "v")
    conn.commit()
    return conn


# ---------------------------------------------------------------------------
# Test 1: from_blob(to_blob(v)) equals v
# ---------------------------------------------------------------------------


def test_blob_round_trip():
    v = np.array([1.0, 2.0, 3.0], dtype=np.float32)
    restored = from_blob(to_blob(v))
    np.testing.assert_array_equal(restored, v)


# ---------------------------------------------------------------------------
# Test 2: One frame — frame -1 equals frame 0
# ---------------------------------------------------------------------------


def test_one_frame_whole_equals_frame(tmp_path):
    conn = make_db(tmp_path, [1])
    embedder = FakeEmbedder([unit(0)])
    settings = types.SimpleNamespace(embed_model="fake")
    done, failed = run_embed(conn, tmp_path, settings, None, lambda n: embedder)
    assert done == 1
    row0 = conn.execute(
        "SELECT vector FROM embeddings WHERE asset_id=1 AND frame=0"
    ).fetchone()
    rowm1 = conn.execute(
        "SELECT vector FROM embeddings WHERE asset_id=1 AND frame=-1"
    ).fetchone()
    np.testing.assert_array_equal(from_blob(row0[0]), from_blob(rowm1[0]))


# ---------------------------------------------------------------------------
# Test 3: Two frames — frame -1 has 0.7071 in places 0 and 1
# ---------------------------------------------------------------------------


def test_two_frames_mean(tmp_path):
    conn = make_db(tmp_path, [2])
    embedder = FakeEmbedder([unit(0), unit(1)])
    settings = types.SimpleNamespace(embed_model="fake")
    done, failed = run_embed(conn, tmp_path, settings, None, lambda n: embedder)
    assert done == 1
    rowm1 = conn.execute(
        "SELECT vector FROM embeddings WHERE asset_id=1 AND frame=-1"
    ).fetchone()
    whole = from_blob(rowm1[0])
    assert abs(whole[0] - 0.7071) < 0.01
    assert abs(whole[1] - 0.7071) < 0.01


# ---------------------------------------------------------------------------
# Test 4: Two assets, first NaN → (1, 1), asset 1 is error
# ---------------------------------------------------------------------------


def test_nan_second_succeeds(tmp_path):
    db_path = tmp_path / "m.db"
    make_db(tmp_path, [1, 1])
    good_vec = unit(0)
    call_count = [0]

    class FailingEmbedder:
        def __init__(self, vectors):
            self.vectors = list(vectors)

        def embed_images(self, paths):
            call_count[0] += 1
            if call_count[0] == 1:
                return [np.full(768, float("nan"), dtype=np.float32)]
            return [self.vectors.pop(0)]

    embedder = FailingEmbedder([good_vec])
    settings = types.SimpleNamespace(embed_model="fake")
    done, failed = run_embed(
        sqlite3.connect(str(db_path)), tmp_path, settings, None,
        lambda n: embedder,
    )
    assert (done, failed) == (1, 1)
    new_conn = sqlite3.connect(str(db_path))
    status = new_conn.execute(
        "SELECT status FROM stage_status WHERE asset_id=1 AND stage='embed'"
    ).fetchone()
    assert status is not None
    assert status[0] == "error"
    new_conn.close()


# ---------------------------------------------------------------------------
# Test 5: Same as test 4 with vector of length 5
# ---------------------------------------------------------------------------


def test_nan_length_5(tmp_path):
    db_path = tmp_path / "m.db"
    make_db(tmp_path, [1, 1])
    good_vec = np.zeros(768, dtype=np.float32)
    good_vec[0] = 1.0
    call_count = [0]

    class FailingEmbedder:
        def __init__(self, vectors):
            self.vectors = list(vectors)

        def embed_images(self, paths):
            call_count[0] += 1
            if call_count[0] == 1:
                return [np.zeros(5, dtype=np.float32)]
            return [self.vectors.pop(0)]

    embedder = FailingEmbedder([good_vec])
    settings = types.SimpleNamespace(embed_model="fake")
    done, failed = run_embed(
        sqlite3.connect(str(db_path)), tmp_path, settings, None,
        lambda n: embedder,
    )
    assert (done, failed) == (1, 1)
    new_conn = sqlite3.connect(str(db_path))
    status = new_conn.execute(
        "SELECT status FROM stage_status WHERE asset_id=1 AND stage='embed'"
    ).fetchone()
    assert status is not None
    assert status[0] == "error"
    new_conn.close()


# ---------------------------------------------------------------------------
# Test 6: Second run returns (0, 0), embedder not called
# ---------------------------------------------------------------------------


def test_second_run_empty(tmp_path):
    db_path = tmp_path / "m.db"
    make_db(tmp_path, [1])
    embedder = FakeEmbedder([unit(0)])
    settings = types.SimpleNamespace(embed_model="fake")
    done1, _ = run_embed(
        sqlite3.connect(str(db_path)), tmp_path, settings, None,
        lambda n: embedder,
    )
    assert done1 == 1
    called = [False]

    def fail_embedder(name):
        called[0] = True
        raise RuntimeError("should not be called")

    done2, failed2 = run_embed(
        sqlite3.connect(str(db_path)), tmp_path, settings, None,
        lambda n: fail_embedder(n),
    )
    assert (done2, failed2) == (0, 0)
    assert not called[0], "embedder should not be called on second run"


# ---------------------------------------------------------------------------
# Test 7: Changed embed_model embeds again
# ---------------------------------------------------------------------------


def test_changed_model_embeds_again(tmp_path):
    db_path = tmp_path / "m.db"
    make_db(tmp_path, [1])
    embedder1 = FakeEmbedder([unit(0)])
    settings1 = types.SimpleNamespace(embed_model="v1")
    done1, _ = run_embed(
        sqlite3.connect(str(db_path)), tmp_path, settings1, None,
        lambda n: embedder1,
    )
    assert done1 == 1
    embedder2 = FakeEmbedder([unit(1)])
    settings2 = types.SimpleNamespace(embed_model="v2")
    done2, _ = run_embed(
        sqlite3.connect(str(db_path)), tmp_path, settings2, None,
        lambda n: embedder2,
    )
    assert done2 == 1


# ---------------------------------------------------------------------------
# Test 8: most_similar returns closest first, skips missing file
# ---------------------------------------------------------------------------


def test_most_similar_order(tmp_path):
    db_path = tmp_path / "m.db"
    make_db(tmp_path, [1, 1])
    embedder = FakeEmbedder([unit(0), unit(1)])
    settings = types.SimpleNamespace(embed_model="fake")
    conn = sqlite3.connect(str(db_path))
    done, _ = run_embed(conn, tmp_path, settings, None, lambda n: embedder)
    assert done == 2
    # Mark file for asset 2 as missing
    conn.execute(
        "UPDATE files SET missing_since='x' WHERE asset_id=2"
    )
    conn.commit()
    query = unit(0)
    results = most_similar(conn, "fake", query, count=10)
    assert len(results) == 1
    assert results[0][1] > 0  # positive score
    conn.close()
