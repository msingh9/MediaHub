# Page: finish

The three files in `src/mediahub/web/` were replaced with corrected versions and checked in a browser. Do not change them.

0. `server.py`: a browser that drops a waiting connection fills the log with `ConnectionResetError`. Add this method to `_Handler`, before `log_message`:

   ```python
   def handle(self):
       try:
           super().handle()
       except ConnectionError:
           pass
   ```
1. `README.md`: add the commands `mediahub cluster` and `mediahub serve`, with one line each. Say that the view is at http://127.0.0.1:8765, can only be reached from this Mac, and is stopped with Ctrl+C.
2. Run the full suite with `uv run pytest -q`. If a server test looks for text of the old page, correct the test.
3. `git add -A`, check that `git status --short` lists nothing from `data/` or `sample-media/`, and commit locally with the message `Correct the media view page`. Never push.

Report the test count. Then stop. Leave the running server alone.
