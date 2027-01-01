# TASK 13: casting

The casting code is already written and reviewed. Do not change files in `src/`. Keep your thinking very short.
The user agreed to install PyChromecast. Do these steps in order:

1. `uv add "PyChromecast>=14.1.1"`
2. `uv run pytest -q` . If a test fails, do not edit anything: show me the failure and stop.
3. `curl -s http://127.0.0.1:8765/api/status` . If it shows a running job, tell me and stop.
4. Restart the server: `pkill -f "mediahub serve"; sleep 3; nohup uv run mediahub serve > data/serve.log 2>&1 &`
5. Add a section "Casting to a Chromecast" to `README.md`, in the style of the other sections. Say:
   - Open a photo or video, press Cast, choose the TV. Previous and next also change the TV. Stop casting ends it.
   - While casting, a second small server shares only the cast item, only with that TV. The page itself stays on this Mac.
   - Videos a Chromecast can't play are converted first. Copies are kept in `data/cast`, at most 5 GB. Originals are only read.
   - If no Chromecast is found: same Wi-Fi, and System Settings, Privacy & Security, Local Network must allow the app that started MediaHub.
6. Do not commit yet. Reply with the last line of the pytest output.
