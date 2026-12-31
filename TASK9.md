# Phase 2, step 3: page

Read the "Page" section of PHASE2.md, then `src/mediahub/library.py`. Only change files in `src/mediahub/web/`, unless something in the server is broken. The three files there now are only placeholders: write each one from new. If that breaks a server test that looks for placeholder text, correct the test.

0. The last commit left out `library.py`, `web/` and some tests. Run `git add -A` and `git status --short`, check that nothing from `data/` or `sample-media/` is listed, and commit with the message `Add missing library, page and test files`.
1. `index.html`: `<header>` with `<input type="search" id="q">` labelled "Search", three buttons for All, Photos and Videos with `aria-pressed`, and `<p id="total" aria-live="polite">`. `<main id="groups">`. `<dialog id="viewer">` with a close button, previous and next buttons, a place for the picture and a panel for the details. Load `app.js` with `defer`. Every address starts with `/` and nothing comes from the internet.
2. `style.css`: colours as variables with a dark set in `@media (prefers-color-scheme: dark)`. A quiet neutral background so the pictures stand out, one accent colour, system font. The header sticks to the top. Pictures are 180 px high (120 px on narrow screens) with their width from `aspect-ratio`, 6 px apart, `object-fit: cover`, in a wrapping flex row. Clear focus rings. The viewer fills the window, with the panel at the side, or below on narrow screens.
3. `app.js`, in this order, checking in between that `node --check` passes if node is installed:
   1. `state = {q, kind}` read from and written to the address with `URLSearchParams`. Typing uses `history.replaceState`. Choosing a kind or a tag uses `pushState`. `popstate` loads again.
   2. `load()` fetches `/api/clusters`. Use an `AbortController` to cancel the request before it.
   3. `tile(item)` returns a `<button>` with an `<img loading="lazy" decoding="async">`, `alt` from the caption, and for videos the length as `m:ss`. An item without width or height is square.
   4. `group(cluster)`: heading, count, the first 12 tiles, and "Show all N" when there are more. "Show all" fetches 100 at a time with an `IntersectionObserver` on an element after the last tile, and turns into "Show less".
   5. The viewer: `showModal()`, the photo from `/preview/ID/0` or `<video controls preload="metadata" src="/media/ID">`, then the details. Stop the video when closing or moving on. On the video's `error` event show the preview frames and "This browser can't play this video."
   6. The messages for nothing found, no media yet, and no answer from the server.
   Use `textContent` for all text. No `innerHTML` anywhere.
4. Run the full suite. `git add -A`, then commit locally with the message `Add the media view page`. Never push.
5. Start the server so that it carries on after you finish: `nohup uv run mediahub serve > data/serve.log 2>&1 &`. Wait 3 seconds and show `data/serve.log` and `curl -s http://127.0.0.1:8765/api/clusters | head -c 300`.

Then stop.
