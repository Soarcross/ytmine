# ruff: noqa: E501, F811 - fixtures are imported from other test modules
"""Imported Yomitan dictionaries: parsing, lookups, and the app's import routes."""

import io
import json
import zipfile

import pytest

import ja_stub
from test_app_notes_v2 import anki, env  # noqa: F401 - pytest fixtures
from ytmine.lang.userdict import (
    DictionaryImportError,
    UserDictionaries,
    describe,
    glosses,
    import_yomitan,
)


def make_zip(path, index=None, banks=None):
    index = {"title": "Test Dict", "format": 3, "revision": "1"} if index is None else index
    banks = banks if banks is not None else {
        "term_bank_1.json": [
            ["行", "xíng", "", "", 0, ["OK", {"type": "text", "text": "capable"}], 1, ""],
            ["行", "háng", "", "", 0, [{"type": "structured-content", "content": [
                {"tag": "li", "content": "row"}, {"tag": "li", "content": "profession"},
                {"tag": "img", "path": "x.png"}]}], 2, ""],
            ["空", "", "", "", 0, [], 3, ""],
        ]
    }  # fmt: skip
    with zipfile.ZipFile(path, "w") as z:
        if index is not False:
            z.writestr("index.json", json.dumps(index))
        for name, rows in banks.items():
            z.writestr(name, json.dumps(rows, ensure_ascii=False))
    return path


def test_glossary_items_are_flattened_to_text():
    assert glosses(["a", {"type": "text", "text": "b"}, {"type": "image"}]) == ["a", "b"]
    content = {
        "type": "structured-content",
        "content": [{"tag": "li", "content": "x"}, {"tag": "li", "content": ["y", " z"]}],
    }
    assert glosses([content]) == ["x; y z"]


def test_import_and_lookup(tmp_path):
    info = import_yomitan(make_zip(tmp_path / "d.zip"), tmp_path / "dicts")
    assert info["title"] == "Test Dict" and info["entries"] == 2  # the empty entry is skipped
    listing = [{"id": info["id"], "title": "Test Dict", "enabled": True}]
    found = UserDictionaries(tmp_path / "dicts", listing).lookup("行")
    assert [(e.reading, e.definitions, e.source) for e in found] == [
        ("xíng", ("OK", "capable"), "Test Dict"),
        ("háng", ("row; profession",), "Test Dict"),
    ]
    listing[0]["enabled"] = False
    assert UserDictionaries(tmp_path / "dicts", listing).lookup("行") == []


def test_format_1_rows_put_glosses_at_the_end(tmp_path):
    z = make_zip(
        tmp_path / "v1.zip",
        index={"title": "Old", "version": 1},
        banks={"term_bank_1.json": [["好", "hǎo", "", "", 0, "good", "fine"]]},
    )
    info = import_yomitan(z, tmp_path / "dicts")
    found = UserDictionaries(tmp_path / "dicts", [{"id": info["id"]}]).lookup("好")
    assert found[0].definitions == ("good", "fine")


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"index": False}, "index.json"),
        ({"banks": {}}, "term banks"),
        ({"banks": {"term_bank_1.json": [["空", "", "", "", 0, [], 1, ""]]}}, "usable"),
    ],
)
def test_bad_dictionaries_are_refused(tmp_path, kwargs, message):
    with pytest.raises(DictionaryImportError, match=message):
        import_yomitan(make_zip(tmp_path / "bad.zip", **kwargs), tmp_path / "dicts")
    assert (
        not list((tmp_path / "dicts").glob("*.sqlite")) if (tmp_path / "dicts").exists() else True
    )


def test_not_a_zip(tmp_path):
    path = tmp_path / "x.zip"
    path.write_text("hello")
    with pytest.raises(DictionaryImportError, match="not a zip"):
        import_yomitan(path, tmp_path / "dicts")


def test_import_route_adds_entries_ahead_of_cedict(env, tmp_path):  # noqa: F811
    client, settings, config_file = env
    data = make_zip(tmp_path / "d.zip").read_bytes()
    r = client.post(
        "/api/dictionaries",
        data={"file": (io.BytesIO(data), "dict.zip")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 201
    dict_id = r.get_json()["added"]["id"]
    entries = client.get("/api/lookup?q=行").get_json()["entries"]
    assert entries[0]["source"] == "Test Dict" and entries[-1]["source"] == ""
    assert dict_id in config_file.read_text(encoding="utf-8")

    client.patch(f"/api/dictionaries/{dict_id}", json={"enabled": False})
    assert all(e["source"] == "" for e in client.get("/api/lookup?q=行").get_json()["entries"])

    assert client.delete(f"/api/dictionaries/{dict_id}").status_code == 200
    assert client.get("/api/dictionaries").get_json()["dictionaries"] == []


def test_import_route_refuses_junk(env):  # noqa: F811
    client, *_ = env
    r = client.post(
        "/api/dictionaries",
        data={"file": (io.BytesIO(b"nope"), "x.zip")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 422


# -- language, roles and the Japanese shapes ----------------------------------------------


def japanese_row(term, reading, glossary, tags="", score=0):
    return [term, reading, tags, "", score, glossary, 1, ""]


def test_import_reports_language_and_roles(tmp_path):
    info = import_yomitan(ja_stub.jmdict_zip(tmp_path / "j.zip"), tmp_path / "d")
    assert info["lang"] == "ja" and info["roles"] == ["terms"]
    chinese = import_yomitan(make_zip(tmp_path / "c.zip"), tmp_path / "d")
    assert chinese["lang"] == "zh" and chinese["roles"] == ["terms"]
    assert import_yomitan(make_zip(tmp_path / "c2.zip"), tmp_path / "d", lang="ja")["lang"] == "ja"


def test_language_comes_from_the_index_or_from_the_headwords(tmp_path):
    rows = {"term_bank_1.json": [["学生", "xuésheng", "", "", 0, ["student"], 1, ""]]}
    declared = make_zip(tmp_path / "a.zip", {"title": "X", "sourceLanguage": "ja"}, rows)
    assert describe(declared)["lang"] == "ja"
    cmn = make_zip(tmp_path / "b.zip", {"title": "X", "sourceLanguage": "cmn"}, rows)
    assert describe(cmn)["lang"] == "zh"
    kana = {"term_bank_1.json": [japanese_row("食べる", "たべる", ["to eat"])]}
    assert describe(make_zip(tmp_path / "c.zip", None, kana))["lang"] == "ja"
    # kana in a Chinese dictionary's definitions say nothing
    odd = {"term_bank_1.json": [["学生", "xuésheng", "", "", 0, ["a student, ガクセイ"], 1, ""]]}
    assert describe(make_zip(tmp_path / "d.zip", None, odd))["lang"] == "zh"


@pytest.mark.parametrize(
    "title, roles",
    [
        ("JMdict (English)", ["terms"]),
        ("JMnedict", ["names"]),
        ("日本語文法辞典", ["grammar"]),
        ("Grammar of Things", ["grammar"]),
    ],
)
def test_roles_follow_the_title(tmp_path, title, roles):
    zip_path = ja_stub.write_zip(
        tmp_path / "x.zip", title, term=[japanese_row("食べる", "たべる", ["to eat"])]
    )
    assert describe(zip_path)["roles"] == roles
    assert import_yomitan(zip_path, tmp_path / "d")["roles"] == roles


def test_structured_content_keeps_the_glossary_and_drops_the_examples(tmp_path):
    info = import_yomitan(ja_stub.jmdict_zip(tmp_path / "j.zip"), tmp_path / "d")
    dicts = UserDictionaries(tmp_path / "d", [{**info, "enabled": True}], "ja")
    found = dicts.lookup("食べる")
    assert found[0].definitions == ("to eat",)
    assert all("例文" not in d for e in found for d in e.definitions)


def test_structured_content_without_a_marked_glossary_is_flattened():
    content = {"type": "structured-content", "content": [
        {"tag": "li", "content": "to eat"},
        {"tag": "img", "path": "p.png"}, {"tag": "rt", "content": "たべる"}]}  # fmt: skip
    assert glosses([content]) == ["to eat"]
    assert glosses("plain") == ["plain"]
    assert glosses([{"type": "text", "text": ""}, 5, None]) == []


def test_grammar_dictionaries_keep_only_the_marked_meaning(tmp_path):
    long = "[接続] 動詞て形\n[意味] 〜してもよい。許可を表す。\n[例文] 食べてもいい。"
    rows = [
        japanese_row("てもいい", "てもいい", [long]),
        japanese_row("ながら", "ながら", ["while"]),
    ]
    zip_path = ja_stub.write_zip(tmp_path / "g.zip", "日本語文法", term=rows)
    info = import_yomitan(zip_path, tmp_path / "d")
    dicts = UserDictionaries(tmp_path / "d", [{**info, "enabled": True}], "ja")
    found = dicts.lookup("てもいい", roles=("grammar",))
    assert found[0].definitions == ("〜してもよい。許可を表す。",)
    assert found[0].kind == "grammar"
    assert dicts.lookup("ながら", roles=("grammar",))[0].definitions == ("while",)
    assert dicts.lookup("てもいい") == []  # grammar is not a terms dictionary


def _meta_dictionary(tmp_path, rows, title="Meta"):
    zip_path = ja_stub.write_zip(tmp_path / f"{title}.zip", title, term_meta=rows)
    info = import_yomitan(zip_path, tmp_path / "d")
    return info, UserDictionaries(tmp_path / "d", [{**info, "enabled": True}], "ja")


@pytest.mark.parametrize(
    "data, expected",
    [
        ({"reading": "たべる", "frequency": {"value": 311, "displayValue": "311㋕"}}, "311㋕"),
        ({"reading": "たべる", "frequency": {"value": 311}}, "311"),
        ({"reading": "たべる", "frequency": 311}, "311"),
        (311, "311"),
        ({"value": 311, "displayValue": "311"}, "311"),
        ("rank 311", "rank 311"),
    ],
)
def test_frequency_shapes(tmp_path, data, expected):
    info, dicts = _meta_dictionary(tmp_path, [["食べる", "freq", data]])
    assert info["roles"] == ["frequency"]
    assert dicts.frequency("食べる", "たべる") == (("Meta", expected),)


def test_frequency_picks_the_matching_reading_and_the_best_rank(tmp_path):
    rows = [
        ["空く", "freq", {"reading": "あく", "frequency": {"value": 900, "displayValue": "900"}}],
        ["空く", "freq", {"reading": "すく", "frequency": {"value": 50, "displayValue": "50"}}],
    ]
    _, dicts = _meta_dictionary(tmp_path, rows)
    assert dicts.frequency("空く", "あく")[0][1] == "900"
    assert dicts.frequency("空く", "すく")[0][1] == "50"
    assert dicts.frequency("空く", "")[0][1] == "50"
    assert dicts.frequency("無い", "ない") == ()


def test_unusable_frequency_rows_are_skipped(tmp_path):
    rows = [["食べる", "freq", {"frequency": {"value": "x"}}], ["a", "freq", [1]], [5, "freq", 1]]
    with pytest.raises(DictionaryImportError, match="usable"):
        _meta_dictionary(tmp_path, rows)


def test_pitch_positions(tmp_path):
    rows = [
        ["橋", "pitch", {"reading": "はし", "pitches": [{"position": 2}, {"position": 2}]}],
        ["端", "pitch", {"reading": "はし", "pitches": [{"position": 0}, {"position": -1}]}],
        ["箸", "pitch", {"reading": "はし", "pitches": [{"position": 1}, {"position": "x"}]}],
    ]
    info, dicts = _meta_dictionary(tmp_path, rows, "Pitch")
    assert info["roles"] == ["pitch"]
    assert dicts.pitch("橋", "はし") == (2,)  # repeated positions once
    assert dicts.pitch("端", "はし") == (0,)  # 0 means no drop
    assert dicts.pitch("箸", "はし") == (1,)
    assert dicts.pitch("橋", "ほし") == ()  # another reading
    assert dicts.pitch("橋", "") == (2,)
    assert dicts.pitch("無", "ない") == ()


def test_kanji_dictionary(tmp_path):
    info = import_yomitan(ja_stub.kanji_zip(tmp_path / "k.zip"), tmp_path / "d")
    assert info["roles"] == ["kanji"] and info["lang"] == "ja"
    dicts = UserDictionaries(tmp_path / "d", [{**info, "enabled": True}], "ja")
    assert dicts.kanji("食食") == [
        {
            "character": "食",
            "onyomi": ["ショク"],
            "kunyomi": ["た.べる"],
            "meanings": ["eat", "food"],
        }
    ]  # each character once
    assert dicts.kanji("学") == [] and dicts.kanji("") == []


def test_known_terms(tmp_path):
    info = import_yomitan(ja_stub.jmdict_zip(tmp_path / "j.zip"), tmp_path / "d")
    dicts = UserDictionaries(tmp_path / "d", [{**info, "enabled": True}], "ja")
    found = dicts.known_terms({"食べる", "日本語", "存在しない", "かもしれない", "たべる"})
    assert found["食べる"] == "たべる" and found["日本語"] == "にほんご"
    assert "存在しない" not in found
    assert "かもしれない" in found  # listed as かも知れない, usually written in kana
    assert "たべる" not in found  # only words usually written in kana count by reading
    assert dicts.known_terms(set()) == {}
    assert dicts.known_terms({"食べる"}, roles=("names",)) == {}


def test_user_dictionaries_only_see_their_own_language(tmp_path):
    ja_info = import_yomitan(ja_stub.jmdict_zip(tmp_path / "j.zip"), tmp_path / "d")
    zh_info = import_yomitan(make_zip(tmp_path / "c.zip"), tmp_path / "d")
    listing = [{**ja_info, "enabled": True}, {**zh_info, "enabled": True}]
    ja = UserDictionaries(tmp_path / "d", listing, "ja")
    zh = UserDictionaries(tmp_path / "d", listing, "zh")
    assert [d["id"] for d in ja.enabled()] == [ja_info["id"]]
    assert [d["id"] for d in zh.enabled()] == [zh_info["id"]]
    assert ja.version() == (ja_info["id"],)
    assert ja.lookup("行") == [] and zh.lookup("食べる") == []
    assert ja.lookup("食べる")[0].source == "JMdict [test]"
    # no "lang" in a record means Chinese
    assert [d["id"] for d in UserDictionaries(tmp_path / "d", [{"id": "x"}]).enabled()] == ["x"]
    assert UserDictionaries(tmp_path / "d", [{"id": "x"}], "ja").enabled() == []


def test_roles_filter_enabled(tmp_path):
    listing = [
        {"id": "a", "roles": ["terms"]},
        {"id": "b", "roles": ["pitch", "frequency"], "lang": "zh"},
        {"id": "c", "lang": "zh"},
        {"id": "d", "roles": ["terms"], "enabled": False},
    ]
    dicts = UserDictionaries(tmp_path, listing)
    assert [d["id"] for d in dicts.enabled("terms")] == ["a", "c"]
    assert [d["id"] for d in dicts.enabled("frequency")] == ["b"]
    assert [d["id"] for d in dicts.enabled()] == ["a", "b", "c"]


def test_a_homophone_is_listed_after_the_written_form_and_kana_words(tmp_path):
    info = import_yomitan(ja_stub.jmdict_zip(tmp_path / "j.zip"), tmp_path / "d")
    dicts = UserDictionaries(tmp_path / "d", [{**info, "enabled": True}], "ja")
    by_reading = dicts.lookup("かける", written="掛ける")
    assert [e.headword for e in by_reading][0] == "掛ける"
    assert {e.headword for e in by_reading} == {"掛ける", "賭ける"}
    assert dicts.lookup("空く")[0].reading == "すく"  # best score first
