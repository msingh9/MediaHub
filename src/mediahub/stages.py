"""Stage helpers: query assets needing work and record results."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone


def _utc_now() -> str:
    """Return the current UTC time as ISO 8601 with offset."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def assets_needing(
    conn: sqlite3.Connection,
    stage: str,
    version: str,
    limit: int | None = None,
) -> list[int]:
    """Return asset IDs that need *stage* with the given *version*.

    An asset needs the stage when:
    - It has no ``stage_status`` row, or
    - The stored ``version`` differs, or
    - Status is ``error`` with fewer than 3 attempts.

    Assets whose files are all missing are excluded.

    When *stage* is not ``prepare``, only include assets whose
    ``prepare`` row has status ``done``.

    Results are ordered by asset id.
    """
    # Assets with no stage_status row for this stage
    cur1 = conn.execute(
        "SELECT a.id FROM assets a "
        "WHERE a.id NOT IN ("
        "  SELECT ss.asset_id FROM stage_status ss WHERE ss.stage = ?"
        ") "
        "AND a.id IN ("
        "  SELECT f.asset_id FROM files f WHERE f.missing_since IS NULL"
        ")",
        (stage,),
    )
    ids1 = set(row[0] for row in cur1.fetchall())

    # Assets with wrong version or error < 3 attempts
    cur2 = conn.execute(
        "SELECT a.id FROM assets a "
        "JOIN stage_status ss ON ss.asset_id = a.id AND ss.stage = ? "
        "WHERE (ss.version != ? OR (ss.status = 'error' AND ss.attempts < 3)) "
        "AND a.id IN ("
        "  SELECT f.asset_id FROM files f WHERE f.missing_since IS NULL"
        ")",
        (stage, version),
    )
    ids2 = set(row[0] for row in cur2.fetchall())

    ids = sorted(ids1 | ids2)

    # When stage is not prepare, only include assets whose prepare row
    # has status "done".
    if stage != "prepare":
        ready_ids = {
            row[0]
            for row in conn.execute(
                "SELECT ss.asset_id FROM stage_status ss "
                "WHERE ss.stage = 'prepare' AND ss.status = 'done'",
            ).fetchall()
        }
        ids = [aid for aid in ids if aid in ready_ids]

    if limit is not None:
        ids = ids[:limit]
    return ids


def progress(conn: sqlite3.Connection) -> dict[str, int]:
    """How many present items there are, and how many each stage has finished."""
    present = "SELECT asset_id FROM files WHERE missing_since IS NULL"
    counts = {"total": conn.execute(f"SELECT count(*) FROM assets WHERE id IN ({present})").fetchone()[0]}
    for stage in ("prepare", "embed", "faces", "describe"):
        counts[stage] = conn.execute(
            f"SELECT count(*) FROM stage_status WHERE stage = ? AND status = 'done' AND asset_id IN ({present})", (stage,)).fetchone()[0]
    return counts


def mark_done(conn: sqlite3.Connection, asset_id: int, stage: str, version: str) -> None:
    """Mark *asset_id* as done for *stage* with the given *version*."""
    conn.execute(
        """\
        INSERT INTO stage_status (asset_id, stage, status, version, updated_at)
        VALUES (?, ?, 'done', ?, ?)
        ON CONFLICT (asset_id, stage)
        DO UPDATE SET status = 'done',
                      version = excluded.version,
                      attempts = 1,
                      error = NULL,
                      updated_at = excluded.updated_at
        WHERE stage_status.status != 'done'
           OR stage_status.version != excluded.version
        """,
        (asset_id, stage, version, _utc_now()),
    )


def mark_error(
    conn: sqlite3.Connection,
    asset_id: int,
    stage: str,
    version: str,
    message: str,
) -> None:
    """Record an error for *asset_id* on *stage*.

    When the stored version matches, increment attempts.
    Otherwise start fresh at 1.
    """
    # Check if there's an existing row for this asset+stage
    cur = conn.execute(
        "SELECT version, attempts FROM stage_status "
        "WHERE asset_id = ? AND stage = ?",
        (asset_id, stage),
    )
    row = cur.fetchone()

    if row is not None and row[0] == version:
        # Same version: increment attempts
        new_attempts = row[1] + 1
        conn.execute(
            """\
            INSERT INTO stage_status (asset_id, stage, status, version, error, attempts, updated_at)
            VALUES (?, ?, 'error', ?, ?, ?, ?)
            ON CONFLICT (asset_id, stage)
            DO UPDATE SET status = 'error',
                          error = excluded.error,
                          attempts = excluded.attempts,
                          updated_at = excluded.updated_at
            """,
            (asset_id, stage, version, message, new_attempts, _utc_now()),
        )
    else:
        # Different version or no row: start at 1
        conn.execute(
            """\
            INSERT INTO stage_status (asset_id, stage, status, version, error, attempts, updated_at)
            VALUES (?, ?, 'error', ?, ?, 1, ?)
            ON CONFLICT (asset_id, stage)
            DO UPDATE SET status = 'error',
                          version = excluded.version,
                          error = excluded.error,
                          attempts = 1,
                          updated_at = excluded.updated_at
            """,
            (asset_id, stage, version, message, _utc_now()),
        )
