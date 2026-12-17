"""Speech recognition with a fake engine: faster_whisper is never imported here."""

import threading
import time

import pytest

from ytmine import fetch, updater
from ytmine import whisper as wh
from ytmine.app import Services, create_app
from ytmine.config import Settings
from ytmine.fetch import FetchError, VideoData

OWN_PAGE = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors"}
VID = "abcdefghijk"


class FakeBackend:
    def __init__(self, segments=None, available=True, device="cpu", detected="zh", gate=None):
        self._available, self._device, self.detected = available, device, detected
        self.segments = (
            segments
            if segments is not None
            else [
                (0.0, 2.0, "我喜欢学习中文。"),
                (2.5, 4.0, "今天天气很好。"),
                (4.5, 6.0, "我们一起去吧。"),
            ]
        )
        self.gate = gate
        self.loads = []
        self.transcribed = []

    def available(self):
        return self._available

    def device(self):
        return self._device

    def load(self, setting, root, report, force_cpu=False):
        self.loads.append((setting, force_cpu))
        report("downloading_model")
        dev = "cpu" if force_cpu else self._device
        return dev, wh.resolve_model(setting, dev)

    def load_audio(self, path):
        return "samples"

    def detect(self, audio, languages):
        return self.detected if self.detected in languages else None

    def transcribe(self, audio, language, device):
        self.transcribed.append((language, device))

        def gen():
            for start, end, text in self.segments:
                if self.gate:
                    self.gate.wait(5)
                yield wh.Segment(start, end, text)

        return gen(), 60.0


def fake_fetch(needs=True, known=True, lang="zh"):
    calls = []

    def fetch_video(url, cache_dir, languages, whisper=False, replace_auto=False):
        calls.append((whisper, replace_auto))
        if not whisper:
            err = FetchError("no captions", "hint", status=422, code="not_chinese")
            err.captionless = True
            raise err
        return VideoData(
            VID, "T", 60.0, "", "Whisper", lang=lang, needs_transcript=needs, language_known=known
        )

    fetch_video.calls = calls
    return fetch_video


def make_client(tmp_path, backend=None, fetcher=None, **settings_kw):
    tmp_path.mkdir(parents=True, exist_ok=True)
    audio = tmp_path / "audio.m4a"
    audio.write_bytes(b"x")
    settings = Settings(
        data_dir=tmp_path / "data",
        cache_dir=tmp_path / "cache",
        languages=["zh", "ja"],
        token_file=tmp_path / "token",
        config_file=tmp_path / "config.json",
        **settings_kw,
    )
    backend = backend or FakeBackend()
    services = Services(
        fetch_video=fetcher or fake_fetch(),
        download_audio=lambda vid, cache: audio,
        find_ffmpeg=lambda: None,
        whisper=wh.Whisper(backend),
    )
    app = create_app(settings, services)
    return app.test_client(), settings, services, backend


def wait_done(client, video_id=VID, state="done", timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(f"/api/transcript?video_id={video_id}").get_json()
        if body["state"] in (state, "error"):
            return body
        time.sleep(0.02)
    raise AssertionError(body)


def load(client):
    return client.post("/api/load", json={"url": "https://youtu.be/" + VID})


def test_load_returns_transcribing(tmp_path):
    gate = threading.Event()
    client, *_ = make_client(tmp_path, FakeBackend(gate=gate))
    body = load(client).get_json()
    gate.set()
    assert body["lines"] == [] and body["zh_source"] == "Whisper" and body["transcribing"] is True


def test_transcript_polling_in_order_with_from(tmp_path):
    client, *_ = make_client(tmp_path)
    load(client)
    body = wait_done(client)
    assert [ln["index"] for ln in body["lines"]] == [0, 1, 2]
    assert body["lines"][0]["text"] == "我喜欢学习中文。"
    assert body["lines"][0]["tokens"]
    assert body["duration"] == 60.0 and body["error"] is None
    tail = client.get(f"/api/transcript?video_id={VID}&from=2").get_json()
    assert [ln["index"] for ln in tail["lines"]] == [2]


def test_progressive_lines_and_states(tmp_path):
    gate = threading.Event()
    client, *_ = make_client(tmp_path, FakeBackend(gate=gate))
    load(client)
    body = client.get(f"/api/transcript?video_id={VID}").get_json()
    assert body["state"] in ("waiting_audio", "loading_model", "downloading_model", "running")
    gate.set()
    assert wait_done(client)["state"] == "done"


def test_mine_a_transcribed_line_and_fix_caption(tmp_path):
    client, settings, services, _ = make_client(tmp_path)
    video = None
    load(client)
    wait_done(client)
    services.cut_clip = lambda *a, **k: None
    response = client.patch("/api/lines/1", json={"video_id": VID, "text": "今天天气不错。"})
    assert response.status_code == 200
    body = client.get(f"/api/transcript?video_id={VID}&from=1").get_json()
    assert body["lines"][0]["text"] == "今天天气不错。" and body["lines"][0]["edited"]
    # the span check in /api/mine sees the grown list
    r = client.post("/api/mine", json={"video_id": VID, "line_index": 9})
    assert r.status_code == 400 and video is None


def test_cached_transcript_is_reused(tmp_path):
    client, settings, services, backend = make_client(tmp_path)
    load(client)
    wait_done(client)
    assert (settings.cache_dir / VID / "whisper-small.json").is_file()
    client2, _, _, backend2 = make_client(tmp_path)  # fresh process, same cache
    body = load(client2).get_json()
    assert body["transcribing"] is False and body["zh_source"] == "Whisper (saved)"
    assert [ln["text"] for ln in body["lines"]][0] == "我喜欢学习中文。"
    assert backend2.loads == []


def test_reload_while_running_shares_the_job(tmp_path):
    gate = threading.Event()
    client, _, _, backend = make_client(tmp_path, FakeBackend(gate=gate))
    load(client)
    time.sleep(0.2)
    assert load(client).get_json()["transcribing"] is True
    gate.set()
    wait_done(client)
    assert len(backend.transcribed) == 1


def test_off_or_missing_keeps_not_chinese(tmp_path):
    fetcher = fake_fetch()
    client, settings, *_ = make_client(tmp_path, FakeBackend(available=False), fetcher)
    r = load(client)
    assert r.status_code == 422 and r.get_json()["code"] == "not_chinese"
    assert "Whisper" in r.get_json()["hint"]  # recommends it
    assert fetcher.calls == [(False, False)] or fetcher.calls == []
    client, settings, *_ = make_client(tmp_path / "b", FakeBackend(), fake_fetch())
    client.put("/api/settings", json={"whisper": {"enabled": False}})
    r = load(client)
    assert r.status_code == 422 and r.get_json()["code"] == "not_chinese"


def test_unknown_language_detected_or_rejected(tmp_path):
    client, *_ = make_client(tmp_path, FakeBackend(detected="ja"), fake_fetch(known=False))
    load(client)
    body = wait_done(client)
    assert body["state"] == "done" and body["lang"] == "ja"
    client, *_ = make_client(tmp_path / "x", FakeBackend(detected="en"), fake_fetch(known=False))
    load(client)
    body = wait_done(client)
    assert body["state"] == "error" and body["code"] == "not_chinese"


def test_cuda_failure_falls_back_to_cpu(tmp_path):
    class Flaky(FakeBackend):
        def transcribe(self, audio, language, device):
            if device == "cuda":

                def boom():
                    raise RuntimeError("cublas64_12.dll not found")
                    yield

                return boom(), 60.0
            return super().transcribe(audio, language, device)

    client, _, _, backend = make_client(tmp_path, Flaky(device="cuda"))
    load(client)
    body = wait_done(client)
    assert body["state"] == "done" and body["device"] == "cpu" and len(body["lines"]) == 3
    assert backend.loads[-1][1] is True


def test_settings_round_trip_and_validation(tmp_path):
    client, *_ = make_client(tmp_path)
    got = client.get("/api/settings").get_json()["whisper"]
    assert got["enabled"] is True and got["model"] == "auto" and got["replace_auto"] is False
    assert got["installed"] is True and got["device"] == "cpu"
    assert got["models"] == ["auto", "small", "medium", "large-v3-turbo"]
    ok = client.put(
        "/api/settings",
        json={"whisper": {"model": "medium", "enabled": False, "replace_auto": True}},
    )
    assert ok.status_code == 200 and ok.get_json()["whisper"]["model"] == "medium"
    assert client.put("/api/settings", json={"whisper": {"model": "huge"}}).status_code == 400
    assert client.put("/api/settings", json={"whisper": {"enabled": "yes"}}).status_code == 400
    assert client.put("/api/settings", json={"whisper": {"replace_auto": 1}}).status_code == 400
    assert client.put("/api/settings", json={"whisper": 3}).status_code == 400
    settings2 = Settings(data_dir=tmp_path / "d", cache_dir=tmp_path / "c")
    settings2._apply_config_file(tmp_path / "config.json")
    assert settings2.whisper == {"enabled": False, "model": "medium", "replace_auto": True}


def test_replace_auto_passes_flag(tmp_path):
    fetcher = fake_fetch()
    client, *_ = make_client(tmp_path, fetcher=fetcher)
    client.put("/api/settings", json={"whisper": {"replace_auto": True}})
    load(client)
    assert fetcher.calls[-1] == (True, True)


def test_install_route(tmp_path, monkeypatch):
    client, *_ = make_client(tmp_path)
    ran = []
    monkeypatch.setattr(updater, "_run", lambda command, timeout=0: ran.append(command) or _Proc(0))
    assert client.post("/api/whisper/install").status_code == 403
    r = client.post("/api/whisper/install", headers=OWN_PAGE)
    assert r.status_code == 200 and r.get_json()["restart"] is True and r.get_json()["ok"]
    assert "faster-whisper>=1.1" in ran[0] and "-m" in ran[0]
    monkeypatch.setattr(updater, "busy", lambda: True)
    assert client.post("/api/whisper/install", headers=OWN_PAGE).status_code == 409


def test_install_failure_message(monkeypatch):
    monkeypatch.setattr(updater, "_run", lambda command, timeout=0: _Proc(1, "", "boom"))
    result = updater.install_whisper()
    assert not result.ok and "boom" in result.message


def test_windows_gpu_adds_cuda_libraries(monkeypatch):
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(updater.shutil, "which", lambda name: "nvidia-smi")
    assert "nvidia-cudnn-cu12==9.*" in updater.whisper_packages()
    monkeypatch.setattr(updater.shutil, "which", lambda name: None)
    assert updater.whisper_packages() == ["faster-whisper>=1.1", "av<17"]


class _Proc:
    def __init__(self, code, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


# -- fetch ---------------------------------------------------------------------------------


def test_whisper_language_hints():
    langs = ("zh", "ja")
    assert fetch.whisper_language({"language": "ja"}, langs) == ("ja", True)
    assert fetch.whisper_language({"language": "en"}, langs) is None
    assert fetch.whisper_language({"automatic_captions": {"en-orig": [{}]}}, langs) is None
    assert fetch.whisper_language({"title": "日本語のレッスン"}, langs) == ("ja", True)
    assert fetch.whisper_language({"title": "hello"}, langs) == ("zh", False)


def _patch_info(monkeypatch, info):
    monkeypatch.setattr(fetch, "video_info", lambda video_id: info)


def test_fetch_video_returns_needs_transcript(tmp_path, monkeypatch):
    _patch_info(monkeypatch, {"title": "T", "language": "zh", "duration": 30})
    with pytest.raises(FetchError) as err:
        fetch.fetch_video(VID, tmp_path, ("zh",))
    assert err.value.code == "not_chinese" and err.value.captionless
    data = fetch.fetch_video(VID, tmp_path, ("zh",), whisper=True)
    assert (data.needs_transcript, data.target_vtt, data.target_source) == (True, "", "Whisper")
    _patch_info(monkeypatch, {"title": "T", "language": "en"})
    with pytest.raises(FetchError):  # a language the user does not mine stays an error
        fetch.fetch_video(VID, tmp_path, ("zh",), whisper=True)


def test_replace_auto_only_for_auto_captions(tmp_path, monkeypatch):
    auto = {"title": "T", "language": "zh", "automatic_captions": {"zh-orig": [{}]}}
    _patch_info(monkeypatch, auto)
    data = fetch.fetch_video(VID, tmp_path, ("zh",), whisper=True, replace_auto=True)
    assert data.needs_transcript
    manual = {"title": "T", "language": "zh", "subtitles": {"zh-Hans": [{}]}}
    _patch_info(monkeypatch, manual)

    class Stop(Exception):
        pass

    import yt_dlp

    class FakeYDL:
        def __init__(self, options):
            raise Stop

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    with pytest.raises(Stop):  # manual subtitles go on to the normal download
        fetch.fetch_video(VID, tmp_path, ("zh",), whisper=True, replace_auto=True)


def test_probe_with_whisper(monkeypatch):
    _patch_info(monkeypatch, {"title": "T", "language": "ja"})
    assert fetch.probe_video(VID, ("zh", "ja")) is None
    assert fetch.probe_video(VID, ("zh", "ja"), whisper=True) == "ja"
    _patch_info(monkeypatch, {"title": "hello"})
    assert fetch.probe_video(VID, ("zh", "ja"), whisper=True) == ""
    _patch_info(monkeypatch, {"title": "T", "language": "en"})
    assert fetch.probe_video(VID, ("zh", "ja"), whisper=True) is None


def test_probe_route(tmp_path):
    seen = []

    def probe(url, languages, whisper=False):
        seen.append(whisper)
        return "" if whisper else None

    audio = tmp_path / "a.m4a"
    settings = Settings(
        data_dir=tmp_path / "d", cache_dir=tmp_path / "c", token_file=tmp_path / "t"
    )
    app = create_app(settings, Services(probe_video=probe, whisper=wh.Whisper(FakeBackend())))
    client = app.test_client()
    body = client.post("/api/probe", json={"url": VID}).get_json()
    assert body == {"chinese": True, "language": None}
    client.put("/api/settings", json={"whisper": {"enabled": False}})
    assert client.post("/api/probe", json={"url": VID}).get_json()["chinese"] is False
    assert seen == [True, False] and audio


# -- cleaning ------------------------------------------------------------------------------


def clean(rows):
    cleaner, out = wh.Cleaner(), []
    for start, end, text in rows:
        out += cleaner.feed(start, end, text)
    cleaner.finish()
    return [ln.text for ln in out]


def test_cleaner_drops_junk():
    assert clean(
        [
            (0, 1, "  你好。 "),
            (1, 2, ""),
            (2, 3, "字幕由Amara.org社区提供"),
            (3, 4, "你好。"),
            (4, 5, "请不吝点赞 订阅 转发 打赏支持明镜与点点栏目"),
            (5, 6, "再见。"),
        ]
    ) == ["你好。", "再见。"]


def test_sign_off_kept_in_the_middle_dropped_at_the_end():
    assert clean(
        [(0, 1, "こんにちは。"), (1, 2, "ありがとうございました。"), (2, 3, "では次。")]
    ) == ["こんにちは。", "ありがとうございました。", "では次。"]
    assert clean([(0, 1, "こんにちは。"), (1, 2, "ご視聴ありがとうございました")]) == [
        "こんにちは。"
    ]


def test_model_choice():
    assert wh.resolve_model("auto", "cuda") == "large-v3-turbo"
    assert wh.resolve_model("auto", "cpu") == "small"
    assert wh.resolve_model("medium", "cuda") == "medium"


def test_split_words_at_sentence_ends_and_pauses():
    class W:
        def __init__(self, word, start, end):
            self.word, self.start, self.end = word, start, end

    words = [
        W("我喜欢", 0.0, 1.0),
        W("学习。", 1.0, 2.0),
        W("今天", 2.1, 3.0),
        W("天气好", 3.0, 4.0),
        W("再见", 9.0, 10.0),
        W("了。", 10.0, 10.5),
    ]
    assert wh.split_words(words) == [
        (0.0, 2.0, "我喜欢学习。"),
        (2.1, 4.0, "今天天气好"),
        (9.0, 10.5, "再见了。"),
    ]
