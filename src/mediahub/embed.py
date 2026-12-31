"""Embed stage: produce vectors from previews using EmbeddingGemma 2."""

from __future__ import annotations

import pathlib
import time
from typing import Any

import numpy as np

from mediahub.stages import assets_needing, mark_done, mark_error

DIM: int = 768


# ---------------------------------------------------------------------------
# 1. normalize
# ---------------------------------------------------------------------------

def normalize(vector: np.ndarray) -> np.ndarray:
    """Return a copy of *vector* scaled to unit length (float32).

    Raises ``ValueError`` when the vector has the wrong size,
    is empty, or contains NaN / infinity.
    """
    if vector.size == 0:
        raise ValueError("vector is empty")
    if vector.shape[0] != DIM:
        raise ValueError(
            f"expected {DIM} dimensions, got {vector.shape[0]}"
        )
    if np.any(np.isnan(vector)) or np.any(np.isinf(vector)):
        raise ValueError("vector contains NaN or infinity")
    norm = np.linalg.norm(vector)
    if norm == 0:
        raise ValueError("zero-norm vector")
    return (vector / norm).astype(np.float32)


# ---------------------------------------------------------------------------
# 2. blob helpers
# ---------------------------------------------------------------------------

def to_blob(vector: np.ndarray) -> bytes:
    """Serialize *vector* (float32 array) to little-endian bytes."""
    return vector.astype("<f4").tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    """Deserialize little-endian bytes to a float32 numpy array."""
    return np.frombuffer(blob, dtype="<f4")


# ---------------------------------------------------------------------------
# 3. GemmaEmbedder
# ---------------------------------------------------------------------------

class GemmaEmbedder:
    """Wrap ``google/embeddinggemma-2`` via sentence-transformers."""

    def __init__(self, model_name: str) -> None:
        import torch
        from sentence_transformers import SentenceTransformer

        device = (
            "mps"
            if torch.backends.mps.is_available()
            else "cpu"
        )
        self.model = SentenceTransformer(
            model_name,
            model_kwargs={"torch_dtype": torch.float32},
            config_kwargs={"audio_config": None},
            device=device,
        )
        self._device = device

    def embed_images(self, paths: list[pathlib.Path]) -> list[np.ndarray]:
        """Encode a list of opened Pillow images and return raw vectors."""
        from PIL import Image

        images = []
        for p in paths:
            img = Image.open(p)
            img = img.convert("RGB")
            images.append(img)
        vectors = self.model.encode(
            images,
            show_progress_bar=False,
            normalize_embeddings=False,
        )
        return [v.astype(np.float32) for v in vectors]

    def embed_text(self, text: str) -> np.ndarray:
        """Encode text using the SearchQuery prompt and return one vector."""
        vectors = self.model.encode(
            [text],
            prompt_name="SearchQuery",
            show_progress_bar=False,
            normalize_embeddings=False,
        )
        return vectors[0].astype(np.float32)


# ---------------------------------------------------------------------------
# 4. embed_asset
# ---------------------------------------------------------------------------

def embed_asset(
    conn: Any,
    data_dir: pathlib.Path,
    embedder: GemmaEmbedder,
    asset_id: int,
    model_name: str,
) -> bool:
    """Embed all previews of *asset_id* and store vectors.

    Deletes old rows for this model first.  One row per frame
    (frame >= 0) and one ``whole`` row (frame == -1).  For a
    single-frame asset the whole vector equals that frame's
    vector.  For several frames it is the normalised mean.

    Raises ``ValueError`` on bad vectors or no previews.
    """
    # Fetch preview file paths in frame order
    cur = conn.execute(
        "SELECT frame, time_s, path FROM previews "
        "WHERE asset_id = ? ORDER BY frame",
        (asset_id,),
    )
    previews = cur.fetchall()

    if not previews:
        raise ValueError("no previews")

    # Resolve relative paths to absolute paths under data_dir
    preview_paths = [
        data_dir / row[2] for row in previews
    ]

    # Embed
    vectors = embedder.embed_images(preview_paths)

    # Normalise each
    norms: list[np.ndarray] = []
    for v in vectors:
        norms.append(normalize(v))

    # Delete old rows for this model
    conn.execute(
        "DELETE FROM embeddings WHERE asset_id = ? AND model = ?",
        (asset_id, model_name),
    )

    # Store one row per frame
    for (frame, _time_s, _path), vec in zip(previews, norms):
        conn.execute(
            "INSERT INTO embeddings (asset_id, model, frame, dim, vector) "
            "VALUES (?, ?, ?, ?, ?)",
            (asset_id, model_name, frame, DIM, to_blob(vec)),
        )

    # Compute whole vector
    if len(norms) == 1:
        whole = norms[0]
    else:
        mean = np.mean(norms, axis=0)
        whole = normalize(mean)

    conn.execute(
        "INSERT INTO embeddings (asset_id, model, frame, dim, vector) "
        "VALUES (?, ?, ?, ?, ?)",
        (asset_id, model_name, -1, DIM, to_blob(whole)),
    )


# ---------------------------------------------------------------------------
# 5. run_embed
# ---------------------------------------------------------------------------

def run_embed(
    conn: Any,
    data_dir: pathlib.Path,
    settings: Any,
    limit: int | None,
    make_embedder: Any,
) -> tuple[int, int]:
    """Embed assets.  Returns ``(done, failed)``.

    *make_embedder* is a callable that returns a ``GemmaEmbedder``.
    The version is the model name.  Commit after each asset.
    On ``Exception`` roll back, ``mark_error``, commit, continue.
    If the model itself cannot be loaded, stop with a clear message
    and mark nothing as failed.
    """
    model_name = settings.embed_model
    asset_ids = assets_needing(conn, "embed", model_name, limit)
    if not asset_ids:
        return 0, 0

    # Try to create the embedder; if it fails, stop immediately
    try:
        embedder = make_embedder(model_name)
    except Exception as exc:
        raise RuntimeError(f"embedder failed: {exc}") from exc

    done = 0
    failed = 0
    total = len(asset_ids)
    total_time = 0.0

    for i, asset_id in enumerate(asset_ids, 1):
        start = time.perf_counter()
        print(f"Embed {i}/{total}", end="")
        try:
            embed_asset(
                conn, data_dir, embedder, asset_id, model_name
            )
            mark_done(conn, asset_id, "embed", model_name)
            conn.commit()
            done += 1
        except Exception as exc:
            conn.rollback()
            mark_error(conn, asset_id, "embed", model_name, str(exc))
            conn.commit()
            failed += 1
        elapsed = time.perf_counter() - start
        total_time += elapsed
        print(f" {elapsed:.1f}s")

    if total:
        avg = total_time / total
        print(f"\nAverage: {avg:.1f}s/asset")
    return done, failed


# ---------------------------------------------------------------------------
# 6. most_similar
# ---------------------------------------------------------------------------

def most_similar(
    conn: Any,
    model_name: str,
    query_vector: np.ndarray,
    count: int = 10,
) -> list[tuple[str, float]]:
    """Return ``(path, score)`` for the *count* best matches.

    Only considers assets that have at least one file that is
    not missing.  Scores are dot-products against the normalised
    ``whole`` vector.
    """
    cur = conn.execute(
        "SELECT e.asset_id, e.vector FROM embeddings e "
        "WHERE e.model = ? AND e.frame = -1 "
        "AND EXISTS (SELECT 1 FROM files f WHERE f.asset_id = e.asset_id AND f.missing_since IS NULL)",
        (model_name,),
    )

    results: list[tuple[float, int]] = []
    q = normalize(query_vector)
    q_flat = q.flatten()
    for asset_id, blob in cur.fetchall():
        vec = from_blob(blob)
        score = float(np.dot(vec, q_flat))
        results.append((score, asset_id))

    results.sort(key=lambda x: x[0], reverse=True)
    results = results[:count]

    # Resolve asset_id -> path
    out: list[tuple[str, float]] = []
    for score, asset_id in results:
        cur2 = conn.execute(
            "SELECT f.path FROM files f "
            "WHERE f.asset_id = ? AND f.missing_since IS NULL "
            "LIMIT 1",
            (asset_id,),
        )
        row = cur2.fetchone()
        if row is not None:
            out.append((row[0], score))

    return out
