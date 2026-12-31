# Milestone 5: finish phase 1

Do these in order. Only read from `sample-media`. Do not start an ingest without `--limit` before step 5.

Step 0 is already done.

1. Finish `tests/test_resume.py`.
   1. `test_keyboard_interrupt_resume` fails because of a mistake in the test, not in the program: `call_count` goes back to 0, so the same `ask` interrupts again on its third call. For the second run, use a new function `ask_ok` that adds 1 to its own counter and always returns the good JSON. Do not catch the interrupt in any other way. Run it.
   2. Add this test as it is, and run it:

   ```python
   GOOD = json.dumps({"caption": "desc", "tags": ["tag1"], "visible_text": ""})

   class CountingEmbedder:
       calls = 0
       def __init__(self, name="x"): pass
       def embed_images(self, paths):
           CountingEmbedder.calls += len(paths)
           v = np.zeros(768, dtype=np.float32); v[0] = 1.0
           return [v for _ in paths]

   def ingest(media, db, data_dir, asked):
       s = types.SimpleNamespace(ollama_url="x", describe_model="m", embed_model="e",
                                 preview_max_edge=256, max_video_frames=8)
       def ask(*a, **k):
           asked.append(1)
           return GOOD
       scan(media, db)
       with connection(db) as conn:
           run_prepare(conn, data_dir, s, None)
           run_embed(conn, data_dir, s, None, CountingEmbedder)
           run_describe(conn, data_dir, s, None, ask)
           return conn.execute("SELECT asset_id, stage, status, updated_at FROM stage_status ORDER BY 1, 2").fetchall()

   def photo(path, color):
       Image.new("RGB", (64, 64), color).save(path)

   def test_second_run_does_nothing_and_new_photo_is_added(tmp_path):
       media = tmp_path / "media"; media.mkdir()
       data = tmp_path / "data"; data.mkdir()
       db = data / "m.db"
       photo(media / "a.jpg", "red"); photo(media / "b.jpg", "blue")
       CountingEmbedder.calls = 0
       asked = []
       first = ingest(media, db, data, asked)
       assert len(first) == 6 and {r[2] for r in first} == {"done"}
       assert (CountingEmbedder.calls, len(asked)) == (2, 2)
       assert ingest(media, db, data, asked) == first
       assert (CountingEmbedder.calls, len(asked)) == (2, 2)
       photo(media / "c.jpg", "green")
       third = ingest(media, db, data, asked)
       assert len(third) == 9 and third[:6] == first
       assert (CountingEmbedder.calls, len(asked)) == (3, 3)
   ```

   It needs `import numpy as np`, `from PIL import Image` and `from mediahub.scan import scan`.
2. Real check. Write `scripts/check_resume.py`, run with `uv run python scripts/check_resume.py`. It starts `[sys.executable, "-u", "-m", "mediahub.cli", "ingest", "sample-media", "--limit", "10"]` with `subprocess.Popen` (not through `uv`, so the signal reaches it, and `-u` so the output arrives at once), wait until the output shows `Describe 3/`, and send `SIGINT` to that process only. Print `status`. Run the same command again. Print `status`. Nothing may be marked failed by the interruption.
3. Write a short `README.md`: what it does, what must be installed (uv, ffmpeg, Ollama with the model), then each command with one example line, where the data is stored, that the original media is never changed, and what to do when Ollama stops answering.
4. Run the full suite with `uv run pytest -q`.

5. The user has approved the full run. Only if step 2 marked nothing as failed and every test in step 4 passes, start it in the background, so that it carries on after you finish:

   `nohup caffeinate -i uv run python -u -m mediahub.cli ingest sample-media > data/ingest.log 2>&1 &`

   Wait 30 seconds, then show the last lines of `data/ingest.log` once. Do not wait for the run to end and do not start it twice.

Report the two `status` outputs, the test count and the log lines. Then stop.
