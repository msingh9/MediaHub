# Milestone 3: embed

Read the "Technology", "Embed" and "Database" sections of PHASE1.md first. Do these steps in order, in small edits, and run the related tests after each one. Only read from `sample-media`.

## Step 1. stages.py

`embed` and `describe` can only work on assets that are ready. In `assets_needing`, when the stage is not `prepare`, include only assets whose `prepare` row has status `done`. Test it: an asset that is not prepared, and one whose prepare failed, are both left out.

Also fix `run_prepare`: on `KeyboardInterrupt`, roll back and raise, but do **not** call `mark_error`. Stopping a run is not a failure of that file, and after three stops the file would be skipped for good. Add this check to the existing interrupt test. `run_embed` must behave the same way.

## Step 2. Dependencies

Run `uv add numpy sentence-transformers`. The user has approved this and the EmbeddingGemma 2 download. If the model later says a package is missing, such as `torchvision`, add that one package and mention it in your report.

## Step 3. `src/mediahub/embed.py`

1. `normalize(vector) -> numpy float32 array` of length 1. Raises `ValueError` if the vector has the wrong size (`DIM = 768`), contains NaN or infinity, or has length 0.
2. `to_blob(vector) -> bytes` and `from_blob(blob) -> array`, using dtype `"<f4"`.
3. `class GemmaEmbedder` with `__init__(model_name)`, `embed_images(paths) -> list of vectors` and `embed_text(text) -> vector`.
   - Import `torch` and `sentence_transformers` inside `__init__`, so that other commands start fast and tests do not need them.
   - Load with `model_kwargs={"torch_dtype": torch.float32}` and `config_kwargs={"audio_config": None}`. Never use float16. Use device `mps` when `torch.backends.mps.is_available()`, otherwise `cpu`.
   - Pass opened RGB Pillow images, with no text prompt. Text uses `prompt_name="SearchQuery"`.
4. `embed_asset(conn, data_dir, embedder, asset_id, model_name)`: embeds all previews of the asset in frame order, normalizes each, deletes the asset's old rows for this model, stores one row per frame, and stores the `whole` row with frame -1. For one frame, `whole` equals that frame's vector. For several, it is the normalized mean of the normalized frame vectors.
5. `run_embed(conn, data_dir, settings, limit, make_embedder) -> (done, failed)`: finds the assets first, and creates the embedder only if there is work. The version is the model name. Commit after each asset. On `Exception`, roll back, `mark_error`, commit, continue. If the model itself cannot be loaded, stop with a clear message and mark nothing as failed. Print progress as `Embed 3/20`, and the seconds per asset at the end, without the time taken to load the model.
6. `most_similar(conn, model_name, query_vector, count=10)`: loads the `whole` vectors of assets that have a file that is not missing, and returns paths with their scores, best first.

## Step 4. Commands

- `mediahub ingest` runs embed after prepare, with the same `--limit`.
- `mediahub similar "WORDS"` embeds the words, then prints score and path for the 10 best.

## Step 5. Tests

`tests/test_embed.py` uses a fake embedder that returns fixed vectors, and never loads the real model. Cover: blob round trip, a vector with NaN and one of the wrong size becoming recorded errors, a photo's `whole` vector, a video's `whole` vector having length 1 and the right value, a second run embedding nothing and never creating the embedder, a changed model name embedding again, and the order returned by `most_similar`. Tests that run `ingest` through `main` must replace the real embedder with the fake one.

## Step 6. Check the real model

1. Run the full suite.
2. Run `uv run mediahub ingest sample-media --limit 20`.
3. Write `scripts/check_embeddings.py`: for the 20 assets, print the path, the vector's length, and the closest other asset with its score. Run it.
4. Run `mediahub similar` with three phrases: "a screenshot of text", "people" and "outdoors".

Show all output, the seconds per asset, and `ollama ps`. Then stop.
