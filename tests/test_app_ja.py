"""The API with Japanese: loading, mining, lookups, known words, settings, setup, downloads,
local imports and the split between ytmine's .apkg and the user's own note type."""

import io
import json
import sqlite3
import time
import zipfile

import pytest

import ja_stub
from test_ankiconnect import FakeAnki
from ytmine import app as app_module
from ytmine import download
from ytmine import lang as lang_module
from ytmine.app import Services, create_app
from ytmine.config import Settings
from ytmine.fetch import VideoData
from ytmine.lang.ja import Japanese
from ytmine.lang.zh import Chinese

JA = """WEBVTT

00:00:02.000 --> 00:00:04.000
私は学生です。

00:00:07.000 --> 00:00:09.000
電話をかけた

00:00:12.000 --> 00:00:14.000
昨日は何も食べられなかったので、お腹が空いています。
"""
URL = "https://youtu.be/abcdefghijk"


class LoadingData(ja_stub.StubSudachi):
    """Word data that is not there (yet)."""

    is_ready = False

    def __init__(self, status):
        self._status = status

    def wait(self, timeout=None):
        return False

    def status(self):
        return self._status


class FakeAnkiWithNotes(FakeAnki):
    def __init__(self):
        super().__init__()
        self.notes, self.next_id = {}, 100

    def handle(self, action, params):
        if action in ("createDeck", "storeMediaFile"):
            return 1, None
        if action == "addNote":
            self.next_id += 1
            self.notes[self.next_id] = params["note"]
            return self.next_id, None
        return super().handle(action, params)


@pytest.fixture
def anki():
    fake = FakeAnkiWithNotes()
    yield fake
    fake.close()


@pytest.fixture
def japanese(tmp_path, monkeypatch):
    """A Japanese module with recorded morphemes and tiny dictionaries, never downloading."""
    lang = Japanese()
    lang.use_data(ja_stub.StubSudachi())
    lang.setup_calls = []
    lang.setup = lambda cache_dir: lang.setup_calls.append(cache_dir)
    monkeypatch.setitem(lang_module._INSTANCES, "ja", lang)
    return lang


@pytest.fixture
def get_calls(monkeypatch):
    """Which languages the app asked for, in order."""
    calls, real = [], app_module.get_language
    monkeypatch.setattr(
        app_module, "get_language", lambda code: (calls.append(code), real(code))[1]
    )
    return calls


def make_app(tmp_path, anki=None, *, languages=("ja",), with_dictionaries=True, cards=()):
    audio = tmp_path / "audio.webm"
    audio.write_bytes(b"x")
    settings = Settings(
        data_dir=tmp_path / "data",
        cache_dir=tmp_path / "cache",
        config_file=tmp_path / "config" / "config.json",
        languages=list(languages),
        ankiconnect_url=anki.url if anki else "http://127.0.0.1:1",
        card_types={"listening": True, "reading": True, "vocab_recognition": True,
                    "vocab_production": False, "cloze": False},
    )  # fmt: skip
    settings.ensure_dirs()
    if with_dictionaries:
        (tmp_path / "zips").mkdir(exist_ok=True)
        settings.dictionaries = ja_stub.install(settings.dictionaries_dir, tmp_path / "zips")
    if cards:
        settings.history_path.write_text(json.dumps({"version": 1, "cards": list(cards)}))
    services = Services(
        fetch_video=lambda url, cache, languages: VideoData(
            "abcdefghijk", "Test video", 60.0, JA, "manual (ja)", lang="ja"
        ),
        probe_video=lambda url, languages: "ja" if "ja" in languages else None,
        download_audio=lambda vid, cache: audio,
        cut_clip=lambda ffmpeg, source, dest, start, length: dest.write_bytes(b"mp3"),
        find_ffmpeg=lambda: "ffmpeg",
    )
    app = create_app(settings, services)
    return app, app.test_client(), settings


@pytest.fixture
def env(tmp_path, japanese, get_calls):
    return make_app(tmp_path)


def load(client):
    return client.post("/api/load", json={"url": URL}).get_json()


def token_index(line, text):
    return next(i for i, t in enumerate(line["tokens"]) if t[0] == text)


def mine_telephone(client):
    """Mine 電話をかけた with かけた (dictionary form かける) as the target."""
    line = load(client)["lines"][1]
    return client.post(
        "/api/mine",
        json={
            "line_index": 1,
            "target_index": token_index(line, "かけた"),
            "target_text": "かけた",
        },
    )


# -- loading -------------------------------------------------------------------------------


def test_load_a_japanese_video(env):
    _, client, _ = env
    data = load(client)
    assert (data["lang"], data["reading_name"], data["language_name"]) == (
        "ja", "Furigana", "Japanese",
    )  # fmt: skip
    assert data["zh_source"] == "manual (ja)"
    assert [line["text"] for line in data["lines"]][:2] == ["私は学生です。", "電話をかけた"]
    watashi = data["lines"][0]["tokens"][0]
    assert watashi[:3] == ["私", "わたし", True]
    assert watashi[3] == [["私", "わたし"]] and watashi[4] == "私"
    kaketa = data["lines"][1]["tokens"][2]
    assert kaketa[0] == "かけた" and kaketa[4] == "かける"


def test_load_needs_a_language_first(tmp_path, japanese):
    _, client, _ = make_app(tmp_path, languages=())
    r = client.post("/api/load", json={"url": URL})
    assert r.status_code == 409 and r.get_json()["code"] == "setup_needed"
    info = client.get("/api/info").get_json()
    assert info["setup_needed"] is True and info["languages"] == []
    assert client.post("/api/probe", json={"url": URL}).get_json()["chinese"] is False


def test_probe_names_the_language(env):
    _, client, _ = env
    assert client.post("/api/probe", json={"url": URL}).get_json() == {
        "chinese": True,
        "language": "ja",
    }
    info = client.get("/api/info").get_json()
    assert info["languages"] == ["ja"] and info["setup_needed"] is False


def test_load_waits_for_word_data_and_says_why_not(tmp_path, japanese):
    _, client, _ = make_app(tmp_path)
    japanese.use_data(
        LoadingData(
            {"state": "loading", "error": None, "received": 20_000_000, "total": 41_000_000}
        )
    )
    r = client.post("/api/load", json={"url": URL})
    body = r.get_json()
    assert r.status_code == 503 and body["code"] == "loading_data"
    assert "still downloading" in body["error"] and "20 of 41 MB" in body["error"]

    japanese.use_data(
        LoadingData({"state": "unavailable", "error": "no network", "received": 0, "total": 0})
    )
    body = client.post("/api/load", json={"url": URL}).get_json()
    assert "could not be downloaded: no network" in body["error"]
    assert body["code"] == "loading_data"


def test_empty_subtitles_name_the_language(tmp_path, japanese):
    empty = Services(
        fetch_video=lambda url, cache, languages: VideoData(
            "abcdefghijk", "T", 60.0, "WEBVTT\n", "manual (ja)", lang="ja"
        ),
        find_ffmpeg=lambda: "ffmpeg",
    )
    settings = Settings(data_dir=tmp_path / "d", cache_dir=tmp_path / "c", languages=["ja"])
    r = create_app(settings, empty).test_client().post("/api/load", json={"url": URL})
    assert r.status_code == 422 and "Japanese subtitles were empty" in r.get_json()["error"]


# -- mining, lookups and words -------------------------------------------------------------


def test_mine_a_word_with_its_dictionary_form(env):
    _, client, _ = env
    r = mine_telephone(client)
    assert r.status_code == 201
    card = r.get_json()
    assert card["lang"] == "ja" and card["target"] == "かけた" and card["target_base"] == "かける"
    assert card["pinyin"] == "電話[でんわ]をかけた"
    assert card["parts"] == {"before": "電話を", "target": "かけた", "after": ""}
    heads = [e["headword"] for e in card["target_entries"]]
    assert heads[0] == "掛ける" and set(heads) <= {"掛ける", "賭ける"}
    assert card["target_kind"] == "word"
    again = client.post("/api/mine", json={"line_index": 1})
    assert again.status_code == 409 and again.get_json()["duplicate"] is True
    assert load(client)["lines"][1]["mined"] is True
    assert client.get("/api/cards").get_json()["cards"][0]["lang"] == "ja"


def test_mine_falls_back_to_the_offset_when_token_numbers_changed(env):
    _, client, _ = env
    load(client)
    r = client.post(
        "/api/mine",
        json={"line_index": 1, "target_index": 99, "target_offset": 3, "target_text": "かけた"},
    )
    assert r.status_code == 201 and r.get_json()["target_start"] == 3
    r = client.post(
        "/api/mine",
        json={"line_index": 0, "target_index": 99, "target_offset": 1, "target_text": "学生"},
    )
    assert r.status_code == 400  # the offset does not match either


def test_a_long_japanese_sentence_counts_kana(env):
    _, client, _ = env
    load(client)
    card = client.post("/api/mine", json={"line_index": 2}).get_json()
    listed = client.get("/api/cards").get_json()["cards"][0]
    assert listed["id"] == card["id"]
    # 24 kana and kanji (the two marks are not counted): all of them count, not only kanji.
    assert listed["hints"]["characters"] == 24 and listed["hints"]["long"] is False


def test_lookup_in_japanese(env):
    _, client, _ = env
    data = client.get("/api/lookup", query_string={"q": "食べる", "lang": "ja"}).get_json()
    entry = data["entries"][0]
    assert entry["headword"] == "食べる" and entry["reading"] == "たべる"
    assert entry["pitch"] == [2] and entry["frequency"] == [["JPDB [test]", "311"]]
    assert data["characters"][0]["character"] == "食"
    assert data["characters"][0]["meanings"] == ["eat", "food"]
    # The loaded video's language is the default; `base` finds the dictionary form.
    load(client)
    found = client.get("/api/lookup", query_string={"q": "かけた", "base": "かける"}).get_json()
    assert [e["headword"] for e in found["entries"]][:1] == ["掛ける"]
    assert client.get("/api/lookup?q=x&lang=xx").status_code == 400


def test_marking_a_kana_word_known_leaves_its_homophones(env):
    _, client, _ = env
    load(client)
    known = client.post(
        "/api/known", json={"word": "かけた", "base": "かける", "known": True}
    ).get_json()["known"]
    assert {"かけた", "かける", "掛ける"} <= set(known) and "賭ける" not in known
    assert client.get("/api/vocab").get_json()["known"] == known
    again = client.post("/api/known", json={"word": "かけた", "base": "かける", "known": False})
    assert again.get_json()["known"] == []
    assert client.post("/api/known", json={"word": "x", "lang": "xx"}).status_code == 400


def test_mined_words_include_forms_and_headword_but_not_every_homophone(env):
    _, client, _ = env
    mine_telephone(client)
    mined = set(client.get("/api/vocab?lang=ja").get_json()["mined"])
    assert {"かけた", "かける", "掛ける"} <= mined and "賭ける" not in mined


def test_editing_a_japanese_card_keeps_its_language(env):
    _, client, _ = env
    card = mine_telephone(client).get_json()
    edited = client.patch(f"/api/cards/{card['id']}", json={"english": "Made a call."}).get_json()
    assert edited["english"] == "Made a call." and edited["lang"] == "ja"
    retarget = client.patch(f"/api/cards/{card['id']}", json={"target": "電話"}).get_json()
    assert retarget["target_entries"] == [] and retarget["target_base"] is None
    assert retarget["parts"]["before"] == ""


def test_japanese_lines_can_be_fixed(env):
    _, client, _ = env
    load(client)
    r = client.patch("/api/lines/1", json={"text": "電話をした"})
    assert r.status_code == 200 and r.get_json()["tokens"][0][0]


def test_ai_test_uses_a_japanese_sample_without_chinese(tmp_path, japanese):
    seen = []

    def ask(provider, prompt):
        seen.append(prompt)
        return json.dumps(
            {"sense": 1, "gloss": "to be hungry", "hint": "hunger", "reading": "すく"}
        )

    settings = Settings(data_dir=tmp_path / "d", cache_dir=tmp_path / "c", languages=["ja"])
    settings.ai.update(enabled=True, provider="openai", base_url="https://x.example/v1", model="m")
    client = create_app(settings, Services(find_ffmpeg=lambda: None, ask_ai=ask)).test_client()
    body = client.post("/api/ai/test").get_json()
    assert body["word"] == "空いている" and body["sentence"] == "お腹が空いている"
    assert "Language: Japanese" in seen[0] and "すく: to be hungry" in seen[0]
    assert "あく: to open" in seen[0]


# -- settings ------------------------------------------------------------------------------


def test_settings_carry_languages_decks_and_custom_sends(env):
    _, client, settings = env
    got = client.get("/api/settings").get_json()
    assert got["languages"] == ["ja"]
    assert got["deck_names"] == {"zh": "ytmine Mandarin", "ja": "ytmine Japanese"}
    assert set(got["custom_sends"]) == {"zh", "ja"}

    r = client.put("/api/settings", json={"deck_names": {"ja": "My Japanese"}})
    assert r.get_json()["deck_names"]["ja"] == "My Japanese"
    assert r.get_json()["deck_names"]["zh"] == "ytmine Mandarin"
    assert client.put("/api/settings", json={"deck_names": {"xx": "A"}}).status_code == 400
    assert client.put("/api/settings", json={"deck_names": {"ja": "A::B"}}).status_code == 400

    send = {"lang": "ja", "enabled": True, "model": "Lapis", "deck": "Mining",
            "fields": {"Text": "{cloze}"}}  # fmt: skip
    got = client.put("/api/settings", json={"custom_send": send}).get_json()
    assert got["custom_sends"]["ja"]["model"] == "Lapis"
    assert got["custom_sends"]["zh"]["enabled"] is False and got["custom_send"]["model"] == ""
    assert client.put("/api/settings", json={"custom_send": {"lang": "xx"}}).status_code == 400
    saved = json.loads(settings.config_file.read_text(encoding="utf-8"))
    assert saved["deck_names"]["ja"] == "My Japanese" and saved["custom_sends"]["ja"]["deck"]


def test_languages_can_be_changed_and_a_new_one_is_switched_on(env, monkeypatch):
    _, client, settings = env
    started = []
    monkeypatch.setattr(Chinese, "setup", lambda self, cache_dir: started.append("zh"))
    assert client.put("/api/settings", json={"languages": []}).status_code == 400
    assert client.put("/api/settings", json={"languages": ["xx"]}).status_code == 400
    assert started == []
    got = client.put("/api/settings", json={"languages": ["zh", "ja"]}).get_json()
    assert got["languages"] == ["zh", "ja"] and started == ["zh"]
    saved = json.loads(settings.config_file.read_text(encoding="utf-8"))
    assert saved["languages"] == ["zh", "ja"]


def test_disabled_languages_are_neither_imported_nor_started(tmp_path, japanese, get_calls):
    _, client, _ = make_app(tmp_path)
    load(client)
    mine_telephone(client)
    client.get("/api/cards")
    client.get("/api/info")
    assert set(get_calls) == {"ja"}
    assert japanese.setup_calls == [tmp_path / "cache"]  # started once


# -- first-run setup and downloads -------------------------------------------------------


def fake_fetch_file(url, dest, progress=None, sha256=None):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if "KANJIDIC" in url:
        ja_stub.kanji_zip(dest)
    elif "JMdict_english" in url:
        ja_stub.jmdict_zip(dest)
    else:
        raise download.DownloadError("Download failed: not in this test")
    if progress:
        progress(10, 10)
    return dest


def wait_for(check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def test_setup_lists_languages_and_downloads_what_was_ticked(tmp_path, japanese, monkeypatch):
    monkeypatch.setattr(download, "fetch_file", fake_fetch_file)
    _, client, settings = make_app(tmp_path, languages=(), with_dictionaries=False)
    setup = client.get("/api/setup").get_json()
    assert setup["languages"] == [] and [a["code"] for a in setup["available"]] == ["zh", "ja"]
    ja = setup["available"][1]
    assert ja["built_in"][0]["title"] == "Sudachi"
    defaults = {r["key"] for r in ja["recommended"] if r["default"]}
    assert defaults == {"jmdict", "kanjidic"}
    assert japanese.setup_calls == []  # nothing starts before the choice

    assert client.post("/api/setup", json={"languages": []}).status_code == 400
    assert client.post("/api/setup", json={"languages": ["xx"]}).status_code == 400
    bad = client.post("/api/setup", json={"languages": ["ja"], "downloads": ["nothing"]})
    assert bad.status_code == 400 and settings.languages == []
    wrong = client.post("/api/setup", json={"languages": ["zh"], "downloads": ["jmdict"]})
    assert wrong.status_code == 400 and settings.languages == []

    r = client.post("/api/setup", json={"languages": ["ja"], "downloads": ["jmdict", "kanjidic"]})
    assert r.status_code == 200
    assert settings.languages == ["ja"] and len(japanese.setup_calls) == 1

    def done():
        rows = client.get("/api/dictionaries").get_json()["recommended"]
        return all(r["installed"] for r in rows if r["key"] in ("jmdict", "kanjidic"))

    assert wait_for(done)
    view = client.get("/api/dictionaries").get_json()
    assert sorted(d["title"] for d in view["dictionaries"]) == ["JMdict [test]", "KANJIDIC [test]"]
    assert all(d["lang"] == "ja" and d["enabled"] for d in view["dictionaries"])
    assert {r["key"] for r in view["recommended"]} == {r["key"] for r in ja["recommended"]}
    assert view["resources"] == [
        {"lang": "ja", "title": "Sudachi", "about": "Finds where words begin and end",
         "megabytes": 41, "state": "ready", "error": None, "received": 0, "total": 0},
    ]  # fmt: skip
    saved = json.loads(settings.config_file.read_text(encoding="utf-8"))
    assert saved["languages"] == ["ja"] and len(saved["dictionaries"]) == 2
    # Words are found as soon as the dictionary is in, with no restart.
    found = client.get("/api/lookup?q=食べる&lang=ja").get_json()["entries"]
    assert found[0]["headword"] == "食べる"


def test_recommended_downloads_can_be_queued_later(tmp_path, japanese, monkeypatch):
    monkeypatch.setattr(download, "fetch_file", fake_fetch_file)
    _, client, settings = make_app(tmp_path, with_dictionaries=False)
    assert client.post("/api/dictionaries/download", json={}).status_code == 400
    assert client.post("/api/dictionaries/download", json={"keys": ["nope"]}).status_code == 400
    r = client.post("/api/dictionaries/download", json={"keys": ["kanjidic"]})
    assert r.status_code == 200
    assert wait_for(lambda: len(settings.dictionaries) == 1)
    # Asking again for something already in does nothing.
    client.post("/api/dictionaries/download", json={"keys": ["kanjidic"]})
    time.sleep(0.2)
    assert len(settings.dictionaries) == 1


def test_a_failed_download_is_reported_in_its_row(tmp_path, japanese, monkeypatch):
    monkeypatch.setattr(download, "fetch_file", fake_fetch_file)
    _, client, _ = make_app(tmp_path, with_dictionaries=False)
    client.post("/api/dictionaries/download", json={"keys": ["jpdb"]})  # the fake refuses this
    assert wait_for(
        lambda: (
            next(
                r
                for r in client.get("/api/dictionaries").get_json()["recommended"]
                if r["key"] == "jpdb"
            )["job"]["state"]
            == "error"
        )
    )
    rows = client.get("/api/dictionaries").get_json()["recommended"]
    jpdb = next(r for r in rows if r["key"] == "jpdb")
    assert "not in this test" in jpdb["job"]["error"] and jpdb["installed"] is False


def test_recommended_rows_only_cover_enabled_languages(tmp_path, japanese):
    _, client, _ = make_app(tmp_path, with_dictionaries=False)
    view = client.get("/api/dictionaries").get_json()
    assert {r["lang"] for r in view["recommended"]} == {"ja"}
    assert [r["lang"] for r in view["resources"]] == ["ja"]


# -- importing from files ------------------------------------------------------------------


def upload(client, path, **form):
    return client.post(
        "/api/dictionaries",
        data={"file": (io.BytesIO(path.read_bytes()), "dict.zip"), **form},
        content_type="multipart/form-data",
    )


def test_upload_takes_a_language(tmp_path, japanese):
    _, client, _ = make_app(tmp_path, with_dictionaries=False)
    zipped = ja_stub.jmdict_zip(tmp_path / "up.zip")
    r = upload(client, zipped, lang="ja")
    body = r.get_json()
    assert r.status_code == 201 and body["added"]["lang"] == "ja"
    assert body["dictionaries"][0]["lang"] == "ja" and "recommended" in body and "resources" in body
    assert upload(client, zipped, lang="xx").status_code == 400
    item = body["dictionaries"][0]["id"]
    off = client.patch(f"/api/dictionaries/{item}", json={"enabled": False}).get_json()
    assert off["dictionaries"][0]["enabled"] is False
    gone = client.delete(f"/api/dictionaries/{item}").get_json()
    assert gone["dictionaries"] == []


def two_term_dictionaries(tmp_path, client):
    first = upload(client, ja_stub.jmdict_zip(tmp_path / "a.zip"), lang="ja").get_json()
    rows = [["食べる", "たべる", "v1", "", 1, ["to dine"], 1, ""]]
    second = tmp_path / "b.zip"
    ja_stub.write_zip(second, "Other [test]", term=rows)
    both = upload(client, second, lang="ja").get_json()
    return [d["id"] for d in both["dictionaries"]], first


def eat_source(client):
    found = client.get("/api/lookup", query_string={"q": "食べる", "lang": "ja"}).get_json()
    return found["entries"][0]["source"]


def test_dictionaries_can_be_reordered(tmp_path, japanese):
    _, client, settings = make_app(tmp_path, with_dictionaries=False)
    ids, _ = two_term_dictionaries(tmp_path, client)
    assert eat_source(client) == "JMdict [test]"
    r = client.put("/api/dictionaries/order", json={"lang": "ja", "ids": ids[::-1]})
    assert r.status_code == 200
    assert [d["id"] for d in r.get_json()["dictionaries"]] == ids[::-1]
    assert eat_source(client) == "Other [test]"  # no restart needed
    saved = json.loads(settings.config_file.read_text())["dictionaries"]
    assert [d["id"] for d in saved] == ids[::-1]
    client.put("/api/dictionaries/order", json={"lang": "ja", "ids": ids})
    assert eat_source(client) == "JMdict [test]"


def test_reordering_leaves_other_languages_in_place(tmp_path, japanese):
    _, client, settings = make_app(tmp_path, with_dictionaries=False)
    ids, _ = two_term_dictionaries(tmp_path, client)
    zh = {"id": "zhdict", "title": "ZH", "enabled": True, "entries": 1, "lang": "zh"}
    settings.dictionaries.insert(1, zh)  # zh sits between the two Japanese ones
    r = client.put("/api/dictionaries/order", json={"lang": "ja", "ids": ids[::-1]})
    assert [d["id"] for d in r.get_json()["dictionaries"]] == [ids[1], "zhdict", ids[0]]


@pytest.mark.parametrize(
    "body",
    [
        {"lang": "ja", "ids": "x"},
        {"lang": "ja", "ids": []},
        {"lang": "ja", "ids": ["only-one"]},
        {"lang": "ja", "ids": "DUP"},
        {"lang": "ja", "ids": "UNKNOWN"},
        {"lang": "ja", "ids": "OTHER_LANG"},
        {"lang": "xx", "ids": "ALL"},
        {"ids": "ALL"},
        {"lang": "ja"},
        {"lang": "ja", "ids": [1, 2]},
    ],
)
def test_a_bad_reorder_changes_nothing(tmp_path, japanese, body):
    _, client, settings = make_app(tmp_path, with_dictionaries=False)
    ids, _ = two_term_dictionaries(tmp_path, client)
    settings.dictionaries.append({"id": "zhdict", "title": "ZH", "enabled": True, "lang": "zh"})
    fill = {
        "DUP": [ids[0], ids[0]],
        "UNKNOWN": [ids[0], "nope"],
        "OTHER_LANG": [ids[0], "zhdict"],
        "ALL": ids,
    }
    if isinstance(body.get("ids"), str) and body["ids"] in fill:
        body = {**body, "ids": fill[body["ids"]]}
    r = client.put("/api/dictionaries/order", json=body)
    assert r.status_code == 400 and r.get_json()["error"]
    assert [d["id"] for d in settings.dictionaries] == [*ids, "zhdict"]


def test_dictionaries_in_downloads_can_be_imported(tmp_path, japanese):
    app, client, settings = make_app(tmp_path, with_dictionaries=False)
    folder = tmp_path / "Downloads"
    folder.mkdir()
    app.config["DOWNLOADS_DIR"] = folder
    ja_stub.pitch_zip(folder / "pitch.zip")
    ja_stub.kanji_zip(folder / "kanji.zip")
    (folder / "notes.zip").write_text("not a dictionary")
    outside = ja_stub.jmdict_zip(tmp_path / "outside.zip")

    found = client.get("/api/dictionaries/local").get_json()
    assert found["folder"] == str(folder)
    assert sorted(f["file"] for f in found["found"]) == ["kanji.zip", "pitch.zip"]
    assert {f["lang"] for f in found["found"]} == {"ja"}

    r = client.post(
        "/api/dictionaries/local",
        json={"files": ["pitch.zip", "notes.zip", "../outside.zip", str(outside)]},
    )
    body = r.get_json()
    assert r.status_code == 200
    assert [a["title"] for a in body["added"]] == ["Pitch [test]"]
    assert sorted(e["file"] for e in body["errors"]) == sorted(
        ["notes.zip", "../outside.zip", str(outside)]
    )
    assert [d["title"] for d in body["dictionaries"]] == ["Pitch [test]"]
    assert [f["file"] for f in client.get("/api/dictionaries/local").get_json()["found"]] == [
        "kanji.zip"
    ]
    assert len(settings.dictionaries) == 1
    assert client.post("/api/dictionaries/local", json={"files": []}).status_code == 400


# -- sending and exporting -----------------------------------------------------------------

ZH_CARD = {
    "id": "zhvideo0001_2000", "lang": "zh", "video_id": "zhvideo0001", "title": "Zh video",
    "start": 2.0, "end": 4.0, "sentence": "我喜欢学习中文。", "pinyin": "wǒ xǐ huān.",
    "english": "I like studying Chinese.", "target": "", "target_start": None,
    "audio_file": "ytmine_zhvideo0001_2000.mp3", "session_id": "old",
    "created_at": "2026-01-01T00:00:00", "note_v": 2, "channel": "", "modified_at": 1.0,
}  # fmt: skip
CUSTOM_JA = {"lang": "ja", "enabled": True, "model": "Lapis", "deck": "JA Mining",
             "fields": {"Text": "{cloze}"}}  # fmt: skip


def test_export_puts_both_languages_in_one_package(tmp_path, japanese):
    _, client, _ = make_app(tmp_path, languages=("zh", "ja"), cards=[ZH_CARD])
    mine_telephone(client)
    client.put(
        "/api/settings", json={"deck_names": {"ja": "My Japanese"}, "deck_name": "My Chinese"}
    )
    r = client.get("/api/export.apkg")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    path = tmp_path / "out.apkg"
    path.write_bytes(r.data)
    with zipfile.ZipFile(path) as z:
        z.extract("collection.anki2", tmp_path)
    db = sqlite3.connect(tmp_path / "collection.anki2")
    decks = json.loads(db.execute("select decks from col").fetchone()[0])
    names = " ".join(d["name"] for d in decks.values())
    db.close()
    assert "My Japanese" in names and "My Chinese" in names
    assert client.get("/api/cards").get_json()["cards"] == []  # both are marked exported


def test_send_splits_cards_by_language(tmp_path, japanese, anki):
    _, client, _ = make_app(tmp_path, anki, languages=("zh", "ja"), cards=[ZH_CARD])
    client.put("/api/settings", json={"custom_send": CUSTOM_JA})
    mine_telephone(client)
    r = client.post("/api/anki/send", json={})
    body = r.get_json()
    assert r.status_code == 200
    assert body["added"] == 1 and body["updated"] == 0 and body["skipped"] == 0
    assert body["imported"] >= 1 and body["notes"] == body["imported"] + 1
    (note,) = anki.notes.values()
    assert note["modelName"] == "Lapis" and note["deckName"] == "JA Mining"
    assert [c["action"] for c in anki.calls].count("importPackage") == 1
    assert client.get("/api/cards").get_json()["cards"] == []


def test_send_with_only_the_own_note_type_has_no_package(tmp_path, japanese, anki):
    _, client, _ = make_app(tmp_path, anki)
    client.put("/api/settings", json={"custom_send": CUSTOM_JA})
    mine_telephone(client)
    body = client.post("/api/anki/send", json={}).get_json()
    assert "imported" not in body and body["added"] == 1 and body["notes"] == 1
    assert "importPackage" not in [c["action"] for c in anki.calls]
    again = client.post("/api/anki/send", json={})
    assert again.status_code == 400  # nothing new


def test_a_failing_second_part_says_what_was_sent(tmp_path, japanese, anki):
    _, client, _ = make_app(tmp_path, anki, languages=("zh", "ja"), cards=[ZH_CARD])
    client.put("/api/settings", json={"custom_send": CUSTOM_JA})
    mine_telephone(client)
    anki.import_ok = False  # the .apkg part fails after the own-note-type part went through
    r = client.post("/api/anki/send", json={})
    assert r.status_code == 502
    assert "Already sent to Anki" in r.get_json()["error"] and "Japanese" in r.get_json()["error"]
    left = client.get("/api/cards").get_json()["cards"]
    assert [c["lang"] for c in left] == ["zh"]  # only what failed stays queued
    anki.import_ok = True
    assert client.post("/api/anki/send", json={}).status_code == 200
    assert client.get("/api/cards").get_json()["cards"] == []


def test_japanese_cards_still_list_when_japanese_is_switched_off(tmp_path, japanese):
    _, client, settings = make_app(tmp_path)
    mine_telephone(client)
    settings.languages = ["zh"]
    card = client.get("/api/cards").get_json()["cards"][0]
    assert card["lang"] == "ja" and card["parts"]["target"] == "かけた"
    edited = client.patch(f"/api/cards/{card['id']}", json={"english": "Phoned."})
    assert edited.status_code == 200
    assert client.get("/api/export.apkg").status_code == 200


# -- scoping by language -------------------------------------------------------------------


def two_languages(tmp_path, japanese, anki=None):
    """A Chinese card from history plus a freshly mined Japanese one."""
    legacy = {k: v for k, v in ZH_CARD.items() if k != "lang"}  # no lang key counts as zh
    _, client, _ = make_app(tmp_path, anki, languages=("zh", "ja"), cards=[legacy])
    mine_telephone(client)
    return client


def listed(client, lang=None):
    url = "/api/cards" + (f"?lang={lang}" if lang else "")
    return [c.get("lang", "zh") for c in client.get(url).get_json()["cards"]]


def test_card_list_can_be_scoped_to_a_language(tmp_path, japanese):
    client = two_languages(tmp_path, japanese)
    assert sorted(listed(client)) == ["ja", "zh"]
    assert listed(client, "ja") == ["ja"]
    assert listed(client, "zh") == ["zh"]
    assert client.get("/api/cards?lang=fr").status_code == 400


def test_export_can_be_scoped_and_only_marks_that_language(tmp_path, japanese):
    client = two_languages(tmp_path, japanese)
    assert client.get("/api/export.apkg?lang=fr").status_code == 400
    r = client.get("/api/export.apkg?lang=ja")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    assert listed(client) == ["zh"]  # the Chinese card is still waiting
    r = client.get("/api/export.apkg?lang=ja")
    assert r.status_code == 400 and "Every card is already in Anki" in r.get_json()["error"]
    assert client.get("/api/export.apkg?lang=zh").status_code == 200
    assert listed(client) == []


def test_export_says_when_only_that_language_is_empty(tmp_path, japanese):
    _, client, _ = make_app(tmp_path, languages=("zh", "ja"))
    mine_telephone(client)
    r = client.get("/api/export.apkg?lang=zh")
    assert r.status_code == 400 and "No cards to export" in r.get_json()["error"]
    assert client.get("/api/export.apkg?lang=ja").status_code == 200


def test_send_can_be_scoped_and_only_marks_that_language(tmp_path, japanese, anki):
    client = two_languages(tmp_path, japanese, anki)
    assert client.post("/api/anki/send", json={"lang": "fr"}).status_code == 400
    r = client.post("/api/anki/send", json={"lang": "zh"})
    assert r.status_code == 200
    assert listed(client) == ["ja"]
    again = client.post("/api/anki/send", json={"lang": "zh"})
    assert again.status_code == 400
    assert client.post("/api/anki/send", json={"lang": "ja"}).status_code == 200
    assert listed(client) == []


def test_without_lang_everything_is_still_exported(tmp_path, japanese):
    client = two_languages(tmp_path, japanese)
    assert client.get("/api/export.apkg").status_code == 200
    assert listed(client) == []


# -- editing a sentence keeps the word's dictionary data in step -----------------------------

STALE_JA = {
    "id": "abcdefghijk_7000", "lang": "ja", "video_id": "abcdefghijk", "title": "Test video",
    "start": 7.0, "end": 9.0, "sentence": "電話をかけた", "pinyin": "電話[でんわ]をかけた",
    "english": "", "target": "かけた", "target_start": 3, "target_base": "ふるい",
    "target_entries": [{"headword": "古い", "alt_form": "", "reading": "ふるい",
                        "definitions": ["old"], "kind": "word", "source": "x"}],
    "target_kind": "word", "audio_file": "ytmine_abcdefghijk_7000.mp3", "session_id": "old",
    "created_at": "2026-01-01T00:00:00", "note_v": 2, "channel": "", "modified_at": 1.0,
}  # fmt: skip


def test_editing_the_sentence_recomputes_the_base_and_entries(tmp_path, japanese):
    _, client, _ = make_app(tmp_path, cards=[STALE_JA])
    edited = client.patch(f"/api/cards/{STALE_JA['id']}", json={"sentence": "電話をかけた。"})
    card = edited.get_json()
    assert card["target"] == "かけた" and card["target_base"] == "かける"
    assert [e["headword"] for e in card["target_entries"]][0] == "掛ける"
    assert card["parts"] == {"before": "電話を", "target": "かけた", "after": "。"}


def test_editing_the_sentence_so_the_word_is_gone_is_refused(tmp_path, japanese):
    _, client, _ = make_app(tmp_path, cards=[STALE_JA])
    r = client.patch(f"/api/cards/{STALE_JA['id']}", json={"sentence": "私は学生です。"})
    assert r.status_code == 400
    assert client.get("/api/cards?all=1").get_json()["cards"][0]["target_base"] == "ふるい"


def test_editing_only_the_english_leaves_the_dictionary_data_alone(tmp_path, japanese):
    _, client, _ = make_app(tmp_path, cards=[STALE_JA])
    card = client.patch(f"/api/cards/{STALE_JA['id']}", json={"english": "Called."}).get_json()
    assert card["target_base"] == "ふるい" and card["target_entries"][0]["headword"] == "古い"


def test_lookup_with_the_sentence_tells_kana_homophones_apart(tmp_path, japanese, get_calls):
    from test_lang_ja import HOMOPHONES
    from ytmine.lang.userdict import UserDictionaries, import_yomitan

    rows = [[t, r, tags, "", s, ja_stub.structured(d), 1, ""] for t, r, tags, s, d in HOMOPHONES]
    info = import_yomitan(
        ja_stub.write_zip(tmp_path / "h.zip", "JMdict [h]", term=rows), tmp_path / "d"
    )
    _, client, _ = make_app(tmp_path, with_dictionaries=False)
    japanese.user_dictionaries = UserDictionaries(tmp_path / "d", [{**info, "enabled": True}], "ja")

    def heads(**args):
        data = client.get("/api/lookup", query_string={"q": "かえる", "lang": "ja", **args})
        return [e["headword"] for e in data.get_json()["entries"]]

    assert heads() == ["蛙", "帰る"]
    assert heads(sentence="うちにかえる", start=3) == ["帰る", "蛙"]
    # A start that does not point at the word, or is not a number, is ignored.
    assert heads(sentence="うちにかえる", start=0) == ["蛙", "帰る"]
    assert heads(sentence="うちにかえる", start="x") == ["蛙", "帰る"]
    assert heads(sentence="うちにかえる", start=-1) == ["蛙", "帰る"]
    assert heads(sentence="あ" * 301, start=0) == ["蛙", "帰る"]
    assert heads(sentence="うちにかえる") == ["蛙", "帰る"]
