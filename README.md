# MediaHub

Find and ingest media (photos and videos) into a local SQLite database.

## What it does

MediaHub scans a directory of photos and videos, extracts metadata, generates
embeddings for similarity search, and uses Ollama to write captions and tags.
Everything runs locally — no data leaves your Mac.

## What you need

- [uv](https://github.com/astral-sh/uv) for dependency management
- [ffmpeg](https://ffmpeg.org/) for video frame extraction
- [Ollama](https://ollama.com/) with the models listed in `mediahub.toml`

## Commands

```bash
# Scan media, prepare previews, embed, and describe
uv run python -m mediahub.cli ingest sample-media --limit 10

# Show per-stage counts and errors
uv run python -m mediahub.cli status

# Clear error rows so assets can be re-processed
uv run python -m mediahub.cli retry

# Show details for one file
uv run python -m mediahub.cli show path/to/photo.jpg

# Search by keywords
uv run python -m mediahub.cli search "sunset beach"

# Find visually similar images
uv run python -m mediahub.cli similar "mountain lake"

# Cluster similar media into groups
uv run python -m mediahub.cli cluster

# Start the local HTTP media viewer at http://127.0.0.1:8765 (only reachable from this Mac; stop with Ctrl+C)
uv run python -m mediahub.cli serve
```

## Where data is stored

The SQLite database lives in `data/mediahub.db` and preview images are written
to `data/previews/`. The original media files are never modified.

## When Ollama stops answering

If Ollama becomes unavailable the describe stage raises a `RuntimeError` and
marks nothing as failed. Restart Ollama, then run `ingest` again — it will
resume from where it left off.
