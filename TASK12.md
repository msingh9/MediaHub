# Finish names and folders

The tests were corrected. Work on tests only, not on `src/`.

1. Run `uv run pytest -q`. If a test fails, change only that test with a small edit, never the whole file. If the fault is in `src/`, report it and stop.
2. Delete the folder `build/` in the project. It only holds three generated test pictures and an empty folder.
3. `git add -A`, check that `git status --short` lists nothing from `data/` or `sample-media/`, and commit locally: `Add names for faces and folders from the page`. Never push.
4. Leave the running server alone: it is up to date and may be in use.

Report the test count. Then stop.
