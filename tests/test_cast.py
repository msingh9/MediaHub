"""Casting, with a pretend Chromecast. Nothing here uses the real network."""

import os
import subprocess
import time
import types
import urllib.error
import urllib.request

import pytest
from PIL import Image

from mediahub import cast
from mediahub.people import Problem


class Media:
    def __init__(self):
        self.status = types.SimpleNamespace(player_state="PLAYING", idle_reason=None, adjusted_current_time=1.0, duration=3.0)
        self.url = None

    def play_media(self, url, content_type, **options):
        self.url, self.type, self.options = url, content_type, options
        self.body = urllib.request.urlopen(url).read()

    def pause(self):
        self.status.player_state = "PAUSED"


class Tv:
    uuid, app_id = "tv1", cast.RECEIVER

    def __init__(self):
        self.media_controller, self.left = Media(), False
        self.socket_client = types.SimpleNamespace(is_connected=True)
        self.cast_info = types.SimpleNamespace(host="127.0.0.1")
        self.status = types.SimpleNamespace(volume_level=0.5)

    def quit_app(self, timeout):
        self.left = True

    def disconnect(self, timeout):
        pass


class Tvs:
    def __init__(self):
        self.tv = Tv()

    def find(self, wait):
        return [{"id": "tv1", "name": "Living room", "model": "Chromecast"}]

    def connect(self, device_id):
        return self.tv

    def close(self):
        pass


@pytest.fixture
def caster(tmp_path, monkeypatch):
    monkeypatch.setattr(cast.shutil, "which", lambda name: None)  # no caffeinate
    made = cast.Caster(tmp_path / "data", Tvs())
    yield made
    made.close()


def photo(folder, name="a.png", size=(4000, 3000), **options):
    path = folder / name
    Image.new("RGB", size, "red").save(path, **options)
    return {"id": 1, "kind": "photo", "key": name, "title": "Red", "path": path}


def video(folder, name, *options):
    path = folder / name
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=1", "-f", "lavfi",
                    "-i", "sine=duration=1", "-c:v", "libx264", *options, str(path)], check=True)
    return {"id": 2, "kind": "video", "key": name, "title": "", "path": path}


def until_shown(caster, phase="on"):
    end = time.monotonic() + 20
    while caster.status()["phase"] == "preparing" and time.monotonic() < end:
        time.sleep(0.02)
    assert caster.status()["phase"] == phase
    return caster.status()


def answer(url, **headers):
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5).status
    except urllib.error.HTTPError as error:
        return error.code


def make(item, folder):
    return cast.make_file(item, folder / "cast", lambda share: None, lambda: True)


def test_photo_is_made_smaller_and_upright(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # turned by 90 degrees
    file, kind = make(photo(tmp_path, "a.jpg", exif=exif), tmp_path)
    assert kind == "image/jpeg"
    with Image.open(file) as image:
        assert image.size == (810, 1080)


def test_playable_mp4_is_used_as_it_is(tmp_path):
    item = video(tmp_path, "a.mp4", "-pix_fmt", "yuv420p", "-c:a", "aac")
    assert make(item, tmp_path) == (item["path"], "video/mp4")


@pytest.mark.parametrize("options", [("-pix_fmt", "yuv420p", "-c:a", "pcm_s16le"), ("-pix_fmt", "yuv444p", "-c:a", "aac")])
def test_other_videos_become_playable_and_the_original_stays(tmp_path, options):
    item = video(tmp_path, "a.mov", *options)
    before = item["path"].read_bytes()
    file, kind = make(item, tmp_path)
    made = cast.probe(file)
    assert kind == "video/mp4" and made["video_ok"] and made["audio"] and made["audio_ok"]
    assert item["path"].read_bytes() == before
    assert [f.name for f in file.parent.iterdir()] == [file.name]  # no leftovers


def test_a_newer_request_stops_converting(tmp_path):
    item = video(tmp_path, "a.mov", "-pix_fmt", "yuv444p", "-c:a", "aac")
    with pytest.raises(cast.Outdated):
        cast.make_file(item, tmp_path / "cast", lambda share: None, lambda: False)
    assert list((tmp_path / "cast").iterdir()) == []


def test_tidy_deletes_the_oldest_copies_but_keeps_the_current_one(tmp_path):
    for number, name in enumerate(["old.mp4", "middle.mp4", "new.mp4"]):
        (tmp_path / name).write_bytes(b"x" * 10)
        os.utime(tmp_path / name, (number + 1, number + 1))
    cast.tidy(tmp_path, tmp_path / "old.mp4", limit=15)
    assert sorted(f.name for f in tmp_path.iterdir()) == ["new.mp4", "old.mp4"]


def test_only_the_cast_item_is_shared_and_only_with_the_tv(tmp_path, caster):
    caster.cast("tv1", photo(tmp_path))
    until_shown(caster)
    media = caster._chromecasts.tv.media_controller
    first = media.url
    assert media.body[:2] == b"\xff\xd8"
    assert answer(first, Range="bytes=0-9") == 206
    assert answer(first.rsplit("/", 1)[0] + "/") == 404
    assert answer(first.rsplit("/", 1)[0] + "/api/people") == 404

    caster.cast(None, photo(tmp_path, "b.png"))
    until_shown(caster)
    assert media.url != first and answer(first) == 404  # the earlier address stopped working

    caster._tv._server.tv = "192.0.2.1"  # now this computer is not the TV
    assert answer(media.url) == 404


def test_stop_closes_the_door(tmp_path, caster):
    caster.cast("tv1", photo(tmp_path))
    until_shown(caster)
    tv = caster._chromecasts.tv
    caster.control("stop")
    assert tv.left and caster.status()["phase"] == "off"
    with pytest.raises(OSError):
        urllib.request.urlopen(tv.media_controller.url, timeout=2)


def test_controls(tmp_path, caster):
    with pytest.raises(Problem):
        caster.control("pause")
    with pytest.raises(Problem):
        caster.cast(None, photo(tmp_path))  # no TV chosen yet
    caster.cast("tv1", video(tmp_path, "a.mp4", "-pix_fmt", "yuv420p", "-c:a", "aac"), 0.5)
    assert until_shown(caster)["media"]["state"] == "PLAYING"
    assert caster._chromecasts.tv.media_controller.options["current_time"] == 0.5
    caster.control("pause")
    assert caster.status()["media"]["state"] == "PAUSED"
    for command, value in [("seek", None), ("seek", -1), ("volume", 2), ("dance", 1)]:
        with pytest.raises(Problem):
            caster.control(command, value)


def test_a_broken_file_is_reported(tmp_path, caster):
    path = tmp_path / "a.mov"
    path.write_bytes(b"not a video")
    caster.cast("tv1", {"id": 3, "kind": "video", "key": "3", "title": "", "path": path})
    assert until_shown(caster, "failed")["error"] == "This video can't be read."


def test_a_tv_left_running_can_be_released(caster):
    """After a restart MediaHub has forgotten the cast, but the TV still shows it."""
    tv = caster._chromecasts.tv
    assert caster.status()["phase"] == "off"
    assert [s["running"] for s in caster.screens()] == ["A photo or video"]
    caster.release("tv1")
    assert tv.left
    tv.app_id, tv.left = None, False
    assert [s["running"] for s in caster.screens()] == [""]
    caster.release("tv1")
    assert not tv.left  # nothing to end


def test_release_ends_the_current_cast(tmp_path, caster):
    caster.cast("tv1", photo(tmp_path))
    until_shown(caster)
    assert caster.screens()[0]["running"] == "MediaHub"
    caster.release("tv1")
    assert caster._chromecasts.tv.left and caster.status()["phase"] == "off" and caster._tv is None


def test_leftovers_of_a_cut_off_run_are_removed(tmp_path):
    (tmp_path / "cast").mkdir()
    (tmp_path / "cast" / "x.part").write_bytes(b"x")
    (tmp_path / "cast" / "x.mp4").write_bytes(b"x")
    cast.Caster(tmp_path, Tvs())
    assert [f.name for f in (tmp_path / "cast").iterdir()] == ["x.mp4"]


def slides(folder, count=3, seconds=0.2, broken=()):
    def fetch(number):
        if number in broken:
            raise Problem("gone")
        return photo(folder, f"{number}.png", (40, 30)) | {"id": number}
    return cast.Slides(range(1, count + 1), fetch, seconds)


def until(check, seconds=10):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.01)
    assert check()


def test_slides_repeat_only_after_all_were_shown():
    drawn = cast.Slides(range(50), None)
    assert sorted(drawn.draw() for _ in range(50)) == list(range(50)) == sorted(drawn.draw() for _ in range(50))


def test_random_photos_go_on_until_stopped(tmp_path, caster):
    seen = set()
    caster.shuffle("tv1", slides(tmp_path, broken=(2,)))
    until(lambda: seen.add((caster.status()["item"] or {}).get("id")) or {1, 3} <= seen)
    assert 2 not in seen and caster.status()["slides"]["count"] == 3
    caster.control("stop")
    assert caster.status()["phase"] == "off" and "slides" not in caster.status()


def test_pause_next_and_pace(tmp_path, caster):
    caster.shuffle("tv1", slides(tmp_path, seconds=3600))
    media = caster._chromecasts.tv.media_controller
    until(lambda: caster.status()["phase"] == "on")
    first = media.url
    caster.control("pause")
    caster.control("pace", 5)
    assert caster.status()["slides"] == {"paused": True, "seconds": 5, "count": 3}
    caster.control("next")
    until(lambda: media.url != first)
    with pytest.raises(Problem):
        caster.control("pace", 0)


def test_random_photos_never_take_the_tv_back(tmp_path, caster):
    caster.shuffle("tv1", slides(tmp_path, seconds=3600))
    tv = caster._chromecasts.tv
    until(lambda: caster.status()["phase"] == "on")
    time.sleep(0.3)
    last = tv.media_controller.url
    tv.app_id = "another app"
    until(lambda: caster.status()["phase"] == "off")
    time.sleep(0.3)
    assert tv.media_controller.url == last and not tv.left


def test_casting_one_item_ends_the_random_photos(tmp_path, caster):
    caster.shuffle("tv1", slides(tmp_path))
    until(lambda: caster.status()["phase"] == "on")
    caster.cast(None, photo(tmp_path, "one.png") | {"id": 99})
    until_shown(caster)
    time.sleep(0.6)
    assert caster.status()["item"]["id"] == 99 and "slides" not in caster.status()


def test_random_photos_report_when_nothing_can_be_read(tmp_path, caster):
    with pytest.raises(Problem):
        caster.shuffle("tv1", slides(tmp_path, count=0))
    caster.shuffle("tv1", slides(tmp_path, broken=(1, 2, 3)))
    until(lambda: caster.status()["phase"] == "failed")
    assert "disk" in caster.status()["error"]


def test_private_photos_leave_the_running_random_photos(tmp_path, caster):
    caster.shuffle("tv1", slides(tmp_path, count=2, seconds=3600))
    until(lambda: caster.status()["phase"] == "on")
    now = caster.status()["item"]["id"]
    caster.control("pause")
    caster.leave_out([now])
    until(lambda: caster.status()["item"]["id"] == 3 - now)  # the other one, at once
    caster.leave_out([3 - now])
    until(lambda: caster.status()["phase"] == "off")
