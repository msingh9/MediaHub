# Phase 2, step 2: server

Read AGENTS.md and the "Server" section of PHASE2.md. Do these in order, one small edit at a time. Write each test on its own and run it before the next.

1. `src/mediahub/library.py`: only database reading, no HTTP.
   - `fts_query(q) -> str | None`: None when `q` has no words. Each word goes in double quotes with inner double quotes doubled, and the last one gets `*` right after its closing quote.
   - `list_clusters(conn, q, kind, per_cluster=12) -> dict`, `cluster_items(conn, cluster_id, q, kind, offset, limit=100) -> dict` and `asset_detail(conn, asset_id) -> dict | None`, with the shapes in PHASE2.md. The detail has the item's fields plus `name`, `path`, `taken_at`, `taken_at_source`, `size_bytes`, `camera`, `video_codec`, `tags`, `visible_text` and `frames` (the preview frame numbers).
   - `preview_path(conn, data_dir, asset_id, frame)` and `media_path(conn, asset_id)`: the file, or None. `media_path` takes the first file that is not missing and still exists.
   - Do not run one query per asset in the lists.
2. `tests/test_library.py`: two groups and one asset without a group, counts, both kinds, a search inside groups, a half-typed last word, a query with `"`, `*` and `AND`, a group with no match left out, paging without gaps or repeats, a missing file left out, an unknown asset.
3. `src/mediahub/server.py`: `make_server(data_dir, port) -> ThreadingHTTPServer` and the request handler. Compare the `Host` header with `127.0.0.1:PORT` and `localhost:PORT`. Open the database read-only with `sqlite3.connect(f"file:{quoted path}?mode=ro", uri=True)` for each request, and close it. A bad number in the address gives 400, an unknown one 404, and an unexpected error 500 with a short JSON message and no details of the code.
4. `tests/test_server.py` with a real server on port 0 in a thread and `http.client`: the page, both cluster lists, detail, a preview, a whole media file, the ranges `bytes=0-9`, `bytes=10-` and `bytes=-10`, a range outside the file (416), `HEAD`, a wrong `Host` (403), `POST` (501 or 405), `/../pyproject.toml` and `/preview/1/../../mediahub.db` (404).
5. `mediahub serve [--port 8765]`. Make `src/mediahub/web/index.html`, `app.js` and `style.css` with a short placeholder. Ctrl+C stops it without an error. A port already in use gives a clear message and status 1.
6. Run the full suite. Commit locally with the message `Add local server for the media view`. Never push.

Do not leave a server running. Then stop.
