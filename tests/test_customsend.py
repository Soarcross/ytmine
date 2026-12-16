# ruff: noqa: E501, F811 - fixtures are imported from other test modules
"""Sending into the user's own note type, and the card helper."""

import json

import pytest

from test_ankiconnect import FakeAnki
from test_app_notes_v2 import mine_word
from ytmine import ai, customsend
from ytmine.app import Services, create_app
from ytmine.config import Settings
from ytmine.fetch import VideoData


class FakeAnkiWithModels(FakeAnki):
    def __init__(self):
        super().__init__()
        self.notes = {}
        self.media = []
        self.next_id = 100

    def handle(self, action, params):
        if action == "modelNames":
            return ["Basic", "Chinese-Manhua-Cloze"], None
        if action == "deckNames":
            return ["Default", "Mining"], None
        if action == "modelFieldNames":
            return ["Text", "Audio", "Picture", "Meaning", "Extra"], None
        if action == "createDeck":
            return 1, None
        if action == "storeMediaFile":
            self.media.append(params["filename"])
            return params["filename"], None
        if action == "addNote":
            fields = params["note"]["fields"]
            if any(n["fields"] == fields for n in self.notes.values()):
                return None, "cannot create note because it is a duplicate"
            self.next_id += 1
            self.notes[self.next_id] = params["note"]
            return self.next_id, None
        if action == "updateNoteFields":
            note = params["note"]
            if note["id"] not in self.notes:
                return None, "Note was not found: " + str(note["id"])
            self.notes[note["id"]]["fields"] = note["fields"]
            return None, None
        return super().handle(action, params)


ZH = """WEBVTT

00:00:02.000 --> 00:00:04.000
我喜欢学习中文。
"""


@pytest.fixture
def setup(tmp_path, fixture_text):
    from ytmine.lang import get_language
    from ytmine.lang.cedict import build_database

    anki = FakeAnkiWithModels()
    audio = tmp_path / "audio.webm"
    audio.write_bytes(b"x")
    settings = Settings(
        data_dir=tmp_path / "data",
        cache_dir=tmp_path / "cache",
        ankiconnect_url=anki.url,
        config_file=tmp_path / "c.json",
        card_types={
            "listening": True,
            "reading": True,
            "vocab_recognition": True,
            "vocab_production": False,
            "cloze": False,
        },  # the pre-cloze defaults
    )
    build_database(fixture_text("cedict_mini.txt"), settings.cache_dir / "cedict" / "cedict.sqlite")
    answers = {}
    services = Services(
        fetch_video=lambda url, cache, languages: VideoData("abcdefghijk", "T", 60.0, ZH, "manual"),
        download_audio=lambda vid, cache: audio,
        cut_clip=lambda ffmpeg, source, dest, start, length: dest.write_bytes(b"mp3"),
        find_ffmpeg=lambda: "ffmpeg",
        ask_ai=lambda provider, prompt: answers["text"],
    )
    client = create_app(settings, services).test_client()
    get_language("zh").wait_ready(10)
    yield client, settings, anki, answers
    anki.close()


MAPPING = {"Text": "{cloze}", "Audio": "{audio}", "Meaning": "{definition}", "Extra": "{english}"}


def turn_on(client):
    return client.put(
        "/api/settings",
        json={"custom_send": {"enabled": True, "model": "Chinese-Manhua-Cloze", "deck": "Mining",
                              "fields": MAPPING}},
    )  # fmt: skip


def test_suggested_mapping_follows_field_names():
    guess = customsend.suggest_mapping(["Text", "Audio", "Picture", "Meaning", "Pinyin", "Odd"])
    assert guess == {
        "Text": "{cloze}", "Audio": "{audio}", "Picture": "{screenshot}",
        "Meaning": "{definition}", "Pinyin": "{reading}", "Odd": "",
    }  # fmt: skip


def test_anki_routes_list_note_types_and_fields(setup):
    client, *_ = setup
    assert client.get("/api/anki/models").get_json() == {
        "models": ["Basic", "Chinese-Manhua-Cloze"],
        "decks": ["Default", "Mining"],
    }
    r = client.get("/api/anki/fields?model=Chinese-Manhua-Cloze").get_json()
    assert r["fields"][0] == "Text" and r["suggested"]["Text"] == "{cloze}"


def test_unknown_markers_and_half_setups_are_refused(setup):
    client, *_ = setup
    bad = client.put("/api/settings", json={"custom_send": {"fields": {"Text": "{nope}"}}})
    assert bad.status_code == 400 and "{nope}" in bad.get_json()["error"]
    half = client.put("/api/settings", json={"custom_send": {"enabled": True, "model": "Basic"}})
    assert half.status_code == 400


def test_send_adds_notes_then_updates_them_after_an_edit(setup):
    client, settings, anki, _ = setup
    assert turn_on(client).status_code == 200
    card = mine_word(client)
    r = client.post("/api/anki/send", json={}).get_json()
    assert r["added"] == 1
    note = next(iter(anki.notes.values()))
    assert note["modelName"] == "Chinese-Manhua-Cloze" and note["deckName"] == "Mining"
    # The hint comes from the dictionary, so only the cloze itself is checked here.
    assert note["fields"]["Text"].startswith("我喜欢{{c1::学习")
    assert note["fields"]["Audio"] == f"[sound:ytmine_{card['id']}.mp3]"
    assert anki.media == [f"ytmine_{card['id']}.mp3"]

    client.patch(f"/api/cards/{card['id']}", json={"english": "I like studying Chinese."})
    r = client.post("/api/anki/send", json={}).get_json()
    assert r["updated"] == 1 and r["added"] == 0 and len(anki.notes) == 1
    assert next(iter(anki.notes.values()))["fields"]["Extra"] == "I like studying Chinese."


def test_a_note_deleted_in_anki_is_added_again(setup):
    client, settings, anki, _ = setup
    turn_on(client)
    card = mine_word(client)
    client.post("/api/anki/send", json={})
    anki.notes.clear()
    client.patch(f"/api/cards/{card['id']}", json={"english": "changed"})
    r = client.post("/api/anki/send", json={}).get_json()
    assert r["added"] == 1 and len(anki.notes) == 1


def test_card_helper_needs_ai_and_validates_its_answer(setup):
    client, settings, _, answers = setup
    r = client.post("/api/card-helper", json={"description": "cloze with pictures"})
    assert r.status_code == 400 and r.get_json()["code"] == "no_ai"
    client.put(
        "/api/settings",
        json={"ai": {"enabled": True, "provider": "ollama", "base_url": "http://localhost:11434/v1",
                     "model": "qwen3:8b"}},
    )  # fmt: skip
    answers["text"] = json.dumps(
        {"card_types": {"cloze": True, "listening": "yes"}, "cloze_layout": "multi",
         "screenshots": True, "explanation": "Cloze cards with a picture."}
    )  # fmt: skip
    r = client.post("/api/card-helper", json={"description": "cloze with pictures"}).get_json()
    assert r["card_types"] == {
        "listening": False, "reading": False, "vocab_recognition": False,
        "vocab_production": False, "cloze": True,
    }  # fmt: skip
    assert r["cloze_layout"] == "multi" and r["screenshots"] is True
    assert settings.card_types["cloze"] is False  # suggested, not applied


def test_card_helper_refuses_an_all_off_answer():
    with pytest.raises(ai.AIError):
        ai.recommend_format(
            ai.Provider("openai", "https://x", "m"),
            "nothing",
            send=lambda p, t: '{"card_types": {}}',
        )
