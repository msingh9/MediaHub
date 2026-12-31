# Milestone 3: finish embeddings

`embed.py` is nearly right. `tests/test_embed.py` is too complicated and does not pass, so delete it and write it again in small pieces. Do these in order. Change only what each item names.

1. In `embed.py`, both `encode` calls use `show_progress=False`. The correct name is `show_progress_bar=False`.
2. `embed_asset`: remove the `try` around `normalize`, so a bad vector raises `ValueError`. Return nothing. `run_embed` already handles exceptions: on success it calls `mark_done`, commits and counts. Remove the `if success` branch. If an asset has no previews, raise `ValueError("no previews")`.
3. `most_similar`: replace the list of `?` placeholders with
   `AND EXISTS (SELECT 1 FROM files f WHERE f.asset_id = e.asset_id AND f.missing_since IS NULL)`, and use `q = normalize(query_vector)`.
4. `run_embed`: when `make_embedder` fails, raise `RuntimeError` with the reason. In `cli.py`, catch it in `ingest`, print the reason and return 1. At the end of `run_embed`, print the average seconds per asset, without the model's loading time.
5. Delete `tests/test_embed.py` and start a new one with only this helper, then add **one test at a time and run it before writing the next**:

   ```python
   def unit(i):
       v = np.zeros(768, dtype=np.float32); v[i] = 1.0
       return v

   class FakeEmbedder:
       def __init__(self, vectors): self.vectors = list(vectors)
       def embed_images(self, paths): return [self.vectors.pop(0) for _ in paths]

   def make_db(tmp_path, frames_per_asset):
       """One asset per entry, with that many previews and prepare marked done."""
       db = tmp_path / "m.db"
       init_db(db)
       conn = sqlite3.connect(db)
       for i, frames in enumerate(frames_per_asset, 1):
           conn.execute("INSERT INTO assets (id, fingerprint, kind, size_bytes, created_at) VALUES (?, ?, 'photo', 1, 'x')", (i, f"fp{i}"))
           conn.execute("INSERT INTO files (asset_id, root, path, size_bytes, mtime_ns, last_seen_at) VALUES (?, '/r', ?, 1, 1, 'x')", (i, f"/r/{i}.jpg"))
           for n in range(frames):
               conn.execute("INSERT INTO previews VALUES (?, ?, NULL, ?)", (i, n, f"previews/{i}/{n}.jpg"))
           mark_done(conn, i, "prepare", "v")
       conn.commit()
       return conn
   ```

   Settings can be `types.SimpleNamespace(embed_model="fake")`. The tests:
   1. `from_blob(to_blob(v))` equals `v`.
   2. One frame: the row with frame -1 equals the row with frame 0.
   3. Two frames `unit(0)` and `unit(1)`: the row with frame -1 has 0.7071 in places 0 and 1.
   4. Two assets, the first gets a vector with NaN: the result is `(1, 1)`, and asset 1 has status `error` when read through a new connection.
   5. The same with a vector of length 5.
   6. A second run returns `(0, 0)`, with a `make_embedder` that fails the test if called.
   7. A changed `embed_model` embeds again.
   8. `most_similar` returns the closest path first, and leaves out an asset whose file is missing.
6. Run the full suite.
7. Run `uv run mediahub ingest sample-media --limit 20`. This downloads the model the first time, which the user has approved. If it fails, show the error. If the download asks for a login or token, stop and report that.
8. Run `uv run mediahub similar` with "a screenshot of text", then "people", then "outdoors".

Report the average seconds per asset and the three results. Then stop.
