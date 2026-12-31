"""Load settings from mediahub.toml."""

from __future__ import annotations

import pathlib
import subprocess
import tomllib
from dataclasses import dataclass


@dataclass
class Settings:
    data_dir: str = "./data"
    embed_model: str = "google/embeddinggemma-2"
    describe_model: str = "qwen3.6:35b-a3b-coding"
    ollama_url: str = "http://localhost:11434"
    preview_max_edge: int = 1024
    max_video_frames: int = 8


_NETWORK_TYPES = {"smbfs", "nfs", "afpfs", "webdav", "cifs"}


def _is_local(path: pathlib.Path) -> bool:
    """Return True if path lives on a local (non-network) filesystem.

    On macOS, reads ``/sbin/mount`` output and finds the longest mount point
    that contains the path.  Refuses smbfs, nfs, afpfs and webdav.
    If the path does not exist yet, checks its nearest existing parent.
    """
    # Resolve to a real path for mount-point matching
    try:
        real = path.resolve()
    except OSError:
        real = path

    try:
        out = subprocess.run(
            ["/sbin/mount"], capture_output=True, text=True, check=True
        ).stdout
    except (FileNotFoundError, subprocess.CalledProcessError):
        return True  # can't determine, assume local

    # Check the path and all its parents against mount points
    # (so /a/bc doesn't match /a/b, and nested mounts are found)
    paths_to_check: list[str] = []
    p = real
    while True:
        paths_to_check.append(str(p))
        if p == p.parent:
            break
        p = p.parent

    best_len = 0
    best_type = ""
    for check_path in paths_to_check:
        for line in out.splitlines():
            try:
                on_idx = line.index(" on ")
                mount_point = line[on_idx + 4 : line.index("(", on_idx)].strip()
                paren = line.index("(", on_idx)
                fstype = line[paren + 1 : line.index(")", paren)].strip()
                fstype = fstype.split(",")[0].strip()
            except (ValueError, IndexError):
                continue
            if (check_path.startswith(mount_point + "/") or
                    check_path == mount_point):
                if len(mount_point) > best_len:
                    best_len = len(mount_point)
                    best_type = fstype.lower()

    if best_type in _NETWORK_TYPES:
        return False
    return True


def load(project_dir: pathlib.Path | str = pathlib.Path(".")) -> Settings:
    """Load settings from mediahub.toml in *project_dir*."""
    project_dir = pathlib.Path(project_dir)
    toml_path = project_dir / "mediahub.toml"
    settings = Settings()
    if toml_path.exists():
        with open(toml_path, "rb") as f:
            data = tomllib.load(f)
        for key, default in [
            ("data_dir", settings.data_dir),
            ("embed_model", settings.embed_model),
            ("describe_model", settings.describe_model),
            ("ollama_url", settings.ollama_url),
            ("preview_max_edge", settings.preview_max_edge),
            ("max_video_frames", settings.max_video_frames),
        ]:
            if key in data:
                setattr(settings, key, data[key])
    # Validate data_dir is local
    data_path = (project_dir / settings.data_dir).resolve()
    if not _is_local(data_path):
        raise RuntimeError(
            f"data_dir '{settings.data_dir}' points to a network volume "
            f"({data_path}). SQLite is not safe on network drives."
        )
    return settings


__all__ = ["Settings", "load"]
