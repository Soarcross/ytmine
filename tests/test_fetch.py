import pytest

from ytmine import fetch
from ytmine.fetch import (
    EN_AUTO,
    EN_MANUAL,
    NOT_CHINESE,
    ZH_AUTO,
    ZH_MANUAL,
    FetchError,
    choose_track,
    parse_video_id,
    probe_video,
    spoken_track,
    watch_url,
)

VID = "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.youtube.com/watch?v={VID}",
        f"https://www.youtube.com/watch?list=PL123&v={VID}&t=30s",
        f"https://youtu.be/{VID}?si=abc",
        f"https://www.youtube.com/shorts/{VID}",
        f"https://www.youtube.com/embed/{VID}",
        f"https://m.youtube.com/watch?v={VID}",
        VID,
    ],
)
def test_parse_video_id(url):
    assert parse_video_id(url) == VID


def test_parse_video_id_rejects_other_urls():
    with pytest.raises(FetchError):
        parse_video_id("https://example.com/watch?v=whatever")


def test_watch_url_with_timestamp():
    assert watch_url(VID, 12.7) == f"https://www.youtube.com/watch?v={VID}&t=12s"


def track(manual, auto, kind="zh"):
    prefs = (ZH_MANUAL, ZH_AUTO) if kind == "zh" else (EN_MANUAL, EN_AUTO)
    return choose_track({k: [1] for k in manual}, {k: [1] for k in auto}, *prefs, kind)


def test_manual_chinese_beats_auto():
    assert track(["zh-Hans"], ["zh-orig"]) == ("zh-Hans", False)


def test_simplified_preferred_over_traditional_manual():
    assert track(["zh-Hant", "zh-Hans"], []) == ("zh-Hans", False)


def test_falls_back_to_any_manual_zh_variant():
    assert track(["zh-SG"], ["zh-orig"]) == ("zh-SG", False)


def test_falls_back_to_auto_captions():
    assert track(["en"], ["zh-orig", "zh-Hans", "en"]) == ("zh-orig", True)


def test_no_chinese_returns_none():
    assert track(["en", "fr"], ["en"]) is None


def test_live_chat_is_not_a_subtitle_track():
    assert choose_track({"live_chat": [1]}, {}, ZH_MANUAL, ZH_AUTO, "zh") is None


def test_english_prefers_manual_then_auto():
    assert track(["en-GB"], ["en"], "en") == ("en-GB", False)
    assert track([], ["en-orig", "en"], "en") == ("en-orig", True)


# spoken_track with only Chinese switched on: shapes taken from real yt-dlp metadata (2026-11-16).


def chinese_track(i):
    return spoken_track(i, ("zh",))[1]


def info(language=None, manual=(), auto=()):
    return {
        "language": language,
        "subtitles": {k: [1] for k in manual},
        "automatic_captions": {k: [1] for k in auto},
    }


def not_chinese(i):
    with pytest.raises(FetchError) as exc:
        chinese_track(i)
    assert exc.value.code == NOT_CHINESE
    assert exc.value.status == 422
    return exc.value


def test_chinese_video_with_manual_track():
    # gnCXffOg7T8 / -ZXVm_6b3rk: no language set, manual zh, auto zh is a translation of it
    assert chinese_track(info(manual=["zh", "en"], auto=["zh", "en", "fr"])) == ("zh", False)


def test_english_video_with_translated_chinese_auto_captions():
    # dQw4w9WgXcQ: language en, speech recognised as English, zh-Hans is a machine translation
    err = not_chinese(info("en", manual=["en", "ja"], auto=["en-orig", "en", "zh-Hans", "zh-Hant"]))
    assert "en" in err.message


def test_language_unset_but_speech_is_english():
    err = not_chinese(info(auto=["en-orig", "en", "zh-Hans"]))
    assert "machine-translated" in err.hint


def test_korean_video_even_with_manual_chinese_subtitles():
    # 9bZkp7q19f0 is language ko; a fan-made zh track does not make it Chinese content
    not_chinese(info("ko", manual=["zh-Hans", "en"], auto=["ko-orig", "zh-Hans"]))


def test_auto_chinese_translated_from_a_manual_english_track():
    not_chinese(info(manual=["en"], auto=["zh-Hans", "en"]))


def test_no_tracks_at_all():
    # kJQP7kiw5Fk: nothing to read
    err = not_chinese(info())
    assert "machine-translated" not in err.hint


def test_chinese_speech_recognition_is_accepted():
    assert chinese_track(info(auto=["zh-orig", "zh-Hans", "en"])) == ("zh-orig", True)
    assert chinese_track(info("zh-CN", auto=["zh-Hans-orig", "zh-Hans"])).is_auto


def test_auto_chinese_with_nothing_to_translate_from_is_accepted():
    assert chinese_track(info(auto=["zh-Hans"])) == ("zh-Hans", True)


def test_chinese_language_codes():
    for language in ("zh", "zh-Hans", "zh-TW", "cmn", "yue-HK"):
        assert chinese_track(info(language, manual=["zh-TW"])) == ("zh-TW", False)


def test_probe_video(monkeypatch):
    monkeypatch.setattr(fetch, "video_info", lambda v: info("en", auto=["en-orig", "zh-Hans"]))
    assert probe_video(f"https://youtu.be/{VID}") is None
    monkeypatch.setattr(fetch, "video_info", lambda v: info(manual=["zh-Hans"]))
    assert probe_video(VID) == "zh"


def test_video_info_is_cached(monkeypatch):
    import yt_dlp

    calls = []

    class FakeYDL:
        def __init__(self, options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download):
            calls.append(url)
            return {"id": VID}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(fetch, "_info_cache", {})
    assert fetch.video_info(VID) == {"id": VID}
    assert fetch.video_info(VID) == {"id": VID}
    assert len(calls) == 1


def test_probe_video_passes_other_errors_on(monkeypatch):
    def broken(video_id):
        raise FetchError("yt-dlp could not fetch this video: boom")

    monkeypatch.setattr(fetch, "video_info", broken)
    with pytest.raises(FetchError):
        probe_video(VID)


# spoken_track with Japanese switched on.

ZH, JA, BOTH = ("zh",), ("ja",), ("zh", "ja")


def test_manual_japanese_track():
    assert spoken_track(info(manual=["ja", "en"], auto=["ja", "en", "zh-Hans"]), JA) == (
        "ja",
        ("ja", False),
    )


def test_manual_ja_jp_is_a_japanese_track():
    assert spoken_track(info(manual=["ja-JP"]), JA)[1] == ("ja-JP", False)


def test_japanese_auto_captions_from_speech_recognition():
    got = spoken_track(info(auto=["ja-orig", "ja", "en", "zh-Hans"]), JA)
    assert got == ("ja", ("ja-orig", True))


def test_machine_translated_japanese_on_an_english_video_is_refused():
    # speech is English; ja is a translation of it
    with pytest.raises(FetchError) as exc:
        spoken_track(info(auto=["en-orig", "en", "ja"]), JA)
    assert exc.value.code == NOT_CHINESE and exc.value.status == 422
    assert "machine-translated" in exc.value.hint
    with pytest.raises(FetchError):
        spoken_track(info(manual=["en"], auto=["ja", "en"]), JA)


def test_declared_language_decides_between_both():
    assert spoken_track(info("ja", manual=["ja", "zh-Hans"]), BOTH)[0] == "ja"
    assert spoken_track(info("zh-TW", manual=["ja", "zh-TW"]), BOTH)[0] == "zh"


def test_only_zh_refuses_a_japanese_video_and_the_other_way_round():
    ja_video = info("ja", manual=["ja"], auto=["ja-orig", "ja"])
    zh_video = info("zh-Hans", manual=["zh-Hans"])
    for video, only in ((ja_video, ZH), (zh_video, JA)):
        with pytest.raises(FetchError) as exc:
            spoken_track(video, only)
        assert exc.value.code == NOT_CHINESE and exc.value.status == 422
    assert spoken_track(ja_video, JA)[0] == "ja" and spoken_track(zh_video, ZH)[0] == "zh"


def test_declared_language_names_what_is_enabled():
    with pytest.raises(FetchError) as exc:
        spoken_track(info("en", manual=["en"]), BOTH)
    assert "Chinese or Japanese" in exc.value.message


def test_both_manual_tracks_without_a_language_are_decided_by_the_recognised_speech():
    both = {"manual": ["zh-Hans", "ja"]}
    assert spoken_track(info(auto=["ja-orig", "ja"], **both), BOTH)[0] == "ja"
    assert spoken_track(info(auto=["zh-orig", "zh-Hans"], **both), BOTH)[0] == "zh"


def test_both_manual_tracks_without_speech_data_are_decided_by_kana_in_the_title():
    def titled(title):
        return {**info(manual=["zh-Hans", "ja"]), "title": title}

    assert spoken_track(titled("今日のごはん"), BOTH)[0] == "ja"
    assert spoken_track(titled("今天的饭"), BOTH)[0] == "zh"
    assert spoken_track(titled("カレーを作る"), BOTH)[0] == "ja"
    assert spoken_track({**info(manual=["zh-Hans", "ja"]), "title": None}, BOTH)[0] == "zh"


def test_a_manual_track_in_the_likelier_language_beats_auto_in_the_other():
    got = spoken_track(info(manual=["ja"], auto=["zh-orig", "zh-Hans"]), BOTH)
    assert got[0] == "ja"


def test_probe_video_reports_the_language(monkeypatch):
    monkeypatch.setattr(fetch, "video_info", lambda v: info(manual=["ja"]))
    assert probe_video(VID, JA) == "ja"
    assert probe_video(VID, BOTH) == "ja"
    assert probe_video(VID, ZH) is None


def test_no_languages_cannot_match():
    with pytest.raises(FetchError):
        spoken_track(info(manual=["ja"]), ())


# Titles that give the language away when the video does not declare one.


def titled(title, manual=(), auto=()):
    return {**info(manual=manual, auto=auto), "title": title}


def refused(video, languages):
    with pytest.raises(FetchError) as exc:
        spoken_track(video, languages)
    assert exc.value.code == NOT_CHINESE and exc.value.status == 422


def test_title_naming_japanese_rules_out_chinese():
    video = titled("Comprehensible Japanese - Let's learn", manual=["ja", "zh-Hans"])
    refused(video, ZH)
    assert spoken_track(video, JA)[0] == "ja"
    assert spoken_track(video, BOTH)[0] == "ja"


def test_kana_title_with_only_chinese_subtitles_is_not_chinese():
    video = titled("東京Vlog お店の会話", manual=["zh-Hant", "en"])
    for languages in (ZH, JA, BOTH):
        refused(video, languages)


def test_title_naming_chinese_rules_out_japanese():
    video = titled("日常生活中文对话", manual=["zh-Hans", "ja"])
    refused(video, JA)
    assert spoken_track(video, BOTH)[0] == "zh"
    assert spoken_track(video, ZH)[0] == "zh"


def test_title_naming_neither_or_both_keeps_the_order_of_languages():
    both_tracks = ["zh-Hans", "ja"]
    assert spoken_track(titled("Vlog 12", manual=both_tracks), BOTH)[0] == "zh"
    assert spoken_track(titled("Vlog 12", manual=both_tracks), ("ja", "zh"))[0] == "ja"
    mixed = titled("Japanese and Chinese for beginners", manual=both_tracks)
    assert spoken_track(mixed, BOTH)[0] == "zh"
    assert spoken_track(mixed, ("ja", "zh"))[0] == "ja"


def test_recognised_speech_comes_first_and_beats_the_title():
    video = titled("Vlog 12", manual=["zh-Hans", "ja"], auto=["ja-orig", "ja"])
    assert spoken_track(video, BOTH)[0] == "ja"
    # speech names a language, so the title is not consulted
    video = titled("Comprehensible Japanese", manual=["zh-Hans", "ja"], auto=["zh-orig"])
    assert spoken_track(video, BOTH)[0] == "zh"


def test_a_random_403_is_tried_again(monkeypatch, tmp_path):
    import yt_dlp
    from yt_dlp.utils import DownloadError

    calls = []

    class FakeYDL:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download):
            calls.append(url)
            if len(calls) < 3:
                raise DownloadError("HTTP Error 403: Forbidden")
            (tmp_path / "abcdefghijk" / "audio.m4a").write_bytes(b"x")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(fetch.time, "sleep", lambda seconds: None)
    assert fetch.download_audio("abcdefghijk", tmp_path).name == "audio.m4a"
    assert len(calls) == 3


def test_a_refused_english_track_does_not_stop_the_video(monkeypatch, tmp_path):
    import yt_dlp
    from yt_dlp.utils import DownloadError

    info = {
        "language": "ja",
        "title": "T",
        "automatic_captions": {"ja-orig": [{}], "ja": [{}], "en": [{}]},
    }
    saved = []

    class FakeYDL:
        def __init__(self, options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download):
            for name in saved:
                (tmp_path / "abcdefghijk" / name).write_text("WEBVTT\n", encoding="utf-8")
            raise DownloadError("Unable to download video subtitles for 'en': HTTP Error 429")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(fetch, "video_info", lambda video_id: info)
    with pytest.raises(FetchError):  # nothing arrived at all
        fetch.fetch_video("abcdefghijk", tmp_path, ("ja",))
    saved.append("abcdefghijk.ja-orig.vtt")
    data = fetch.fetch_video("abcdefghijk", tmp_path, ("ja",))
    assert (data.lang, data.en_vtt, data.en_source) == ("ja", None, None)
