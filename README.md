# MediaHub

A private viewer for your own photos and videos. MediaHub scans the folders you choose, groups pictures that look
alike, lets you search them in plain words, and shows them on a Chromecast. The analysis runs on your own computer:
your photos and their descriptions are not uploaded anywhere.

![The Graph view, with a made-up library](docs/graph.png)

- **Groups and graph:** similar pictures together, as rows or as a network you can zoom into
- **Search and Ask:** keywords, or a conversation such as "videos at the beach", then "only the short ones"
- **People:** name a face once, and MediaHub looks for the same person everywhere
- **Cast:** one photo or video, or random photos until you stop
- **Settings:** themes, including your own, and what to include in the library or on the TV

## What you need

MediaHub was built and tested on a Mac with Apple silicon and 64 GB of memory. Choosing a folder with a window,
and a few helper commands, only work on macOS.

- [uv](https://github.com/astral-sh/uv), which also installs Python 3.12 and the packages
- [ffmpeg](https://ffmpeg.org/), for frames from videos and for converting videos the TV can't play
- [Ollama](https://ollama.com/) with a model that reads pictures and can call tools. The default in `mediahub.toml`
  is `qwen3.6:35b-a3b-coding`, which is large; `describe_model` takes another name if you have less memory

Packages and the picture model (`google/embeddinggemma-2`) are downloaded the first time they are needed. The face
models (about 39 MB) are downloaded when you ask MediaHub to find faces.

## Start

```bash
uv sync
uv run mediahub ingest ~/Pictures --limit 20   # try a few files first
uv run mediahub serve                          # then open http://127.0.0.1:8765
```

Leave out `--limit` for the whole folder. Describing each picture takes at least a few seconds, so a large library can
take many hours. You can stop at any time, and the next run carries on. More folders can be added on the Folders page.

The page has no password. It only answers the computer it runs on.

## Commands

```bash
uv run mediahub status                 # counts and errors for each stage
uv run mediahub retry                  # try failed files again at the next ingest
uv run mediahub show path/to/photo.jpg # everything known about one file
uv run mediahub search "sunset beach"  # by keywords
uv run mediahub similar "mountain lake" # by what the pictures look like
uv run mediahub cluster                # group the library again
uv run mediahub faces --install        # download the face models and find faces
```

## Where data is stored

The SQLite database is `data/mediahub.db`, and small preview images are in `data/previews/`. They hold descriptions,
names and faces from your library, so don't share the `data` folder. Git ignores it. Your original files are only read.

## Graph view

The Graph view shows your media as a network of linked nodes. Items are connected
when their embeddings are visually similar, letting you explore clusters without
keywords.

## Ask panel

The Ask panel lets you search your media library conversationally. It uses the local
Ollama model to pick keyword and meaning searches, narrow results, and show sets —
everything runs on this Mac. No data leaves your machine.

## People

Name faces you see in your photos and videos. MediaHub detects faces, extracts
a 128-number vector for each one, and lets you assign names. Once named, the
system matches other faces automatically and groups similar unnamed faces. You
can rename, reject, or forget a person at any time. Renaming someone to a name that
already exists offers to merge the two, and the merged person keeps all their faces.
"Yes to all" confirms every suggested face at once. Names appear in search
results so you can find every photo containing a specific person.

## Folders

Add folders to scan for new media. MediaHub tracks which folders are listed and
only reads them — it never modifies your files. You can scan a folder again to
pick up new or changed files, or remove a folder from the list.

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

## Development

```bash
uv run pytest -q
```

The tests use made-up files, not your library. `AGENTS.md` holds the standing rules for coding agents, and
`agentChat/` the instructions that were used to build MediaHub with them, in the order of the phases, tasks and reviews.

## License

[MIT](LICENSE). The models and packages that MediaHub downloads have their own licenses.
