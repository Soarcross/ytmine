"""The Japanese language module, on recorded Sudachi output and tiny dictionaries."""

import pytest

import ja_stub
from ytmine.lang import get_language
from ytmine.lang.ja import Japanese, furigana, hiragana

LONG = "昨日は何も食べられなかったので、お腹が空いています。"


@pytest.fixture
def ja(tmp_path):
    return ja_stub.japanese(tmp_path / "dicts", tmp_path)


@pytest.fixture
def bare():
    """No word data and no dictionaries at all."""
    return Japanese()


# -- furigana -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "surface, reading, expected",
    [
        ("食べる", "たべる", [("食", "た"), ("べる", "")]),
        ("お願い", "おねがい", [("お", ""), ("願", "ねが"), ("い", "")]),
        ("日本", "にほん", [("日本", "にほん")]),
        ("振り返る", "ふりかえる", [("振", "ふ"), ("り", ""), ("返", "かえ"), ("る", "")]),
        ("人々", "ひとびと", [("人々", "ひとびと")]),
        ("ひらがな", "ひらがな", [("ひらがな", "")]),
        ("食べる", "", [("食べる", "")]),
        ("カタカナ", "かたかな", [("カタカナ", "")]),
        ("食べる", "のむ", [("食べる", "のむ")]),  # cannot be lined up: all over the word
        ("", "", [("", "")]),
    ],
)
def test_furigana(surface, reading, expected):
    assert furigana(surface, reading) == expected


def test_furigana_matches_katakana_in_the_surface_against_hiragana():
    assert furigana("食べテ", "たべて") == [("食", "た"), ("べテ", "")]
    assert hiragana("カタカナ") == "かたかな"


# -- words -------------------------------------------------------------------------------


def test_an_inflected_verb_is_one_word_with_its_dictionary_form(ja):
    words = {w.text: w for w in ja.words(LONG)}
    assert "食べられなかった" in words
    assert words["食べられなかった"].base == "食べる"
    assert words["空いています"].base == "空く"
    assert ja.segment("食べられなかった") == ["食べられなかった"]


def test_node_is_not_split_into_no_and_de(ja):
    assert "ので" in ja.segment(LONG)
    assert "の" not in ja.segment(LONG)


def test_copula_stays_its_own_word(ja):
    assert ja.segment("私は学生です。") == ["私", "は", "学生", "です", "。"]


def test_compounds_listed_in_a_dictionary_are_joined(ja):
    assert ja.segment("日本語を勉強しています。")[:2] == ["日本語", "を"]
    assert ja.segment("三人います")[0] == "三人"


def test_compounds_need_a_dictionary_that_lists_them(tmp_path):
    lang = Japanese()
    lang.use_data(ja_stub.StubSudachi())
    assert lang.segment("日本語") == ["日本", "語"]  # as Sudachi gave it
    with_dicts = ja_stub.japanese(tmp_path / "d", tmp_path)
    assert with_dicts.segment("日本語") == ["日本語"]
    assert with_dicts.reading("日本語") == "にほんご"


def test_joined_tokens_always_equal_the_text(ja, bare):
    texts = [
        LONG, "私は学生です。", "気を付けてください。", "電話をかけた", "", " ", "  ",
        "😀", "食べる😀食べる", "ＡＢＣ　１２３", "ｶﾀｶﾅ", "「こんにちは」", "...", "a b  c",
        "\n", "ー", "々", "한국어", "hello 世界",
    ]  # fmt: skip
    for lang in (ja, bare):
        for text in texts:
            assert "".join(lang.segment(text)) == text, text
            assert "".join(t[0] for t in lang.tokens(text)) == text, text
            for token in lang.tokens(text):
                assert "".join(piece for piece, _ in token[3]) == token[0], text


def test_without_word_data_text_falls_back_to_runs(bare):
    pieces = bare.segment("私はカタカナと日本語")
    assert "".join(pieces) == "私はカタカナと日本語"
    assert "カタカナ" in pieces and "日本語" in pieces
    assert bare.lookup("食べる") == []
    assert bare.expressions("気を付けてください。") == []
    assert bare.characters("食") == []
    assert bare.card_entries([]) == []
    assert bare.base_form("食べた", "食べた") is None


def test_tokens_carry_ruby_pieces_and_the_base_form(ja):
    tokens = {t[0]: t for t in ja.tokens(LONG)}
    assert tokens["昨日"][1:3] == ["きのう", True]
    assert tokens["昨日"][3] == [["昨日", "きのう"]]
    assert tokens["食べられなかった"][3][0] == ["食", "た"]
    assert tokens["食べられなかった"][4] == "食べる"
    assert tokens["は"][1] == "" and tokens["は"][2] is True
    assert tokens["。"][2] is False


def test_reading_of_a_token(ja):
    assert ja.reading("昨日") == "きのう"
    assert ja.reading("は") == ""
    assert ja.reading("私") == "わたし"  # not the formal わたくし


def test_reading_text_is_anki_furigana_notation(ja):
    assert ja.reading_text("私は学生です。") == "私[わたし]は 学生[がくせい]です。"
    assert ja.reading_text("電話をかけた") == "電話[でんわ]をかけた"
    out = ja.reading_text(LONG)
    assert out.startswith("昨日[きのう]は ")
    assert "食[た]べられなかったので、" in out
    assert ja.reading_text("") == ""


def test_base_form(ja):
    assert ja.base_form(LONG, "食べられなかった") == "食べる"
    assert ja.base_form(LONG, "空いています") == "空く"
    assert ja.base_form(LONG, "昨日") is None  # already its own dictionary form
    assert ja.base_form(LONG, "ありません") is None  # not in the text
    assert ja.base_form(LONG, "食べられ") is None  # cuts through a word


# -- dictionary ------------------------------------------------------------------------


def test_lookup_by_the_dictionary_form_first(ja):
    found = ja.lookup("食べられなかった")
    assert [e.headword for e in found] == ["食べる"]
    assert found[0].definitions == ("to eat",)
    assert ja.lookup("食べられなかった", base="食べる")[0].headword == "食べる"


def test_lookup_adds_pitch_and_frequency(ja):
    entry = ja.lookup("食べる")[0]
    assert entry.pitch == (2,)
    assert entry.frequency == (("JPDB [test]", "311"),)
    assert entry.to_dict()["pitch"] == [2]
    assert entry.to_dict()["frequency"] == [["JPDB [test]", "311"]]
    plain = ja.lookup("私")[0]
    assert plain.pitch == () and plain.frequency == ()
    assert "pitch" not in plain.to_dict() and "frequency" not in plain.to_dict()


def test_lookup_prefers_the_reading_sudachi_gives(ja):
    assert ja.lookup("私")[0].reading == "わたし"


def test_lookup_of_an_unknown_word_is_empty(ja):
    assert ja.lookup("存在しない") == []
    assert ja.lookup("") == []


def test_expressions_match_the_inflected_form(ja):
    found = ja.expressions("気を付けてください。")
    assert [(s.start, s.end, s.text) for s in found] == [(0, 5, "気を付けて")]
    assert found[0].entries[0].headword == "気を付ける"
    assert found[0].entries[0].kind == "expression"
    assert ja.expressions("") == []
    assert ja.expressions("私は学生です。") == []  # particles side by side are not expressions


def test_card_entries_come_from_one_dictionary(ja):
    from dataclasses import replace

    first = ja.lookup("食べる")[0]
    entries = [replace(first, source="A"), replace(first, source="B"), replace(first, source="A")]
    assert [e.source for e in ja.card_entries(entries)] == ["A", "A"]
    grammar = replace(first, kind="grammar", source="G")
    assert ja.card_entries([grammar]) == []
    assert ja.card_entries([grammar, replace(first, source="B")])[0].source == "B"


def test_characters(ja):
    chars = ja.characters("食べる")
    assert chars == [
        {
            "character": "食",
            "onyomi": ["ショク"],
            "kunyomi": ["た.べる"],
            "meanings": ["eat", "food"],
        }
    ]
    assert ja.characters("たべる") == []
    assert ja.characters("") == []


def test_dictionary_status_states(tmp_path, bare):
    assert bare.dictionary_status() == {"state": "none", "error": None}
    assert bare.data_status()["state"] == "none"
    assert bare.wait_ready(0) is False

    class Loading(ja_stub.StubSudachi):
        is_ready = False

        def status(self):
            return {"state": "loading", "error": None, "received": 1, "total": 2}

        def wait(self, timeout=None):
            return False

    lang = Japanese()
    lang.use_data(Loading())
    assert lang.dictionary_status()["state"] == "loading"
    assert lang.wait_ready(0) is False

    class Broken(Loading):
        def status(self):
            return {"state": "unavailable", "error": "no network", "received": 0, "total": 0}

    lang.use_data(Broken())
    assert lang.dictionary_status()["error"] == "no network"

    # word data there, but no dictionary imported yet
    lang = Japanese()
    lang.use_data(ja_stub.StubSudachi())
    status = lang.dictionary_status()
    assert status["state"] == "unavailable" and "Dictionaries" in status["error"]

    ready = ja_stub.japanese(tmp_path / "d", tmp_path)
    assert ready.dictionary_status() == {"state": "ready", "error": None}
    assert ready.wait_ready(0) is True


def test_dictionary_status_needs_an_enabled_terms_dictionary(ja):
    for item in ja.user_dictionaries.listing:
        if "terms" in item["roles"]:
            item["enabled"] = False
    assert ja.dictionary_status()["state"] == "unavailable"
    assert ja.lookup("食べる") == []


def test_words_follow_changes_to_the_dictionaries(tmp_path):
    lang = ja_stub.japanese(tmp_path / "d", tmp_path)
    assert lang.segment("日本語") == ["日本語"]
    for item in lang.user_dictionaries.listing:
        item["enabled"] = False
    assert lang.segment("日本語") == ["日本", "語"]  # the cache follows the dictionaries


def test_registry_gives_one_shared_instance():
    assert get_language("ja") is get_language("ja")
    assert get_language("ja").code == "ja" and get_language("ja").reading_name == "Furigana"


def test_a_caption_row_that_repeats_the_other_in_kana_is_dropped():
    lang = Japanese()
    both = "皆さんは朝起きたら何をしますか\nみなさんは　あさおきたら　なにをしますか"
    assert lang.clean_caption(both) == "皆さんは朝起きたら何をしますか"
    two_parts = "今日は寒いから\nコートをきてください"
    assert lang.clean_caption(two_parts) == two_parts
    assert lang.clean_caption("すごい\nほんとう") == "すごい\nほんとう"


def test_sentence_openers_are_one_word_only_at_the_start(tmp_path):
    lang = ja_stub.japanese(tmp_path / "d", tmp_path)
    assert lang.segment("だから朝は起きます")[0] == "だから"
    assert lang.segment("雨だから行かない")[:3] == ["雨", "だ", "から"]


def test_the_reading_of_nani_depends_on_what_follows(tmp_path):
    lang = ja_stub.japanese(tmp_path / "d", tmp_path)
    assert lang.reading_text("何をしますか").startswith("何[なに]")
    assert lang.reading_text("何ですか").startswith("何[なん]")
    assert lang.reading_text("何人いますか").startswith("何人[なんにん]")


def test_a_kana_row_with_a_slip_is_still_dropped():
    rows = (
        "だから朝はコップ一杯の水を必ず飲みます\n"
        "だから　あさは　コップ　いっぱい　の　みずを　のみます"
    )
    assert "\n" not in Japanese().clean_caption(rows)
