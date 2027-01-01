# Graph view and conversational search

The code is already in place: `assistant.py`, `graph.py`, changes in `library.py`, `server.py`, `cli.py`, and the page files in `src/mediahub/web/`. Do not change that code. If a test shows a fault in it, report the fault and stop.

1. Restart the server so that it uses the new code. Only stop the MediaHub server: `pkill -f "mediahub serve"`, then `nohup uv run mediahub serve > data/serve.log 2>&1 &`. Check with `curl -s "http://127.0.0.1:8765/api/graph?q=dog" | head -c 300`.
2. Write `tests/test_graph.py`. Make a small database the way `tests/test_library.py` does, with 768-number unit vectors in `embeddings` (`frame` -1, use `to_blob` from `mediahub.embed`). Test that: a missing file is not a node; the closest two items are linked; every link has two different node indexes inside the list, and no link appears twice; `only=[1, 2]` gives two nodes; `max_nodes=2` gives two nodes and the full `total`; a database without vectors gives no links.
3. Write `tests/test_assistant.py`. Never call Ollama or load a model: give `Assistant(Settings(), ask, embed_text)` a fake `ask(url, model, messages, tools)` that returns prepared messages from a list, such as `{"content": "", "tool_calls": [{"function": {"name": "keyword_search", "arguments": {"words": "dog"}}}]}` and at the end `{"content": "Here you go."}`. Test that: keyword_search then show gives a `show` event whose `set` works with `result()`; narrow, combine with and, or, minus; pick ignores unknown ids; an unknown set name does not end the turn; an empty set is not shown; a second message with the same conversation can use `s1`; `AssistantUnavailable` from `ask` gives an `error` event; endless tool calls end with an `error` event.
4. Add to `tests/test_server.py`: POST `/api/chat` with a fake assistant's `ask` streams JSON lines that end with an answer; a foreign `Origin` gives 403; a body that is not JSON gives 400; `/api/clusters?set=unknown` gives 410; `/api/graph` gives 200.
5. `README.md`: two short paragraphs on the Graph view and the Ask panel. Ask uses the local Ollama model, nothing leaves this Mac.
6. Run `uv run pytest -q`. Then `git add -A`, check that `git status --short` lists nothing from `data/` or `sample-media/`, and commit locally: `Add graph view and conversational search`. Never push.

Report the test count and any fault you found. Then stop.
