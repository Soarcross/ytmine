"""Build Anki decks (.apkg) from mined cards.

The deck and note type IDs below are fixed on purpose. Anki matches imports by
ID, so re-importing a newer export updates the same deck and notes instead of
creating copies. Each note's GUID comes from the card id (video id + start
time), so the same line always maps to the same note.

There are four note types. The original "ytmine Mandarin sentence" type (MODEL_ID) is
frozen: cards mined before the rework keep exporting through it unchanged. New cards
(`note_v` == 2) use the sentence v2 and vocab types below, each with its own fixed ID, and
the optional cloze type (an Anki Cloze note type, also with a fixed ID).
"Send to Anki" imports this same .apkg (see ankiconnect.py), so both routes share them.
"""

from __future__ import annotations

import hashlib
import html
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import genanki

from ytmine.fetch import watch_url
from ytmine.history import sentence_key
from ytmine.lang import Language, get_language

# Never change these once released, or existing users will get duplicate decks.
MODEL_ID = 1812734606
DECK_ID = 2040316857

# Added in the rework. Also permanent.
SENTENCE_V2_MODEL_ID = 1735428291
VOCAB_MODEL_ID = 1926035417
SENTENCES_DECK_ID = 1618204475
VOCAB_DECK_ID = 2074981536

# Added with the cloze preset. Also permanent.
CLOZE_MODEL_ID = 1483920657
CLOZE_DECK_ID = 1349026518

MODEL_NAME = "ytmine Mandarin sentence"
FIELDS = ["Front", "Audio", "Sentence", "Target", "Pinyin", "English", "Link"]
CARD_NAME = "Sentence"
FRONT_TEMPLATE = '<div class="sentence">{{Front}}</div>\n{{Audio}}'
BACK_TEMPLATE = (
    '<div class="sentence">{{Sentence}}</div>\n'
    '{{#Target}}<div class="target">{{Target}}</div>{{/Target}}\n'
    '<div class="pinyin">{{Pinyin}}</div>\n'
    '<div class="english">{{English}}</div>\n'
    '<div class="link">{{Link}}</div>'
)
CSS = """
.card { font-family: "Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", sans-serif;
        text-align: center; font-size: 20px; }
.sentence { font-size: 30px; margin: 12px 0; }
.blank { color: #3b82f6; font-weight: bold; }
.target { font-size: 22px; color: #3b82f6; }
.pinyin { color: #888; }
.english { margin-top: 8px; }
.link { margin-top: 12px; font-size: 14px; }
"""


def _text(value: str) -> str:
    """Escape text for an Anki field. Quotes stay as-is so searches like "it's" still match."""
    return html.escape(value, quote=False)


def card_modified(card: dict) -> float:
    """When the card last changed in ytmine (seconds since the epoch).

    Written as the note's modification time, so Anki's "update if newer" import
    keeps edits made in Anki after the card was mined or last edited here.
    """
    if isinstance(card.get("modified_at"), (int, float)):
        return float(card["modified_at"])
    try:
        return time.mktime(time.strptime(card.get("created_at", ""), "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return time.time()


class _Note(genanki.Note):
    """A genanki note that keeps its own modification time instead of the export time."""

    def __init__(self, *args, modified: float, **kwargs):
        super().__init__(*args, **kwargs)
        self.modified = modified

    def write_to_db(self, cursor, timestamp, deck_id, id_gen):
        super().write_to_db(cursor, self.modified, deck_id, id_gen)


def format_timestamp(seconds: float) -> str:
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def front_html(card: dict, lang: Language) -> str:
    """The sentence with the target word replaced by a blank (if a target is set)."""
    sentence = card["sentence"]
    parts = lang.cloze(sentence, card.get("target") or "", card.get("target_start"))
    if parts is None:
        return _text(sentence)
    blank = f'<span class="blank">{_text(lang.blank)}</span>'
    return _text(parts.before) + blank + _text(parts.after)


def note_fields(card: dict, lang: Language) -> dict[str, str]:
    """Field name -> value for one card. Used by both the .apkg export and AnkiConnect."""
    audio = card.get("audio_file")
    link = watch_url(card["video_id"], card["start"])
    return {
        "Front": front_html(card, lang),
        "Audio": f"[sound:{audio}]" if audio else "",
        "Sentence": _text(card["sentence"]),
        "Target": _text(card.get("target") or ""),
        "Pinyin": _text(card.get("pinyin") or ""),
        "English": _text(card.get("english") or ""),
        "Link": f'<a href="{html.escape(link)}">{format_timestamp(card["start"])}</a>',
    }


def _model() -> genanki.Model:
    return genanki.Model(
        MODEL_ID,
        MODEL_NAME,
        fields=[{"name": name} for name in FIELDS],
        templates=[{"name": CARD_NAME, "qfmt": FRONT_TEMPLATE, "afmt": BACK_TEMPLATE}],
        css=CSS,
    )


# -- v2: sentence and vocab note types ------------------------------------------------

SENTENCE_V2_NAME = "ytmine Mandarin sentence v2"
SENTENCE_V2_FIELDS = [
    "Sentence", "Audio", "Blanked", "Highlighted", "Target", "Pinyin", "English",
    "Definition", "Link", "ListeningCard", "ReadingCard",
]  # fmt: skip
VOCAB_NAME = "ytmine Mandarin vocab"
VOCAB_FIELDS = [
    "Word", "Traditional", "Pinyin", "Definition", "Kind", "SentenceWithWordHighlighted",
    "SentenceBlanked", "SentenceAudio", "English", "Link", "Examples", "SourceId",
    "RecognitionCard", "ProductionCard",
]  # fmt: skip

_SENTENCE_DETAILS = (
    '<div class="sentence">{{Sentence}}</div>\n'
    '{{#Target}}<div class="target">{{Target}}</div>{{/Target}}\n'
    '<div class="pinyin">{{Pinyin}}</div>\n'
    '{{#Definition}}<div class="definition">{{Definition}}</div>{{/Definition}}\n'
    '<div class="english">{{English}}</div>\n'
    '<div class="link">{{Link}}</div>'
)
# A card is only made when its front renders something, so a card type is switched off by
# leaving its toggle field empty (Anki's own rule for conditional fronts).
SENTENCE_TEMPLATES = [
    {
        "name": "Listening",
        "qfmt": (
            '{{#ListeningCard}}<div class="wrap">{{Audio}}'
            '<div class="sentence">{{Blanked}}</div></div>{{/ListeningCard}}'
        ),
        "afmt": '{{FrontSide}}<hr id="answer"><div class="wrap">' + _SENTENCE_DETAILS + "</div>",
    },
    {
        "name": "Reading",
        "qfmt": (
            '{{#ReadingCard}}<div class="wrap">'
            '<div class="sentence">{{Highlighted}}</div></div>{{/ReadingCard}}'
        ),
        "afmt": (
            '{{FrontSide}}<hr id="answer"><div class="wrap">'
            + _SENTENCE_DETAILS
            + "{{Audio}}</div>"
        ),
    },
]
_VOCAB_SENTENCE = (
    '<div class="sentence">{{SentenceWithWordHighlighted}}</div>{{SentenceAudio}}\n'
    '<div class="english">{{English}}</div>\n'
    '{{#Examples}}<div class="examples">{{Examples}}</div>{{/Examples}}\n'
    '<div class="link">{{Link}}</div>'
)
VOCAB_TEMPLATES = [
    {
        "name": "Recognition",
        "qfmt": (
            '{{#RecognitionCard}}<div class="wrap"><div class="word">{{Word}}</div></div>'
            "{{/RecognitionCard}}"
        ),
        "afmt": (
            '{{FrontSide}}<hr id="answer"><div class="wrap">'
            '{{#Traditional}}<div class="trad">{{Traditional}}</div>{{/Traditional}}\n'
            '<div class="pinyin">{{Pinyin}}</div>\n'
            '{{#Kind}}<div class="kind">{{Kind}}</div>{{/Kind}}\n'
            '<div class="definition">{{Definition}}</div>\n' + _VOCAB_SENTENCE + "</div>"
        ),
    },
    {
        "name": "Production",
        "qfmt": (
            '{{#ProductionCard}}<div class="wrap"><div class="definition">{{Definition}}</div>'
            '<div class="sentence">{{SentenceBlanked}}</div></div>{{/ProductionCard}}'
        ),
        "afmt": (
            '{{FrontSide}}<hr id="answer"><div class="wrap"><div class="word">{{Word}}</div>\n'
            '<div class="pinyin">{{Pinyin}}</div>\n' + _VOCAB_SENTENCE + "</div>"
        ),
    },
]
CSS_V2 = """
.card { font-family: "Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", sans-serif;
        font-size: 20px; line-height: 1.5; text-align: center; color: #1f2328;
        background: #ffffff; margin: 0; padding: 8px; }
.wrap { max-width: 640px; margin: 0 auto; }
.sentence { font-size: 30px; margin: 12px 0; }
.word { font-size: 44px; margin: 16px 0 8px; }
.trad { font-size: 22px; color: #6b7280; }
.blank, .hl, .target { color: #2563eb; font-weight: bold; }
.target { font-size: 22px; }
.pinyin { color: #6b7280; }
.kind { display: inline-block; font-size: 14px; color: #6b7280; border: 1px solid #9ca3af;
        border-radius: 10px; padding: 0 8px; margin-top: 4px; }
.definition { margin: 8px 0; text-align: left; display: inline-block; max-width: 100%; }
.definition .rd { color: #6b7280; margin-right: 6px; }
.english { margin-top: 8px; }
.examples { margin-top: 12px; font-size: 16px; text-align: left; }
.examples .ex { margin: 6px 0; }
.link { margin-top: 12px; font-size: 14px; }
hr#answer { border: 0; border-top: 1px solid #d1d5db; margin: 16px 0; }
.nightMode .card, .card.nightMode { color: #e5e7eb; background: #1e1e1e; }
.nightMode .blank, .nightMode .hl, .nightMode .target,
.card.nightMode .blank, .card.nightMode .hl, .card.nightMode .target { color: #60a5fa; }
.nightMode .pinyin, .nightMode .trad, .nightMode .kind, .nightMode .definition .rd,
.card.nightMode .pinyin, .card.nightMode .trad, .card.nightMode .kind,
.card.nightMode .definition .rd { color: #9ca3af; }
.nightMode hr#answer, .card.nightMode hr#answer { border-top-color: #4b5563; }
.nightMode a, .card.nightMode a { color: #93c5fd; }
@media (max-width: 480px) {
  .sentence { font-size: 24px; }
  .word { font-size: 36px; }
  .card { font-size: 18px; }
}
"""

_MEDIA_RE = r'\[sound:([^\]]+)\]|<img src="([^"]+)">'

KIND_LABELS = {"chengyu": "成语 chengyu", "suyu": "俗语 suyu", "xiehouyu": "歇后语 xiehouyu"}
MAX_EXTRA_EXAMPLES = 5


@dataclass
class ExportOptions:
    """Which cards to build and how to lay out the decks (from the web UI's settings)."""

    listening: bool = True
    reading: bool = True
    vocab_recognition: bool = True
    vocab_production: bool = False
    deck_split: str = "none"  # none, channel or video
    cloze: bool = False
    cloze_layout: str = "single"  # single: a note per sentence; multi: a note per word
    cloze_max_sentences: int = 6

    @property
    def sentences(self) -> bool:
        return self.listening or self.reading

    @property
    def vocab(self) -> bool:
        return self.vocab_recognition or self.vocab_production

    @classmethod
    def from_settings(cls, settings) -> ExportOptions:
        types = settings.card_types
        return cls(
            listening=types.get("listening", True),
            reading=types.get("reading", True),
            vocab_recognition=types.get("vocab_recognition", True),
            vocab_production=types.get("vocab_production", False),
            deck_split=settings.deck_split,
            cloze=types.get("cloze", False),
            cloze_layout=settings.cloze_layout,
            cloze_max_sentences=settings.cloze_max_sentences,
        )


def is_v2(card: dict) -> bool:
    """New cards are stamped note_v 2 when mined. Older cards stay on the original note type.

    Japanese never had the original type, so its cards always count as v2.
    """
    return card.get("note_v") == 2 or card.get("lang") == "ja"


def slug(name: str) -> str:
    """A tag-safe version of a name: no spaces, colons or punctuation. Chinese is kept."""
    return re.sub(r"[^\w-]+", "_", name.strip().lower()).strip("_")


def _deck_id(kind: str, key: str) -> int:
    """A stable deck ID for a per-channel or per-video subdeck."""
    digest = hashlib.sha1(f"ytmine:{kind}:{key}".encode()).hexdigest()
    return 100_000_000 + int(digest[:8], 16) % 1_900_000_000


def _deck_part(name: str) -> str:
    """One level of a deck name. Anki uses '::' as the separator, so it cannot appear inside."""
    return re.sub(r"\s+", " ", name.replace(":", "-")).strip()[:60] or "Unknown"


def card_entries(card: dict, lang: Language) -> list[dict]:
    """Dictionary entries for the card's target word, as saved when it was mined.

    If none were saved (the dictionary was offline then), look them up now.
    """
    target = card.get("target") or ""
    if not target:
        return []
    saved = card.get("target_entries")
    if saved:
        return saved
    found = lang.lookup(target, card.get("target_base"))
    return [e.to_dict() for e in lang.card_entries(found)]


def card_kind(card: dict, entries: list[dict]) -> str:
    kinds = {e.get("kind") for e in entries} | {card.get("target_kind")}
    # The kinds of the two languages never overlap, so one list serves both.
    for kind in ("chengyu", "suyu", "xiehouyu", "yojijukugo", "expression"):
        if kind in kinds:
            return kind
    return "word"


def chosen_sense(card: dict) -> dict:
    """The sense that fits this sentence, if one was picked (by the AI step), else {}."""
    sense = card.get("target_sense")
    return (
        sense if isinstance(sense, dict) and (sense.get("definition") or sense.get("gloss")) else {}
    )


def definition_html(
    entries: list[dict], always_show_reading: bool = True, sense: dict | None = None
) -> str:
    """Definitions grouped by reading, so a 多音字 shows each pronunciation with its meanings.

    With one reading the label is dropped when the card already shows that pinyin elsewhere.
    When a sense was picked for this sentence it comes first, marked, and the dictionary's
    full list follows in a quieter style. The space after a reading is real text, because a
    user's own note type has no styling for `.rd` to keep it off the meaning.
    """
    shown = entries[:4]
    label = always_show_reading or len({e["reading"] for e in shown}) > 1
    rows = []
    if sense:
        reading = sense.get("pinyin") or ""
        meaning = sense.get("definition") or sense.get("gloss") or ""
        rd = f'<span class="rd">{_text(reading)}</span> ' if reading else ""
        rows.append(f'<div class="def chosen">{rd}{_text(meaning)}</div>')
    for entry in shown:
        defs = "; ".join(entry.get("definitions", [])[:6])
        reading = f'<span class="rd">{_text(entry["reading"])}</span> ' if label else ""
        rows.append(f'<div class="def{" other" if sense else ""}">{reading}{_text(defs)}</div>')
    return "".join(rows)


# CC-CEDICT labels that say how a word sounds socially, shown in the Nuance field.
REGISTER_LABELS = {
    "vulgar": "vulgar",
    "slang": "slang",
    "derog.": "derogatory",
    "offensive": "offensive",
    "coll.": "colloquial",
    "literary": "literary",
    "dialect": "dialect",
    "archaic": "archaic",
    "old": "dated",
}
_LABEL_RE = re.compile(r"\((" + "|".join(re.escape(k) for k in REGISTER_LABELS) + r")\)")


def nuance_html(card: dict, entries: list[dict]) -> str:
    """Short notes for the back of a cloze card: the AI's note, other readings, register."""
    sense = chosen_sense(card)
    notes = []
    if sense.get("note"):
        notes.append(_text(sense["note"]))
    readings = list(dict.fromkeys(e["reading"] for e in entries))
    if len(readings) > 1:
        here = sense.get("pinyin")
        tail = f" (here: {_text(here)})" if here else ""
        label = "Other readings" if card.get("lang") == "ja" else "多音字"
        notes.append(f"{label}: {_text(' / '.join(readings))}{tail}")
    labels: list[str] = []
    for entry in entries:
        for definition in entry.get("definitions", []):
            for match in _LABEL_RE.finditer(definition):
                label = REGISTER_LABELS[match.group(1)]
                if label not in labels:
                    labels.append(label)
    if labels:
        notes.append("Register: " + ", ".join(labels))
    return "".join(f"<div>{n}</div>" for n in notes)


def cloze_hint(card: dict, entries: list[dict]) -> str:
    """At most three English words, so the blank has one right answer."""
    sense = chosen_sense(card)
    if sense.get("hint"):
        text = sense["hint"]
    elif sense:
        text = sense.get("gloss") or sense.get("definition") or ""
    elif entries and entries[0].get("definitions"):
        text = entries[0]["definitions"][0]
    else:
        return ""
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", text)
    text = re.split(r"[;,]", text)[0]
    text = re.sub(r"[{}:]", "", text)
    words = text.split()
    if card.get("lang") == "ja" and len(words) > 3 and words[0] == "to":
        words = words[1:]  # "to brush one's teeth" would lose the word that matters
    return " ".join(words[:3])


def cloze_text(card: dict, lang: Language, hint: str) -> str | None:
    """The sentence with the target as {{c1::target::hint}}, or None without a target."""
    target = card.get("target") or ""
    if not target or "}}" in target or "::" in target:
        return None
    parts = lang.cloze(card["sentence"], target, card.get("target_start"))
    if parts is None:
        return None
    inner = _text(parts.target) + (f"::{_text(hint)}" if hint else "")
    return _text(parts.before) + "{{c1::" + inner + "}}" + _text(parts.after)


def highlighted_html(card: dict, lang: Language) -> str:
    """The sentence with the target word marked (no blank)."""
    sentence = card["sentence"]
    parts = lang.cloze(sentence, card.get("target") or "", card.get("target_start"))
    if parts is None:
        return _text(sentence)
    mark = f'<span class="hl">{_text(parts.target)}</span>'
    return _text(parts.before) + mark + _text(parts.after)


def card_tags(card: dict, kind: str, lang_code: str | None = None) -> list[str]:
    tags = ["ytmine", f"ytmine::video::{card['video_id']}"]
    channel = slug(card.get("channel") or "")
    if channel:
        tags.append(f"ytmine::channel::{channel}")
    if kind in KIND_LABELS or kind in ("yojijukugo", "expression"):
        tags.append(f"ytmine::kind::{kind}")
    code = lang_code or card.get("lang")
    if code and code != "zh":
        tags.append(f"ytmine::lang::{code}")
    return tags


def _toggle(on: bool) -> str:
    return "y" if on else ""


def sentence_fields_v2(card: dict, lang: Language, options: ExportOptions) -> dict[str, str]:
    entries = card_entries(card, lang)
    audio = card.get("audio_file")
    link = watch_url(card["video_id"], card["start"])
    return {
        "Sentence": _text(card["sentence"]),
        "Audio": f"[sound:{audio}]" if audio else "",
        "Blanked": front_html(card, lang),
        "Highlighted": highlighted_html(card, lang),
        "Target": _text(card.get("target") or ""),
        "Pinyin": _text(card.get("pinyin") or ""),
        "English": _text(card.get("english") or ""),
        "Definition": definition_html(entries, sense=chosen_sense(card)),
        "Link": f'<a href="{html.escape(link)}">{format_timestamp(card["start"])}</a>',
        "ListeningCard": _toggle(options.listening),
        "ReadingCard": _toggle(options.reading),
    }


def vocab_key(card: dict, lang: Language) -> str:
    """One vocab note per headword. Simplified and traditional spellings share a key."""
    entries = card_entries(card, lang)
    return sentence_key(entries[0]["headword"] if entries else card["target"])


def vocab_fields(group: list[dict], lang: Language, options: ExportOptions) -> dict[str, str]:
    """Fields for one vocab note. `group` is every card that mined this word, oldest first.

    The oldest card supplies the main example. The others become extra examples, so mining
    a word again from another video adds to the note instead of creating a second one.
    """
    first = group[0]
    entries = next((e for c in group if (e := card_entries(c, lang))), [])
    sense = chosen_sense(first)
    kind = card_kind(first, entries)
    audio = first.get("audio_file")
    link = watch_url(first["video_id"], first["start"])
    readings = list(dict.fromkeys(e["reading"] for e in entries))
    examples = "".join(
        f'<div class="ex">{highlighted_html(c, lang)} '
        f'<span class="en">{_text(c.get("english") or "")}</span>'
        f"{'[sound:' + c['audio_file'] + ']' if c.get('audio_file') else ''}</div>"
        for c in group[1 : 1 + MAX_EXTRA_EXAMPLES]
    )
    return {
        "Word": _text(entries[0]["headword"] if entries else first["target"]),
        "Traditional": _text(next((e["alt_form"] for e in entries if e["alt_form"]), "")),
        "Pinyin": _text(" / ".join(readings) or lang.reading_text(first["target"])),
        "Definition": definition_html(entries, always_show_reading=False, sense=sense),
        "Kind": KIND_LABELS.get(kind, ""),
        "SentenceWithWordHighlighted": highlighted_html(first, lang),
        "SentenceBlanked": front_html(first, lang),
        "SentenceAudio": f"[sound:{audio}]" if audio else "",
        "English": _text(first.get("english") or ""),
        "Link": f'<a href="{html.escape(link)}">{format_timestamp(first["start"])}</a>',
        "Examples": examples,
        "SourceId": first["id"],
        "RecognitionCard": _toggle(options.vocab_recognition),
        "ProductionCard": _toggle(options.vocab_production),
    }


# -- cloze -------------------------------------------------------------------------------

CLOZE_NAME = "ytmine Mandarin cloze"
CLOZE_FIELDS = [
    "Text", "Word", "Pinyin", "Definition", "Nuance", "English", "Audio", "Image",
    "ContextBefore", "ContextAfter", "Link", "SourceId",
]  # fmt: skip
_CLOZE_FRONT = (
    '<div class="wrap">{{#Image}}<div class="shot">{{Image}}</div>{{/Image}}'
    '{{#ContextBefore}}<div class="ctx">{{ContextBefore}}</div>{{/ContextBefore}}'
    '<div class="sentence">{{cloze:Text}}</div>'
    '{{#ContextAfter}}<div class="ctx">{{ContextAfter}}</div>{{/ContextAfter}}</div>'
)
CLOZE_TEMPLATES = [
    {
        "name": "Cloze",
        "qfmt": _CLOZE_FRONT,
        "afmt": (
            _CLOZE_FRONT + '<hr id="answer"><div class="wrap">{{Audio}}'
            '{{#Word}}<div class="target">{{Word}}</div>{{/Word}}\n'
            '<div class="pinyin">{{Pinyin}}</div>\n'
            '{{#Definition}}<div class="definition">{{Definition}}</div>{{/Definition}}\n'
            '{{#Nuance}}<div class="nuance">{{Nuance}}</div>{{/Nuance}}\n'
            '<div class="english">{{English}}</div>\n'
            '<div class="link">{{Link}}</div></div>'
        ),
    }
]
CSS_CLOZE = (
    CSS_V2
    + """
.cloze { color: #2563eb; font-weight: bold; }
.nightMode .cloze, .card.nightMode .cloze { color: #60a5fa; }
.ctx { font-size: 20px; color: #6b7280; margin: 6px 0; }
.shot img { max-width: 100%; max-height: 260px; border-radius: 6px; }
.nuance { margin: 8px 0; font-size: 16px; text-align: left; display: inline-block; }
.definition .other { opacity: 0.65; font-size: 16px; }
.definition .chosen { font-weight: 600; }
.nightMode .ctx, .card.nightMode .ctx { color: #9ca3af; }
"""
)


def _word_line(card: dict, entries: list[dict]) -> str:
    """The target word with the reading that fits the sentence (or the dictionary's first)."""
    target = card.get("target") or ""
    reading = chosen_sense(card).get("pinyin") or (entries[0]["reading"] if entries else "")
    return _text(target) + (f' <span class="rd">{_text(reading)}</span>' if reading else "")


def _image_tag(card: dict) -> str:
    image = card.get("image_file")
    return f'<img src="{html.escape(image)}">' if image else ""


def cloze_fields(card: dict, lang: Language) -> dict[str, str] | None:
    """One cloze note for one sentence, or None if the card has no target word."""
    entries = card_entries(card, lang)
    text = cloze_text(card, lang, cloze_hint(card, entries))
    if text is None:
        return None
    audio = card.get("audio_file")
    link = watch_url(card["video_id"], card["start"])
    return {
        "Text": text,
        "Word": _word_line(card, entries),
        "Pinyin": _text(card.get("pinyin") or ""),
        "Definition": definition_html(entries, sense=chosen_sense(card)),
        "Nuance": nuance_html(card, entries),
        "English": _text(card.get("english") or ""),
        "Audio": f"[sound:{audio}]" if audio else "",
        "Image": _image_tag(card),
        "ContextBefore": "<br>".join(_text(t) for t in card.get("context_before") or []),
        "ContextAfter": "<br>".join(_text(t) for t in card.get("context_after") or []),
        "Link": f'<a href="{html.escape(link)}">{format_timestamp(card["start"])}</a>',
        "SourceId": card["id"],
    }


def cloze_word_fields(group: list[dict], lang: Language, limit: int) -> dict[str, str] | None:
    """One cloze note for a word: up to `limit` of its sentences, oldest first, all as c1.

    One answer fills every blank, so no sentence gives away another. New sentences are added
    after the existing ones, so the note grows instead of changing under the user.
    """
    first = group[0]
    entries = next((e for c in group if (e := card_entries(c, lang))), [])
    hint = cloze_hint(first, entries)
    rows = []
    for card in group:
        text = cloze_text(card, lang, hint)
        if text is not None:
            rows.append((card, text))
        if len(rows) >= limit:
            break
    if not rows:
        return None
    audio = "".join(f"[sound:{c['audio_file']}]" for c, _ in rows if c.get("audio_file"))
    link = watch_url(first["video_id"], first["start"])
    return {
        "Text": "<br>".join(text for _, text in rows),
        "Word": _word_line(first, entries),
        "Pinyin": "<br>".join(_text(c.get("pinyin") or "") for c, _ in rows),
        "Definition": definition_html(entries, sense=chosen_sense(first)),
        "Nuance": nuance_html(first, entries),
        "English": "<br>".join(_text(c.get("english") or "") for c, _ in rows),
        "Audio": audio,
        "Image": next((tag for c, _ in rows if (tag := _image_tag(c))), ""),
        "ContextBefore": "",
        "ContextAfter": "",
        "Link": f'<a href="{html.escape(link)}">{format_timestamp(first["start"])}</a>',
        "SourceId": first["id"],
    }


def _cloze_model() -> genanki.Model:
    return genanki.Model(
        CLOZE_MODEL_ID,
        CLOZE_NAME,
        fields=[{"name": name} for name in CLOZE_FIELDS],
        templates=CLOZE_TEMPLATES,
        css=CSS_CLOZE,
        model_type=genanki.Model.CLOZE,
    )


def _sentence_model() -> genanki.Model:
    return genanki.Model(
        SENTENCE_V2_MODEL_ID,
        SENTENCE_V2_NAME,
        fields=[{"name": name} for name in SENTENCE_V2_FIELDS],
        templates=SENTENCE_TEMPLATES,
        css=CSS_V2,
    )


def _vocab_model() -> genanki.Model:
    return genanki.Model(
        VOCAB_MODEL_ID,
        VOCAB_NAME,
        fields=[{"name": name} for name in VOCAB_FIELDS],
        templates=VOCAB_TEMPLATES,
        css=CSS_V2,
    )


@dataclass(frozen=True)
class Preset:
    """Everything that differs between languages: note types, decks, GUIDs and field builders.

    Chinese is `ZH_PRESET`; Japanese lives in export_ja.py. `build_package` has one code path
    and asks the card's preset for the rest.
    """

    code: str
    sentence_model: Callable[[], genanki.Model]
    sentence_names: list[str]
    sentence_fields: Callable[[dict, Language, ExportOptions], dict[str, str]]
    vocab_model: Callable[[], genanki.Model]
    vocab_names: list[str]
    vocab_key: Callable[[dict, Language], str]
    vocab_fields: Callable[[list[dict], Language, ExportOptions], dict[str, str]]
    cloze_model: Callable[[], genanki.Model]
    cloze_names: list[str]
    cloze_fields: Callable[[dict, Language], dict[str, str] | None]
    cloze_word_fields: Callable[[list[dict], Language, int], dict[str, str] | None]
    sentences_deck_id: int
    vocab_deck_id: int
    cloze_deck_id: int
    guid_sentence: str
    guid_vocab: str
    guid_cloze: str
    guid_cloze_word: str
    split_prefix: str = ""  # keeps per-channel and per-video deck IDs apart between languages


ZH_PRESET = Preset(
    code="zh",
    sentence_model=_sentence_model,
    sentence_names=SENTENCE_V2_FIELDS,
    sentence_fields=sentence_fields_v2,
    vocab_model=_vocab_model,
    vocab_names=VOCAB_FIELDS,
    vocab_key=vocab_key,
    vocab_fields=vocab_fields,
    cloze_model=_cloze_model,
    cloze_names=CLOZE_FIELDS,
    cloze_fields=cloze_fields,
    cloze_word_fields=cloze_word_fields,
    sentences_deck_id=SENTENCES_DECK_ID,
    vocab_deck_id=VOCAB_DECK_ID,
    cloze_deck_id=CLOZE_DECK_ID,
    guid_sentence="ytmine-sentence-v2",
    guid_vocab="ytmine-vocab",
    guid_cloze="ytmine-cloze",
    guid_cloze_word="ytmine-cloze-word",
)


def preset_for(lang: Language) -> Preset:
    """The preset for a language. Japanese is imported only when it is needed."""
    if lang.code == "ja":
        from ytmine import export_ja

        return export_ja.JA_PRESET
    return ZH_PRESET


def build_package(
    cards: list[dict],
    media_dir: Path,
    deck_name: str,
    options: ExportOptions | None = None,
    lang: Language | None = None,
    vocab_context: list[dict] | None = None,
    deck_names: dict[str, str] | None = None,
) -> genanki.Package:
    """Assemble a genanki package with every card's notes and audio clips.

    Chinese cards without `note_v` 2 go through the original note type into the original deck.
    New cards produce a v2 sentence note in `<deck>::Sentences` and, when they have a target
    word, one vocab note per headword in `<deck>::Vocab`. Japanese cards do the same with the
    Japanese note types.

    `deck_names` maps a language code to its deck name; a language missing from it uses
    `deck_name`. One package can hold both languages, and vocab notes are never shared
    between them.

    `vocab_context` is every card (oldest first). When given, a vocab note is built from all of
    them that mined the word, so exporting only some cards still writes the whole note.
    """
    options = options or ExportOptions()
    legacy_model = _model()
    models: dict[str, dict[str, genanki.Model]] = {}
    decks: dict[int, genanki.Deck] = {}

    def model(preset: Preset, kind: str) -> genanki.Model:
        """One model object per preset and kind, made when first needed."""
        made = models.setdefault(preset.code, {})
        if kind not in made:
            made[kind] = getattr(preset, f"{kind}_model")()
        return made[kind]

    def deck(deck_id: int, name: str) -> genanki.Deck:
        if deck_id not in decks:
            decks[deck_id] = genanki.Deck(deck_id, name)
        return decks[deck_id]

    def name_for(code: str) -> str:
        return (deck_names or {}).get(code) or deck_name

    media_files: dict[str, str] = {}  # file name -> path, so a clip is only added once

    def attach_audio(fields: dict[str, str], *names: str) -> None:
        """Keep each [sound:...] or <img src> only if its file exists, and register the file."""
        for name in names:
            for match in list(re.finditer(_MEDIA_RE, fields[name])):
                file = match.group(1) or match.group(2)
                path = media_dir / file
                if path.is_file():
                    media_files[file] = str(path)
                else:
                    fields[name] = fields[name].replace(match.group(0), "")

    vocab_groups: dict[tuple[str, str], list[dict]] = {}
    cloze_groups: dict[tuple[str, str], list[dict]] = {}
    for card in cards:
        card_lang = lang or get_language(card.get("lang", "zh"))
        preset = preset_for(card_lang)
        base_name = name_for(card_lang.code)
        if preset is ZH_PRESET and not is_v2(card):
            fields = note_fields(card, card_lang)
            attach_audio(fields, "Audio")
            deck(DECK_ID, base_name).add_note(
                _Note(
                    model=legacy_model,
                    fields=[fields[name] for name in FIELDS],
                    guid=genanki.guid_for(card["id"]),
                    tags=["ytmine"],
                    modified=card_modified(card),
                )
            )
            continue

        entries = card_entries(card, card_lang)
        kind = card_kind(card, entries)
        tags = card_tags(card, kind, preset.code)
        if options.sentences and not card.get("vocab_only"):
            fields = preset.sentence_fields(card, card_lang, options)
            attach_audio(fields, *(n for n in ("Audio", "Image") if n in fields))
            sentence_deck = f"{base_name}::Sentences"
            deck_id = preset.sentences_deck_id
            if options.deck_split == "channel" and card.get("channel"):
                sentence_deck += f"::{_deck_part(card['channel'])}"
                deck_id = _deck_id(preset.split_prefix + "channel", card["channel"])
            elif options.deck_split == "video":
                sentence_deck += f"::{_deck_part(card.get('title') or card['video_id'])}"
                deck_id = _deck_id(preset.split_prefix + "video", card["video_id"])
            deck(deck_id, sentence_deck).add_note(
                _Note(
                    model=model(preset, "sentence"),
                    fields=[fields[name] for name in preset.sentence_names],
                    guid=genanki.guid_for(preset.guid_sentence, card["id"]),
                    tags=tags,
                    modified=card_modified(card),
                )
            )
        if options.vocab and card.get("target"):
            key = (preset.code, preset.vocab_key(card, card_lang))
            vocab_groups.setdefault(key, []).append(card)
        if options.cloze and card.get("target") and not card.get("vocab_only"):
            if options.cloze_layout == "multi":
                key = (preset.code, preset.vocab_key(card, card_lang))
                cloze_groups.setdefault(key, []).append(card)
                continue
            fields = preset.cloze_fields(card, card_lang)
            if fields is not None:
                attach_audio(fields, "Audio", "Image")
                deck(preset.cloze_deck_id, f"{base_name}::Cloze").add_note(
                    _Note(
                        model=model(preset, "cloze"),
                        fields=[fields[name] for name in preset.cloze_names],
                        guid=genanki.guid_for(preset.guid_cloze, card["id"]),
                        tags=tags,
                        modified=card_modified(card),
                    )
                )

    def completed(
        groups: dict[tuple[str, str], list[dict]],
    ) -> dict[tuple[str, str], list[dict]]:
        """Each word's group from every card that mined it, not just the ones exported now."""
        if vocab_context is None or not groups:
            return groups
        complete: dict[tuple[str, str], list[dict]] = {key: [] for key in groups}
        for card in vocab_context:
            if is_v2(card) and card.get("target"):
                card_lang = lang or get_language(card.get("lang", "zh"))
                key = (card_lang.code, preset_for(card_lang).vocab_key(card, card_lang))
                if key in complete:
                    complete[key].append(card)
        return {key: group or groups[key] for key, group in complete.items()}

    vocab_groups = completed(vocab_groups)
    cloze_groups = completed(cloze_groups)

    def group_tags(group: list[dict], card_lang: Language, preset: Preset) -> list[str]:
        tags: list[str] = []
        for card in group:
            kind = card_kind(card, card_entries(card, card_lang))
            tags += [t for t in card_tags(card, kind, preset.code) if t not in tags]
        return tags

    for (code, key), group in cloze_groups.items():
        card_lang = lang or get_language(group[0].get("lang", "zh"))
        preset = preset_for(card_lang)
        fields = preset.cloze_word_fields(group, card_lang, options.cloze_max_sentences)
        if fields is None:
            continue
        attach_audio(fields, "Audio", "Image")
        deck(preset.cloze_deck_id, f"{name_for(code)}::Cloze").add_note(
            _Note(
                model=model(preset, "cloze"),
                fields=[fields[name] for name in preset.cloze_names],
                guid=genanki.guid_for(preset.guid_cloze_word, key),
                tags=group_tags(group, card_lang, preset),
                modified=max(card_modified(c) for c in group),
            )
        )

    for (code, key), group in vocab_groups.items():
        card_lang = lang or get_language(group[0].get("lang", "zh"))
        preset = preset_for(card_lang)
        fields = preset.vocab_fields(group, card_lang, options)
        attach_audio(fields, "SentenceAudio", "Examples")
        deck(preset.vocab_deck_id, f"{name_for(code)}::Vocab").add_note(
            _Note(
                model=model(preset, "vocab"),
                fields=[fields[name] for name in preset.vocab_names],
                guid=genanki.guid_for(preset.guid_vocab, key),
                tags=group_tags(group, card_lang, preset),
                modified=max(card_modified(c) for c in group),
            )
        )

    package = genanki.Package(list(decks.values()))
    package.media_files = list(media_files.values())
    return package


def note_count(package: genanki.Package) -> int:
    decks = package.decks if isinstance(package.decks, list) else [package.decks]
    return sum(len(d.notes) for d in decks)


def export_apkg(
    cards: list[dict],
    media_dir: Path,
    deck_name: str,
    out_path: Path,
    options: ExportOptions | None = None,
) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    build_package(cards, media_dir, deck_name, options).write_to_file(str(out_path))
    return out_path
