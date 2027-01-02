"""Tests for people.py and faces.py."""

from __future__ import annotations

import pathlib
import sqlite3

import numpy as np
import pytest

from mediahub.db import connection, init_db
from mediahub.faces import run_faces
from mediahub.people import (
    Problem, give_name, match, not_this, ignore, rename, forget, merge, moved,
    names, items_of, overview, person, faces_in, refresh_search,
)
from mediahub.stages import mark_done


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _vec(dim: int = 128, seed: float | None = None) -> np.ndarray:
    if seed is not None:
        rng = np.random.default_rng(seed)
        v = rng.normal(0, 1, size=dim).astype(np.float32)
    else:
        v = np.random.default_rng().normal(0, 1, size=dim).astype(np.float32)
    return v / np.linalg.norm(v)


def _blob(vec: np.ndarray) -> bytes:
    return vec.astype("<f4").tobytes()


def _make_db(tmp_path: pathlib.Path, n: int = 6) -> tuple[pathlib.Path, sqlite3.Connection]:
    """Create a DB with n assets and unique file paths."""
    db = tmp_path / "people.db"
    init_db(db)
    conn = sqlite3.connect(str(db))
    for i in range(1, n + 1):
        conn.execute(
            "INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) VALUES (?, ?, 'photo', 100, 'x')",
            (i, f"fp{i}"),
        )
        conn.execute(
            "INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at) VALUES (?, ?, ?, 100, 1, 'x')",
            (i, "/root", f"/root/p{i}.jpg"),
        )
        conn.execute(
            "INSERT INTO previews (asset_id, frame, path) VALUES (?, 0, ?)", (i, f"previews/{i}/0.jpg"),
        )
        conn.execute(
            "INSERT INTO search (rowid, caption, tags, visible_text) VALUES (?, 'caption', '', '')", (i,),
        )
    conn.commit()
    return db, conn


# ---------------------------------------------------------------------------
# give_name
# ---------------------------------------------------------------------------


def test_give_name_creates_person(tmp_path: pathlib.Path):
    db, conn = _make_db(tmp_path)
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_vec(128),))
    conn.commit()
    pid = give_name(conn, "Alice", [1], [])
    row = conn.execute("SELECT id, name FROM people WHERE id = ?", (pid,)).fetchone()
    assert row is not None
    assert row[1] == "Alice"


def test_give_name_existing_gets_id(tmp_path: pathlib.Path):
    db, conn = _make_db(tmp_path, n=4)
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_vec(128),))
    conn.commit()
    p1 = give_name(conn, "Alice", [1], [])
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (3, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_vec(128),))
    conn.commit()
    p2 = give_name(conn, "Alice", [2], [])
    assert p1 == p2


def test_give_name_empty_raises(tmp_path: pathlib.Path):
    db, conn = _make_db(tmp_path)
    with pytest.raises(Problem):
        give_name(conn, "Alice", [], [])


def test_give_name_bad_name_raises(tmp_path: pathlib.Path):
    db, conn = _make_db(tmp_path)
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_vec(128),))
    conn.commit()
    with pytest.raises(Problem):
        give_name(conn, "!!!", [1], [])


# ---------------------------------------------------------------------------
# match
# ---------------------------------------------------------------------------


def test_match_clear_face_gets_name_auto(tmp_path: pathlib.Path):
    """A face that matches a user-named person gets source='auto'."""
    db, conn = _make_db(tmp_path, n=4)
    similar = _vec(128, seed=42)
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector, person_id, source) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?, 1, 'user')", (_blob(similar),))
    conn.execute("INSERT INTO people (id, name, created_at) VALUES (1, 'Alice', 'x')")
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (2, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_blob(similar),))
    conn.commit()
    changed = match(conn)
    assert changed > 0
    row = conn.execute("SELECT person_id, source FROM faces WHERE asset_id = 2").fetchone()
    assert row is not None
    assert row[0] == 1
    assert row[1] == "auto"


def test_match_unlike_face_does_not_get_name(tmp_path: pathlib.Path):
    """A face that does not look like any person stays unnamed."""
    db, conn = _make_db(tmp_path, n=2)
    v1 = _vec(128, seed=10)
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector, person_id, source) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?, 1, 'user')", (_blob(v1),))
    conn.execute("INSERT INTO people (id, name, created_at) VALUES (1, 'Bob', 'x')")
    v2 = _vec(128, seed=999)
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (2, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_blob(v2),))
    conn.commit()
    match(conn)
    row = conn.execute("SELECT person_id FROM faces WHERE asset_id = 2").fetchone()
    assert row[0] is None


def test_match_rejected_never_gets_back(tmp_path: pathlib.Path):
    """A rejected face never gets the name again."""
    db, conn = _make_db(tmp_path, n=2)
    v = _vec(128, seed=10)
    conn.execute("INSERT INTO people (id, name, created_at) VALUES (1, 'Carol', 'x')")
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector, person_id, source) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?, 1, 'user')", (_blob(v),))
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (2, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_blob(v),))
    conn.execute("INSERT INTO face_rejections (face_id, person_id) VALUES (2, 1)")
    conn.commit()
    match(conn)
    row = conn.execute("SELECT person_id FROM faces WHERE asset_id = 2").fetchone()
    assert row[0] is None


def test_match_one_person_per_frame(tmp_path: pathlib.Path):
    """A person is assigned at most once per frame (asset_id, frame)."""
    db, conn = _make_db(tmp_path, n=3)
    v = _vec(128, seed=55)
    conn.execute("INSERT INTO people (id, name, created_at) VALUES (1, 'Dave', 'x')")
    # Face 1 is user-named for person 1
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector, person_id, source) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?, 1, 'user')", (_blob(v),))
    # Two faces in the same picture look like Dave
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (2, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_blob(v),))
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (2, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_blob(v),))
    conn.commit()
    match(conn)
    rows = conn.execute("SELECT id FROM faces WHERE person_id = 1 AND asset_id = 2").fetchall()
    assert len(rows) == 1


# ---------------------------------------------------------------------------
# not_this
# ---------------------------------------------------------------------------


def test_not_this_rejects(tmp_path: pathlib.Path):
    """not_this adds a rejection."""
    db, conn = _make_db(tmp_path, n=2)
    v = _vec(128, seed=33)
    conn.execute("INSERT INTO people (id, name, created_at) VALUES (1, 'Eve', 'x')")
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector, person_id, source) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?, 1, 'user')", (_blob(v),))
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (2, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_blob(v),))
    conn.commit()
    not_this(conn, 1, [2])
    row = conn.execute("SELECT person_id FROM face_rejections WHERE face_id = 2 AND person_id = 1").fetchone()
    assert row is not None


# ---------------------------------------------------------------------------
# ignore
# ---------------------------------------------------------------------------


def test_ignore_marks_ignored(tmp_path: pathlib.Path):
    """ignore sets ignored=1 and clears person_id."""
    db, conn = _make_db(tmp_path, n=2)
    v = _vec(128, seed=77)
    conn.execute("INSERT INTO people (id, name, created_at) VALUES (1, 'Frank', 'x')")
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector, person_id, source) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?, 1, 'user')", (_blob(v),))
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (2, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_blob(v),))
    conn.commit()
    ignore(conn, [2])
    row = conn.execute("SELECT ignored, person_id FROM faces WHERE id = 2").fetchone()
    assert row[0] == 1
    assert row[1] is None


# ---------------------------------------------------------------------------
# rename
# ---------------------------------------------------------------------------


def test_rename_works(tmp_path: pathlib.Path):
    """rename changes the name."""
    db, conn = _make_db(tmp_path, n=1)
    conn.execute("INSERT INTO people (id, name, created_at) VALUES (1, 'Old', 'x')")
    conn.commit()
    rename(conn, 1, "New")
    row = conn.execute("SELECT name FROM people WHERE id = 1").fetchone()
    assert row[0] == "New"


def test_rename_duplicate_raises(tmp_path: pathlib.Path):
    """rename to an existing name raises Problem."""
    db, conn = _make_db(tmp_path, n=1)
    conn.execute("INSERT INTO people (id, name, created_at) VALUES (1, 'A', 'x'), (2, 'B', 'x')")
    conn.commit()
    with pytest.raises(Problem):
        rename(conn, 1, "B")


# ---------------------------------------------------------------------------
# forget
# ---------------------------------------------------------------------------


def test_forget_removes_person(tmp_path: pathlib.Path):
    """forget removes the person and clears faces."""
    db, conn = _make_db(tmp_path, n=2)
    v = _vec(128, seed=88)
    conn.execute("INSERT INTO people (id, name, created_at) VALUES (1, 'Grace', 'x')")
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector, person_id, source) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?, 1, 'user')", (_blob(v),))
    conn.commit()
    forget(conn, 1)
    row = conn.execute("SELECT id FROM people WHERE id = 1").fetchone()
    assert row is None
    face = conn.execute("SELECT person_id FROM faces WHERE id = 1").fetchone()
    assert face[0] is None


# ---------------------------------------------------------------------------
# search integration
# ---------------------------------------------------------------------------


def test_name_in_search(tmp_path: pathlib.Path):
    """After giving a name, the person name appears in search."""
    db, conn = _make_db(tmp_path, n=1)
    v = _vec(128, seed=11)
    conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (1, 0, 0, 0, 0.1, 0.1, 30, 0.9, ?)", (_blob(v),))
    conn.commit()
    give_name(conn, "Henry", [1], [])
    row = conn.execute("SELECT people FROM search WHERE rowid = 1").fetchone()
    assert "henry" in row[0].lower()


# ---------------------------------------------------------------------------
# run_faces with fake finder
# ---------------------------------------------------------------------------


def test_run_faces_with_fake_finder(tmp_path: pathlib.Path):
    """run_faces with a fake finder finds faces and marks done."""
    db, conn = _make_db(tmp_path, n=2)
    for i in range(1, 3):
        preview_dir = tmp_path / f"previews/{i}"
        preview_dir.mkdir(parents=True, exist_ok=True)
        (preview_dir / "0.jpg").write_bytes(b"fake image data" * 100)

    def fake_finder(path):
        return [{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2, "size_px": 50, "score": 0.9,
                 "vector": _vec(128, seed=42 + hash(str(path)) % 1000)}]

    mark_done(conn, 1, "prepare", "v")
    mark_done(conn, 1, "embed", "m")
    mark_done(conn, 1, "describe", "m")
    mark_done(conn, 2, "prepare", "v")
    mark_done(conn, 2, "embed", "m")
    mark_done(conn, 2, "describe", "m")
    conn.commit()

    done, failed = run_faces(conn, tmp_path, limit=None, make_finder=lambda _: type("Fake", (), {"find": lambda _, p: fake_finder(p)})())
    assert done == 2
    assert failed == 0


def test_run_faces_second_run_does_nothing(tmp_path: pathlib.Path):
    """A second run on already-done assets does nothing."""
    db, conn = _make_db(tmp_path, n=2)
    for i in range(1, 3):
        preview_dir = tmp_path / f"previews/{i}"
        preview_dir.mkdir(parents=True, exist_ok=True)
        (preview_dir / "0.jpg").write_bytes(b"fake image data" * 100)

    mark_done(conn, 1, "faces", "yunet-2026may;sface-2021dec;1")
    mark_done(conn, 2, "faces", "yunet-2026may;sface-2021dec;1")
    conn.commit()

    def fake_finder(path):
        return []

    done, failed = run_faces(conn, tmp_path, limit=None, make_finder=lambda _: type("Fake", (), {"find": lambda _, p: fake_finder(p)})())
    assert done == 0


def test_run_faces_broken_picture_does_not_stop(tmp_path: pathlib.Path):
    """A broken picture raises but does not stop the run."""
    db, conn = _make_db(tmp_path, n=2)
    # Only asset 1 has a valid preview directory
    preview_dir1 = tmp_path / "previews/1"
    preview_dir1.mkdir(parents=True, exist_ok=True)
    (preview_dir1 / "0.jpg").write_bytes(b"fake image data" * 100)
    # Asset 2: no preview at all, so finder will fail

    mark_done(conn, 1, "prepare", "v")
    mark_done(conn, 1, "embed", "m")
    mark_done(conn, 1, "describe", "m")
    mark_done(conn, 2, "prepare", "v")
    mark_done(conn, 2, "embed", "m")
    mark_done(conn, 2, "describe", "m")
    conn.commit()

    def fake_finder(path):
        if path.parent.name == "1":
            return [{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2, "size_px": 50, "score": 0.9,
                     "vector": _vec(128, seed=42)}]
        raise ValueError("cannot read")

    done, failed = run_faces(conn, tmp_path, limit=None, make_finder=lambda _: type("Fake", (), {"find": lambda _, p: fake_finder(p)})())
    assert done == 1
    assert failed == 1


# ---------------------------------------------------------------------------
# merge, and the looks a merged person keeps
# ---------------------------------------------------------------------------


def _near(base: np.ndarray, angle: float, seed: int) -> np.ndarray:
    """A unit vector with this cosine to base."""
    other = _vec(seed=seed)
    other = other - base * float(other @ base)
    other /= np.linalg.norm(other)
    return (base * angle + other * np.sqrt(1 - angle ** 2)).astype(np.float32)


def _face(conn: sqlite3.Connection, asset: int, vector: np.ndarray, frame: int = 0) -> int:
    return conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector) VALUES (?, ?, 0, 0, 0.1, 0.1, 30, 0.9, ?)",
                        (asset, frame, _blob(vector))).lastrowid


def _three_people(tmp_path: pathlib.Path):
    """Ann and Bea are really one person with two looks, Cid is someone else. Each: one confirmed, two automatic."""
    _, conn = _make_db(tmp_path, 9)
    looks = [_vec(seed=s) for s in (1, 2, 3)]
    faces = [[_face(conn, 3 * p + 1 + i, _near(look, c, 50 + 3 * p + i)) for i, c in enumerate((1.0, 0.62, 0.6))] for p, look in enumerate(looks)]
    ids = [give_name(conn, name, [mine[0]], []) for name, mine in zip(("Ann", "Bea", "Cid"), faces)]
    for who, mine in zip(ids, faces):
        assert conn.execute("SELECT count(*) FROM faces WHERE person_id = ?", (who,)).fetchone()[0] == 3
    return conn, looks, faces, ids


def _owner(conn: sqlite3.Connection, face: int):
    return conn.execute("SELECT person_id, source, look FROM faces WHERE id = ?", (face,)).fetchone()


def test_merge_keeps_every_face_of_both(tmp_path: pathlib.Path):
    conn, _, faces, (ann, bea, cid) = _three_people(tmp_path)
    cids = [_owner(conn, f) for f in faces[2]]
    merge(conn, bea, ann)
    match(conn)
    assert [_owner(conn, f)[:2] for f in faces[0] + faces[1]] == [(ann, "user"), (ann, "auto"), (ann, "auto")] * 2
    assert [_owner(conn, f) for f in faces[2]] == cids
    assert dict(names(conn)) == {ann: "Ann", cid: "Cid"}
    found = lambda word: {i for i, in conn.execute("SELECT rowid FROM search WHERE search MATCH ?", (word,))}
    assert found("ann") == {1, 2, 3, 4, 5, 6} and found("bea") == set()


def test_merge_carries_rejections_but_confirmed_faces_win(tmp_path: pathlib.Path):
    conn, _, faces, (ann, bea, cid) = _three_people(tmp_path)
    not_this(conn, bea, [faces[1][1]])
    conn.execute("INSERT INTO face_rejections VALUES (?, ?)", (faces[1][0], ann))
    merge(conn, bea, ann)
    assert conn.execute("SELECT * FROM face_rejections").fetchall() == [(faces[1][1], ann)]
    assert _owner(conn, faces[1][1])[0] is None and _owner(conn, faces[1][0])[:2] == (ann, "user")


def test_merge_refuses_itself_and_unknown_people(tmp_path: pathlib.Path):
    conn, _, _, (ann, *_) = _three_people(tmp_path)
    for pair in ((ann, ann), (ann, 99), (99, ann)):
        with pytest.raises(Problem):
            merge(conn, *pair)


def test_new_confirmed_face_joins_the_nearest_look(tmp_path: pathlib.Path):
    conn, looks, faces, (ann, bea, cid) = _three_people(tmp_path)
    merge(conn, bea, ann)
    give_name(conn, "Ann", [faces[1][1]], [])
    assert _owner(conn, faces[1][1]) == (ann, "user", _owner(conn, faces[1][0])[2])
    assert _owner(conn, faces[0][0])[2] != _owner(conn, faces[1][0])[2]
    give_name(conn, "Cid", [faces[1][1]], [])
    assert _owner(conn, faces[1][1]) == (cid, "user", 0)


def test_moved_counts_faces_that_left_someone_else(tmp_path: pathlib.Path):
    conn, _, faces, (ann, bea, cid) = _three_people(tmp_path)
    before = dict(conn.execute("SELECT id, person_id FROM faces WHERE source = 'auto'"))
    assert moved(conn, before, ann) == []
    give_name(conn, "Ann", [faces[1][1], faces[1][2], faces[2][1]], [])
    assert moved(conn, before, ann) == [{"name": "Bea", "count": 2}, {"name": "Cid", "count": 1}]


def test_version_5_gets_looks_and_keeps_faces(tmp_path: pathlib.Path):
    conn, _, faces, _ = _three_people(tmp_path)
    conn.execute("ALTER TABLE faces DROP COLUMN look")
    conn.execute("PRAGMA user_version = 5")
    conn.commit()
    before = conn.execute("SELECT * FROM faces").fetchall()
    init_db(tmp_path / "people.db")
    after = conn.execute("SELECT * FROM faces").fetchall()
    assert [row[:-1] for row in after] == before and {row[-1] for row in after} == {0}
    assert (tmp_path / "people-before-v6.db").exists()
