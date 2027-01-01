"""The folders MediaHub looks in. It only ever reads them."""

from __future__ import annotations

import os
import pathlib
import sqlite3
import subprocess
from typing import Any

from mediahub.people import Problem, _now

NO_ACCESS = ("macOS does not let MediaHub read this folder. Open System Settings, Privacy & Security, Files & Folders "
             "(or Full Disk Access), and allow the app that started MediaHub, such as Terminal or OpenCode. "
             "Then restart MediaHub and add the folder again.")


def check(path: Any, data_dir: pathlib.Path) -> pathlib.Path:
    """The real path of a folder that can be added, or Problem with the reason."""
    if not isinstance(path, str) or not path.strip():
        raise Problem("Choose a folder or type its path.")
    folder = pathlib.Path(path.strip()).expanduser()
    if not folder.is_absolute():
        raise Problem("Type the full path, such as /Users/you/Pictures.")
    try:
        folder = folder.resolve()
        if not folder.is_dir():
            raise Problem("There is no folder at this path.")
        os.listdir(folder)
    except PermissionError:
        raise Problem(NO_ACCESS) from None
    except OSError as exc:
        raise Problem(f"This folder can't be read: {exc.strerror or exc}.") from None
    data = data_dir.resolve()
    if data.is_relative_to(folder) or folder.is_relative_to(data):
        raise Problem("This folder holds MediaHub's own data. Choose a folder with only your media.")
    return folder


def listed(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    result = []
    for path, scanned in conn.execute("SELECT path, last_scan_at FROM folders ORDER BY path").fetchall():
        prefix = path.rstrip("/") + "/"
        photos, videos = conn.execute(
            "SELECT coalesce(sum(kind = 'photo'), 0), coalesce(sum(kind = 'video'), 0) FROM assets WHERE id IN "
            "(SELECT asset_id FROM files WHERE missing_since IS NULL AND substr(path, 1, ?) = ?)", (len(prefix), prefix)).fetchone()
        result.append({"path": path, "photos": photos, "videos": videos, "last_scan_at": scanned})
    return result


def add(conn: sqlite3.Connection, folder: pathlib.Path) -> None:
    for path, in conn.execute("SELECT path FROM folders"):
        if str(folder) == path:
            raise Problem("This folder is already in the list. Use “Scan again” to look for new files.")
        if folder.is_relative_to(path):
            raise Problem(f"This folder is already covered by {path}.")
    conn.execute("INSERT INTO folders (path, added_at) VALUES (?, ?)", (str(folder), _now()))


def scanned(conn: sqlite3.Connection, folder: pathlib.Path) -> None:
    """Note a finished scan. A folder scanned from the command line joins the list too."""
    covered = any(folder.is_relative_to(path) and str(folder) != path for path, in conn.execute("SELECT path FROM folders"))
    if not covered:
        conn.execute("INSERT INTO folders (path, added_at, last_scan_at) VALUES (?, ?, ?) "
                     "ON CONFLICT (path) DO UPDATE SET last_scan_at = excluded.last_scan_at", (str(folder), _now(), _now()))


def remove(conn: sqlite3.Connection, path: str) -> None:
    """Take a folder off the list. Its items leave the views; the files and their descriptions stay."""
    if not conn.execute("DELETE FROM folders WHERE path = ?", (path,)).rowcount:
        raise Problem("This folder is not in the list.")
    left = [p for p, in conn.execute("SELECT path FROM folders")]
    for number, file in conn.execute("SELECT id, path FROM files WHERE missing_since IS NULL").fetchall():
        place = pathlib.PurePath(file)
        if place.is_relative_to(path) and not any(place.is_relative_to(other) for other in left):
            conn.execute("UPDATE files SET missing_since = ? WHERE id = ?", (_now(), number))


def choose() -> str | None:
    """Ask with the Mac's own folder window. None when the user cancels."""
    try:
        result = subprocess.run(
            ["osascript", "-e", "activate", "-e", 'POSIX path of (choose folder with prompt "Choose a folder with photos and videos")'],
            capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        raise Problem("The folder window could not be opened. Type the path instead.") from None
    if result.returncode:
        if "-128" in result.stderr:
            return None
        raise Problem("The folder window could not be opened. Type the path instead.")
    return result.stdout.strip()
