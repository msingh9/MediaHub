# TASK 15: Ask must change the page

Keep your thinking very short. Do not change any file. Do these steps in order:

1. `uv run pytest -q` . If a test fails, show me the failure and stop.
2. `curl -s http://127.0.0.1:8765/api/status` . If it shows a running job, tell me and stop.
3. Restart the server: `pkill -f "mediahub serve"; sleep 3; nohup uv run mediahub serve > data/serve.log 2>&1 &`
4. Do not commit. Reply with the last line of the pytest output.
