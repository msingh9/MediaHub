"""Graph view data: items as nodes, linked to the pictures they look most like."""

from __future__ import annotations

import sqlite3
from typing import Any

import numpy as np

from mediahub.embed import DIM
from mediahub.library import _groups

MAX_NODES = 2000
NEIGHBOURS = 4


def build_graph(
    conn: sqlite3.Connection,
    model: str,
    q: str = "",
    kind: str = "",
    only: list[int] | None = None,
    max_nodes: int = MAX_NODES,
) -> dict[str, Any]:
    """Nodes with their group, and links as [node index, node index, similarity].

    Links are found among the matching items only, so a filtered graph stays connected.
    Above *max_nodes* an even sample across the groups is used; "total" is the full count.
    """
    groups = _groups(conn, q, kind, only)
    nodes = [{**item, "group": group["id"]} for group in groups for item in group["items"]]
    total = len(nodes)
    if total > max_nodes:
        nodes = [nodes[i * total // max_nodes] for i in range(max_nodes)]
    present = {node["group"] for node in nodes}
    return {
        "total": total,
        "groups": [{"id": g["id"], "name": g["name"], "count": g["count"], "private": g["private"]} for g in groups if g["id"] in present],
        "nodes": nodes,
        "links": _links(conn, model, [node["id"] for node in nodes]),
    }


def _links(conn: sqlite3.Connection, model: str, ids: list[int]) -> list[list[float]]:
    index_of = {asset_id: i for i, asset_id in enumerate(ids)}
    owners, blobs = [], []
    for asset_id, blob in conn.execute(
        "SELECT asset_id, vector FROM embeddings WHERE model = ? AND frame = -1 AND dim = ? ORDER BY asset_id",
        (model, DIM),
    ):
        if asset_id in index_of:
            owners.append(index_of[asset_id])
            blobs.append(blob)
    count = min(NEIGHBOURS, len(owners) - 1)
    if count < 1:
        return []
    vectors = np.frombuffer(b"".join(blobs), dtype="<f4").reshape(len(owners), DIM)
    scores = vectors @ vectors.T
    np.fill_diagonal(scores, -np.inf)
    best = np.argsort(-scores, axis=1, kind="stable")[:, :count]
    best_scores = np.take_along_axis(scores, best, axis=1)
    # Everyone keeps the closest neighbour. The others must not be among the weakest quarter.
    floor = float(np.quantile(best_scores, 0.25))
    links: dict[tuple[int, int], float] = {}
    for row, (columns, values) in enumerate(zip(best.tolist(), best_scores.tolist())):
        for rank, (column, score) in enumerate(zip(columns, values)):
            if rank == 0 or score >= floor:
                a, b = sorted((owners[row], owners[column]))
                links[a, b] = round(score, 3)
    return [[a, b, score] for (a, b), score in sorted(links.items())]
