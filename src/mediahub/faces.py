"""Faces stage: find faces in the previews and turn each into a vector. Runs on this Mac only.

Finding: YuNet (MIT). Comparing: SFace (Apache 2.0). Both run through OpenCV.
"""

from __future__ import annotations

import hashlib
import pathlib
import sqlite3
import urllib.request
from typing import Any

import numpy as np

from mediahub.people import group, match
from mediahub.stages import assets_needing, mark_done, mark_error

VERSION = "yunet-2026may;sface-2021dec;1"
MIN_FACE = 30  # pixels in the preview; smaller faces can't be compared reliably
_BASE = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
_MODELS = {
    "detector.onnx": ("face_detection_yunet/face_detection_yunet_2026may.onnx",
                      "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0"),
    "recognizer.onnx": ("face_recognition_sface/face_recognition_sface_2021dec.onnx",
                        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}


def models_dir(data_dir: pathlib.Path) -> pathlib.Path:
    return data_dir / "models" / "faces"


def installed(data_dir: pathlib.Path) -> bool:
    return all((models_dir(data_dir) / name).is_file() for name in _MODELS)


def install(data_dir: pathlib.Path) -> None:
    """Download the two models (39 MB). A file with another checksum is refused."""
    folder = models_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    for name, (address, checksum) in _MODELS.items():
        target = folder / name
        if target.is_file():
            continue
        print(f"Downloading {address}", flush=True)
        with urllib.request.urlopen(_BASE + address, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != checksum:
            raise RuntimeError(f"{address} is not the expected file")
        part = target.with_suffix(".part")
        part.write_bytes(data)
        part.replace(target)


class FaceFinder:
    def __init__(self, data_dir: pathlib.Path) -> None:
        import cv2

        folder = models_dir(data_dir)
        self._cv2 = cv2
        self._detector = cv2.FaceDetectorYN.create(str(folder / "detector.onnx"), "", (320, 320), 0.8, 0.3, 500)
        self._recognizer = cv2.FaceRecognizerSF.create(str(folder / "recognizer.onnx"), "")

    def find(self, path: pathlib.Path) -> list[dict[str, Any]]:
        """Faces in one picture: box as shares of the picture, size in pixels, score and unit vector."""
        image = self._cv2.imread(str(path))
        if image is None:
            raise ValueError(f"cannot read {path.name}")
        height, width = image.shape[:2]
        found = self._detect(image, 1.0)
        if max(height, width) > 640:  # the detector misses very large faces at full size
            for face in self._detect(image, 0.4):
                if all(_overlap(face, other) < 0.3 for other in found):
                    found.append(face)
        faces = []
        for face in found:
            x, y, w, h = (float(v) for v in face[:4])
            if min(w, h) < MIN_FACE:
                continue
            vector = self._recognizer.feature(self._recognizer.alignCrop(image, face)).flatten().astype(np.float32)
            norm = float(np.linalg.norm(vector))
            if not np.isfinite(norm) or norm == 0:
                continue
            faces.append({"x": x / width, "y": y / height, "w": w / width, "h": h / height,
                          "size_px": round(min(w, h)), "score": float(face[14]), "vector": vector / norm})
        return faces

    def _detect(self, image: np.ndarray, scale: float) -> list[np.ndarray]:
        if scale != 1.0:
            image = self._cv2.resize(image, None, fx=scale, fy=scale, interpolation=self._cv2.INTER_AREA)
        self._detector.setInputSize((image.shape[1], image.shape[0]))
        _, faces = self._detector.detect(image)
        if faces is None:
            return []
        faces = faces.copy()
        faces[:, :14] /= scale
        return list(faces)


def _overlap(a: np.ndarray, b: np.ndarray) -> float:
    wide = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    high = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if wide <= 0 or high <= 0:
        return 0.0
    return float(wide * high / (a[2] * a[3] + b[2] * b[3] - wide * high))


def faces_asset(conn: sqlite3.Connection, data_dir: pathlib.Path, finder: Any, asset_id: int) -> int:
    """Replace the faces of one asset. What the user decided moves to the new faces."""
    found = []
    for frame, path in conn.execute("SELECT frame, path FROM previews WHERE asset_id = ? ORDER BY frame", (asset_id,)).fetchall():
        found += [(frame, face) for face in finder.find(data_dir / path)]
    decided = conn.execute("SELECT frame, vector, person_id, source, ignored FROM faces "
                           "WHERE asset_id = ? AND (source = 'user' OR ignored = 1)", (asset_id,)).fetchall()
    conn.execute("DELETE FROM face_rejections WHERE face_id IN (SELECT id FROM faces WHERE asset_id = ?)", (asset_id,))
    conn.execute("DELETE FROM faces WHERE asset_id = ?", (asset_id,))
    for frame, face in found:
        person_id, source, ignored = None, None, 0
        for old_frame, blob, *decision in decided:
            if old_frame == frame and float(np.frombuffer(blob, dtype="<f4") @ face["vector"]) > 0.8:
                person_id, source, ignored = decision
        conn.execute("INSERT INTO faces (asset_id, frame, x, y, w, h, size_px, score, vector, person_id, source, ignored) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (asset_id, frame, face["x"], face["y"], face["w"], face["h"], face["size_px"], face["score"],
                      face["vector"].astype("<f4").tobytes(), person_id, source, ignored))
    return len(found)


def run_faces(conn: sqlite3.Connection, data_dir: pathlib.Path, limit: int | None, make_finder: Any) -> tuple[int, int]:
    """Find faces where that is still to do, then name and group them. Returns (done, failed)."""
    ids = assets_needing(conn, "faces", VERSION, limit)
    done = failed = 0
    if ids:
        finder = make_finder(data_dir)
        for number, asset_id in enumerate(ids, 1):
            try:
                count = faces_asset(conn, data_dir, finder, asset_id)
                mark_done(conn, asset_id, "faces", VERSION)
                done += 1
                print(f"Faces {number}/{len(ids)}: {count}", flush=True)
            except Exception as exc:
                conn.rollback()
                mark_error(conn, asset_id, "faces", VERSION, str(exc))
                failed += 1
                print(f"Faces {number}/{len(ids)}: failed, {exc}", flush=True)
            conn.commit()
    match(conn)
    group(conn)
    conn.commit()
    return done, failed
