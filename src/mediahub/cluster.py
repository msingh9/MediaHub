"""Clustering: group similar media assets."""

from __future__ import annotations

import math
import pathlib
import sqlite3
from typing import Any

import numpy as np

from mediahub.db import SCHEMA_VERSION, connection, init_db


# ---------------------------------------------------------------------------
# 1. group_count
# ---------------------------------------------------------------------------


def group_count(n: int) -> int:
    """Return the number of clusters for *n* assets.

    Square root of n, rounded, at least 1 and at most 60.
    """
    if n <= 0:
        return 0
    count = round(math.sqrt(n))
    return max(1, min(count, 60))


# ---------------------------------------------------------------------------
# 2. make_groups
# ---------------------------------------------------------------------------


def make_groups(vectors: np.ndarray, count: int) -> np.ndarray:
    """Cluster *vectors* and return a numpy array of labels.

    Uses AgglomerativeClustering with Ward linkage.  For more than
    15 000 vectors KMeans is used instead (random_state=0).
    ``count`` is never more than the number of vectors.
    """
    n = len(vectors)
    if n == 0:
        return np.array([], dtype=np.intp)
    if n == 1:
        return np.array([0], dtype=np.intp)

    from sklearn.cluster import AgglomerativeClustering, KMeans

    if n > 15000:
        model = KMeans(n_clusters=count, random_state=0, n_init=10)
    else:
        model = AgglomerativeClustering(
            n_clusters=count, linkage="ward"
        )
    labels = model.fit_predict(vectors)
    return labels.astype(np.intp)


# ---------------------------------------------------------------------------
# 3. name_group
# ---------------------------------------------------------------------------


def name_group(
    member_tags: list[list[str]],
    all_tag_counts: dict[str, int],
    total: int,
) -> str:
    """Name a cluster from its members' tags.

    *member_tags* is a list of tag lists (one per member).
    *all_tag_counts* maps tag -> how many members have it.
    *total* is the number of assets in the group.

    Score for a tag = (share of members with tag) * log(total / count).
    Skip tags that only one asset has unless the group has one asset.
    No good tag gives "Other".
    Returns the two highest-scoring tags joined by " & ".
    """
    if total == 0:
        return "Other"

    scores: dict[str, float] = {}
    for tags in member_tags:
        seen: set[str] = set()
        for tag in tags:
            if tag in seen:
                continue
            seen.add(tag)
            count = all_tag_counts.get(tag, 0)
            if count == 0:
                continue
            # Skip tag that only one asset has, unless group has one asset
            if count == 1 and total > 1:
                continue
            share = count / total
            scores[tag] = scores.get(tag, 0.0) + share * math.log(total / count)

    if not scores:
        return "Other"

    sorted_tags = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    top = [tag for tag, _ in sorted_tags[:2]]
    return " & ".join(top)


# ---------------------------------------------------------------------------
# 4. run_cluster
# ---------------------------------------------------------------------------


def run_cluster(
    conn: sqlite3.Connection,
    embed_model: str,
    count: int | None = None,
) -> int:
    """Cluster assets and write clusters/cluster_members tables.

    Reads vectors (frame=-1) and tags for assets that have at least
    one non-missing file.  Computes everything first, then replaces
    both tables in one transaction.  Returns the number of groups.

    No vectors → 0 groups and empties both tables.
    """
    # Fetch vectors and tags for assets with at least one non-missing file
    cur = conn.execute(
        "SELECT e.asset_id, e.vector FROM embeddings e "
        "WHERE e.model = ? AND e.frame = -1 "
        "AND EXISTS ("
        "  SELECT 1 FROM files f "
        "  WHERE f.asset_id = e.asset_id AND f.missing_since IS NULL"
        ")",
        (embed_model,),
    )
    rows = cur.fetchall()
    if not rows:
        conn.execute("DELETE FROM cluster_members")
        conn.execute("DELETE FROM clusters")
        conn.commit()
        return 0

    asset_ids: list[int] = []
    vectors_list: list[np.ndarray] = []
    for asset_id, blob in rows:
        vec = np.frombuffer(blob, dtype="<f4")
        asset_ids.append(asset_id)
        vectors_list.append(vec)

    vectors = np.stack(vectors_list)

    # Determine cluster count
    if count is None:
        count = group_count(len(asset_ids))

    # Compute clusters
    labels = make_groups(vectors, count)

    # Build tag data per asset
    asset_tags: dict[int, list[str]] = {}
    for asset_id in asset_ids:
        desc = conn.execute(
            "SELECT tags FROM descriptions WHERE asset_id = ?",
            (asset_id,),
        ).fetchone()
        if desc is not None:
            import json
            asset_tags[asset_id] = json.loads(desc[0])
        else:
            asset_tags[asset_id] = []

    # Compute cluster members and tag counts
    unique_labels = np.unique(labels)
    cluster_info: dict[int, dict[str, Any]] = {}
    for label in unique_labels:
        label_int = int(label)
        mask = labels == label_int
        member_ids = [aid for aid, m in zip(asset_ids, mask) if m]
        member_tags_list = [asset_tags.get(aid, []) for aid in member_ids]

        # Count tags within this cluster
        tag_counts: dict[str, int] = {}
        for tags in member_tags_list:
            seen: set[str] = set()
            for t in tags:
                if t in seen:
                    continue
                seen.add(t)
                tag_counts[t] = tag_counts.get(t, 0) + 1

        cluster_info[label_int] = {
            "members": member_ids,
            "member_tags": member_tags_list,
            "tag_counts": tag_counts,
        }

    # Compute cluster averages for member ordering
    cluster_avgs: dict[int, np.ndarray] = {}
    for label in unique_labels:
        label_int = int(label)
        member_mask = labels == label_int
        member_vecs = vectors[member_mask]
        cluster_avgs[label_int] = np.mean(member_vecs, axis=0)

    # Compute distances and sort members
    for label in unique_labels:
        info = cluster_info[label]
        member_ids = info["members"]
        distances = []
        for aid in member_ids:
            vec = vectors[asset_ids.index(aid)]
            dist = np.linalg.norm(vec - cluster_avgs[label])
            distances.append((dist, aid))
        distances.sort(key=lambda x: x[0])
        info["ordered_ids"] = [aid for _, aid in distances]

    # Name each cluster
    for label in unique_labels:
        info = cluster_info[label]
        name = name_group(
            info["member_tags"],
            info["tag_counts"],
            len(info["members"]),
        )
        info["name"] = name

    # Replace both tables in one transaction
    try:
        conn.execute("DELETE FROM cluster_members")
        conn.execute("DELETE FROM clusters")

        position = 0
        # Sort clusters by size descending for position assignment
        sorted_labels = sorted(
            unique_labels,
            key=lambda l: len(cluster_info[l]["members"]),
            reverse=True,
        )
        for label in sorted_labels:
            info = cluster_info[int(label)]
            conn.execute(
                "INSERT INTO clusters (id, name, position) VALUES (?, ?, ?)",
                (int(label), info["name"], position),
            )
            for member_pos, aid in enumerate(info["ordered_ids"]):
                conn.execute(
                    "INSERT INTO cluster_members (asset_id, cluster_id, position) "
                    "VALUES (?, ?, ?)",
                    (int(aid), int(label), member_pos),
                )
            position += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return len(unique_labels)
