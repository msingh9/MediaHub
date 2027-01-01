# Names for faces, and more folders

The code is already in place: `people.py`, `faces.py`, `folders.py`, `jobs.py`, changes in `db.py`, `server.py`, `cli.py`, `library.py`, `assistant.py`, `describe.py`, `prepare.py`, `stages.py`, and the page files in `src/mediahub/web/`. Do not change that code. If a test shows a fault in it, report the fault and carry on with the rest.

1. The user approved this install (65 MB). Run `uv add opencv-python-headless`.
2. Restart the server: `pkill -f "mediahub serve"`, then `nohup uv run mediahub serve > data/serve.log 2>&1 &`. Starting it brings the database up to version 3 and keeps a copy of the old one in `data/`.
3. Run `uv run mediahub faces --install`. Report the last line. It downloads the models and looks for faces in all items.
4. Run `uv run pytest -q`. Tests that expect database version 2, or a `search` table or item detail without the new parts, are out of date: correct those tests.
5. Write `tests/test_people.py`. Never load a model: insert faces with 128-number unit vectors made with numpy. Test `give_name`, `match` (a clear face gets the name with source `auto`, an unlike one does not, a rejected one never gets it back, one person at most once per frame), `not_this`, `ignore`, `rename` to a name that exists raises `Problem`, `forget`, that a name can be found in `search`, and `run_faces` with a fake finder, including a second run that does nothing and a broken picture that does not stop the run.
6. Write `tests/test_folders.py` for `check`, `add`, `remove` and `listed` in `folders.py`, and for `Jobs` with `command=["bash", "-c"]`. Include a folder without read permission. Also test in `tests/test_db.py` that a version 2 database keeps its rows and gets `people` in `search`.
7. Add to `tests/test_server.py`: `/api/action` with `do: "name"`, an unknown `do` gives 400, a foreign `Origin` gives 403, `/api/people`, `/api/status`, and `/face/1`.
8. `README.md`: short paragraphs on People and on Folders, and the command `mediahub faces`.
9. Run `uv run pytest -q`. Then `git add -A`, check that `git status --short` lists nothing from `data/` or `sample-media/`, and commit locally: `Add names for faces and folders from the page`. Never push.

Report the test count and any fault you found. Then stop.
