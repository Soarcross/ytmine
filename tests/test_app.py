"""End-to-end tests of the Flask API with the network and ffmpeg faked out."""

import re
from pathlib import Path

import pytest

from ytmine.app import Services, create_app
from ytmine.config import Settings
from ytmine.fetch import FetchError, VideoData

ZH = """WEBVTT

00:00:02.000 --> 00:00:04.000
我喜欢学习中文。

00:00:05.000 --> 00:00:07.000
今天天气很好。
"""
EN = """WEBVTT

00:00:02.000 --> 00:00:04.000
I like studying Chinese.
"""


def fake_fetch(url, cache_dir, languages):
    if "bad" in url:
        raise FetchError("yt-dlp could not fetch this video: boom", "pip install -U yt-dlp")
    video_id = url.rsplit("/", 1)[-1]  # youtu.be/<id>
    zh = (
        ZH.replace("今天天气很好", "今天天气很好" + video_id[-1])
        if video_id != "abcdefghijk"
        else ZH
    )
    return VideoData(video_id, "Test video", 60.0, zh, "manual (zh-Hans)", EN, "manual (en)")


def fake_probe(url, languages):
    if "bad" in url:
        raise FetchError("yt-dlp could not fetch this video: boom")
    return None if "english" in url else "zh"


cut_calls = []


def fake_cut(ffmpeg, source, dest, start, length):
    dest.write_bytes(b"fake mp3")
    cut_calls.append((start, length))


@pytest.fixture
def client(tmp_path):
    cut_calls.clear()
    audio = tmp_path / "audio.webm"
    audio.write_bytes(b"x")
    settings = Settings(
        data_dir=tmp_path / "data",
        cache_dir=tmp_path / "cache",
        ankiconnect_url="http://127.0.0.1:1",  # nothing listens here
        card_types={
            "listening": True,
            "reading": True,
            "vocab_recognition": True,
            "vocab_production": False,
            "cloze": False,
        },  # the pre-cloze defaults
    )
    services = Services(
        fetch_video=fake_fetch,
        probe_video=fake_probe,
        download_audio=lambda vid, cache: audio,
        cut_clip=fake_cut,
        find_ffmpeg=lambda: "ffmpeg",
    )
    return create_app(settings, services).test_client()


def load(client):
    return client.post("/api/load", json={"url": "https://youtu.be/abcdefghijk"}).get_json()


def test_load_returns_lines_with_tokens_and_english(client):
    data = load(client)
    assert data["title"] == "Test video"
    assert [line["text"] for line in data["lines"]] == ["我喜欢学习中文。", "今天天气很好。"]
    assert data["lines"][0]["english"] == "I like studying Chinese."
    assert "".join(t[0] for t in data["lines"][0]["tokens"]) == "我喜欢学习中文。"


def test_load_error_is_reported_with_hint(client):
    response = client.post("/api/load", json={"url": "bad"})
    assert response.status_code == 502
    assert "pip install -U yt-dlp" in response.get_json()["hint"]


def test_mine_creates_card_with_clip_and_pinyin(client):
    load(client)
    response = client.post("/api/mine", json={"line_index": 0})
    assert response.status_code == 201
    card = response.get_json()
    assert card["sentence"] == "我喜欢学习中文。"
    assert card["pinyin"].startswith("wǒ xǐ huān")
    assert card["english"] == "I like studying Chinese."
    # The next line starts at 5.0 s, so the clip runs into the gap up to 4.95 s.
    assert cut_calls[0] == pytest.approx((1.7, 3.25))
    assert client.get(card["audio_url"]).data == b"fake mp3"


def test_mining_the_same_sentence_twice_is_rejected(client):
    load(client)
    client.post("/api/mine", json={"line_index": 0})
    again = client.post("/api/mine", json={"line_index": 0})
    assert again.status_code == 409 and again.get_json()["duplicate"] is True


def test_cloze_target_is_validated_and_stored(client):
    data = load(client)
    tokens = data["lines"][0]["tokens"]
    ti = next(i for i, t in enumerate(tokens) if t[0] == "学习")
    card = client.post(
        "/api/mine", json={"line_index": 0, "target_index": ti, "target_text": "学习"}
    ).get_json()
    assert card["target"] == "学习"
    assert card["parts"] == {"before": "我喜欢", "target": "学习", "after": "中文。"}


def test_wrong_target_is_rejected(client):
    load(client)
    response = client.post(
        "/api/mine", json={"line_index": 0, "target_index": 0, "target_text": "不是"}
    )
    assert response.status_code == 400


def test_edit_and_delete_card(client):
    load(client)
    card = client.post("/api/mine", json={"line_index": 0}).get_json()
    edited = client.patch(
        f"/api/cards/{card['id']}", json={"english": "I enjoy Chinese.", "target": "中文"}
    ).get_json()
    assert edited["english"] == "I enjoy Chinese."
    assert edited["parts"]["before"] == "我喜欢学习"
    assert client.delete(f"/api/cards/{card['id']}").status_code == 200
    assert client.get("/api/cards").get_json()["cards"] == []
    # Deleting frees the sentence for mining again.
    assert client.post("/api/mine", json={"line_index": 0}).status_code == 201


def test_export_apkg_downloads_a_zip(client):
    load(client)
    client.post("/api/mine", json={"line_index": 0})
    response = client.get("/api/export.apkg")
    assert response.status_code == 200
    assert response.data[:2] == b"PK"


def test_export_with_no_cards_explains_itself(client):
    assert client.get("/api/export.apkg").status_code == 400


def test_send_to_anki_when_anki_is_closed(client):
    load(client)
    client.post("/api/mine", json={"line_index": 0})
    response = client.post("/api/anki/send", json={})
    assert response.status_code == 502
    assert "Open Anki" in response.get_json()["error"]


def test_requests_from_other_hosts_are_refused(client):
    response = client.get("/api/info", headers={"Host": "evil.example"})
    assert response.status_code == 403


def test_cross_site_posts_are_refused(client):
    response = client.post(
        "/api/load", json={"url": "x"}, headers={"Origin": "https://evil.example"}
    )
    assert response.status_code == 403


def test_index_page_is_served(client):
    response = client.get("/")
    assert response.status_code == 200 and b"ytmine" in response.data
    response.close()


def test_mine_a_span_of_lines_as_one_card(client):
    load(client)
    response = client.post(
        "/api/mine",
        json={
            "line_index": 0,
            "line_end": 1,
            "target_line": 1,
            "target_index": 1,
            "target_text": "很",
        },
    )
    assert response.status_code == 201
    card = response.get_json()
    assert card["sentence"] == "我喜欢学习中文。今天天气很好。"
    assert card["id"] == "abcdefghijk_2000_7000"  # differs from the single-line card's id
    assert card["parts"] == {"before": "我喜欢学习中文。今天天气", "target": "很", "after": "好。"}
    assert cut_calls[0] == pytest.approx((1.7, 6.5))  # 1.2 s into the gap after 7.0 s
    # The single first line is a different sentence, so it can still be mined.
    assert client.post("/api/mine", json={"line_index": 0}).status_code == 201


def test_span_target_must_be_inside_the_span(client):
    load(client)
    response = client.post(
        "/api/mine",
        json={
            "line_index": 0,
            "line_end": 0,
            "target_line": 1,
            "target_index": 1,
            "target_text": "天气",
        },
    )
    assert response.status_code == 400


def test_bad_span_is_rejected(client):
    load(client)
    assert client.post("/api/mine", json={"line_index": 1, "line_end": 0}).status_code == 400
    assert client.post("/api/mine", json={"line_index": 0, "line_end": 5}).status_code == 400


def test_full_audio_is_served_for_the_fallback_player(client):
    assert client.get("/api/audio").status_code == 404  # no video yet
    load(client)
    client.post("/api/mine", json={"line_index": 0})  # waits for the audio download
    response = client.get("/api/audio")
    assert response.status_code == 200
    assert response.data == b"x"


def test_load_reports_punctuated_subtitles(client):
    assert load(client)["unpunctuated"] is False


def test_lines_of_a_multi_line_card_show_as_mined_after_reload(client):
    load(client)
    client.post("/api/mine", json={"line_index": 0, "line_end": 1})
    assert [line["mined"] for line in load(client)["lines"]] == [True, True]


def test_overlay_script_is_served_and_the_page_loads_it_before_app_js(client):
    page = client.get("/").get_data(as_text=True)
    assert page.index("/static/overlay.js") < page.index("/static/app.js")
    assert 'id="stage"' in page and 'id="overlay-root"' in page
    assert client.get("/static/overlay.js").status_code == 200


def test_export_skips_cards_already_in_anki(client):
    load(client)
    first = client.post("/api/mine", json={"line_index": 0}).get_json()
    assert client.get("/api/export.apkg").status_code == 200
    # Exported cards leave the default list and the next export.
    assert client.get("/api/cards").get_json()["cards"] == []
    again = client.get("/api/export.apkg")
    assert again.status_code == 400 and "already in Anki" in again.get_json()["error"]
    # "include cards already exported" still finds them.
    assert len(client.get("/api/cards?scope=all").get_json()["cards"]) == 1
    assert client.get("/api/export.apkg?scope=all").status_code == 200

    # A newly mined card is exported on its own.
    second = client.post("/api/mine", json={"line_index": 1}).get_json()
    assert [c["id"] for c in client.get("/api/cards").get_json()["cards"]] == [second["id"]]
    client.get("/api/export.apkg")

    # Editing an exported card queues it again, so Anki gets the change.
    client.patch(f"/api/cards/{first['id']}", json={"english": "Changed."})
    assert [c["id"] for c in client.get("/api/cards").get_json()["cards"]] == [first["id"]]


def test_a_failed_send_to_anki_leaves_cards_queued(client):
    load(client)
    client.post("/api/mine", json={"line_index": 0})
    assert client.post("/api/anki/send", json={}).status_code == 502  # Anki is not running
    assert len(client.get("/api/cards").get_json()["cards"]) == 1


def test_probe_reports_whether_a_video_is_chinese(client):
    r = client.post("/api/probe", json={"url": "https://youtu.be/abcdefghijk"})
    assert r.status_code == 200 and r.get_json() == {"chinese": True, "language": "zh"}
    r = client.post("/api/probe", json={"url": "https://youtu.be/english-vid"})
    assert r.status_code == 200 and r.get_json() == {"chinese": False, "language": None}


def test_probe_passes_fetch_problems_on(client):
    r = client.post("/api/probe", json={"url": "https://youtu.be/bad"})
    assert r.status_code == 502 and "boom" in r.get_json()["error"]
    assert client.post("/api/probe", json={}).status_code == 400


def test_load_error_carries_the_not_chinese_code(tmp_path):
    def english(url, cache_dir, languages):
        raise FetchError("This video is not in Chinese.", status=422, code="not_chinese")

    app = create_app(
        Settings(data_dir=tmp_path / "d", cache_dir=tmp_path / "c"),
        Services(fetch_video=english, find_ffmpeg=lambda: "ffmpeg"),
    )
    r = app.test_client().post("/api/load", json={"url": "https://youtu.be/abcdefghijk"})
    assert r.status_code == 422 and r.get_json()["code"] == "not_chinese"


def load_id(client, video_id):
    return client.post("/api/load", json={"url": f"https://youtu.be/{video_id}"}).get_json()


def test_two_loaded_videos_can_both_be_mined(client):
    a, b = "aaaaaaaaaaa", "bbbbbbbbbbb"
    load_id(client, a)
    load_id(client, b)
    card_a = client.post("/api/mine", json={"line_index": 0, "video_id": a})
    card_b = client.post("/api/mine", json={"line_index": 0, "video_id": b})
    assert card_a.status_code == 201 and card_b.status_code == 409  # same sentence as A
    card_b = client.post("/api/mine", json={"line_index": 1, "video_id": b})
    assert card_b.status_code == 201
    assert card_a.get_json()["video_id"] == a
    assert card_b.get_json()["video_id"] == b
    assert card_b.get_json()["sentence"].endswith("b。")


def test_fixing_a_line_goes_to_the_named_video(client):
    a, b = "aaaaaaaaaaa", "bbbbbbbbbbb"
    load_id(client, a)
    load_id(client, b)
    fixed = client.patch("/api/lines/0", json={"text": "改过的字", "video_id": a})
    assert fixed.status_code == 200 and fixed.get_json()["edited"] is True
    again = load_id(client, a)
    assert again["lines"][0]["text"] == "改过的字"
    assert load_id(client, b)["lines"][0]["text"] != "改过的字"


def test_no_video_id_means_the_latest_loaded(client):
    load_id(client, "aaaaaaaaaaa")
    load_id(client, "bbbbbbbbbbb")
    card = client.post("/api/mine", json={"line_index": 1}).get_json()
    assert card["video_id"] == "bbbbbbbbbbb"


def test_audio_and_status_are_per_video(client):
    a, b = "aaaaaaaaaaa", "bbbbbbbbbbb"
    load_id(client, a)
    load_id(client, b)
    client.post("/api/mine", json={"line_index": 0, "video_id": a})  # waits for the download
    assert client.get(f"/api/audio-status?video_id={a}").get_json()["state"] == "ready"
    assert client.get(f"/api/audio?v={a}").data == b"x"
    assert client.get("/api/audio-status?video_id=zzzzzzzzzzz").status_code == 412
    assert client.get("/api/audio?v=zzzzzzzzzzz").status_code == 404


def test_only_the_last_four_videos_are_kept(client):
    ids = [c * 11 for c in "abcde"]
    for video_id in ids:
        load_id(client, video_id)
    old = client.post("/api/mine", json={"line_index": 0, "video_id": ids[0]})
    assert old.status_code == 412
    for video_id in ids[1:]:
        assert client.get(f"/api/audio-status?video_id={video_id}").status_code == 200


def test_the_least_recently_used_video_is_dropped_first(client):
    ids = [c * 11 for c in "abcde"]
    for video_id in ids[:4]:
        load_id(client, video_id)
    assert client.get(f"/api/audio-status?video_id={ids[0]}").status_code == 200  # use a
    load_id(client, ids[4])
    assert client.get(f"/api/audio-status?video_id={ids[0]}").status_code == 200
    assert client.get(f"/api/audio-status?video_id={ids[1]}").status_code == 412


def test_reloading_a_video_replaces_its_entry(client):
    load_id(client, "aaaaaaaaaaa")
    for c in "bcd":
        load_id(client, c * 11)
    load_id(client, "aaaaaaaaaaa")  # still four videos
    for c in "abcd":
        assert client.get(f"/api/audio-status?video_id={c * 11}").status_code == 200


def test_page_scripts_do_not_declare_the_same_name_twice():
    """The page's scripts share one scope: a const declared in two of them stops the second."""
    static = Path(__file__).parents[1] / "src" / "ytmine" / "static"
    names = []
    for script in ("overlay.js", "app.js", "settings.js"):
        text = (static / script).read_text(encoding="utf-8")
        names += re.findall(r"^(?:const|let|class|(?:async )?function) ([\w$]+)", text, re.M)
    assert sorted(n for n in set(names) if names.count(n) > 1) == []
