"""Casting one photo or video to a Chromecast.

The TV fetches the file from this Mac. For that a second, tiny server runs on the home network while
something is cast. It knows only the cast item, under a secret address, and answers only that one TV.
The page's own server stays closed to the network.
"""

from __future__ import annotations

import json
import pathlib
import random
import secrets
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from collections.abc import Callable
from http.server import ThreadingHTTPServer
from typing import Any

from PIL import Image, ImageOps

from mediahub import prepare  # noqa: F401  (registers HEIC with Pillow)
from mediahub.library import media_path
from mediahub.people import Problem
from mediahub.sending import Sender

RECEIVER = "CC1AD845"            # Google's default media player on every Chromecast
IDLE = (None, "", "E8C28D3C")     # no app, or the screen saver
CACHE_BYTES = 5 * 1024**3        # converted files kept under data/cast
NO_TV = "No Chromecast answered. Is it on, and on the same Wi-Fi as this Mac?"
NOT_REACHED = ("The TV could not fetch the file from this Mac. Check that both are on the same Wi-Fi, and that the macOS "
               "firewall (System Settings, Network, Firewall) allows incoming connections for Python.")


class Outdated(Exception):
    """Something else was cast in the meantime."""


def cast_item(conn: sqlite3.Connection, asset_id: Any) -> dict[str, Any]:
    row = conn.execute("SELECT a.id, a.kind, a.fingerprint, d.caption FROM assets a LEFT JOIN descriptions d ON d.asset_id = a.id "
                       "WHERE a.id = ?", (asset_id,)).fetchone() if type(asset_id) is int else None
    path = media_path(conn, row[0]) if row else None
    if path is None:
        raise Problem("This file can't be reached right now. Is its disk connected?")
    return {"id": row[0], "kind": row[1], "key": f"{row[0]}-{row[2][:12]}", "title": row[3] or "", "path": pathlib.Path(path)}


# ---- making a file the TV can show ----

def _number(fraction: str | None) -> float:
    top, _, bottom = (fraction or "0/1").partition("/")
    return float(top) / float(bottom) if float(bottom or 0) else 0.0


def probe(path: pathlib.Path) -> dict[str, Any]:
    result = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                            capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise Problem("This video can't be read.")
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise Problem("This file holds no video.")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    turned = any(int(side.get("rotation") or 0) % 360 for side in video.get("side_data_list", []))
    return {
        "video_ok": (video.get("codec_name") == "h264" and video.get("pix_fmt") in ("yuv420p", "yuvj420p") and not turned
                     and 0 < video.get("level", 0) <= 42 and max(video["width"], video["height"]) <= 1920
                     and video["width"] * video["height"] <= 1920 * 1088),
        "audio": audio is not None,
        "audio_ok": audio is None or audio.get("codec_name") in ("aac", "mp3"),
        "rate": _number(video.get("avg_frame_rate")),
        "hdr": video.get("color_transfer") in ("arib-std-b67", "smpte2084"),
        "seconds": float(data.get("format", {}).get("duration") or 0),
    }


def video_commands(source: pathlib.Path, target: pathlib.Path, info: dict[str, Any], has_filter: Callable[[str], bool]) -> list[list[str]]:
    """ffmpeg calls to try in order: the Mac's video chip first, then the processor."""
    start = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(source), "-map", "0:V:0"]
    sound = ["-map", "0:a:0", "-c:a", "copy"] if info["audio_ok"] else ["-map", "0:a:0", "-c:a", "aac", "-b:a", "192k", "-ac", "2"]
    end = [*(sound if info["audio"] else []), "-sn", "-dn", "-map_metadata", "-1", "-movflags", "+faststart", "-progress", "pipe:1", "-f", "mp4", str(target)]
    if info["video_ok"]:
        return [[*start, "-c:v", "copy", *end]]
    steps = ["scale=w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"]
    if info["rate"] > 30.5:
        steps.append("fps=30")
    if info["hdr"] and has_filter("zscale") and has_filter("tonemap"):
        steps.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv")
    steps.append("format=yuv420p")
    picture = ["-vf", ",".join(steps), "-profile:v", "high", "-level", "4.1", "-g", "60"]
    return [[*start, *picture, "-c:v", "h264_videotoolbox", "-b:v", "10M", *end],
            [*start, *picture, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", *end]]


def _has_filter(name: str) -> bool:
    listed = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30).stdout
    return f" {name} " in listed


def make_file(item: dict[str, Any], folder: pathlib.Path, progress: Callable[[float], None], current: Callable[[], bool]) -> tuple[pathlib.Path, str]:
    """A file every Chromecast can show, and its type. The original is only read."""
    source = item["path"]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (item["key"] + (".jpg" if item["kind"] == "photo" else ".mp4"))
    if target.is_file():
        target.touch()
        return target, "image/jpeg" if item["kind"] == "photo" else "video/mp4"
    part = folder / f"{secrets.token_hex(6)}.part"
    try:
        if item["kind"] == "photo":
            with Image.open(source) as image:
                image = ImageOps.exif_transpose(image)
                image.thumbnail((1920, 1080))
                if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
                    image = image.convert("RGBA")
                    image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
                image.convert("RGB").save(part, format="JPEG", quality=90)
            part.replace(target)
            return target, "image/jpeg"
        info = probe(source)
        if info["video_ok"] and info["audio_ok"] and source.suffix.lower() in (".mp4", ".m4v"):
            return source, "video/mp4"
        for command in video_commands(source, part, info, _has_filter):
            if _run(command, info["seconds"], progress, current):
                part.replace(target)
                return target, "video/mp4"
        raise Problem("This video could not be converted for the TV.")
    finally:
        part.unlink(missing_ok=True)


def _run(command: list[str], seconds: float, progress: Callable[[float], None], current: Callable[[], bool]) -> bool:
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        for line in process.stdout:
            if not current():
                raise Outdated
            name, _, value = line.strip().partition("=")
            if name == "out_time_us" and value.isdigit() and seconds > 0:
                progress(min(int(value) / 1e6 / seconds, 1.0))
        return process.wait() == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()


def tidy(folder: pathlib.Path, keep: pathlib.Path, limit: int = CACHE_BYTES) -> None:
    """Delete the converted files that were not used for the longest time. Only ever inside *folder*."""
    files = sorted((f for f in folder.iterdir() if f.is_file() and f.suffix in (".jpg", ".mp4")), key=lambda f: -f.stat().st_mtime)
    total = 0
    for file in files:
        total += file.stat().st_size
        if total > limit and file != keep:
            file.unlink()


# ---- the server for the TV ----

class _TvHandler(Sender):
    def do_GET(self) -> None:
        server = self.server
        try:
            if self.client_address[0] != server.tv or self.path != server.address or server.file is None:
                self._json(404, {"error": "not found"})
                return
            server.fetched = True
            self._file(server.file, cache=False)
        except (ConnectionError, TimeoutError, OSError):
            self.close_connection = True

    do_HEAD = do_GET


class TvServer:
    """Serves one file to one device, on the network that leads to it."""

    def __init__(self, tv: str) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect((tv, 8009))  # sends nothing, only picks the network
            here = route.getsockname()[0]
        self._server = ThreadingHTTPServer((here, 0), _TvHandler)
        self._server.daemon_threads = True
        self._server.tv, self._server.address, self._server.file, self._server.fetched = tv, None, None, False
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def offer(self, file: pathlib.Path) -> str:
        """Replace the shared file. Returns its new address; the old one stops working."""
        self._server.file, self._server.fetched = file, False
        self._server.address = f"/{secrets.token_urlsafe(24)}{file.suffix.lower()}"
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}{self._server.address}"

    @property
    def fetched(self) -> bool:
        return self._server.fetched

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


# ---- the Chromecast ----

class Chromecasts:
    """Finding and connecting, through PyChromecast."""

    def __init__(self) -> None:
        self._browser = None

    def _start(self) -> None:
        if self._browser is None:
            try:
                import pychromecast.discovery as discovery
                import zeroconf
            except ImportError:
                raise Problem("Casting needs the package pychromecast. Run: uv sync") from None
            self._zeroconf = zeroconf.Zeroconf()
            self._browser = discovery.CastBrowser(discovery.SimpleCastListener(), self._zeroconf)
            self._browser.start_discovery()

    def find(self, wait: float) -> list[dict[str, str]]:
        self._start()
        end = time.monotonic() + wait
        while not self._browser.devices and time.monotonic() < end:
            time.sleep(0.1)
        if wait and self._browser.devices:
            time.sleep(1)  # others may answer a little later
        found = [{"id": str(key), "name": info.friendly_name or "Chromecast", "model": info.model_name or ""}
                 for key, info in list(self._browser.devices.items()) if info.cast_type not in ("audio", "group")]
        return sorted(found, key=lambda device: device["name"].casefold())

    def connect(self, device_id: str) -> Any:
        import pychromecast

        self._start()
        info = next((info for key, info in list(self._browser.devices.items()) if str(key) == device_id), None)
        if info is None:
            raise Problem(NO_TV)
        cast = pychromecast.get_chromecast_from_cast_info(info, self._zeroconf, tries=2, retry_wait=2, timeout=10)
        try:
            cast.wait(timeout=12)
        except Exception:
            cast.disconnect(timeout=0)
            raise Problem(f"{info.friendly_name} does not answer.") from None
        return cast

    def close(self) -> None:
        if self._browser is not None:
            self._browser.stop_discovery()
            self._browser = None


class Slides:
    """Photos in random order. Each comes once before any comes again."""

    def __init__(self, ids: list[int], fetch: Callable[[int], dict[str, Any]], seconds: float = 10) -> None:
        self._ids, self._left, self.fetch, self.seconds = list(ids), [], fetch, seconds
        self.paused = self.skip = False

    @property
    def count(self) -> int:
        return len(self._ids)

    def holds(self, asset_id: int) -> bool:
        return asset_id in self._ids

    def drop(self, ids: list[int]) -> None:
        gone = set(ids)
        self._ids, self._left = [i for i in self._ids if i not in gone], [i for i in self._left if i not in gone]

    def draw(self) -> int:
        if not self._left:
            self._left = random.sample(self._ids, len(self._ids))
        return self._left.pop()


class Caster:
    """What is on the TV. Casting runs in the background; the newest request wins."""

    def __init__(self, data_dir: pathlib.Path, chromecasts: Any = None) -> None:
        self._folder = pathlib.Path(data_dir) / "cast"
        for left in self._folder.glob("*.part"):  # from a run that was cut off
            left.unlink(missing_ok=True)
        self._chromecasts = chromecasts or Chromecasts()
        self._lock = threading.Lock()       # the fields below
        self._work = threading.Lock()       # one background cast at a time
        self._turn = 0
        self._cast: Any = None
        self._tv: TvServer | None = None
        self._awake: subprocess.Popen | None = None
        self._device: dict[str, str] | None = None
        self._item: dict[str, Any] | None = None
        self._slides: Slides | None = None  # the running slideshow
        self._phase, self._share, self._error, self._loaded_at = "off", 0.0, "", 0.0

    def status(self, look: bool = False) -> dict[str, Any]:
        """The state for the page. With *look*, also the devices on the network."""
        answer: dict[str, Any] = {}
        if look:
            try:
                answer["devices"] = self._chromecasts.find(8)
            except (Problem, OSError) as exc:
                answer["devices"], answer["problem"] = [], str(exc)
        with self._lock:
            cast, phase = self._cast, self._phase
            item = self._item and {key: self._item[key] for key in ("id", "kind", "title")}
            answer |= {"phase": phase, "device": self._device, "item": item, "share": self._share, "error": self._error}
            loaded, tv, slides = self._loaded_at, self._tv, self._slides
        if slides:
            answer["slides"] = {"paused": slides.paused, "seconds": slides.seconds, "count": slides.count}
        if phase != "on" or cast is None:
            return answer
        if cast.app_id not in (None, RECEIVER) and time.monotonic() - loaded > 10:
            self._end()  # another app took over the TV
            return answer | {"phase": "off", "device": None, "item": None}
        media = cast.media_controller.status
        playing = {"state": media.player_state, "at": media.adjusted_current_time or 0, "seconds": media.duration,
                   "volume": cast.status.volume_level if cast.status else None}
        if media.player_state == "IDLE" and media.idle_reason == "ERROR":
            answer["error"] = "The TV could not play this." if tv and tv.fetched else NOT_REACHED
        elif tv and not tv.fetched and time.monotonic() - loaded > 15:
            answer["error"] = NOT_REACHED
        return answer | {"media": playing}

    def screens(self) -> list[dict[str, Any]]:
        """Every TV and what runs on it, also when something else started it. None: the TV does not answer."""
        def look(device: dict[str, str]) -> dict[str, Any]:
            if self._device and self._device["id"] == device["id"]:
                return device | {"running": "MediaHub"}
            try:
                tv = self._chromecasts.connect(device["id"])
            except Exception:
                return device | {"running": None}
            try:
                running = "" if tv.app_id in IDLE else "A photo or video" if tv.app_id == RECEIVER else tv.app_display_name or "Another app"
                return device | {"running": running}
            finally:
                tv.disconnect(timeout=2)

        devices = self._chromecasts.find(8)
        with ThreadPoolExecutor(8) as pool:
            return list(pool.map(look, devices))

    def release(self, device_id: Any) -> None:
        """End whatever runs on a TV, also when something else started it."""
        if not isinstance(device_id, str):
            raise Problem("Choose a TV first.")
        if self._device and self._device["id"] == device_id:
            self._end(quit_app=True)
            return
        tv = self._chromecasts.connect(device_id)
        try:
            if tv.app_id not in IDLE:
                tv.quit_app(timeout=8)
        except Exception:
            raise Problem("The TV did not answer.") from None
        finally:
            tv.disconnect(timeout=2)

    def cast(self, device_id: Any, item: dict[str, Any], at: Any = None) -> None:
        """Show an item. Without a device, on the connected one."""
        start = float(at) if isinstance(at, (int, float)) and 0 < at < 1e6 and item["kind"] == "video" else None
        with self._lock:
            device_id = self._choose(device_id)
            self._slides, self._item = None, item
            turn = self._turn
        threading.Thread(target=self._show, args=(turn, device_id, item, start), daemon=True).start()

    def _choose(self, device_id: Any) -> str:
        """Begin something new on a TV. Call with the lock held."""
        if device_id is None and self._device:
            device_id = self._device["id"]
        if not isinstance(device_id, str):
            raise Problem("Choose a Chromecast first.")
        self._turn += 1
        self._phase, self._share, self._error = "preparing", 0.0, ""
        if not self._device or self._device["id"] != device_id:
            self._device = {"id": device_id, "name": next((d["name"] for d in self._chromecasts.find(0) if d["id"] == device_id), "Chromecast")}
        return device_id

    def shuffle(self, device_id: Any, slides: Slides) -> None:
        """Show photos in random order until something else is asked for."""
        if not slides.count:
            raise Problem("There are no photos here to play.")
        with self._lock:
            device_id = self._choose(device_id)
            self._slides, self._item = slides, None
        threading.Thread(target=self._play, args=(device_id, slides), daemon=True).start()

    def leave_out(self, ids: list[int]) -> None:
        """Take items out of the running random photos, also the one on the TV now."""
        with self._lock:
            if self._slides:
                self._slides.drop(ids)

    def _play(self, device_id: str, slides: Slides) -> None:
        unreadable, begun = 0, False
        while self._slides is slides:
            if not slides.count:
                self._end(quit_app=True)  # all of them were made private
                return
            try:
                item = slides.fetch(slides.draw())
                make_file(item, self._folder, lambda share: None, lambda: self._slides is slides)
                unreadable = 0
            except Exception:
                unreadable += 1  # skip it, unless everything fails, as when a disk is gone
                if unreadable >= min(20, slides.count):
                    self._fail(slides, "These photos can't be read right now. Is their disk connected?")
                continue
            if begun and (self._cast is None or self._cast.app_id != RECEIVER):
                if self._slides is slides:
                    self._end()  # taken over while this photo was read
                return
            with self._lock:
                if self._slides is not slides:
                    return
                if not slides.holds(item["id"]):
                    continue  # made private while it was read
                self._turn += 1
                turn, self._item = self._turn, item
            self._show(turn, device_id, item, None)
            if self._phase == "failed" or not self._linger(slides):
                return
            begun = True

    def _linger(self, slides: Slides) -> bool:
        """Leave the photo on the TV for its time. False ends the slideshow."""
        began, shown, seen = time.monotonic(), 0.0, False
        slides.skip = False
        while self._slides is slides:
            cast, tv = self._cast, self._tv
            if cast is None or tv is None:
                return False
            seen = seen or cast.app_id == RECEIVER
            if seen and cast.app_id != RECEIVER:
                if self._slides is slides:
                    self._end()  # the TV is used for something else now: never take it back
                return False
            if seen and tv.fetched:
                item = self._item
                if slides.skip or (item and not slides.holds(item["id"])) or (not slides.paused and shown >= slides.seconds):
                    return True
            elif time.monotonic() - began > 30:
                self._fail(slides, NOT_REACHED)
                return False
            time.sleep(0.1)
            shown += 0 if slides.paused else 0.1
        return False

    def _fail(self, slides: Slides, text: str) -> None:
        with self._lock:
            if self._slides is slides:
                self._slides, self._phase, self._error = None, "failed", text

    def _show(self, turn: int, device_id: str, item: dict[str, Any], start: float | None) -> None:
        def current() -> bool:
            return self._turn == turn

        def progress(share: float) -> None:
            if current():
                self._share = share

        try:
            with self._work:
                if not current():
                    return
                file, content_type = make_file(item, self._folder, progress, current)
                tidy(self._folder, file)
                self._connect(device_id)
                if not current():
                    return
                address = self._tv.offer(file)
                video = item["kind"] == "video"
                self._cast.media_controller.play_media(
                    address, content_type, stream_type="BUFFERED" if video else "NONE", current_time=start,
                    metadata={"metadataType": 0 if video else 4})
                with self._lock:
                    if current():
                        self._phase, self._loaded_at = "on", time.monotonic()
        except Outdated:
            pass
        except Exception as exc:
            with self._lock:
                if current():
                    self._slides, self._phase = None, "failed"
                    self._error = str(exc) if isinstance(exc, Problem) else f"Casting did not work: {exc}"

    def _connect(self, device_id: str) -> None:
        if self._cast is not None and str(self._cast.uuid) == device_id and self._cast.socket_client.is_connected:
            return
        self._disconnect()
        cast = self._chromecasts.connect(device_id)
        try:
            self._tv = TvServer(cast.cast_info.host)
        except OSError:
            cast.disconnect(timeout=0)
            raise Problem(NOT_REACHED) from None
        self._cast = cast
        if shutil.which("caffeinate"):  # the Mac must not fall asleep while the TV reads from it
            self._awake = subprocess.Popen(["caffeinate", "-i"])

    def control(self, command: Any, value: Any = None) -> None:
        if command == "stop":
            self._end(quit_app=True)
            return
        number = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        slides = self._slides
        if slides and command in ("play", "pause", "next", "pace"):
            if command == "next":
                slides.skip = True
            elif command != "pace":
                slides.paused = command == "pause"
            elif number is not None and 3 <= number <= 3600:
                slides.seconds = number
            else:
                raise Problem("That did not work.")
            return
        cast = self._cast
        if cast is None or self._phase != "on":
            raise Problem("Nothing is being cast.")
        try:
            if command == "play":
                cast.media_controller.play()
            elif command == "pause":
                cast.media_controller.pause()
            elif command == "seek" and number is not None and number >= 0:
                cast.media_controller.seek(number)
            elif command == "volume" and number is not None and 0 <= number <= 1:
                cast.set_volume(number)
            else:
                raise Problem("That did not work.")
        except Problem:
            raise
        except Exception:
            raise Problem("The TV did not answer.") from None

    def _end(self, quit_app: bool = False) -> None:
        with self._lock:
            self._turn += 1
            self._phase, self._item, self._device, self._slides, self._error = "off", None, None, None, ""
        with self._work:
            if quit_app and self._cast is not None and self._cast.app_id == RECEIVER:
                try:
                    self._cast.quit_app(timeout=5)
                except Exception:
                    pass
            self._disconnect()

    def _disconnect(self) -> None:
        cast, tv, awake = self._cast, self._tv, self._awake
        self._cast = self._tv = self._awake = None
        if tv:
            tv.close()
        if awake:
            awake.terminate()
            awake.wait()
        if cast:
            try:
                cast.disconnect(timeout=3)
            except Exception:
                pass

    def close(self) -> None:
        if self._cast is not None or self._phase != "off":
            self._end(quit_app=True)
        self._chromecasts.close()
