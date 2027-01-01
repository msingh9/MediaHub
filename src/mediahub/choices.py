"""What the library includes. The user decides this on the Settings page.

A rule names a kind of item, a folder, a person or a word. It leaves items out everywhere ("none"),
or only out of random photos on the TV ("here"). No rule means the items are included everywhere.
"""

from __future__ import annotations

import functools
import json
import re
import sqlite3
from typing import Any

from mediahub.people import Problem, items_of, names

SMALL = 400  # pixels on the short side

# The caption names its subject first: "A pencil drawing of a dog", but not "A child holding a drawing".
_BEFORE = re.compile(r"^\W*(?:an?|the)?\s*(?:close-?\s?up|photo(?:graph)?|picture|image|scan|view)(?: (?:shot|view|photo))? of ", re.I)
_AFTER = re.compile(r"\b(?:of|with|in|on|at|by|and|or|is|are|for|from|that|where|next|behind|(?!painting|drawing)\w+ing)\b", re.I)
_SUBJECTS = {
    "art": re.compile(r"\b(?:painting|drawing|sketch|illustration|cartoon|artwork|mural|collage|comic|poster|clip ?art)s?\b", re.I),
    "screens": re.compile(r"\b(?:screenshot|document|receipt|invoice|diagram|certificate|page|chart|letter"
                          r"|(?:phone|mobile|computer) screen|(?:consent|application|tax|order) form|text message)s?\b", re.I),
}
KINDS = ("photo", "video", "art", "screens", "small")
MODES = ("none", "here")


@functools.lru_cache(maxsize=200_000)
def _subject_is(kind: str, caption: str) -> bool:
    return bool(_SUBJECTS[kind].search(_AFTER.split(_BEFORE.sub("", caption), maxsplit=1)[0]))


def _of_kind(conn: sqlite3.Connection, kind: str) -> set[int]:
    if kind in ("photo", "video"):
        return {i for i, in conn.execute("SELECT id FROM assets WHERE kind = ?", (kind,))}
    if kind == "small":
        return {i for i, in conn.execute("SELECT id FROM assets WHERE kind = 'photo' AND min(width, height) < ?", (SMALL,))}
    return {i for i, caption in conn.execute("SELECT asset_id, caption FROM descriptions") if _subject_is(kind, caption)}


def _with_word(conn: sqlite3.Connection, word: str) -> set[int]:
    return {i for i, in conn.execute("SELECT rowid FROM search WHERE search MATCH ?", ('"' + word.replace('"', '""') + '"',))}


def _only_in(conn: sqlite3.Connection, folders: list[str]) -> set[int]:
    """Items with no copy outside these folders."""
    if not folders:
        return set()
    starts = tuple(folder.rstrip("/") + "/" for folder in folders)
    inside, outside = set(), set()
    for asset_id, path in conn.execute("SELECT asset_id, path FROM files WHERE missing_since IS NULL"):
        (inside if path.startswith(starts) else outside).add(asset_id)
    return inside - outside


def left_out(conn: sqlite3.Connection, tv: bool = False) -> set[int]:
    """The ids the library leaves out; with *tv*, those that random photos on the TV leave out."""
    rules = conn.execute("SELECT what, value FROM choices" + ("" if tv else " WHERE mode = 'none'")).fetchall()
    ids = _only_in(conn, [value for what, value in rules if what == "folder"])
    for what, value in rules:
        if what == "kind":
            ids |= _of_kind(conn, value)
        elif what == "person":
            ids |= set(items_of(conn, int(value)))
        elif what == "word":
            ids |= _with_word(conn, value)
    return ids


def _present(conn: sqlite3.Connection) -> set[int]:
    return {i for i, in conn.execute("SELECT DISTINCT asset_id FROM files WHERE missing_since IS NULL")}


def count_left_out(conn: sqlite3.Connection) -> int:
    ids = left_out(conn)
    return len(ids & _present(conn)) if ids else 0


def choose(conn: sqlite3.Connection, what: Any, value: Any, mode: Any) -> None:
    """Set a rule. Mode "all" removes it."""
    value = " ".join(value.split()) if what == "word" and isinstance(value, str) else value
    if mode == "all" and isinstance(what, str) and isinstance(value, str):
        conn.execute("DELETE FROM choices WHERE what = ? AND value = ?", (what, value))
        return
    known = mode in MODES and isinstance(value, str) and (
        what == "kind" and value in KINDS
        or what == "folder" and conn.execute("SELECT 1 FROM folders WHERE path = ?", (value,)).fetchone()
        or what == "person" and value in [str(number) for number, _ in names(conn)]
        or what == "word" and len(value) <= 60)
    if not known:
        raise Problem("That did not work.")
    if what == "word" and not any(letter.isalnum() for letter in value):
        raise Problem("Type a word, such as cartoon.")
    conn.execute("INSERT INTO choices (what, value, mode) VALUES (?, ?, ?) ON CONFLICT (what, value) DO UPDATE SET mode = excluded.mode",
                 (what, value, mode))


def forget(conn: sqlite3.Connection, what: str, value: Any) -> None:
    conn.execute("DELETE FROM choices WHERE what = ? AND value = ?", (what, str(value)))


def listed(conn: sqlite3.Connection) -> dict[str, Any]:
    """Everything the Settings page shows, with the number of items each choice covers."""
    present = _present(conn)
    modes = {(what, value): mode for what, value, mode in conn.execute("SELECT what, value, mode FROM choices")}

    def row(what: str, value: str, label: str, ids: set[int]) -> dict[str, Any]:
        return {"value": value, "label": label, "count": len(ids & present), "mode": modes.get((what, value), "all")}

    return {
        "total": len(present),
        "left_out": len(left_out(conn) & present),
        "kind": [row("kind", kind, kind, _of_kind(conn, kind)) for kind in KINDS],
        "folder": [row("folder", path, path, _only_in(conn, [path])) for path, in conn.execute("SELECT path FROM folders ORDER BY path").fetchall()],
        "person": [row("person", str(number), name, set(items_of(conn, number))) for number, name in names(conn)],
        "word": [row("word", value, value, _with_word(conn, value)) for what, value in sorted(modes) if what == "word"],
    }


_COLOUR = re.compile(r"#[0-9a-f]{6}")


def look(conn: sqlite3.Connection) -> dict[str, Any]:
    """The chosen theme and the themes the user made."""
    row = conn.execute("SELECT value FROM look").fetchone()
    return json.loads(row[0]) if row else {"theme": "auto", "own": []}


def set_look(conn: sqlite3.Connection, theme: Any, own: Any) -> None:
    good = isinstance(theme, str) and 0 < len(theme) <= 40 and isinstance(own, list) and len(own) <= 30 and all(
        isinstance(one, dict) and set(one) == {"id", "name", "colours"}
        and isinstance(one["id"], str) and 0 < len(one["id"]) <= 40
        and isinstance(one["name"], str) and 0 < len(one["name"].strip()) <= 40
        and isinstance(one["colours"], list) and len(one["colours"]) == 4
        and all(isinstance(colour, str) and _COLOUR.fullmatch(colour) for colour in one["colours"]) for one in own)
    if not good:
        raise Problem("That did not work.")
    conn.execute("DELETE FROM look")
    conn.execute("INSERT INTO look (value) VALUES (?)", (json.dumps({"theme": theme, "own": own}),))


def as_json(ids: set[int]) -> str:
    return json.dumps(sorted(ids))
