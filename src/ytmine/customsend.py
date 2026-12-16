"""Send cards into a note type the user already has in Anki, through AnkiConnect.

ytmine's own note types arrive through an .apkg (see ankiconnect.import_package). Many
learners already have a note type they like, so this route fills theirs instead: each of its
fields gets a template made of markers such as `{sentence}` or `{audio}`, and notes are added
with AnkiConnect's addNote. ytmine creates no note type here, so no fixed IDs are involved.

Each card remembers the Anki note id it became. Sending an edited card again updates that
note (updateNoteFields) instead of adding a copy.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

from ytmine import export, export_ja
from ytmine.ankiconnect import AnkiConnectError, invoke
from ytmine.fetch import watch_url
from ytmine.lang import Language

MARKERS = {
    "sentence": "The sentence",
    "sentence_bold": "The sentence with the word in bold",
    "cloze": "The sentence as an Anki cloze: {{c1::word::hint}}",
    "blanked": "The sentence with the word replaced by [...]",
    "word": "The target word, as it stands in the sentence",
    "headword": "The word's dictionary form (食べる for 食べた)",
    "word_furigana": "The dictionary form with furigana, like 食[た]べる (Japanese)",
    "reading": "The word's reading: pinyin, or hiragana for Japanese",
    "pinyin": "The sentence's reading: pinyin, or furigana for Japanese",
    "sentence_furigana": "The sentence with furigana and the word in bold (pinyin for Chinese)",
    "pitch": "The pitch accent as a graph with its number (Japanese)",
    "pitch_position": "The pitch accent number, like [2] (Japanese)",
    "frequency": "The word's frequency ranks, such as JPDB: 311 (Japanese)",
    "frequency_number": "The first frequency rank as a number (Japanese)",
    "definition": "The word's meanings (the one that fits first, if the AI picked it)",
    "hint": "Up to three English words for the blank",
    "nuance": "Other readings, register, the AI's note",
    "english": "The English subtitle",
    "audio": "The sentence audio clip",
    "screenshot": "The video frame",
    "context_before": "The lines just before",
    "context_after": "The line just after",
    "link": "Link to the moment in the video",
    "title": "The video title",
    "channel": "The channel name",
}
_MARKER_RE = re.compile(r"\{([a-z_]+)\}")


def unknown_markers(template: str) -> list[str]:
    return [m for m in _MARKER_RE.findall(template) if m not in MARKERS]


def _is_lapis(field_names: list[str]) -> bool:
    low = {n.lower() for n in field_names}
    return {"expression", "maindefinition", "sentencefurigana"} <= low


# What each field of the Lapis note type gets. Its other fields stay empty (ExpressionAudio is
# the word's own audio, which ytmine does not have).
_LAPIS = {
    "expression": "{headword}",
    "expressionfurigana": "{word_furigana}",
    "expressionreading": "{reading}",
    "maindefinition": "{definition}",
    "sentence": "{sentence_bold}",
    "sentencefurigana": "{sentence_furigana}",
    "sentenceaudio": "{audio}",
    "picture": "{screenshot}",
    "hint": "{hint}",
    "iswordandsentencecard": "x",
    "pitchposition": "{pitch_position}",
    "frequency": "{frequency}",
    "freqsort": "{frequency_number}",
    "miscinfo": "{title} {link}",
}


def _looks_japanese(field_names: list[str]) -> bool:
    low = [n.lower() for n in field_names]
    return any("furigana" in n for n in low) and any("reading" in n for n in low)


def suggest_mapping(field_names: list[str]) -> dict[str, str]:
    """A first guess at which marker fills each field, from the field's name."""
    if _is_lapis(field_names):
        return {name: _LAPIS.get(name.lower(), "") for name in field_names}
    rules = [
        (("cloze", "text"), "{cloze}"),
        (("screenshot", "image", "picture", "pic", "img"), "{screenshot}"),
        (("audio", "sound"), "{audio}"),
        (("pinyin", "reading"), "{reading}"),
        (("definition", "meaning", "gloss", "glossary"), "{definition}"),
        (("translation", "english"), "{english}"),
        (("hint",), "{hint}"),
        (("nuance", "register", "note"), "{nuance}"),
        (("sentence", "front", "expression", "example"), "{sentence_bold}"),
        (("word", "vocab", "target", "hanzi", "simplified"), "{word}"),
        (("source", "link", "url"), "{link}"),
    ]
    if _looks_japanese(field_names):
        rules = [
            (("expressionfurigana", "wordfurigana", "vocabfurigana"), "{word_furigana}"),
            (("furigana",), "{sentence_furigana}"),
            (("pitch",), "{pitch}"),
            (("freq",), "{frequency}"),
            (("audio", "sound"), "{audio}"),
            (("screenshot", "image", "picture", "pic", "img"), "{screenshot}"),
            (("reading",), "{reading}"),
            (("sentence",), "{sentence_bold}"),
            (("expression",), "{headword}"),
        ] + rules
        # A word-ish field in a Japanese note type holds the dictionary form.
        rules = [(keys, "{headword}" if marker == "{word}" else marker) for keys, marker in rules]
    mapping = {}
    for name in field_names:
        low = name.lower()
        mapping[name] = next((m for keys, m in rules if any(k in low for k in keys)), "")
    return mapping


def marker_values(card: dict, lang: Language) -> dict[str, str]:
    entries = export.card_entries(card, lang)
    hint = export.cloze_hint(card, entries)
    sense = export.chosen_sense(card)
    link = watch_url(card["video_id"], card["start"])
    audio = card.get("audio_file")
    text = export._text  # same escaping as the .apkg
    target = card.get("target") or ""
    bold = export.highlighted_html(card, lang).replace('<span class="hl">', "<b>")
    bold = bold.replace("</span>", "</b>")
    reading = sense.get("pinyin") or (entries[0]["reading"] if entries else "")
    if lang.code == "ja":
        word_furigana = export_ja.word_furigana(card, entries)
        sentence_furigana = export_ja.sentence_furigana(card, lang)
    else:
        word_furigana, sentence_furigana = text(reading), text(card.get("pinyin") or "")
    return {
        "sentence": text(card["sentence"]),
        "sentence_bold": bold,
        "cloze": export.cloze_text(card, lang, hint) or text(card["sentence"]),
        "blanked": export.front_html(card, lang),
        "word": text(target),
        "headword": text(export_ja.headword(card, entries)),
        "word_furigana": word_furigana,
        "reading": text(reading),
        "pinyin": text(card.get("pinyin") or ""),
        "sentence_furigana": sentence_furigana,
        "pitch": export_ja.pitch_html(entries, reading),
        "pitch_position": export_ja.pitch_position(entries, reading),
        "frequency": text(export_ja.frequency_text(entries)),
        "frequency_number": export_ja.frequency_number(entries),
        "definition": export.definition_html(entries, sense=sense),
        "hint": text(hint),
        "nuance": export.nuance_html(card, entries),
        "english": text(card.get("english") or ""),
        "audio": f"[sound:{audio}]" if audio else "",
        "screenshot": export._image_tag(card),
        "context_before": "<br>".join(text(t) for t in card.get("context_before") or []),
        "context_after": "<br>".join(text(t) for t in card.get("context_after") or []),
        "link": f'<a href="{html.escape(link)}">{export.format_timestamp(card["start"])}</a>',
        "title": text(card.get("title") or ""),
        "channel": text(card.get("channel") or ""),
    }


def render(template: str, values: dict[str, str]) -> str:
    return _MARKER_RE.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def send_cards(
    cards: list[dict], config: dict, url: str, media_dir: Path, lang_for, remember
) -> dict:
    """Add or update one note per card in the user's note type. Returns counts.

    `lang_for(card)` gives the card's language. `remember(card_id, note_id, model)` stores
    the Anki note id (and the note type it is in) on the card.
    """
    invoke(url, "version")
    model, deck = config["model"], config["deck"]
    invoke(url, "createDeck", deck=deck)
    stored: set[str] = set()
    counts = {"added": 0, "updated": 0, "skipped": 0}
    for card in cards:
        values = marker_values(card, lang_for(card))
        fields = {name: render(tpl, values) for name, tpl in config["fields"].items() if tpl}
        if not any(v.strip() for v in fields.values()):
            counts["skipped"] += 1
            continue
        for match in re.finditer(export._MEDIA_RE, "".join(fields.values())):
            name = match.group(1) or match.group(2)
            path = media_dir / name
            if name not in stored and path.is_file():
                invoke(url, "storeMediaFile", filename=name, path=str(path.resolve()))
                stored.add(name)
        note_id = card.get("anki_note_id") if card.get("anki_model") == model else None
        if note_id:
            try:
                invoke(url, "updateNoteFields", note={"id": note_id, "fields": fields})
                counts["updated"] += 1
                continue
            except AnkiConnectError as exc:
                if "not found" not in str(exc).lower():
                    raise
                # The note was deleted in Anki: add it again below.
        card_lang = lang_for(card)
        kind = export.card_kind(card, export.card_entries(card, card_lang))
        note = {
            "deckName": deck,
            "modelName": model,
            "fields": fields,
            "tags": export.card_tags(card, kind, card_lang.code),
            "options": {"allowDuplicate": False, "duplicateScope": "deck"},
        }
        try:
            new_id = invoke(url, "addNote", note=note)
        except AnkiConnectError as exc:
            if "duplicate" in str(exc).lower():
                counts["skipped"] += 1
                continue
            raise
        remember(card["id"], new_id, model)
        counts["added"] += 1
    return counts
