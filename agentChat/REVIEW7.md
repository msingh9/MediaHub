# Milestone 4: corrections

Do these in order, one small edit at a time. Write each test on its own and run it before the next.

1. `run_describe` in `describe.py`: it catches `(KeyboardInterrupt, Exception)`, records an error and **carries on**, so Ctrl+C does not stop the run. Catch `KeyboardInterrupt` separately: roll back and `raise`. Catch only `Exception` for the error branch. Test: an `ask` that raises `KeyboardInterrupt` makes `run_describe` raise it, and there is no `describe` row in `stage_status`.
2. `ask_ollama`: every `URLError` and `OSError` becomes `OllamaUnavailable`, so one slow file stops the whole run. Raise `OllamaUnavailable` only for a refused connection (`ConnectionRefusedError`, either directly or as `exc.reason` of a `URLError`). Raise a `TimeoutError` again as an ordinary error. Test: a local server that waits longer than a short `timeout` gives an error that is not `OllamaUnavailable`. In `run_describe`, when three assets **in a row** end in `TimeoutError`, Ollama itself is stuck: delete the three error rows again and raise `RuntimeError("Ollama has stopped answering. Restart it, then run ingest again.")`. Any other result resets the count. Test this with a fake `ask` too.
3. `describe_asset`: ask a second time only after `ValueError` from `parse_answer`. Let every other exception through at once. Close the HTTP response with `with`.
4. Asset 6 failed with cut-off JSON. In `ask_ollama`, raise `num_predict` to 3000. If the reply has `done_reason` equal to `"length"`, raise `ValueError("answer was cut off")`. On the second ask in `describe_asset`, add this sentence to the prompt: "Keep visible_text under 500 characters."
5. `show` in `cli.py` reads the wrong columns. In the `asset` tuple, `taken_at` is 12, `taken_at_source` is 13, `latitude` is 14, `longitude` is 15 and `camera` is 16. In `desc`, `visible_text` is 4. Print width and height for videos too. Test: an asset with a known date, location, camera and visible text prints exactly those values.
6. `search` in `cli.py`: leave out missing files inside the SQL with `EXISTS`, before `LIMIT 20`, instead of afterwards in Python.
7. Print the average seconds per asset at the end of `run_describe`, as `run_embed` does.
8. Run the full suite with `uv run pytest -q`.
9. Run `uv run mediahub ingest sample-media --limit 1`, then `uv run mediahub status`. Asset 6 should now be described.

Report the test count and the `status` output. Then stop. Do not start a full ingest.
