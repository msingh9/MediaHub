"""Items the user marked private. They stay in every view, but random photos on the TV leave them out."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from mediahub.people import Problem, _now


def mark(conn: sqlite3.Connection, ids: list[int], name: str | None = None) -> None:
    """Mark items as one entry. A group has a name."""
    known = [i for i, in conn.execute(
        "SELECT id FROM assets WHERE id IN (SELECT value FROM json_each(?)) AND id NOT IN (SELECT asset_id FROM private)", (json.dumps(ids),))]
    if not known:
        raise Problem("This is private already.")
    entry = conn.execute("INSERT INTO private_entries (name, marked_at) VALUES (?, ?)", (name, _now())).lastrowid
    conn.executemany("INSERT INTO private (asset_id, entry_id) VALUES (?, ?)", [(i, entry) for i in known])


def unmark(conn: sqlite3.Connection, ids: list[int]) -> None:
    conn.execute("DELETE FROM private WHERE asset_id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))
    conn.execute("DELETE FROM private_entries WHERE id NOT IN (SELECT entry_id FROM private)")


def of_entry(conn: sqlite3.Connection, entry: int) -> list[int]:
    return [i for i, in conn.execute("SELECT asset_id FROM private WHERE entry_id = ?", (entry,))]


def all_ids(conn: sqlite3.Connection) -> set[int]:
    return {i for i, in conn.execute("SELECT asset_id FROM private")}


def listed(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """All entries, newest first. A group has a name, a single item its caption."""
    rows = conn.execute(
        "SELECT e.id, e.name, count(*), min(p.asset_id) FROM private_entries e JOIN private p ON p.entry_id = e.id "
        "GROUP BY e.id ORDER BY e.id DESC").fetchall()
    result = []
    for entry, name, items, first in rows:
        kind, caption = conn.execute(
            "SELECT a.kind, d.caption FROM assets a LEFT JOIN descriptions d ON d.asset_id = a.id WHERE a.id = ?", (first,)).fetchone()
        result.append({"id": entry, "group": name is not None, "name": name or caption or ("Video" if kind == "video" else "Photo"),
                       "count": items, "item": first})
    return result
