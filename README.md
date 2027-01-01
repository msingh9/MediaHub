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

## Graph view

The Graph view shows your media as a network of linked nodes. Items are connected
when their embeddings are visually similar, letting you explore clusters without
keywords. The `build_graph` function in `graph.py` builds these links from the
768-dim vectors stored in the `embeddings` table.

## Ask panel

The Ask panel lets you search your media library conversationally. It uses the local
Ollama model to pick keyword and meaning searches, narrow results, and show sets —
everything runs on this Mac. No data leaves your machine.

## People

Name faces you see in your photos and videos. MediaHub detects faces, extracts
a 128-number vector for each one, and lets you assign names. Once named, the
system matches other faces automatically and groups similar unnamed faces. You
can rename, reject, or forget a person at any time. Names appear in search
results so you can find every photo containing a specific person.

## Folders

Add folders to scan for new media. MediaHub tracks which folders are listed and
only reads them — it never modifies your files. You can scan a folder again to
pick up new or changed files, or remove a folder from the list.

## Face recognition

Run `uv run mediahub faces --install` to download the face detection and
recognition models (~39 MB). After that, `uv run mediahub faces` scans all
items for faces and assigns names. The server also exposes `/api/people`,
`/api/status`, and `/face/1` for the web page.

## Settings

Settings, at the bottom of the side bar, has two parts.

Theme: "Same as this Mac", eight ready-made themes, or your own. "Make your own" asks for four colours
(background, cards, text, accent) and a name; the other colours are worked out from them. The theme is
kept in the database, so every browser on this Mac shows it.

What to include: kinds (photos, videos, drawings and art, screenshots and documents, very small pictures),
folders, people you named, and words of your own. "Leave out" applies to the whole library: groups, graph,
search, Ask and random photos on the TV. "Not in random photos" only applies to the TV. Nothing is deleted.
Drawings, screenshots and words are found through the descriptions, so a few can be missed or wrong.

## Private items

Make private, next to a group's name or in the large view, marks a group or a single item.
Private items stay visible on the page, in search and in Ask, but random photos on the TV leave
them out. You can still cast one yourself. The private button at the top lists them, with Undo.
A group is marked as it is now: items that join it later are not private.

## Casting to a Chromecast

Open a photo or video, press Cast, choose the TV. Previous and next also change
the TV. Stop casting ends it. The TV button at the top of the page shows what
each TV is playing and can disconnect it, also after MediaHub was restarted.

Play random photos, also under the TV button, shows photos one after another until
you stop. They come from your whole library, or from your search if there is one.
It goes on when the page is closed, and ends when the TV is used for something else.
 While casting, a second small server shares only
the cast item, only with that TV — the page itself stays on this Mac. Videos a
Chromecast can't play are converted first. Copies are kept in `data/cast`, at
most 5 GB. Originals are only read. If no Chromecast is found: same Wi-Fi, and
System Settings, Privacy & Security, Local Network must allow the app that
started MediaHub.

## When Ollama stops answering

If Ollama becomes unavailable the describe stage raises a `RuntimeError` and
marks nothing as failed. Restart Ollama, then run `ingest` again — it will
resume from where it left off.
