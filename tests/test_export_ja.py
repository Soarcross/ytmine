"""Japanese note types: IDs, fields, pitch graphs, decks, mixed packages and Lapis."""

import json
import re
import sqlite3
import zipfile

import pytest

from ytmine import customsend, export, export_ja
from ytmine.export import ExportOptions, build_package
from ytmine.lang import get_language

ENTRY = {
    "headword": "食べる",
    "alt_form": "",
    "reading": "たべる",
    "definitions": ["to eat"],
    "kind": "word",
    "source": "JMdict",
    "pitch": [2],
    "frequency": [["JPDB", "311"]],
}
SENTENCE = "昨日は何も食べなかった"
FURIGANA = "昨日[きのう]は 何[なに]も 食[た]べなかった"


def ja_card(n=1, **overrides):
    card = {
        "id": f"vid{n:08d}x_{n}000",
        "note_v": 2,
        "lang": "ja",
        "video_id": f"vid{n:08d}x",
        "title": "日本の動画",
        "channel": "Some Channel",
        "start": float(n),
        "end": n + 2.0,
        "sentence": SENTENCE,
        "pinyin": FURIGANA,
        "english": "I ate nothing yesterday",
        "target": "食べなかった",
        "target_base": "食べる",
        "target_start": 5,
        "target_entries": [ENTRY],
        "target_kind": "word",
        "audio_file": f"clip{n}.mp3",
        "created_at": f"2026-01-0{n}T10:00:00",
    }
    card.update(overrides)
    return card


def zh_card(**overrides):
    card = {
        "id": "zhvid00000x_1000",
        "note_v": 2,
        "lang": "zh",
        "video_id": "zhvid00000x",
        "title": "A video",
        "channel": "Chan",
        "start": 1.0,
        "end": 3.0,
        "sentence": "我想食べる",
        "pinyin": "wǒ xiǎng",
        "english": "I want to eat",
        "target": "食べる",
        "target_start": 2,
        "target_entries": [
            {"headword": "食べる", "alt_form": "", "reading": "shí", "definitions": ["eat"]}
        ],
        "audio_file": "clipzh.mp3",
        "created_at": "2026-01-01T10:00:00",
    }
    card.update(overrides)
    return card


@pytest.fixture
def media(tmp_path):
    folder = tmp_path / "media"
    folder.mkdir()
    for name in ("clip1.mp3", "clip2.mp3", "clipzh.mp3"):
        (folder / name).write_bytes(b"x")
    return folder


@pytest.fixture
def ja():
    return get_language("ja")


def read_package(package, workdir):
    path = workdir / "p.apkg"
    workdir.mkdir(parents=True, exist_ok=True)
    package.write_to_file(str(path))
    with zipfile.ZipFile(path) as z:
        z.extract("collection.anki2", workdir)
        media = json.loads(z.read("media"))
    db = sqlite3.connect(workdir / "collection.anki2")
    notes = db.execute("select guid, mid, flds, tags, id from notes order by id").fetchall()
    cards = db.execute("select nid, ord, did from cards order by id").fetchall()
    decks = json.loads(db.execute("select decks from col").fetchone()[0])
    models = json.loads(db.execute("select models from col").fetchone()[0])
    db.close()
    return notes, cards, decks, models, media


def of_model(notes, model_id):
    return [n for n in notes if n[1] == model_id]


def named(names, note):
    return dict(zip(names, note[2].split("\x1f"), strict=True))


def all_notes(package):
    decks = package.decks if isinstance(package.decks, list) else [package.decks]
    return [n for d in decks for n in d.notes]


# -- pinned ids and names ------------------------------------------------------------


def test_ids_and_names_are_pinned():
    assert export_ja.SENTENCE_MODEL_ID == 1408236717
    assert export_ja.VOCAB_MODEL_ID == 1957410283
    assert export_ja.CLOZE_MODEL_ID == 1239675802
    assert export_ja.SENTENCES_DECK_ID == 1771546028
    assert export_ja.VOCAB_DECK_ID == 1090483625
    assert export_ja.CLOZE_DECK_ID == 1865302147
    assert export_ja.SENTENCE_NAME == "ytmine Japanese sentence"
    assert export_ja.VOCAB_NAME == "ytmine Japanese vocab"
    assert export_ja.CLOZE_NAME == "ytmine Japanese cloze"
    ja_ids = {
        export_ja.SENTENCE_MODEL_ID, export_ja.VOCAB_MODEL_ID, export_ja.CLOZE_MODEL_ID,
        export_ja.SENTENCES_DECK_ID, export_ja.VOCAB_DECK_ID, export_ja.CLOZE_DECK_ID,
    }  # fmt: skip
    zh_ids = {
        export.MODEL_ID, export.DECK_ID, export.SENTENCE_V2_MODEL_ID, export.VOCAB_MODEL_ID,
        export.SENTENCES_DECK_ID, export.VOCAB_DECK_ID, export.CLOZE_MODEL_ID,
        export.CLOZE_DECK_ID,
    }  # fmt: skip
    assert len(ja_ids) == 6 and not ja_ids & zh_ids


def test_field_lists():
    assert export_ja.SENTENCE_FIELDS == [
        "Sentence", "Audio", "Blanked", "Highlighted", "Target", "Reading", "Pitch", "Furigana",
        "English", "Definition", "Image", "Link", "ListeningCard", "ReadingCard",
    ]  # fmt: skip
    assert export_ja.VOCAB_FIELDS[:4] == ["Word", "Reading", "Pitch", "Frequency"]
    assert export_ja.CLOZE_FIELDS[0] == "Text" and "Frequency" in export_ja.CLOZE_FIELDS


def test_css_uses_japanese_fonts_and_the_wrapper_has_lang():
    assert export_ja.CSS_JA.index("Hiragino Sans") < export_ja.CSS_JA.index("sans-serif")
    assert "Noto Sans CJK SC" not in export_ja.CSS_JA.split("}")[0]
    assert "nightMode" in export_ja.CSS_JA
    for template in export_ja.SENTENCE_TEMPLATES + export_ja.VOCAB_TEMPLATES:
        assert 'lang="ja"' in template["qfmt"]
    assert "{{furigana:Furigana}}" in export_ja.SENTENCE_TEMPLATES[0]["afmt"]


# -- pitch ---------------------------------------------------------------------------


def highs(graph):
    """Which morae of a graph sit under the line, as a string like 'LHL'."""
    spans = re.findall(r'<span style="border-top:2px solid (\w+)[^"]*">([^<]+)</span>', graph)
    return "".join("H" if kind == "currentColor" else "L" for kind, _ in spans), [
        m for _, m in spans
    ]


def test_morae_keep_small_kana_with_the_previous_one():
    assert export_ja.morae("きょう") == ["きょ", "う"]
    assert export_ja.morae("がっこう") == ["が", "っ", "こ", "う"]
    assert export_ja.morae("コーヒー") == ["コ", "ー", "ヒ", "ー"]
    assert export_ja.morae("ほん") == ["ほ", "ん"]
    assert export_ja.morae("ファイル") == ["ファ", "イ", "ル"]


@pytest.mark.parametrize(
    ("reading", "drop", "shape"),
    [
        ("たべる", 0, "LHH"),
        ("たべる", 1, "HLL"),
        ("たべる", 2, "LHL"),
        ("たべる", 3, "LHH"),  # falls after the last mora: still high on all but the first
        ("さくら", 0, "LHH"),
        ("きょうと", 1, "HLL"),
        ("がっこう", 3, "LHH" + "L"),
        ("あたま", 3, "LHH"),
    ],
)
def test_pitch_shapes(reading, drop, shape):
    graph = export_ja.pitch_graph(reading, drop)
    got, parts = highs(graph)
    assert got == shape
    assert "".join(parts) == reading


def test_the_drop_is_marked_after_the_last_high_mora_only_when_it_falls():
    flat = export_ja.pitch_graph("たべる", 0)
    assert "border-right" not in flat
    falling = export_ja.pitch_graph("たべる", 2)
    assert falling.count("border-right") == 1
    assert re.search(r"border-right:2px solid currentColor\">べ<", falling)


def test_pitch_html_lists_each_position_with_its_number():
    entry = {"headword": "橋", "reading": "はし", "pitch": [0, 2, 1]}
    out = export_ja.pitch_html([entry])
    assert out.count('class="pitch"') == 3
    assert "[0]" in out and "[1]" in out and "[2]" in out
    assert export_ja.pitch_position([entry]) == "[0],[2],[1]"
    assert export_ja.pitch_html([{"headword": "x", "reading": "x"}]) == ""


def test_pitch_prefers_the_entry_with_the_chosen_reading():
    a = {"headword": "空く", "reading": "すく", "pitch": [0]}
    b = {"headword": "空く", "reading": "あく", "pitch": [2]}
    assert export_ja.pitch_position([a, b], "あく") == "[2]"
    assert export_ja.pitch_position([a, b]) == "[0]"


def test_frequency_helpers():
    entries = [{"frequency": [["JPDB", "311"], ["BCCWJ", "1,204"]]}]
    assert export_ja.frequency_text(entries) == "JPDB: 311, BCCWJ: 1,204"
    assert export_ja.frequency_number(entries) == "311"
    assert export_ja.frequency_number([{}]) == ""


# -- fields --------------------------------------------------------------------------


def test_sentence_fields(ja):
    fields = export_ja.sentence_fields(ja_card(), ja, ExportOptions())
    assert list(fields) == export_ja.SENTENCE_FIELDS
    assert fields["Furigana"] == FURIGANA
    assert fields["Reading"] == "たべる"
    assert "[2]" in fields["Pitch"]
    assert fields["Blanked"] == ('昨日は何も<span class="blank">[...]</span>')
    assert '<span class="hl">食べなかった</span>' in fields["Highlighted"]
    assert "to eat" in fields["Definition"]
    assert fields["ListeningCard"] == "y" and fields["ReadingCard"] == "y"


def test_fronts_do_not_give_the_answer_away(ja, tmp_path, media):
    package = build_package([ja_card()], media, "Deck", ExportOptions(vocab_production=True))
    notes, *_ = read_package(package, tmp_path / "w")
    sentence = named(export_ja.SENTENCE_FIELDS, of_model(notes, export_ja.SENTENCE_MODEL_ID)[0])
    listening_front = export_ja.SENTENCE_TEMPLATES[0]["qfmt"]
    assert "Furigana" not in listening_front and "Target" not in listening_front
    assert "Reading}}" not in listening_front and "Pitch" not in listening_front
    assert "食べなかった" not in sentence["Blanked"]
    vocab_front = export_ja.VOCAB_TEMPLATES[1]["qfmt"]
    for hidden in ("{{Word}}", "{{Reading}}", "{{Pitch}}", "Furigana", "SentenceWithWord"):
        assert hidden not in vocab_front
    cloze_front = export_ja.CLOZE_TEMPLATES[0]["qfmt"]
    for hidden in ("Furigana", "{{Word}}", "{{Reading}}", "{{Pitch}}", "{{Definition}}"):
        assert hidden not in cloze_front


def test_vocab_note_uses_the_dictionary_form(ja, tmp_path, media):
    package = build_package([ja_card()], media, "Deck")
    notes, *_ = read_package(package, tmp_path / "w")
    vocab = named(export_ja.VOCAB_FIELDS, of_model(notes, export_ja.VOCAB_MODEL_ID)[0])
    assert vocab["Word"] == "食べる"
    assert vocab["Reading"] == "たべる"
    assert vocab["Frequency"] == "JPDB: 311"
    assert vocab["Furigana"] == FURIGANA
    assert vocab["SentenceAudio"] == "[sound:clip1.mp3]"
    assert vocab["RecognitionCard"] == "y" and vocab["ProductionCard"] == ""


def test_word_falls_back_to_base_then_target(ja):
    bare = ja_card(target_entries=[], target_base="食べる")
    assert export_ja.headword(bare, []) == "食べる"
    assert export_ja.headword(ja_card(target_base=None), []) == "食べなかった"
    assert export_ja.headword(ja_card(), [ENTRY]) == "食べる"


def test_different_inflections_make_one_vocab_note(tmp_path, media):
    cards = [
        ja_card(1),
        ja_card(
            2,
            sentence="毎日食べます",
            pinyin="毎日[まいにち]食[た]べます",
            target="食べます",
            target_start=2,
        ),
    ]
    package = build_package(cards, media, "Deck")
    notes, *_ = read_package(package, tmp_path / "w")
    vocab = of_model(notes, export_ja.VOCAB_MODEL_ID)
    assert len(vocab) == 1
    fields = named(export_ja.VOCAB_FIELDS, vocab[0])
    assert "毎日" in fields["Examples"] and "[sound:clip2.mp3]" in fields["Examples"]
    assert len(of_model(notes, export_ja.SENTENCE_MODEL_ID)) == 2


def test_guids_use_the_ja_prefixes(media):
    package = build_package([ja_card()], media, "Deck", ExportOptions(cloze=True))
    guids = {n.guid for n in all_notes(package)}
    assert len(guids) == 3
    import genanki

    assert genanki.guid_for("ytmine-ja-sentence", ja_card()["id"]) in guids
    assert genanki.guid_for("ytmine-ja-vocab", "食べる") in guids
    assert genanki.guid_for("ytmine-ja-cloze", ja_card()["id"]) in guids


def test_tags(media):
    entries = [{**ENTRY, "headword": "四面楚歌", "kind": "yojijukugo"}]
    cards = [ja_card(target_entries=entries, target_kind="yojijukugo")]
    notes = all_notes(build_package(cards, media, "Deck"))
    for note in notes:
        assert "ytmine::lang::ja" in note.tags
        assert "ytmine::kind::yojijukugo" in note.tags
    vocab = named(export_ja.VOCAB_FIELDS, [0, 0, "\x1f".join(notes[1].fields)])
    assert vocab["Kind"] == "四字熟語 yojijukugo"
    expr = [ja_card(target_entries=[{**ENTRY, "kind": "expression"}], target_kind="expression")]
    assert "ytmine::kind::expression" in all_notes(build_package(expr, media, "Deck"))[0].tags


def test_nuance_says_other_readings_for_japanese(ja):
    other = {**ENTRY, "reading": "くう"}
    text = export.nuance_html(ja_card(), [ENTRY, other])
    assert "Other readings: たべる / くう" in text and "多音字" not in text
    assert "多音字" in export.nuance_html(
        {"lang": "zh"}, [{"reading": "a", "definitions": []}, {"reading": "b", "definitions": []}]
    )


def test_definition_and_hint_work_for_jmdict_style_text():
    pronoun = {**ENTRY, "headword": "私", "reading": "わたし", "definitions": ["I", "me"]}
    assert export.cloze_hint(ja_card(), [ENTRY]) == "to eat"
    assert export.cloze_hint(ja_card(), [{**pronoun, "definitions": ["I; me"]}]) == "I"
    assert "I; me" in export.definition_html([{**pronoun, "definitions": ["I", "me"]}])


# -- decks, cloze, media, mixed ---------------------------------------------------------


def test_deck_layout_and_split_ids(tmp_path, media):
    cards = [ja_card()]
    for split in ("none", "channel", "video"):
        package = build_package(cards, media, "日本語", ExportOptions(deck_split=split))
        _, _, decks, _, _ = read_package(package, tmp_path / split)
        names = {d["name"] for d in decks.values()}
        assert "日本語::Vocab" in names
        assert any(n.startswith("日本語::Sentences") for n in names)
        if split == "channel":
            assert "日本語::Sentences::Some Channel" in names
    zh_split = build_package([zh_card()], media, "D", ExportOptions(deck_split="channel"))
    ja_split = build_package(
        [ja_card(channel="Chan")], media, "D", ExportOptions(deck_split="channel")
    )
    zh_ids = {d.deck_id for d in zh_split.decks}
    assert zh_ids.isdisjoint({d.deck_id for d in ja_split.decks})


def test_cloze_single_and_multi(ja, tmp_path, media):
    package = build_package([ja_card()], media, "Deck", ExportOptions(cloze=True))
    notes, cards, decks, models, _ = read_package(package, tmp_path / "s")
    cloze = of_model(notes, export_ja.CLOZE_MODEL_ID)
    assert len(cloze) == 1
    fields = named(export_ja.CLOZE_FIELDS, cloze[0])
    assert fields["Text"] == "昨日は何も{{c1::食べなかった::to eat}}"
    assert (
        fields["Word"]
        == '食べる <span class="rd">たべる</span> <span class="form">(食べなかった)</span>'
    )
    assert fields["Furigana"] == FURIGANA
    assert models[str(export_ja.CLOZE_MODEL_ID)]["type"] == 1
    assert "Deck::Cloze" in {d["name"] for d in decks.values()}

    cards2 = [
        ja_card(1),
        ja_card(2, sentence="食べる?", pinyin="食[た]べる?", target="食べる", target_start=0),
    ]
    multi = build_package(cards2, media, "Deck", ExportOptions(cloze=True, cloze_layout="multi"))
    notes, *_ = read_package(multi, tmp_path / "m")
    assert len(of_model(notes, export_ja.CLOZE_MODEL_ID)) == 1


def test_same_word_in_both_languages_gives_separate_notes(tmp_path, media):
    cards = [zh_card(), ja_card()]
    package = build_package(
        cards, media, "Default", ExportOptions(cloze=True),
        deck_names={"zh": "Mandarin", "ja": "Nihongo"},
    )  # fmt: skip
    notes, _, decks, _, _ = read_package(package, tmp_path / "w")
    assert len(of_model(notes, export.VOCAB_MODEL_ID)) == 1
    assert len(of_model(notes, export_ja.VOCAB_MODEL_ID)) == 1
    names = {d["name"] for d in decks.values()}
    assert {
        "Mandarin::Sentences",
        "Mandarin::Vocab",
        "Nihongo::Sentences",
        "Nihongo::Vocab",
    } <= names
    assert "Mandarin::Cloze" in names and "Nihongo::Cloze" in names
    guids = [n[0] for n in notes]
    assert len(guids) == len(set(guids))
    zh_vocab = named(export.VOCAB_FIELDS, of_model(notes, export.VOCAB_MODEL_ID)[0])
    assert (
        "eat" in zh_vocab["Definition"]
        and "ytmine::lang::ja" not in of_model(notes, export.VOCAB_MODEL_ID)[0][3]
    )


def test_a_language_missing_from_deck_names_uses_the_default(tmp_path, media):
    package = build_package([zh_card(), ja_card()], media, "Default", deck_names={"ja": "Nihongo"})
    _, _, decks, _, _ = read_package(package, tmp_path / "w")
    names = {d["name"] for d in decks.values()}
    assert "Default::Vocab" in names and "Nihongo::Vocab" in names


def test_vocab_context_never_mixes_languages(media):
    old_zh = zh_card(id="zhold_1", start=0.5)
    cards = [ja_card()]
    package = build_package(cards, media, "D", vocab_context=[old_zh, *cards])
    vocab = [n for n in all_notes(package) if n.model.model_id == export_ja.VOCAB_MODEL_ID]
    assert len(vocab) == 1
    assert "我想" not in vocab[0].fields[export_ja.VOCAB_FIELDS.index("Examples")]


def test_media_is_attached_only_when_present(media, tmp_path):
    (media / "shot.webp").write_bytes(b"x")
    cards = [ja_card(image_file="shot.webp"), ja_card(2, audio_file="missing.mp3")]
    package = build_package(cards, media, "D", ExportOptions(cloze=True))
    names = {p.replace("\\", "/").rsplit("/", 1)[-1] for p in package.media_files}
    assert {"clip1.mp3", "shot.webp"} <= names and "missing.mp3" not in names
    fields = [n.fields for n in all_notes(package)]
    assert not any("missing.mp3" in f for fs in fields for f in fs)
    sentence = next(
        n for n in all_notes(package) if n.model.model_id == export_ja.SENTENCE_MODEL_ID
    )
    assert '<img src="shot.webp">' in sentence.fields[export_ja.SENTENCE_FIELDS.index("Image")]


def test_written_apkg_opens_as_sqlite(tmp_path, media):
    out = tmp_path / "out.apkg"
    export.export_apkg([ja_card()], media, "Deck", out, ExportOptions(vocab_production=True))
    with zipfile.ZipFile(out) as z:
        z.extract("collection.anki2", tmp_path)
    db = sqlite3.connect(tmp_path / "collection.anki2")
    assert db.execute("select count(*) from notes").fetchone()[0] == 2
    # Listening + Reading for the sentence, Recognition + Production for the word.
    assert db.execute("select count(*) from cards").fetchone()[0] == 4
    flds = [r[0] for r in db.execute("select flds from notes")]
    assert any(FURIGANA in f for f in flds)
    db.close()


def test_japanese_cards_without_note_v_still_use_the_japanese_types(media):
    card = ja_card()
    del card["note_v"]
    package = build_package([card], media, "D")
    assert {n.model.model_id for n in all_notes(package)} == {
        export_ja.SENTENCE_MODEL_ID, export_ja.VOCAB_MODEL_ID,
    }  # fmt: skip


def test_chinese_ids_still_the_same():
    assert (export.MODEL_ID, export.SENTENCE_V2_MODEL_ID, export.VOCAB_MODEL_ID) == (
        1812734606, 1735428291, 1926035417,
    )  # fmt: skip
    assert (export.CLOZE_MODEL_ID, export.SENTENCES_DECK_ID, export.VOCAB_DECK_ID) == (
        1483920657, 1618204475, 2074981536,
    )  # fmt: skip


# -- custom send ------------------------------------------------------------------------


def test_marker_values_for_japanese(ja):
    values = customsend.marker_values(ja_card(), ja)
    assert values["headword"] == "食べる"
    assert values["word_furigana"] == "食[た]べる"
    assert values["sentence_furigana"] == "昨日[きのう]は 何[なに]も <b>食[た]べなかった</b>"
    assert values["pitch_position"] == "[2]"
    assert values["pitch"].count("border-top") == 3
    assert values["frequency"] == "JPDB: 311"
    assert values["frequency_number"] == "311"
    assert values["reading"] == "たべる"
    assert values["pinyin"] == FURIGANA


def test_sentence_furigana_stays_plain_when_unsafe(ja):
    # The word starts in the middle of a reading unit.
    unsafe = ja_card(target="日は", target_start=1)
    assert customsend.marker_values(unsafe, ja)["sentence_furigana"] == FURIGANA
    # The reading no longer matches the (edited) sentence.
    edited = ja_card(sentence="昨日は何を食べなかった", target_start=5)
    assert customsend.marker_values(edited, ja)["sentence_furigana"] == FURIGANA
    assert customsend.marker_values(ja_card(target=""), ja)["sentence_furigana"] == FURIGANA


def test_word_furigana_without_a_reading_is_just_the_word(ja):
    entry = {**ENTRY, "headword": "ばか", "reading": "ばか"}
    assert customsend.marker_values(ja_card(target_entries=[entry]), ja)["word_furigana"] == "ばか"


def test_chinese_markers_are_sensible():
    zh = get_language("zh")
    values = customsend.marker_values(zh_card(), zh)
    assert values["headword"] == "食べる"
    assert values["pitch"] == "" and values["pitch_position"] == ""
    assert values["frequency"] == "" and values["frequency_number"] == ""
    assert values["sentence_furigana"] == "wǒ xiǎng"
    assert values["word_furigana"] == "shí"


LAPIS = [
    "Expression", "ExpressionFurigana", "ExpressionReading", "ExpressionAudio", "SelectionText",
    "MainDefinition", "DefinitionPicture", "Sentence", "SentenceFurigana", "SentenceAudio",
    "Picture", "Glossary", "Hint", "IsWordAndSentenceCard", "IsClickCard", "IsSentenceCard",
    "IsAudioCard", "PitchPosition", "PitchCategories", "Frequency", "FreqSort", "MiscInfo",
]  # fmt: skip


def test_lapis_mapping():
    mapping = customsend.suggest_mapping(LAPIS)
    assert mapping["Expression"] == "{headword}"
    assert mapping["ExpressionFurigana"] == "{word_furigana}"
    assert mapping["ExpressionReading"] == "{reading}"
    assert mapping["MainDefinition"] == "{definition}"
    assert mapping["Sentence"] == "{sentence_bold}"
    assert mapping["SentenceFurigana"] == "{sentence_furigana}"
    assert mapping["SentenceAudio"] == "{audio}"
    assert mapping["Picture"] == "{screenshot}"
    assert mapping["Hint"] == "{hint}"
    assert mapping["IsWordAndSentenceCard"] == "x"
    assert mapping["PitchPosition"] == "{pitch_position}"
    assert mapping["Frequency"] == "{frequency}"
    assert mapping["FreqSort"] == "{frequency_number}"
    assert mapping["MiscInfo"] == "{title} {link}"
    for empty in ("ExpressionAudio", "SelectionText", "DefinitionPicture", "Glossary",
                  "IsClickCard", "IsSentenceCard", "IsAudioCard", "PitchCategories"):  # fmt: skip
        assert mapping[empty] == ""
    assert not customsend.unknown_markers(" ".join(mapping.values()))


def test_plain_text_in_a_template_is_sent_as_it_stands(ja):
    values = customsend.marker_values(ja_card(), ja)
    assert customsend.render("x", values) == "x"
    assert customsend.render("{title} {link}", values).startswith("日本の動画 <a href=")


def test_other_japanese_note_types_get_reasonable_guesses():
    mapping = customsend.suggest_mapping(
        ["Expression", "Reading", "Furigana", "Meaning", "Audio", "Pitch", "Picture"]
    )
    assert mapping["Furigana"] == "{sentence_furigana}"
    assert mapping["Reading"] == "{reading}"
    assert mapping["Expression"] == "{headword}"
    assert mapping["Pitch"] == "{pitch}"
    assert mapping["Meaning"] == "{definition}"


def test_chinese_field_names_keep_their_old_suggestions():
    assert customsend.suggest_mapping(["Hanzi", "Pinyin", "Sentence", "Audio"]) == {
        "Hanzi": "{word}",
        "Pinyin": "{reading}",
        "Sentence": "{sentence_bold}",
        "Audio": "{audio}",
    }


def test_a_long_hint_keeps_the_noun():
    entries = [{"definitions": ["to brush one's teeth"]}]
    assert export.cloze_hint({"lang": "ja"}, entries) == "brush one's teeth"
    assert export.cloze_hint({"lang": "ja"}, [{"definitions": ["to get up"]}]) == "to get up"
