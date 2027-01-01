# Commit phase 1, then try out clustering

1. Done already. `.gitignore` covers the stray files.
2. Run `git add -A`, then `git status --short`. Nothing from `sample-media/`, `data/` or `.venv/` may be listed. If anything is, stop and report it.
3. Commit locally with the message `Phase 1: find and ingest media`. Do not push and do not add a remote. If git has no user name or email, stop and report it. Do not invent one.
4. Run `uv run python scripts/try_clusters.py > data/clusters.txt 2>&1`. It only reads the database. Do not change the script.

Report `git log --stat -1 | tail -3`. Then stop.
