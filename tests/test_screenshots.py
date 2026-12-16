# ruff: noqa: E501, F811 - fixtures are imported from other test modules
"""Screenshots: the frame grabber with a real ffmpeg, and the app adding them in the background."""

import subprocess
import time

import pytest

from test_app_notes_v2 import ZH
from ytmine.app import Services, create_app
from ytmine.clips import frame_time, grab_frame
from ytmine.config import Settings
from ytmine.deps import find_ffmpeg
from ytmine.fetch import VideoData

FFMPEG = find_ffmpeg()


def test_frame_time_is_a_second_in_or_halfway():
    assert frame_time(10.0, 15.0) == 11.0
    assert frame_time(10.0, 11.0) == 10.5


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")
def test_grab_frame_saves_a_small_cropped_image(tmp_path):
    source = tmp_path / "video.mp4"
    subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "testsrc=size=1280x720:rate=10:duration=2", "-pix_fmt", "yuv420p", str(source)],
        check=True,
    )  # fmt: skip
    out = grab_frame(FFMPEG, source, tmp_path / "shot.webp", 1.0, crop=True)
    assert out.suffix in (".webp", ".jpg") and out.stat().st_size > 0
    probe = subprocess.run(
        [FFMPEG, "-hide_banner", "-i", str(out)], capture_output=True, text=True
    ).stderr
    assert "640x" in probe  # scaled down to 640 wide, cropped height


def make_client(tmp_path, screenshots, calls):
    audio = tmp_path / "audio.webm"
    audio.write_bytes(b"x")
    video = tmp_path / "video.mp4"
    video.write_bytes(b"v")
    settings = Settings(data_dir=tmp_path / "data", cache_dir=tmp_path / "cache")
    settings.screenshots = screenshots

    def fake_video(vid, cache):
        calls.append("video")
        return video

    def fake_grab(ffmpeg, source, dest, at, crop=True):
        calls.append(("grab", round(at, 2), crop))
        dest.write_bytes(b"img")
        return dest

    services = Services(
        fetch_video=lambda url, cache, languages: VideoData("abcdefghijk", "T", 60.0, ZH, "manual"),
        download_audio=lambda vid, cache: audio,
        cut_clip=lambda ffmpeg, source, dest, start, length: dest.write_bytes(b"mp3"),
        find_ffmpeg=lambda: "ffmpeg",
        download_video=fake_video,
        grab_frame=fake_grab,
    )
    client = create_app(settings, services).test_client()
    client.post("/api/load", json={"url": "https://youtu.be/abcdefghijk"})
    return client, settings


def wait_for_image(client, card_id):
    for _ in range(100):
        card = next(c for c in client.get("/api/cards?scope=all").get_json()["cards"])
        if card.get("image_file"):
            return card
        time.sleep(0.05)
    return card


def test_a_mined_card_gets_a_screenshot_when_they_are_on(tmp_path):
    calls = []
    client, settings = make_client(tmp_path, True, calls)
    card = client.post("/api/mine", json={"line_index": 0}).get_json()
    card = wait_for_image(client, card["id"])
    assert card["image_file"] == f"ytmine_{card['id']}.webp"
    assert ("grab", 3.0, True) in calls  # a second into the line at 2.0 s, cropped
    assert client.get(card["image_url"]).data == b"img"
    client.delete(f"/api/cards/{card['id']}")
    assert not (settings.media_dir / card["image_file"]).exists()


def test_no_video_is_downloaded_when_screenshots_are_off(tmp_path):
    calls = []
    client, _ = make_client(tmp_path, False, calls)
    client.post("/api/mine", json={"line_index": 0})
    time.sleep(0.2)
    assert calls == []


def test_screenshot_settings_round_trip(tmp_path):
    client, settings = make_client(tmp_path, False, [])
    r = client.put("/api/settings", json={"screenshots": True, "screenshot_crop": False})
    assert r.status_code == 200 and settings.screenshots and not settings.screenshot_crop
    assert client.put("/api/settings", json={"screenshots": "yes"}).status_code == 400
