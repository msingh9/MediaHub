"""Scan stage: walk a directory and record files."""

from __future__ import annotations

import hashlib
import os
import pathlib
import time
from datetime import datetime, timezone
from dataclasses import dataclass, field

from mediahub.db import connection, init_db

PHOTOS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif",
    ".webp", ".gif", ".tif", ".tiff", ".bmp",
}
VIDEOS = {
    ".mp4", ".mov", ".m4v", ".mkv", ".avi",
    ".webm", ".mts", ".m2ts", ".3gp",
}
SKIP_PREFIX = "."
SKIP_DIR_SUFFIXES = (".photoslibrary", "@eaDir", ".@__thumb", "@Recycle")


def _utc_now() -> str:
    """Return the current UTC time as ISO 8601 with offset."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class FileInfo:
    path: pathlib.Path
    kind: str  # 'photo' or 'video'
    size_bytes: int
    mtime_ns: int
    fingerprint: str | None


@dataclass
class ScanResult:
    """Results after scanning a directory."""
    root: pathlib.Path
    files: list[FileInfo] = field(default_factory=list)
    photos: int = 0
    videos: int = 0
    duplicates: int = 0
    total_size: int = 0
    errors: list[tuple[pathlib.Path, str]] = field(default_factory=list)
    scan_failed: bool = False  # root unreadable or any dir error


def _is_skip_dir(name: str) -> bool:
    return name.startswith(SKIP_PREFIX) or any(
        name.endswith(suffix) for suffix in SKIP_DIR_SUFFIXES
    )


def _classify(path: pathlib.Path) -> str | None:
    ext = path.suffix.lower()
    if ext in PHOTOS:
        return "photo"
    if ext in VIDEOS:
        return "video"
    return None


def _fingerprint(path: pathlib.Path) -> str:
    """SHA-256 of file size + first/middle/last 1 MiB blocks.

    For files <= 3 MiB, hash the whole file.
    For larger files, use seek to read only three 1 MiB blocks.
    """
    size = path.stat().st_size
    h = hashlib.sha256()
    h.update(str(size).encode())
    if size <= 3 * 1024 * 1024:
        data = path.read_bytes()
        h.update(data)
    else:
        with open(path, "rb") as f:
            # First 1 MiB
            h.update(f.read(1048576))
            # Middle 1 MiB
            f.seek(size // 2 - 524288)
            h.update(f.read(1048576))
            # Last 1 MiB
            f.seek(-1048576, 2)
            h.update(f.read(1048576))
    return h.hexdigest()


def _path_under(root: pathlib.Path, path_str: str) -> bool:
    """Return True if path_str is under root (path-prefix, not substring).

    Uses PurePath.is_relative_to so we don't call resolve() on every row.
    """
    try:
        p = pathlib.PurePath(path_str)
        return p.is_relative_to(root)
    except ValueError:
        return False


def scan(
    root: pathlib.Path,
    db_path: pathlib.Path,
) -> ScanResult:
    """Walk *root* and record every photo/video.

    Returns a ScanResult.  If the root is unreadable or any directory
    gives an error, ``scan_failed`` is True and nothing is marked missing.
    """
    result = ScanResult(root=root)
    root = root.resolve()

    # Check if root is readable
    try:
        list(root.iterdir())
    except OSError as exc:
        result.scan_failed = True
        result.errors.append((root, str(exc)))
        return result

    # Collect all files first
    all_files: list[FileInfo] = []
    walk_failed = False

    def onerror(exc: OSError) -> None:
        nonlocal walk_failed
        walk_failed = True
        result.scan_failed = True
        result.errors.append((root, str(exc)))

    for dirpath, dirnames, filenames in os.walk(
        root, followlinks=False, onerror=onerror
    ):
        # Filter out skip directories (modify in-place)
        dirnames[:] = [
            d for d in dirnames
            if not _is_skip_dir(d)
        ]
        # Sort for determinism
        dirnames.sort()
        filenames.sort()

        for fname in filenames:
            if fname.startswith(SKIP_PREFIX):
                continue
            full = pathlib.Path(dirpath) / fname
            # Skip symlinks (they point to files/dirs outside the tree)
            if full.is_symlink():
                continue
            kind = _classify(full)
            if kind is None:
                continue
            try:
                st = full.stat()
                all_files.append(FileInfo(
                    path=full,
                    kind=kind,
                    size_bytes=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    fingerprint=None,  # will compute below
                ))
            except OSError as exc:
                result.errors.append((full, str(exc)))
                walk_failed = True
                result.scan_failed = True

    # Build database
    init_db(db_path)

    with connection(db_path) as conn:
        # Load existing files from DB
        cur = conn.execute(
            "SELECT id, asset_id, root, path, size_bytes, mtime_ns, "
            "last_seen_at, missing_since FROM files"
        )
        existing: dict[str, dict] = {}
        for row in cur:
            existing[row[3]] = {  # path is unique
                "id": row[0],
                "asset_id": row[1],
                "root": row[2],
                "path": row[3],
                "size_bytes": row[4],
                "mtime_ns": row[5],
                "last_seen_at": row[6],
                "missing_since": row[7],
            }

        # Load existing assets by fingerprint
        cur = conn.execute(
            "SELECT id, fingerprint FROM assets"
        )
        fp_to_asset: dict[str, int] = {}
        for row in cur:
            fp_to_asset[row[1]] = row[0]

        root_str = str(root)

        seen_paths: set[str] = set()
        seen_asset_ids: set[int] = set()

        for idx, fi in enumerate(all_files):
            path_str = str(fi.path)
            seen_paths.add(path_str)

            # Compare path/size/mtime with DB first, fingerprint only
            # new or changed files
            if path_str in existing:
                ex = existing[path_str]
                if (ex["size_bytes"] == fi.size_bytes and
                        ex["mtime_ns"] == fi.mtime_ns):
                    # Unchanged — still update last_seen_at and clear
                    # missing_since
                    now = _utc_now()
                    conn.execute(
                        "UPDATE files SET last_seen_at=?, missing_since=NULL "
                        "WHERE path=?",
                        (now, path_str),
                    )
                    seen_asset_ids.add(ex["asset_id"])
                    continue

            # Need to fingerprint (only for new/changed files)
            if fi.fingerprint is None:
                try:
                    fi.fingerprint = _fingerprint(fi.path)
                except OSError as exc:
                    result.errors.append((fi.path, str(exc)))
                    walk_failed = True
                    result.scan_failed = True
                    continue

            # Find or create asset
            if fi.fingerprint in fp_to_asset:
                asset_id = fp_to_asset[fi.fingerprint]
            else:
                cur = conn.execute(
                    "INSERT INTO assets (fingerprint, kind, size_bytes, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (fi.fingerprint, fi.kind, fi.size_bytes, _utc_now()),
                )
                asset_id = cur.lastrowid
                fp_to_asset[fi.fingerprint] = asset_id
            seen_asset_ids.add(asset_id)

            # Upsert file row
            if path_str in existing:
                conn.execute(
                    "UPDATE files SET asset_id=?, size_bytes=?, mtime_ns=?, "
                    "last_seen_at=?, missing_since=NULL WHERE id=?",
                    (asset_id, fi.size_bytes, fi.mtime_ns,
                     _utc_now(), existing[path_str]["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO files (asset_id, root, path, size_bytes, "
                    "mtime_ns, last_seen_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (asset_id, root_str, path_str, fi.size_bytes,
                     fi.mtime_ns, _utc_now()),
                )

            # Commit after both asset and file row (every 100)
            if (idx + 1) % 100 == 0:
                conn.commit()

        # Handle missing files
        if not walk_failed:
            for path_str, ex in existing.items():
                if not _path_under(root, ex["path"]):
                    continue
                if path_str not in seen_paths:
                    if ex["missing_since"] is None:
                        conn.execute(
                            "UPDATE files SET missing_since=? WHERE path=?",
                            (_utc_now(), path_str),
                        )

    # Compute summary
    result.duplicates = len(all_files) - len(seen_asset_ids)
    for fi in all_files:
        if fi.kind == "photo":
            result.photos += 1
        else:
            result.videos += 1
        result.total_size += fi.size_bytes

    return result


__all__ = ["FileInfo", "ScanResult", "scan"]
