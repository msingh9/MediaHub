# MediaHub phase 2: clustered picture view

## Goal

A page on this Mac that opens with all photos and videos in groups of similar pictures. Typing keywords narrows it down, using the captions, tags and visible text from phase 1. Casting comes in phase 3 and is not part of this.

The rules in AGENTS.md still apply, with "PHASE1.md" in rule 6 read as "PHASE2.md".

## Technology

- No new packages. Grouping uses scikit-learn, which is already installed with sentence-transformers. Add it to `dependencies` in `pyproject.toml`, because the code now imports it directly.
- The server is Python's own `http.server.ThreadingHTTPServer`.
- The page is one HTML, one CSS and one JavaScript file in `src/mediahub/web/`. No framework, no build step, nothing loaded from the internet.

## Grouping

- Input: each asset's whole vector (`frame = -1`) for the current `embed_model`, unit length, for assets with at least one file that is not missing.
- `AgglomerativeClustering(linkage="ward")`. The number of groups is the square root of the number of assets, rounded, at least 1 and at most 60. `--count N` overrides it. For more than 15,000 assets use `KMeans(random_state=0)`, because Ward needs too much memory.
- This was tried on the 972 sample files. HDBSCAN left a third of them without a group, so it is not used.
- A group's name is its two best tags: the ones with the highest (share of the group's assets with the tag) x log(number of assets / number of assets with the tag). Skip a tag that only one asset in the group has, unless the group has one asset. No good tag gives "Other".
- Members are ordered by how close they are to the group's average, closest first. Groups are ordered by size, largest first.

```sql
CREATE TABLE IF NOT EXISTS clusters (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  position INTEGER NOT NULL             -- 0 is shown first
);
CREATE TABLE IF NOT EXISTS cluster_members (
  asset_id INTEGER PRIMARY KEY REFERENCES assets(id),
  cluster_id INTEGER NOT NULL REFERENCES clusters(id),
  position INTEGER NOT NULL             -- 0 is closest to the average
);
CREATE INDEX IF NOT EXISTS cluster_members_cluster ON cluster_members(cluster_id, position);
```

`SCHEMA_VERSION` becomes 2. An existing phase 1 database must gain these tables without losing anything.

## Server

`mediahub serve [--port 8765]` listens on `127.0.0.1` only and prints the address.

| Address | Answer |
|---|---|
| `/`, `/app.js`, `/style.css` | the page |
| `/api/clusters?q=&kind=` | `{"total": n, "clusters": [{"id", "name", "count", "items": [first 12]}]}`, only groups with matches |
| `/api/clusters/ID?q=&kind=&offset=` | `{"count": n, "items": [next 100]}` |
| `/api/assets/ID` | everything the detail view shows |
| `/preview/ID/FRAME` | the JPEG preview, cached by the browser for a day |
| `/media/ID` | the original file, read only, with byte ranges so videos can seek |

- An item is `{"id", "kind", "width", "height", "duration_s", "caption"}`.
- `kind` is empty, `photo` or `video`. `q` is split into words. All must match, and the last word also matches as the start of a word, so results appear while typing. Quote words as `search` does.
- Assets without a group appear in a last group with id 0, named "Not grouped yet". Leave out assets whose files are all missing.
- Security: answer 403 when the `Host` header is not `127.0.0.1` or `localhost` with this port. Only `GET` and `HEAD`. Files are found by asset id in the database, never by a path from the address. Each request opens its own read-only connection.
- `/media` sends 200, or 206 with `Content-Range` for one byte range, or 416 for a range outside the file. It copies in 256 KB pieces. A browser that closes the connection is normal and prints no error.

## Page

- Top bar, always visible: a search box, All / Photos / Videos, and the number of results.
- Below it, each group has its name, its count and a row of its first pictures. "Show all" opens the whole group as a grid in place, loading 100 more when the end comes into view.
- Pictures keep their proportions at a fixed row height, load only when near the screen, and videos show their length.
- Clicking a picture opens a large view: the photo preview or the video with controls, the caption, tags (clicking a tag searches for it), visible text, date, size, camera and file path. Left and right arrow keys move within the group, Escape closes it. If the browser cannot play a video, show its preview frames and say so.
- Search waits 200 ms after typing. An older answer never replaces a newer one. The search and the kind are kept in the address, so reload and Back work.
- Say "Nothing matches" with a button to clear the search, and show a message if the server does not answer.
- Light and dark follow the system. All controls work with the keyboard. Text from the database is set with `textContent`, never `innerHTML`.

## Phase 2 is done when

- The page opens with all 972 sample assets in named groups, and nothing is missing or shown twice.
- Searching "dog" gives the same assets as `mediahub search` rules, inside their groups.
- A video plays and seeks. A photo opens large.
- The full test suite passes, and `sample-media` is unchanged.
