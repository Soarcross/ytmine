# ruff: noqa: E501, F811 - fixtures are imported from other test modules
"""The AI sense step: prompt, answer checking, cache, and the app running it after mining."""

import json
import time

import pytest

from test_app_notes_v2 import ZH
from ytmine import ai
from ytmine.app import Services, create_app
from ytmine.config import Settings
from ytmine.fetch import VideoData

XING = [
    {"headword": "行", "alt_form": "", "reading": "xíng", "definitions": ["to walk", "OK"], "kind": "word"},
    {"headword": "行", "alt_form": "", "reading": "háng", "definitions": ["row"], "kind": "word"},
]  # fmt: skip
PROVIDER = ai.Provider("openai", "https://example.test/v1", "m")


def test_the_prompt_numbers_every_sense_with_its_reading():
    prompt = ai.build_prompt("这个办法不行", "行", 5, XING)
    assert "0. xíng: to walk\n1. xíng: OK\n2. háng: row" in prompt
    assert "character offset 5" in prompt


def test_a_good_answer_becomes_a_sense_record():
    answer = '<think>hmm</think>Sure: {"sense": 1, "gloss": "all right", "hint": "fine, okay then", "pinyin": "XÍNG", "note": ""}'
    sense = ai.parse_answer(answer, XING)
    assert sense == {
        "sense": 1, "definition": "OK", "gloss": "all right", "hint": "fine, okay then",
        "pinyin": "xíng", "note": "",
    }  # fmt: skip


def test_a_made_up_reading_or_index_is_not_trusted():
    sense = ai.parse_answer('{"sense": 9, "gloss": "line", "pinyin": "zzz"}', XING)
    assert sense["sense"] == -1 and sense["definition"] == "line" and sense["pinyin"] == ""
    sense = ai.parse_answer('{"sense": 2, "gloss": "", "pinyin": "nope"}', XING)
    assert sense["pinyin"] == "háng"  # falls back to the chosen sense's reading


def test_unusable_answers_raise():
    for answer in ("no json here", "[1, 2]", '{"sense": -1, "gloss": ""}'):
        with pytest.raises(ai.AIError):
            ai.parse_answer(answer, XING)


def test_hints_are_cut_to_three_words():
    sense = ai.parse_answer('{"sense": 0, "hint": "one two three four"}', XING)
    assert sense["hint"] == "one two three"


def test_answers_are_cached(tmp_path):
    calls = []

    def send(provider, prompt):
        calls.append(prompt)
        return '{"sense": 1, "gloss": "all right"}'

    cache = ai.SenseCache(tmp_path / "c.json")
    first = ai.pick_sense(PROVIDER, "不行", "行", 1, XING, cache=cache, send=send)
    again = ai.pick_sense(
        PROVIDER, "不行", "行", 1, XING, cache=ai.SenseCache(tmp_path / "c.json"), send=send
    )
    assert first == again and len(calls) == 1
    assert first["source"] == "m"


def test_base_urls_must_be_https_or_this_computer():
    assert ai.check_base_url("https://api.openai.com/v1") is None
    assert ai.check_base_url("http://localhost:11434/v1") is None
    assert ai.check_base_url("http://example.com/v1")
    assert ai.check_base_url("file:///etc/passwd")


def test_provider_needs_enabled_url_and_model():
    assert (
        ai.Provider.from_settings({"enabled": False, "base_url": "https://x", "model": "m"}) is None
    )
    p = ai.Provider.from_settings(
        {"enabled": True, "provider": "anthropic", "base_url": "https://x/v1/", "model": "m"}
    )
    assert p.kind == "anthropic" and p.base_url == "https://x/v1"


# -- in the app ---------------------------------------------------------------------------


@pytest.fixture
def app_env(tmp_path, fixture_text):
    from ytmine.lang import get_language
    from ytmine.lang.cedict import build_database

    audio = tmp_path / "audio.webm"
    audio.write_bytes(b"x")
    settings = Settings(
        data_dir=tmp_path / "data", cache_dir=tmp_path / "cache", config_file=tmp_path / "c.json"
    )
    build_database(fixture_text("cedict_mini.txt"), settings.cache_dir / "cedict" / "cedict.sqlite")
    sent = []

    def ask(provider, prompt):
        if "fail" in sent:
            raise ai.AIError("provider down")
        sent.append(prompt)
        return json.dumps({"sense": 0, "gloss": "to study", "hint": "study", "pinyin": "xué xí"})

    services = Services(
        fetch_video=lambda url, cache, languages: VideoData("abcdefghijk", "T", 60.0, ZH, "manual"),
        download_audio=lambda vid, cache: audio,
        cut_clip=lambda ffmpeg, source, dest, start, length: dest.write_bytes(b"mp3"),
        find_ffmpeg=lambda: "ffmpeg",
        ask_ai=ask,
    )
    client = create_app(settings, services).test_client()
    get_language("zh").wait_ready(10)
    return client, settings, sent


def turn_on(client):
    return client.put(
        "/api/settings",
        json={"ai": {"enabled": True, "provider": "openai", "base_url": "https://api.openai.com/v1",
                     "model": "gpt-4.1-mini", "api_key": "sk-test"}},
    )  # fmt: skip


def mine_xuexi(client):
    data = client.post("/api/load", json={"url": "https://youtu.be/abcdefghijk"}).get_json()
    tokens = data["lines"][0]["tokens"]
    index = next(i for i, t in enumerate(tokens) if t[0] == "学习")
    return client.post(
        "/api/mine", json={"line_index": 0, "target_index": index, "target_text": "学习"}
    ).get_json()


def wait_sense(client, card_id):
    for _ in range(100):
        card = next(c for c in client.get("/api/cards").get_json()["cards"] if c["id"] == card_id)
        if card.get("sense_state") != "pending":
            return card
        time.sleep(0.05)
    return card


def test_settings_never_return_the_key(app_env):
    client, settings, _ = app_env
    assert turn_on(client).status_code == 200
    view = client.get("/api/settings").get_json()
    assert view["ai"]["has_key"] is True and "api_key" not in view["ai"]
    assert settings.ai["api_key"] == "sk-test"
    # Leaving the key out keeps it.
    client.put("/api/settings", json={"ai": {"model": "other"}})
    assert settings.ai["api_key"] == "sk-test" and settings.ai["model"] == "other"


def test_settings_reject_a_plain_http_remote_address(app_env):
    client, *_ = app_env
    r = client.put("/api/settings", json={"ai": {"base_url": "http://example.com/v1"}})
    assert r.status_code == 400


def test_mining_with_ai_on_saves_the_sense(app_env):
    client, _, sent = app_env
    turn_on(client)
    card = mine_xuexi(client)
    # The fake provider answers at once, so the thread may finish before the reply is built.
    assert card["sense_state"] in ("pending", "done")
    card = wait_sense(client, card["id"])
    assert card["sense_state"] == "done"
    assert (
        card["target_sense"]["definition"] == "to study; to learn"
        and card["target_sense"]["hint"] == "study"
    )
    assert "我喜欢学习中文" in sent[0]


def test_mining_with_ai_off_sends_nothing(app_env):
    client, _, sent = app_env
    card = mine_xuexi(client)
    assert "sense_state" not in card
    time.sleep(0.1)
    assert sent == []


def test_a_failing_provider_marks_the_card_and_can_be_retried(app_env):
    client, _, sent = app_env
    turn_on(client)
    sent.append("fail")  # the fake provider fails while this marker is in the list
    card = wait_sense(client, mine_xuexi(client)["id"])
    assert card["sense_state"] == "error" and "down" in card["sense_error"]
    sent.remove("fail")
    retried = client.post(f"/api/cards/{card['id']}/sense").get_json()
    assert retried["sense_state"] == "done" and retried["sense_error"] is None


def test_ai_test_route_reports_the_sample(app_env):
    client, *_ = app_env
    assert client.post("/api/ai/test").status_code == 400
    turn_on(client)
    r = client.post("/api/ai/test").get_json()
    assert r["word"] == "行" and r["sense"]["definition"]
