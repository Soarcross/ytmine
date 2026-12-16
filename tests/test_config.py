"""Settings: the first run, older installs without languages, and saving and loading."""

import json

import pytest

from ytmine.config import DEFAULT_DECK_NAMES, Settings


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    for name in ("data", "cache", "config"):
        monkeypatch.setenv(f"YTMINE_{name.upper()}_DIR", str(tmp_path / name))
    return tmp_path


def test_a_first_run_has_no_languages(dirs):
    settings = Settings.load()
    assert settings.languages == []
    assert settings.config_file == dirs / "config" / "config.json"
    assert settings.data_dir == dirs / "data"


def test_an_existing_config_without_languages_means_chinese(dirs):
    (dirs / "config").mkdir()
    (dirs / "config" / "config.json").write_text(json.dumps({"padding": 0.5}), encoding="utf-8")
    settings = Settings.load()
    assert settings.languages == ["zh"] and settings.padding == 0.5


def test_existing_history_without_a_config_means_chinese(dirs):
    (dirs / "data").mkdir()
    (dirs / "data" / "mined_history.json").write_text('{"cards": []}', encoding="utf-8")
    assert Settings.load().languages == ["zh"]


def test_an_unreadable_config_still_counts_as_an_existing_install(dirs):
    (dirs / "config").mkdir()
    (dirs / "config" / "config.json").write_text("{not json", encoding="utf-8")
    assert Settings.load().languages == ["zh"]


def test_languages_are_read_in_a_fixed_order_and_unknown_ones_dropped(dirs):
    (dirs / "config").mkdir()
    (dirs / "config" / "config.json").write_text(
        json.dumps({"languages": ["ja", "xx", "zh", "ja"]}), encoding="utf-8"
    )
    assert Settings.load().languages == ["zh", "ja"]


def test_an_empty_languages_list_stays_empty(dirs):
    (dirs / "config").mkdir()
    (dirs / "config" / "config.json").write_text('{"languages": []}', encoding="utf-8")
    assert Settings.load().languages == []


def test_save_and_load_round_trip(dirs):
    settings = Settings.load()
    settings.languages = ["ja", "zh"]
    settings.deck_name = "My Mandarin"
    settings.deck_names = {"ja": "My Japanese"}
    settings.custom_send = {"enabled": True, "model": "M", "deck": "D", "fields": {"Front": "{x}"}}
    settings.custom_sends = {
        "ja": {"enabled": True, "model": "Lapis", "deck": "J", "fields": {"Word": "{word}"}}
    }
    settings.dictionaries = [
        {
            "id": "0123456789ab",
            "title": "JMdict",
            "enabled": False,
            "entries": 5,
            "lang": "ja",
            "roles": ["terms", "kanji"],
        }  # fmt: skip
    ]
    settings.save_card_settings()

    again = Settings.load()
    assert again.languages == ["zh", "ja"]  # saved as listed, read in the fixed order
    assert again.deck_for("zh") == "My Mandarin" and again.deck_for("ja") == "My Japanese"
    assert again.custom_send_for("zh") == settings.custom_send
    assert again.custom_send_for("ja") == settings.custom_sends["ja"]
    assert again.dictionaries == settings.dictionaries
    assert not (dirs / "config" / "config.json.tmp").exists()


def test_save_keeps_keys_it_does_not_know(dirs):
    (dirs / "config").mkdir()
    path = dirs / "config" / "config.json"
    path.write_text(json.dumps({"something_else": 1, "padding": 0.4}), encoding="utf-8")
    settings = Settings.load()
    settings.save_card_settings()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["something_else"] == 1 and saved["languages"] == ["zh"]


def test_default_deck_names_and_custom_send(dirs):
    settings = Settings.load()
    assert settings.deck_for("zh") == DEFAULT_DECK_NAMES["zh"] == "ytmine Mandarin"
    assert settings.deck_for("ja") == "ytmine Japanese"
    send = settings.custom_send_for("ja")
    assert send == {"enabled": False, "model": "", "deck": "", "fields": {}}
    send["fields"]["x"] = "y"  # a copy, not shared
    assert settings.custom_send_for("ja")["fields"] == {}
    assert settings.custom_send_for("zh") is settings.custom_send


def test_set_deck_and_custom_send_per_language(dirs):
    settings = Settings.load()
    settings.set_deck("ja", "J")
    settings.set_deck("zh", "Z")
    assert (settings.deck_for("ja"), settings.deck_for("zh"), settings.deck_name) == ("J", "Z", "Z")
    settings.set_custom_send("ja", {"enabled": True})
    assert settings.custom_sends == {"ja": {"enabled": True}}
    assert settings.custom_send == {"enabled": False, "model": "", "deck": "", "fields": {}}


def test_a_blank_or_unknown_deck_name_is_ignored(dirs):
    (dirs / "config").mkdir()
    (dirs / "config" / "config.json").write_text(
        json.dumps({"deck_names": {"ja": "  ", "xx": "X", "zh": 5}}), encoding="utf-8"
    )
    settings = Settings.load()
    assert settings.deck_names == {} and settings.deck_for("ja") == "ytmine Japanese"


def test_bad_custom_sends_are_cleaned(dirs):
    (dirs / "config").mkdir()
    (dirs / "config" / "config.json").write_text(
        json.dumps(
            {
                "custom_sends": {
                    "ja": {"enabled": "yes", "model": "M", "fields": {"a": "b", "c": 3}},
                    "xx": {"enabled": True},
                    "zh": "nope",
                }
            }
        ),
        encoding="utf-8",
    )
    assert Settings.load().custom_sends == {
        "ja": {"enabled": False, "model": "M", "deck": "", "fields": {"a": "b"}}
    }


def test_dictionary_records_are_validated(dirs):
    (dirs / "config").mkdir()
    good = {"id": "0123456789ab", "title": "T", "lang": "ja", "roles": ["pitch"]}
    records = [
        good,
        {"id": "aaaaaaaaaaaa", "lang": "xx", "roles": []},  # unknown language: Chinese
        {"id": "../../etc/passwd"},  # the id names a file
        {"id": "ABCDEF123456"},
        "junk",
    ]
    (dirs / "config" / "config.json").write_text(
        json.dumps({"dictionaries": records}), encoding="utf-8"
    )
    loaded = Settings.load().dictionaries
    assert [d["id"] for d in loaded] == ["0123456789ab", "aaaaaaaaaaaa"]
    assert loaded[0] == {**good, "enabled": True, "entries": None}
    assert loaded[1]["lang"] == "zh" and loaded[1]["roles"] == ["terms"]
    assert loaded[1]["title"] == "aaaaaaaaaaaa"


def test_dictionaries_without_a_language_are_chinese(dirs):
    # saved before there were two languages
    (dirs / "config").mkdir()
    (dirs / "config" / "config.json").write_text(
        json.dumps({"dictionaries": [{"id": "0123456789ab", "title": "Old"}]}), encoding="utf-8"
    )
    old = Settings.load().dictionaries[0]
    assert old["lang"] == "zh" and old["roles"] == ["terms"]
