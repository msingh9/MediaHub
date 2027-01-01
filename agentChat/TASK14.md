# TASK 14: finish casting

Keep your thinking very short. Do not change any file. Do these steps in order:

1. `uv run pytest -q` . If a test fails, show me the failure and stop.
2. `curl -s http://127.0.0.1:8765/api/status` . If it shows a running job, tell me and stop.
3. Restart the server: `pkill -f "mediahub serve"; sleep 3; nohup uv run mediahub serve > data/serve.log 2>&1 &`
4. `git add README.md pyproject.toml uv.lock TASK13.md TASK14.md src tests` and check with `git status --short` that nothing from `data/` or `sample-media/` is staged.
5. `git commit -m "Add casting to a Chromecast"` . Never push.
6. Reply with the last line of the pytest output and the commit id.
