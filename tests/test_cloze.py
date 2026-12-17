# ruff: noqa: E501, F811 - fixtures are imported from other test modules
"""The cloze preset: hints, nuance, context lines, one note per sentence or per word."""

from test_app_notes_v2 import anki, env, mine_word  # noqa: F401 - pytest fixtures
from test_export_v2 import media, named, notes_of_model, read_package, v2_card  # noqa: F401
from ytmine.export import (
    CLOZE_DECK_ID,
    CLOZE_FIELDS,
    CLOZE_MODEL_ID,
    ExportOptions,
    build_package,
    cloze_hint,
    nuance_html,
)
from ytmine.lang import get_language

ZH = get_language("zh")
CLOZE_ONLY = dict(listening=False, reading=False, vocab_recognition=False, cloze=True)

XING = [
    {"headword": "行", "alt_form": "", "reading": "xíng", "definitions": ["to walk", "OK"], "kind": "word"},
    {"headword": "行", "alt_form": "", "reading": "háng", "definitions": ["row", "profession"], "kind": "word"},
]  # fmt: skip


def cloze_notes(package, tmp_path):
    notes, cards, decks, models, media_map = read_package(package, tmp_path / "out")
    return [named(CLOZE_FIELDS, n) for n in notes_of_model(notes, CLOZE_MODEL_ID)], cards, models


def test_single_layout_makes_one_cloze_note_per_sentence_with_a_hint(tmp_path, media):
    package = build_package(
        [v2_card(1), v2_card(2)], media, "Deck", ExportOptions(**CLOZE_ONLY), lang=ZH
    )
    notes, cards, models = cloze_notes(package, tmp_path)
    assert len(notes) == 2
    assert notes[0]["Text"] == "这样做{{c1::一举两得::one action}}"
    assert notes[0]["Audio"] == "[sound:clip1.mp3]"
    assert models[str(CLOZE_MODEL_ID)]["type"] == 1  # Anki's Cloze note type
    assert {c[2] for c in cards} == {CLOZE_DECK_ID}


def test_multi_layout_puts_every_sentence_for_a_word_under_one_c1(tmp_path, media):
    cards = [v2_card(1), v2_card(2, sentence="真是一举两得", target_start=2)]
    options = ExportOptions(**CLOZE_ONLY, cloze_layout="multi")
    notes, anki_cards, _ = cloze_notes(build_package(cards, media, "D", options, lang=ZH), tmp_path)
    assert len(notes) == 1
    text = notes[0]["Text"]
    assert text.count("{{c1::一举两得") == 2 and "c2" not in text
    assert notes[0]["Audio"] == "[sound:clip1.mp3][sound:clip2.mp3]"
    assert len(anki_cards) == 1  # one Anki card: one cloze number


def test_multi_layout_respects_the_sentence_cap(tmp_path, media):
    cards = [v2_card(n) for n in (1, 2, 3)]
    for n, card in enumerate(cards):
        card["sentence"] = "一举两得" + "啊" * n
        card["target_start"] = 0
    options = ExportOptions(**CLOZE_ONLY, cloze_layout="multi", cloze_max_sentences=2)
    notes, *_ = cloze_notes(build_package(cards, media, "D", options, lang=ZH), tmp_path)
    assert notes[0]["Text"].count("{{c1::") == 2


def test_cards_without_a_target_make_no_cloze_note(tmp_path, media):
    card = v2_card(1, target="", target_start=None, target_entries=[])
    package = build_package([card], media, "D", ExportOptions(**CLOZE_ONLY), lang=ZH)
    notes, *_ = cloze_notes(package, tmp_path)
    assert notes == []


def test_cloze_is_off_by_default(tmp_path, media):
    notes, *_ = cloze_notes(build_package([v2_card(1)], media, "D", lang=ZH), tmp_path)
    assert notes == []


def test_context_lines_and_screenshot_go_on_the_note(tmp_path, media):
    (media / "shot1.webp").write_bytes(b"img")
    card = v2_card(1, context_before=["前一句"], context_after=["后一句"], image_file="shot1.webp")
    package = build_package([card], media, "D", ExportOptions(**CLOZE_ONLY), lang=ZH)
    notes, *_ = cloze_notes(package, tmp_path)
    assert notes[0]["ContextBefore"] == "前一句"
    assert notes[0]["ContextAfter"] == "后一句"
    assert notes[0]["Image"] == '<img src="shot1.webp">'
    assert "shot1.webp" in package.media_files[-1]


def test_a_missing_screenshot_is_dropped(tmp_path, media):
    card = v2_card(1, image_file="gone.webp")
    package = build_package([card], media, "D", ExportOptions(**CLOZE_ONLY), lang=ZH)
    notes, *_ = cloze_notes(package, tmp_path)
    assert notes[0]["Image"] == ""


def test_the_hint_comes_from_the_chosen_sense_when_there_is_one():
    card = {"target_sense": {"definition": "OK", "hint": "all right", "pinyin": "xíng"}}
    assert cloze_hint(card, XING) == "all right"
    assert cloze_hint({}, XING) == "to walk"
    assert cloze_hint({}, [{"definitions": ["(lit.) a b c d; e"]}]) == "a b c"


def test_nuance_warns_about_other_readings_and_register():
    card = {"target_sense": {"definition": "OK", "pinyin": "xíng", "note": "Casual."}}
    notes = nuance_html(card, XING)
    assert "Casual." in notes and "多音字: xíng / háng (here: xíng)" in notes
    rude = [{"reading": "cào", "definitions": ["fuck (vulgar)"]}]
    assert "Register: vulgar" in nuance_html({}, rude)


def test_the_chosen_sense_leads_the_definition(tmp_path, media):
    card = v2_card(
        1,
        sentence="这个办法不行",
        target="行",
        target_start=5,
        target_entries=XING,
        target_sense={"definition": "OK", "pinyin": "xíng", "hint": "all right"},
    )
    package = build_package([card], media, "D", ExportOptions(**CLOZE_ONLY), lang=ZH)
    notes, *_ = cloze_notes(package, tmp_path)
    assert notes[0]["Definition"].startswith(
        '<div class="def chosen"><span class="rd">xíng</span> OK'
    )
    assert notes[0]["Text"] == "这个办法不{{c1::行::all right}}"


def test_mining_saves_the_lines_around_it(env):  # noqa: F811
    client, *_ = env
    data = client.post("/api/load", json={"url": "https://youtu.be/abcdefghijk"}).get_json()
    assert len(data["lines"]) == 2
    card = client.post("/api/mine", json={"line_index": 1}).get_json()
    assert card["context_before"] == ["我喜欢学习中文。"]
    assert card["context_after"] == []


def test_cloze_settings_round_trip(env):  # noqa: F811
    client, settings, config_file = env
    r = client.put(
        "/api/settings",
        json={"card_types": {"cloze": True}, "cloze_layout": "multi", "cloze_max_sentences": 4},
    )
    assert r.status_code == 200
    assert settings.card_types["cloze"] and settings.cloze_layout == "multi"
    assert '"cloze_layout": "multi"' in config_file.read_text(encoding="utf-8")
    assert client.put("/api/settings", json={"cloze_layout": "three"}).status_code == 400
    assert client.put("/api/settings", json={"cloze_max_sentences": 99}).status_code == 400
