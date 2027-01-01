"""Library: database reading for the server."""

from __future__ import annotations

import io
import json
import pathlib
import sqlite3
from typing import Any

from PIL import Image

from mediahub.choices import as_json, left_out
from mediahub.people import faces_in


def fts_query(q: str) -> str | None:
    """Build an FTS5 query, or None when *q* holds no letters or digits."""
    words = [w for w in q.split() if any(ch.isalnum() for ch in w)]
    if not words:
        return None
    quoted = ['"' + w.replace('"', '""') + '"' for w in words]
    quoted[-1] += "*"
    return " ".join(quoted)


def _item(row) -> dict[str, Any]:
    keys = ("id", "kind", "width", "height", "duration_s", "caption")
    return dict(zip(keys, row)) | {"private": bool(row[6])}


def _groups(conn: sqlite3.Connection, q: str, kind: str, only: list[int] | None = None) -> list[dict[str, Any]]:
    """All groups with all their matching items, in display order. *only* limits them to these ids.

    What the user left out in the settings is never in them.
    """
    where = ["EXISTS (SELECT 1 FROM files f WHERE f.asset_id = a.id AND f.missing_since IS NULL)"]
    args: list[Any] = []
    hidden = left_out(conn)
    if hidden:
        where.append("a.id NOT IN (SELECT value FROM json_each(?))")
        args.append(as_json(hidden))
    query = fts_query(q)
    if query:
        where.append("a.id IN (SELECT rowid FROM search WHERE search MATCH ?)")
        args.append(query)
    if kind:
        where.append("a.kind = ?")
        args.append(kind)
    if only is not None:
        where.append("a.id IN (SELECT value FROM json_each(?))")
        args.append(json.dumps(only))
    rows = conn.execute(
        "SELECT a.id, a.kind, a.width, a.height, a.duration_s, d.caption, "
        "       a.id IN (SELECT asset_id FROM private), coalesce(c.id, 0), coalesce(c.name, 'Not grouped yet') "
        "FROM assets a "
        "LEFT JOIN descriptions d ON d.asset_id = a.id "
        "LEFT JOIN cluster_members m ON m.asset_id = a.id "
        "LEFT JOIN clusters c ON c.id = m.cluster_id "
        f"WHERE {' AND '.join(where)} "
        "ORDER BY c.position IS NULL, c.position, m.position, a.id",
        args,
    )
    groups: list[dict[str, Any]] = []
    for row in rows:
        if not groups or groups[-1]["id"] != row[7]:
            groups.append({"id": row[7], "name": row[8], "count": 0, "private": 0, "items": []})
        groups[-1]["items"].append(_item(row[:7]))
        groups[-1]["count"] += 1
        groups[-1]["private"] += row[6]
    return groups


def list_clusters(conn, q: str, kind: str, per_cluster: int = 12, only: list[int] | None = None) -> dict[str, Any]:
    groups = _groups(conn, q, kind, only)
    for group in groups:
        group["items"] = group["items"][:per_cluster]
    return {"total": sum(g["count"] for g in groups), "clusters": groups}


def cluster_items(conn, cluster_id: int, q: str, kind: str, offset: int, limit: int = 100,
                  only: list[int] | None = None) -> dict[str, Any]:
    for group in _groups(conn, q, kind, only):
        if group["id"] == cluster_id:
            return {"count": group["count"], "items": group["items"][offset:offset + limit]}
    return {"count": 0, "items": []}


def matching_ids(conn, q: str, kind: str, only: list[int] | None = None) -> list[int]:
    return [item["id"] for group in _groups(conn, q, kind, only) for item in group["items"]]


def asset_detail(
    conn: sqlite3.Connection,
    asset_id: int,
) -> dict[str, Any] | None:
    """Return full detail for one asset, or ``None``."""
    row = conn.execute("""
        SELECT a.id, a.kind, a.width, a.height, a.duration_s,
               a.size_bytes, a.camera, a.video_codec,
               a.taken_at, a.taken_at_source,
               d.caption, d.tags, d.visible_text,
               f.path
        FROM assets a
        LEFT JOIN descriptions d ON d.asset_id = a.id
        JOIN files f ON f.asset_id = a.id AND f.missing_since IS NULL
        WHERE a.id = ?
    """, (asset_id,)).fetchone()

    if row is None:
        return None

    frames = [
        frame
        for frame, in conn.execute(
            "SELECT frame FROM previews WHERE asset_id = ? ORDER BY frame",
            (asset_id,),
        ).fetchall()
    ]

    return {
        "id": row[0],
        "kind": row[1],
        "width": row[2],
        "height": row[3],
        "duration_s": row[4],
        "size_bytes": row[5],
        "camera": row[6],
        "video_codec": row[7],
        "taken_at": row[8],
        "taken_at_source": row[9],
        "caption": row[10],
        "tags": json.loads(row[11]) if row[11] else [],
        "visible_text": row[12],
        "path": row[13],
        "name": pathlib.Path(row[13]).name,
        "frames": frames,
        "faces": faces_in(conn, asset_id),
    }


def preview_path(
    conn: sqlite3.Connection,
    data_dir: pathlib.Path,
    asset_id: int,
    frame: int,
) -> str | None:
    """Return the preview file path, or ``None``."""
    row = conn.execute(
        "SELECT path FROM previews WHERE asset_id = ? AND frame = ?",
        (asset_id, frame),
    ).fetchone()
    if row is None:
        return None
    return str(data_dir / row[0])


def media_path(
    conn: sqlite3.Connection,
    asset_id: int,
) -> str | None:
    """Return the first non-missing file path that still exists, or ``None``."""
    rows = conn.execute(
        "SELECT path FROM files WHERE asset_id = ? AND missing_since IS NULL ORDER BY id",
        (asset_id,),
    ).fetchall()
    for path, in rows:
        full = pathlib.Path(path)
        if full.is_file():
            return str(full)
    return None


def face_crop(conn: sqlite3.Connection, data_dir: pathlib.Path, face_id: int) -> bytes | None:
    """A small square JPEG around one face, cut from the preview."""
    row = conn.execute("SELECT f.x, f.y, f.w, f.h, p.path FROM faces f JOIN previews p ON p.asset_id = f.asset_id AND p.frame = f.frame "
                       "WHERE f.id = ?", (face_id,)).fetchone()
    if row is None or not (data_dir / row[4]).is_file():
        return None
    with Image.open(data_dir / row[4]) as image:
        x, y, w, h = row[0] * image.width, row[1] * image.height, row[2] * image.width, row[3] * image.height
        half = min(max(w, h) * 0.75, image.width / 2, image.height / 2)
        cx = min(max(x + w / 2, half), image.width - half)
        cy = min(max(y + h / 2, half), image.height - half)
        crop = image.convert("RGB").crop((int(cx - half), int(cy - half), int(cx + half), int(cy + half)))
    crop.thumbnail((240, 240))
    output = io.BytesIO()
    crop.save(output, format="JPEG", quality=85)
    return output.getvalue()
