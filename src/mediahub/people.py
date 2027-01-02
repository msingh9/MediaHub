"""People: names given to faces, and matching the other faces to them."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from typing import Any

import numpy as np

SURE = 0.55      # similarity from which a face gets the name by itself (about 1 in 100 strangers pass)
MAYBE = 0.42     # from here it is only suggested
GROUP = 0.50     # average similarity inside a group of unnamed faces
MAX_GROUPED = 8000
SHOWN = 24       # faces shown per group

PRESENT = "EXISTS (SELECT 1 FROM files f WHERE f.asset_id = {0}.asset_id AND f.missing_since IS NULL)"


class Problem(Exception):
    """A request that can't be done. The text is shown to the user."""


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _vectors(rows: list[tuple]) -> np.ndarray:
    return np.frombuffer(b"".join(row[-1] for row in rows), dtype="<f4").reshape(len(rows), -1)


def refresh_search(conn: sqlite3.Connection, asset_ids: list[int]) -> None:
    """Write the search rows of these assets again, from their description and people."""
    for asset_id in asset_ids:
        text = conn.execute("SELECT caption, tags, visible_text FROM descriptions WHERE asset_id = ?", (asset_id,)).fetchone()
        names = [n for n, in conn.execute(
            "SELECT DISTINCT p.name FROM faces f JOIN people p ON p.id = f.person_id WHERE f.asset_id = ? ORDER BY p.name", (asset_id,))]
        conn.execute("DELETE FROM search WHERE rowid = ?", (asset_id,))
        if text or names:
            caption, tags, visible = text or ("", "[]", "")
            conn.execute("INSERT INTO search (rowid, caption, tags, visible_text, people) VALUES (?, ?, ?, ?, ?)",
                         (asset_id, caption, " ".join(json.loads(tags)), visible, ", ".join(names)))


# ---- matching ----

def _looks(conn: sqlite3.Connection, person_id: int | None = None) -> dict[tuple[int, int], tuple[np.ndarray, int]]:
    """Per (person, look): the average of the faces the user confirmed, and how many there are.

    A person usually has one look. Merging two names keeps both, because one average of two
    different sets of faces fits neither of them well.
    """
    rows = conn.execute("SELECT person_id, look, vector FROM faces WHERE source = 'user' AND (? IS NULL OR person_id = ?) "
                        "ORDER BY person_id, look, id", (person_id, person_id)).fetchall()
    grouped: dict[tuple[int, int], list[tuple]] = defaultdict(list)
    for row in rows:
        grouped[row[0], row[1]].append(row)
    result = {}
    for key, mine in grouped.items():
        average = _vectors(mine).mean(axis=0)
        result[key] = average / max(float(np.linalg.norm(average)), 1e-6), len(mine)
    return result


def _scores(conn: sqlite3.Connection, rows: list[tuple]) -> tuple[list[int], np.ndarray]:
    """People ids, and how much each face (id, ..., vector) looks like each person.

    Only faces the user confirmed count as examples, so mistakes can't spread.
    """
    looks = _looks(conn)
    people = sorted({person for person, _ in looks})
    if not looks or not rows:
        return people, np.zeros((len(rows), len(people)), dtype=np.float32)
    vectors = _vectors(rows)
    columns: dict[int, np.ndarray] = {}
    for (person, _), (average, count) in looks.items():
        # An average of several faces is a smoother target that strangers reach more easily, so ask for more.
        mine = vectors @ average - 0.07 * min(count - 1, 4) / 4
        columns[person] = np.maximum(columns[person], mine) if person in columns else mine
    scores = np.stack([columns[person] for person in people], axis=1)
    row_of, column_of = {row[0]: i for i, row in enumerate(rows)}, {p: i for i, p in enumerate(people)}
    for face, person in conn.execute("SELECT face_id, person_id FROM face_rejections"):
        if face in row_of and person in column_of:
            scores[row_of[face], column_of[person]] = -1
    return people, scores


def match(conn: sqlite3.Connection) -> int:
    """Give every face that the user did not decide on the name it clearly fits. Returns how many changed."""
    rows = conn.execute("SELECT id, asset_id, frame, person_id, vector FROM faces "
                        "WHERE ignored = 0 AND (source IS NULL OR source = 'auto') ORDER BY id").fetchall()
    people, scores = _scores(conn, rows)
    # A person is in one frame only once.
    taken = {tuple(row) for row in conn.execute("SELECT asset_id, frame, person_id FROM faces WHERE source = 'user'")}
    found: dict[int, int] = {}
    if people and rows:
        best, value = scores.argmax(axis=1), scores.max(axis=1)
        for i in np.argsort(-value, kind="stable").tolist():
            if value[i] < SURE:
                break
            place = (rows[i][1], rows[i][2], people[best[i]])
            if place not in taken:
                taken.add(place)
                found[rows[i][0]] = people[best[i]]
    changed = [(found.get(row[0]), row) for row in rows if found.get(row[0]) != row[3]]
    conn.executemany("UPDATE faces SET person_id = ?, source = ? WHERE id = ?",
                     [(person, "auto" if person else None, row[0]) for person, row in changed])
    refresh_search(conn, sorted({row[1] for _, row in changed}))
    return len(changed)


def group(conn: sqlite3.Connection) -> int:
    """Put unnamed faces that look alike in groups. Returns the number of groups."""
    from sklearn.cluster import AgglomerativeClustering

    rows = conn.execute("SELECT id, vector FROM faces WHERE person_id IS NULL AND ignored = 0 ORDER BY size_px DESC, id").fetchall()
    conn.execute("UPDATE faces SET group_id = NULL")
    if not rows:
        return 0
    vectors = _vectors(rows)
    first = vectors[:MAX_GROUPED]
    labels = np.zeros(1, dtype=int) if len(first) == 1 else AgglomerativeClustering(
        n_clusters=None, metric="cosine", linkage="average", distance_threshold=1 - GROUP).fit_predict(first)
    count = int(labels.max()) + 1
    if len(vectors) > len(first):  # the smallest faces of a very large library join the nearest group
        centres = np.stack([first[labels == i].mean(axis=0) for i in range(count)])
        centres /= np.linalg.norm(centres, axis=1, keepdims=True)
        rest = vectors[MAX_GROUPED:] @ centres.T
        near = np.where(rest.max(axis=1) >= GROUP, rest.argmax(axis=1), np.arange(len(rest)) + count)
        labels = np.concatenate([labels, near])
    conn.executemany("UPDATE faces SET group_id = ? WHERE id = ?", [(int(g) + 1, row[0]) for g, row in zip(labels, rows)])
    return len(set(labels.tolist()))


# ---- what the page shows ----

def names(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    return conn.execute("SELECT id, name FROM people ORDER BY name COLLATE NOCASE").fetchall()


def items_of(conn: sqlite3.Connection, person_id: int) -> list[int]:
    return [i for i, in conn.execute(
        f"SELECT DISTINCT x.asset_id FROM faces x WHERE x.person_id = ? AND {PRESENT.format('x')} ORDER BY x.asset_id", (person_id,))]


def overview(conn: sqlite3.Connection, limit: int = 30) -> dict[str, Any]:
    people = [dict(zip(("id", "name", "items", "cover"), row)) for row in conn.execute(
        "SELECT p.id, p.name, "
        f" (SELECT count(DISTINCT x.asset_id) FROM faces x WHERE x.person_id = p.id AND {PRESENT.format('x')}), "
        " (SELECT x.id FROM faces x WHERE x.person_id = p.id ORDER BY x.source = 'user' DESC, x.size_px DESC LIMIT 1) "
        "FROM people p ORDER BY 3 DESC, p.name COLLATE NOCASE")]
    grouped: dict[int, dict[int, int]] = defaultdict(dict)
    for face, asset, number in conn.execute(
        "SELECT x.id, x.asset_id, coalesce(x.group_id, -x.id) FROM faces x WHERE x.person_id IS NULL AND x.ignored = 0 "
        f"AND {PRESENT.format('x')} ORDER BY x.size_px DESC"):
        grouped[number].setdefault(asset, face)  # one face per photo or video
    ordered = sorted(grouped.items(), key=lambda pair: -len(pair[1]))
    return {
        "people": people,
        "groups": [{"id": number, "items": len(faces), "faces": list(faces.values())[:SHOWN]} for number, faces in ordered[:limit]],
        "more": max(len(ordered) - limit, 0),
    }


def person(conn: sqlite3.Connection, person_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT id, name FROM people WHERE id = ?", (person_id,)).fetchone()
    if row is None:
        return None
    def faces(source: str) -> list[int]:
        best: dict[int, int] = {}
        for face, asset in conn.execute(
            f"SELECT x.id, x.asset_id FROM faces x WHERE x.person_id = ? AND x.source = ? AND {PRESENT.format('x')} "
            "ORDER BY x.size_px DESC", (person_id, source)):
            best.setdefault(asset, face)
        return list(best.values())
    rows = conn.execute("SELECT x.id, x.asset_id, x.vector FROM faces x WHERE x.person_id IS NULL AND x.ignored = 0 "
                        f"AND {PRESENT.format('x')} ORDER BY x.id").fetchall()
    people, scores = _scores(conn, rows)
    maybe: dict[int, int] = {}
    if person_id in people and rows:
        mine = scores[:, people.index(person_id)]
        for i in np.argsort(-mine, kind="stable").tolist():
            if mine[i] < MAYBE or len(maybe) >= SHOWN:
                break
            maybe.setdefault(rows[i][1], rows[i][0])
    return {"id": row[0], "name": row[1], "items": len(items_of(conn, person_id)),
            "confirmed": faces("user"), "auto": faces("auto"), "maybe": list(maybe.values())}


def faces_in(conn: sqlite3.Connection, asset_id: int) -> list[dict[str, Any]]:
    """The faces in one item, each person once, for the large view."""
    seen: set[Any] = set()
    result = []
    for face, person_id, name, number in conn.execute(
        "SELECT x.id, x.person_id, p.name, x.group_id FROM faces x LEFT JOIN people p ON p.id = x.person_id "
        "WHERE x.asset_id = ? AND x.ignored = 0 ORDER BY x.person_id IS NULL, x.size_px DESC", (asset_id,)):
        key = ("person", person_id) if person_id else ("group", number if number is not None else -face)
        if key not in seen:
            seen.add(key)
            result.append({"id": face, "person": person_id, "name": name})
    return result


# ---- what the user decides ----

def _expand(conn: sqlite3.Connection, faces: list[int]) -> list[int]:
    """These faces, and the same face in other frames of the same video."""
    return [i for i, in conn.execute(
        "SELECT DISTINCT y.id FROM faces x JOIN faces y ON y.id = x.id OR (y.asset_id = x.asset_id AND y.ignored = x.ignored "
        " AND ((x.person_id IS NULL AND y.person_id IS NULL AND y.group_id = x.group_id) OR (y.person_id = x.person_id AND y.source = x.source))) "
        "WHERE x.id IN (SELECT value FROM json_each(?))", (json.dumps(faces),))]


def _assets(conn: sqlite3.Connection, faces: list[int]) -> list[int]:
    return [i for i, in conn.execute("SELECT DISTINCT asset_id FROM faces WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(faces),))]


def clean_name(name: Any) -> str:
    text = " ".join(name.split()) if isinstance(name, str) else ""
    if not any(ch.isalnum() for ch in text) or len(text) > 80:
        raise Problem("Type a name of up to 80 characters.")
    return text


def _reject(conn: sqlite3.Connection, faces: list[int], person_id: int) -> None:
    conn.executemany("INSERT OR IGNORE INTO face_rejections (face_id, person_id) VALUES (?, ?)", [(f, person_id) for f in faces])


def _nearest_looks(conn: sqlite3.Connection, person_id: int, faces: list[int]) -> list[tuple[int, int]]:
    """(look, face) for each face that is newly confirmed for this person: the look it is most like."""
    looks = _looks(conn, person_id)
    rows = conn.execute("SELECT id, vector FROM faces WHERE id IN (SELECT value FROM json_each(?)) "
                        "AND NOT (person_id IS ? AND source IS 'user')", (json.dumps(faces), person_id)).fetchall()
    if not rows or not looks:
        return [(0, row[0]) for row in rows]
    numbers = [look for _, look in looks]
    best = (_vectors(rows) @ np.stack([average for average, _ in looks.values()], axis=1)).argmax(axis=1)
    return [(numbers[i], row[0]) for i, row in zip(best.tolist(), rows)]


def moved(conn: sqlite3.Connection, before: dict[int, int], person_id: int) -> list[dict[str, Any]]:
    """Who lost automatic faces to this person, given the automatic faces before. Most faces first."""
    now = {face for face, in conn.execute("SELECT id FROM faces WHERE person_id = ?", (person_id,))}
    lost = Counter(person for face, person in before.items() if face in now and person != person_id)
    called = dict(names(conn))
    return [{"name": called[person], "count": count} for person, count in lost.most_common() if person in called]


def give_name(conn: sqlite3.Connection, name: Any, faces: list[int], without: list[int]) -> int:
    """Name these faces. An existing name gets more examples. Returns the person id."""
    text, faces, without = clean_name(name), _expand(conn, faces), _expand(conn, without)
    faces = [f for f in faces if f not in set(without)]
    if not faces:
        raise Problem("Choose at least one face.")
    row = conn.execute("SELECT id FROM people WHERE name = ? COLLATE NOCASE", (text,)).fetchone()
    person_id = row[0] if row else conn.execute("INSERT INTO people (name, created_at) VALUES (?, ?)", (text, _now())).lastrowid
    conn.executemany("UPDATE faces SET look = ? WHERE id = ?", _nearest_looks(conn, person_id, faces))
    conn.executemany("UPDATE faces SET person_id = ?, source = 'user', ignored = 0 WHERE id = ?", [(person_id, f) for f in faces])
    conn.executemany("DELETE FROM face_rejections WHERE face_id = ? AND person_id = ?", [(f, person_id) for f in faces])
    _reject(conn, without, person_id)
    refresh_search(conn, _assets(conn, faces))
    match(conn)
    return person_id


def not_this(conn: sqlite3.Connection, person_id: int, faces: list[int]) -> None:
    faces = _expand(conn, faces)
    _reject(conn, faces, person_id)
    conn.executemany("UPDATE faces SET person_id = NULL, source = NULL, look = 0 WHERE id = ? AND person_id = ?", [(f, person_id) for f in faces])
    refresh_search(conn, _assets(conn, faces))
    match(conn)


def ignore(conn: sqlite3.Connection, faces: list[int]) -> None:
    faces = _expand(conn, faces)
    conn.executemany("UPDATE faces SET ignored = 1, person_id = NULL, source = NULL, look = 0 WHERE id = ?", [(f,) for f in faces])
    refresh_search(conn, _assets(conn, faces))


def rename(conn: sqlite3.Connection, person_id: int, name: Any) -> None:
    text = clean_name(name)
    if conn.execute("SELECT 1 FROM people WHERE name = ? COLLATE NOCASE AND id != ?", (text, person_id)).fetchone():
        raise Problem(f"There is already someone called {text}.")
    conn.execute("UPDATE people SET name = ? WHERE id = ?", (text, person_id))
    refresh_search(conn, _assets_of(conn, person_id))


def merge(conn: sqlite3.Connection, person_id: int, into: int) -> None:
    """Two names are one person: everything of the first goes to the second, whose name stays."""
    if person_id == into or not {person_id, into} <= {number for number, _ in names(conn)}:
        raise Problem("That did not work.")
    assets = _assets_of(conn, person_id)
    free = conn.execute("SELECT coalesce(max(look), -1) + 1 FROM faces WHERE person_id = ? AND source = 'user'", (into,)).fetchone()[0]
    conn.execute("UPDATE faces SET look = look + ? WHERE person_id = ? AND source = 'user'", (free, person_id))
    conn.execute("UPDATE faces SET person_id = ? WHERE person_id = ?", (into, person_id))
    conn.execute("INSERT OR IGNORE INTO face_rejections (face_id, person_id) SELECT face_id, ? FROM face_rejections WHERE person_id = ?", (into, person_id))
    conn.execute("DELETE FROM face_rejections WHERE person_id = ?", (person_id,))
    conn.execute("DELETE FROM face_rejections WHERE person_id = ? AND face_id IN (SELECT id FROM faces WHERE person_id = ? AND source = 'user')", (into, into))
    conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
    refresh_search(conn, assets)
    match(conn)


def forget(conn: sqlite3.Connection, person_id: int) -> None:
    """Remove the name. The faces go back to the unnamed ones."""
    assets = _assets_of(conn, person_id)
    conn.execute("UPDATE faces SET person_id = NULL, source = NULL, look = 0 WHERE person_id = ?", (person_id,))
    conn.execute("DELETE FROM face_rejections WHERE person_id = ?", (person_id,))
    conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
    refresh_search(conn, assets)
    match(conn)
    group(conn)


def _assets_of(conn: sqlite3.Connection, person_id: int) -> list[int]:
    return [i for i, in conn.execute("SELECT DISTINCT asset_id FROM faces WHERE person_id = ?", (person_id,))]
