# TASK 18: private items

Keep your thinking very short. Do not change any file. Do these steps in order:

1. `uv run pytest -q` . If a test fails, show me the failure and stop.
2. `curl -s http://127.0.0.1:8765/api/status; curl -s http://127.0.0.1:8765/api/cast` . If a job is running, or `phase` is not `off`, tell me and stop: the user is using it.
3. `bash data/restart.sh`
4. `git add README.md TASK18.md src tests && git commit -m "Private items and groups, preview on hover in the graph"` . Never push.
5. Reply with the last line of the pytest output and the commit id.
