# Library: corrections

`list_clusters` reads the wrong columns and keeps missing files, and `tests/test_library.py` is going in circles. Replace, do not repair. Do these in order.

1. `cluster.py`: group id 0 is reserved for "Not grouped yet". In `run_cluster`, write `position + 1` as the group's id in both tables, instead of the label. Test: the smallest id in `clusters` is 1. Run `tests/test_cluster.py`.
2. `library.py`: replace `fts_query`, `list_clusters` and `cluster_items` with exactly this. It was tested on a copy of the real database.

```python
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
    return dict(zip(keys, row))


def _groups(conn: sqlite3.Connection, q: str, kind: str) -> list[dict[str, Any]]:
    """All groups with all their matching items, in display order."""
    where = ["EXISTS (SELECT 1 FROM files f WHERE f.asset_id = a.id AND f.missing_since IS NULL)"]
    args: list[Any] = []
    query = fts_query(q)
    if query:
        where.append("a.id IN (SELECT rowid FROM search WHERE search MATCH ?)")
        args.append(query)
    if kind:
        where.append("a.kind = ?")
        args.append(kind)
    rows = conn.execute(
        "SELECT a.id, a.kind, a.width, a.height, a.duration_s, d.caption, "
        "       coalesce(c.id, 0), coalesce(c.name, 'Not grouped yet') "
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
        if not groups or groups[-1]["id"] != row[6]:
            groups.append({"id": row[6], "name": row[7], "count": 0, "items": []})
        groups[-1]["items"].append(_item(row[:6]))
        groups[-1]["count"] += 1
    return groups


def list_clusters(conn, q: str, kind: str, per_cluster: int = 12) -> dict[str, Any]:
    groups = _groups(conn, q, kind)
    for group in groups:
        group["items"] = group["items"][:per_cluster]
    return {"total": sum(g["count"] for g in groups), "clusters": groups}


def cluster_items(conn, cluster_id: int, q: str, kind: str, offset: int, limit: int = 100) -> dict[str, Any]:
    for group in _groups(conn, q, kind):
        if group["id"] == cluster_id:
            return {"count": group["count"], "items": group["items"][offset:offset + limit]}
    return {"count": 0, "items": []}
```

3. `asset_detail`: `name` is the file's name (`pathlib.Path(path).name`), not the group's name. `tags` is a list: use `json.loads`, and `[]` when there is no description. Return None when no file is left (`JOIN files`, not `LEFT JOIN`). Remove the query for the group's name.
4. `media_path`: go through all files that are not missing, by id, and return the first that exists.
5. Delete `tests/test_library.py` and write it again. Use one fixture, with fixed ids and named columns:

```python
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
```

   Expected: everything gives total 5 and group ids `[1, 2, 0]` with counts 3, 1, 1. `dog` gives assets 1 and 2 only. `do` gives the same. `kind="video"` gives asset 2 only. `"`, `*` and spaces give all 5, and `AND` gives no error. Pages of 2 in group 1 give 1, 2, then 3. `cluster_items` for id 0 gives asset 5. `asset_detail(6)` and `asset_detail(99)` are None.
6. Run `uv run mediahub cluster` again on the real database, so that its group ids are renewed.
7. Now do steps 3 to 6 of TASK8.md. For byte ranges use this:

```python
def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """(first, last) for one byte range, None to send the whole file. ValueError means 416."""
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
    if not match or match.groups() == ("", ""):
        return None
    first, last = match.groups()
    if first == "":
        start, end = max(size - int(last), 0), size - 1
        if int(last) == 0:
            raise ValueError
    else:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
        if last and int(last) < start:
            return None
    if start >= size:
        raise ValueError
    return start, end
```

   Set `protocol_version = "HTTP/1.1"`, always send `Content-Length`, and turn off the request log. Catch `BrokenPipeError` and `ConnectionResetError` around the copying. Reuse the fixture above for `tests/test_server.py` by moving it to `tests/conftest.py`.
