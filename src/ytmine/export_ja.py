"""Japanese note types for the Anki export.

Same layout as the Chinese ones in export.py (sentence with Listening and Reading cards, vocab
with Recognition and Production cards, optional cloze), with their own fixed IDs, decks and GUID
prefixes, so a kanji word mined in both languages gives two separate notes. The sentence is shown
with Anki's own furigana filter, fed by the `Furigana` field (` 昨日[きのう]は 食[た]べた`).
"""

from __future__ import annotations

import html
import re

import genanki

from ytmine import export
from ytmine.export import (
    CSS_CLOZE,
    CSS_V2,
    ExportOptions,
    Preset,
    _image_tag,
    _text,
    _toggle,
    card_entries,
    card_kind,
    chosen_sense,
    cloze_hint,
    cloze_text,
    definition_html,
    format_timestamp,
    front_html,
    highlighted_html,
    nuance_html,
)
from ytmine.fetch import watch_url
from ytmine.history import sentence_key
from ytmine.lang import Language

# Never change these once released, or existing users will get duplicate decks and note types.
SENTENCE_MODEL_ID = 1408236717
VOCAB_MODEL_ID = 1957410283
CLOZE_MODEL_ID = 1239675802
SENTENCES_DECK_ID = 1771546028
VOCAB_DECK_ID = 1090483625
CLOZE_DECK_ID = 1865302147

SENTENCE_NAME = "ytmine Japanese sentence"
SENTENCE_FIELDS = [
    "Sentence", "Audio", "Blanked", "Highlighted", "Target", "Reading", "Pitch", "Furigana",
    "English", "Definition", "Image", "Link", "ListeningCard", "ReadingCard",
]  # fmt: skip
VOCAB_NAME = "ytmine Japanese vocab"
VOCAB_FIELDS = [
    "Word", "Reading", "Pitch", "Frequency", "Definition", "Kind", "SentenceWithWordHighlighted",
    "SentenceBlanked", "SentenceAudio", "Furigana", "English", "Link", "Examples", "SourceId",
    "RecognitionCard", "ProductionCard",
]  # fmt: skip
CLOZE_NAME = "ytmine Japanese cloze"
CLOZE_FIELDS = [
    "Text", "Word", "Reading", "Pitch", "Furigana", "Definition", "Nuance", "English", "Audio",
    "Image", "ContextBefore", "ContextAfter", "Frequency", "Link", "SourceId",
]  # fmt: skip

KIND_LABELS = {"yojijukugo": "四字熟語 yojijukugo", "expression": "表現 expression"}

# -- pitch accent ----------------------------------------------------------------------

_SMALL = set("ゃゅょぁぃぅぇぉゎゕゖャュョァィゥェォヮ")  # joins the mora before it
_LINE = "2px solid currentColor"
_NO_LINE = "2px solid transparent"  # keeps low morae at the same height as high ones
_KATAKANA = {code: code - 0x60 for code in range(ord("ァ"), ord("ヶ") + 1)}


def morae(reading: str) -> list[str]:
    """Split a reading into morae. Small kana join the one before; っ, ー and ん stand alone."""
    out: list[str] = []
    for char in reading:
        if char in _SMALL and out:
            out[-1] += char
        else:
            out.append(char)
    return out


def pitch_pattern(count: int, drop: int) -> list[bool]:
    """High (True) or low (False) for each of `count` morae when the pitch falls after `drop`.

    0 is flat (first low, the rest high), 1 starts high, n starts low and stays high through
    mora n.
    """
    if drop == 0:
        return [i > 0 for i in range(count)]
    if drop == 1:
        return [i == 0 for i in range(count)]
    return [0 < i < drop for i in range(count)]


def pitch_graph(reading: str, drop: int) -> str:
    """The reading with a line over the high morae and a mark where the pitch drops."""
    parts = morae(reading)
    pattern = pitch_pattern(len(parts), drop)
    last_high = max((i for i, high in enumerate(pattern) if high), default=-1)
    spans = []
    for i, (mora, high) in enumerate(zip(parts, pattern, strict=True)):
        style = f"border-top:{_LINE if high else _NO_LINE}"
        if drop > 0 and i == last_high:
            style += f";border-right:{_LINE}"
        spans.append(f'<span style="{style}">{_text(mora)}</span>')
    return "".join(spans)


def to_hiragana(text: str) -> str:
    return text.translate(_KATAKANA)


def pitch_source(entries: list[dict], prefer: str = "") -> dict | None:
    """The entry whose pitch to show: the one with the preferred reading, else the first."""
    with_pitch = [e for e in entries if e.get("pitch")]
    if not with_pitch:
        return None
    return next((e for e in with_pitch if prefer and e.get("reading") == prefer), with_pitch[0])


def _entry_reading(entry: dict) -> str:
    return entry.get("reading") or to_hiragana(entry.get("headword") or "")


def pitch_html(entries: list[dict], prefer: str = "") -> str:
    """One graph per listed pitch position, each followed by its number such as [2]."""
    entry = pitch_source(entries, prefer)
    if entry is None:
        return ""
    reading = _entry_reading(entry)
    shown = []
    for position in dict.fromkeys(entry["pitch"]):
        shown.append(
            '<span class="pitch" style="white-space:nowrap">'
            f"{pitch_graph(reading, int(position))}"
            f'<span style="color:#888;font-size:0.8em"> [{int(position)}]</span></span>'
        )
    return "&emsp;".join(shown)


def pitch_position(entries: list[dict], prefer: str = "") -> str:
    """Just the numbers: [0],[2]."""
    entry = pitch_source(entries, prefer)
    if entry is None:
        return ""
    return ",".join(f"[{int(n)}]" for n in dict.fromkeys(entry["pitch"]))


def frequency_text(entries: list[dict]) -> str:
    """The first entry's frequency ranks as text: `JPDB: 311, BCCWJ: 1204`."""
    entry = next((e for e in entries if e.get("frequency")), None)
    if entry is None:
        return ""
    return ", ".join(f"{title}: {rank}" for title, rank in entry["frequency"])


def frequency_number(entries: list[dict]) -> str:
    """The digits of the first rank, for a sort field."""
    entry = next((e for e in entries if e.get("frequency")), None)
    if entry is None:
        return ""
    match = re.search(r"\d+", str(entry["frequency"][0][1]).replace(",", ""))
    return match.group(0) if match else ""


# -- words -----------------------------------------------------------------------------


def headword(card: dict, entries: list[dict]) -> str:
    """The dictionary form: the entry's headword, else the base form, else the word as written."""
    if entries and entries[0].get("headword"):
        return entries[0]["headword"]
    return card.get("target_base") or card.get("target") or ""


def word_reading(card: dict, entries: list[dict]) -> str:
    """The word's reading (hiragana): the one the AI picked, else the dictionary's first."""
    return chosen_sense(card).get("pinyin") or (_entry_reading(entries[0]) if entries else "")


def _link(card: dict) -> str:
    link = watch_url(card["video_id"], card["start"])
    return f'<a href="{html.escape(link)}">{format_timestamp(card["start"])}</a>'


def sentence_fields(card: dict, lang: Language, options: ExportOptions) -> dict[str, str]:
    entries = card_entries(card, lang)
    audio = card.get("audio_file")
    reading = word_reading(card, entries)
    return {
        "Sentence": _text(card["sentence"]),
        "Audio": f"[sound:{audio}]" if audio else "",
        "Blanked": front_html(card, lang),
        "Highlighted": highlighted_html(card, lang),
        "Target": _text(card.get("target") or ""),
        "Reading": _text(reading),
        "Pitch": pitch_html(entries, reading),
        "Furigana": _text(card.get("pinyin") or ""),
        "English": _text(card.get("english") or ""),
        "Definition": definition_html(entries, sense=chosen_sense(card)),
        "Image": _image_tag(card),
        "Link": _link(card),
        "ListeningCard": _toggle(options.listening),
        "ReadingCard": _toggle(options.reading),
    }


def vocab_key(card: dict, lang: Language) -> str:
    """One vocab note per dictionary form, so 食べた and 食べない share 食べる."""
    return sentence_key(headword(card, card_entries(card, lang)))


def vocab_fields(group: list[dict], lang: Language, options: ExportOptions) -> dict[str, str]:
    """Fields for one vocab note. `group` is every card that mined this word, oldest first."""
    first = group[0]
    entries = next((e for c in group if (e := card_entries(c, lang))), [])
    sense = chosen_sense(first)
    word = headword(first, entries)
    readings = list(dict.fromkeys(_entry_reading(e) for e in entries if _entry_reading(e)))
    reading = " / ".join(readings) or lang.reading(word) or ""
    audio = first.get("audio_file")
    examples = "".join(
        f'<div class="ex">{highlighted_html(c, lang)} '
        f'<span class="en">{_text(c.get("english") or "")}</span>'
        f"{'[sound:' + c['audio_file'] + ']' if c.get('audio_file') else ''}</div>"
        for c in group[1 : 1 + export.MAX_EXTRA_EXAMPLES]
    )
    return {
        "Word": _text(word),
        "Reading": _text(reading),
        "Pitch": pitch_html(entries, word_reading(first, entries)),
        "Frequency": _text(frequency_text(entries)),
        "Definition": definition_html(entries, always_show_reading=False, sense=sense),
        "Kind": KIND_LABELS.get(card_kind(first, entries), ""),
        "SentenceWithWordHighlighted": highlighted_html(first, lang),
        "SentenceBlanked": front_html(first, lang),
        "SentenceAudio": f"[sound:{audio}]" if audio else "",
        "Furigana": _text(first.get("pinyin") or ""),
        "English": _text(first.get("english") or ""),
        "Link": _link(first),
        "Examples": examples,
        "SourceId": first["id"],
        "RecognitionCard": _toggle(options.vocab_recognition),
        "ProductionCard": _toggle(options.vocab_production),
    }


def furigana_notation(pieces: list[tuple[str, str]]) -> str:
    """Pieces of (text, reading) as Anki furigana: 食[た]べる. A space starts each later reading."""
    out = ""
    for piece, ruby in pieces:
        out += f"{' ' if out else ''}{_text(piece)}[{_text(ruby)}]" if ruby else _text(piece)
    return out


def word_furigana(card: dict, entries: list[dict]) -> str:
    """The dictionary form with furigana, like 食[た]べる. Without a reading, just the word."""
    from ytmine.lang.ja import furigana

    word = headword(card, entries)
    return furigana_notation(furigana(word, word_reading(card, entries)))


_RUBY_RE = re.compile(r"( ?)([^ \[\]]+)\[([^\]]*)\]")


def sentence_furigana(card: dict, lang: Language) -> str:
    """The sentence reading with the target word in <b>, or plain if that cannot be done safely.

    The reading is ytmine's own notation (` 昨日[きのう]は 食[た]べた`). It is read back into
    units, and the bold is only put in when the units add up to the sentence and the word starts
    and ends on a unit boundary.
    """
    notation = card.get("pinyin") or ""
    plain = _text(notation)
    target = card.get("target") or ""
    parts = lang.cloze(card["sentence"], target, card.get("target_start")) if target else None
    if parts is None or not notation:
        return plain
    units: list[tuple[str, str, str]] = []  # surface, leading space, rendered text
    at = 0
    for match in _RUBY_RE.finditer(notation):
        units += [(ch, "", _text(ch)) for ch in notation[at : match.start()]]
        lead = match.group(1) if match.start() > 0 else ""
        base, ruby = match.group(2), match.group(3)
        units.append((base, lead, f"{_text(base)}[{_text(ruby)}]"))
        at = match.end()
    units += [(ch, "", _text(ch)) for ch in notation[at:]]
    if "".join(u[0] for u in units) != card["sentence"]:
        return plain
    begin, end = len(parts.before), len(parts.before) + len(parts.target)
    offset, first, last = 0, None, None
    for i, (surface, _, _) in enumerate(units):
        if offset == begin:
            first = i
        offset += len(surface)
        if offset == end:
            last = i
    if first is None or last is None or last < first:
        return plain
    out = ""
    for i, (_, lead, text) in enumerate(units):
        out += lead
        if i == first:
            out += "<b>"
        out += text
        if i == last:
            out += "</b>"
    return out


def _word_line(card: dict, entries: list[dict]) -> str:
    """The dictionary form with its reading, and the form in the sentence if it differs."""
    word, reading = headword(card, entries), word_reading(card, entries)
    line = _text(word) + (f' <span class="rd">{_text(reading)}</span>' if reading else "")
    target = card.get("target") or ""
    if target and target != word:
        line += f' <span class="form">({_text(target)})</span>'
    return line


def cloze_fields(card: dict, lang: Language) -> dict[str, str] | None:
    """One cloze note for one sentence, or None if the card has no target word."""
    entries = card_entries(card, lang)
    text = cloze_text(card, lang, cloze_hint(card, entries))
    if text is None:
        return None
    audio = card.get("audio_file")
    reading = word_reading(card, entries)
    return {
        "Text": text,
        "Word": _word_line(card, entries),
        "Reading": _text(reading),
        "Pitch": pitch_html(entries, reading),
        "Furigana": _text(card.get("pinyin") or ""),
        "Definition": definition_html(entries, sense=chosen_sense(card)),
        "Nuance": nuance_html(card, entries),
        "English": _text(card.get("english") or ""),
        "Audio": f"[sound:{audio}]" if audio else "",
        "Image": _image_tag(card),
        "ContextBefore": "<br>".join(_text(t) for t in card.get("context_before") or []),
        "ContextAfter": "<br>".join(_text(t) for t in card.get("context_after") or []),
        "Frequency": _text(frequency_text(entries)),
        "Link": _link(card),
        "SourceId": card["id"],
    }


def cloze_word_fields(group: list[dict], lang: Language, limit: int) -> dict[str, str] | None:
    """One cloze note for a word: up to `limit` of its sentences, oldest first, all as c1."""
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
    reading = word_reading(first, entries)
    return {
        "Text": "<br>".join(text for _, text in rows),
        "Word": _word_line(first, entries),
        "Reading": _text(reading),
        "Pitch": pitch_html(entries, reading),
        "Furigana": "<br>".join(_text(c.get("pinyin") or "") for c, _ in rows),
        "Definition": definition_html(entries, sense=chosen_sense(first)),
        "Nuance": nuance_html(first, entries),
        "English": "<br>".join(_text(c.get("english") or "") for c, _ in rows),
        "Audio": audio,
        "Image": next((tag for c, _ in rows if (tag := _image_tag(c))), ""),
        "ContextBefore": "",
        "ContextAfter": "",
        "Frequency": _text(frequency_text(entries)),
        "Link": _link(first),
        "SourceId": first["id"],
    }


# -- templates and style ---------------------------------------------------------------

_WRAP = '<div class="wrap" lang="ja">'
# The sentence with furigana, or plain when the card has none.
_FURIGANA_SENTENCE = (
    '{{#Furigana}}<div class="sentence">{{furigana:Furigana}}</div>{{/Furigana}}'
    '{{^Furigana}}<div class="sentence">{{Sentence}}</div>{{/Furigana}}\n'
)
_SENTENCE_DETAILS = (
    _FURIGANA_SENTENCE + '{{#Target}}<div class="target">{{Target}}</div>{{/Target}}\n'
    '{{#Reading}}<div class="reading">{{Reading}}</div>{{/Reading}}\n'
    '{{#Pitch}}<div class="pitchline">{{Pitch}}</div>{{/Pitch}}\n'
    '{{#Definition}}<div class="definition">{{Definition}}</div>{{/Definition}}\n'
    '<div class="english">{{English}}</div>\n'
    '{{#Image}}<div class="shot">{{Image}}</div>{{/Image}}\n'
    '<div class="link">{{Link}}</div>'
)
SENTENCE_TEMPLATES = [
    {
        "name": "Listening",
        "qfmt": (
            "{{#ListeningCard}}" + _WRAP + "{{Audio}}"
            '<div class="sentence">{{Blanked}}</div></div>{{/ListeningCard}}'
        ),
        "afmt": '{{FrontSide}}<hr id="answer">' + _WRAP + _SENTENCE_DETAILS + "</div>",
    },
    {
        "name": "Reading",
        "qfmt": (
            "{{#ReadingCard}}"
            + _WRAP
            + '<div class="sentence">{{Highlighted}}</div></div>{{/ReadingCard}}'
        ),
        "afmt": ('{{FrontSide}}<hr id="answer">' + _WRAP + _SENTENCE_DETAILS + "{{Audio}}</div>"),
    },
]
_VOCAB_SENTENCE = (
    '<div class="sentence">{{SentenceWithWordHighlighted}}</div>{{SentenceAudio}}\n'
    '{{#Furigana}}<div class="furi">{{furigana:Furigana}}</div>{{/Furigana}}\n'
    '<div class="english">{{English}}</div>\n'
    '{{#Examples}}<div class="examples">{{Examples}}</div>{{/Examples}}\n'
    '<div class="link">{{Link}}</div>'
)
_VOCAB_WORD_INFO = (
    '<div class="reading">{{Reading}}</div>\n'
    '{{#Pitch}}<div class="pitchline">{{Pitch}}</div>{{/Pitch}}\n'
)
VOCAB_TEMPLATES = [
    {
        "name": "Recognition",
        "qfmt": (
            "{{#RecognitionCard}}" + _WRAP + '<div class="word">{{Word}}</div></div>'
            "{{/RecognitionCard}}"
        ),
        "afmt": (
            '{{FrontSide}}<hr id="answer">'
            + _WRAP
            + _VOCAB_WORD_INFO
            + '{{#Kind}}<div class="kind">{{Kind}}</div>{{/Kind}}\n'
            '<div class="definition">{{Definition}}</div>\n'
            '{{#Frequency}}<div class="freq">{{Frequency}}</div>{{/Frequency}}\n'
            + _VOCAB_SENTENCE
            + "</div>"
        ),
    },
    {
        "name": "Production",
        "qfmt": (
            "{{#ProductionCard}}" + _WRAP + '<div class="definition">{{Definition}}</div>'
            '<div class="sentence">{{SentenceBlanked}}</div></div>{{/ProductionCard}}'
        ),
        "afmt": (
            '{{FrontSide}}<hr id="answer">'
            + _WRAP
            + '<div class="word">{{Word}}</div>\n'
            + _VOCAB_WORD_INFO
            + _VOCAB_SENTENCE
            + "</div>"
        ),
    },
]
_CLOZE_FRONT = (
    _WRAP + '{{#Image}}<div class="shot">{{Image}}</div>{{/Image}}'
    '{{#ContextBefore}}<div class="ctx">{{ContextBefore}}</div>{{/ContextBefore}}'
    '<div class="sentence">{{cloze:Text}}</div>'
    '{{#ContextAfter}}<div class="ctx">{{ContextAfter}}</div>{{/ContextAfter}}</div>'
)
CLOZE_TEMPLATES = [
    {
        "name": "Cloze",
        "qfmt": _CLOZE_FRONT,
        "afmt": (
            _CLOZE_FRONT + '<hr id="answer">' + _WRAP + "{{Audio}}"
            '{{#Word}}<div class="target">{{Word}}</div>{{/Word}}\n'
            '{{#Pitch}}<div class="pitchline">{{Pitch}}</div>{{/Pitch}}\n'
            '{{#Furigana}}<div class="furi">{{furigana:Furigana}}</div>{{/Furigana}}\n'
            '{{#Definition}}<div class="definition">{{Definition}}</div>{{/Definition}}\n'
            '{{#Nuance}}<div class="nuance">{{Nuance}}</div>{{/Nuance}}\n'
            '{{#Frequency}}<div class="freq">{{Frequency}}</div>{{/Frequency}}\n'
            '<div class="english">{{English}}</div>\n'
            '<div class="link">{{Link}}</div></div>'
        ),
    }
]

_JA_FONTS = '"Hiragino Sans", "Yu Gothic", "Noto Sans CJK JP", "Meiryo", sans-serif'
_EXTRA_CSS = """
.reading, .furi, .freq, .form { color: #6b7280; }
.furi { font-size: 22px; margin: 6px 0; }
.freq { font-size: 14px; margin-top: 4px; }
.pitchline { font-size: 22px; margin: 4px 0; }
.rd { color: #6b7280; }
ruby rt { font-size: 0.5em; color: #6b7280; }
.sentence ruby rt { font-size: 0.45em; }
.nightMode .reading, .nightMode .furi, .nightMode .freq, .nightMode .form, .nightMode .rd,
.card.nightMode .reading, .card.nightMode .furi, .card.nightMode .freq,
.card.nightMode .form, .card.nightMode .rd,
.nightMode ruby rt, .card.nightMode ruby rt { color: #9ca3af; }
"""


def _japanese_css(base: str) -> str:
    """The Chinese stylesheet with the Japanese font stack first, so kanji use Japanese glyphs."""
    css = re.sub(r"font-family:[^;]*;", f"font-family: {_JA_FONTS};", base, count=1)
    return css + _EXTRA_CSS


CSS_JA = _japanese_css(CSS_V2)
CSS_JA_CLOZE = _japanese_css(CSS_CLOZE)


def sentence_model() -> genanki.Model:
    return genanki.Model(
        SENTENCE_MODEL_ID,
        SENTENCE_NAME,
        fields=[{"name": name} for name in SENTENCE_FIELDS],
        templates=SENTENCE_TEMPLATES,
        css=CSS_JA,
    )


def vocab_model() -> genanki.Model:
    return genanki.Model(
        VOCAB_MODEL_ID,
        VOCAB_NAME,
        fields=[{"name": name} for name in VOCAB_FIELDS],
        templates=VOCAB_TEMPLATES,
        css=CSS_JA,
    )


def cloze_model() -> genanki.Model:
    return genanki.Model(
        CLOZE_MODEL_ID,
        CLOZE_NAME,
        fields=[{"name": name} for name in CLOZE_FIELDS],
        templates=CLOZE_TEMPLATES,
        css=CSS_JA_CLOZE,
        model_type=genanki.Model.CLOZE,
    )


JA_PRESET = Preset(
    code="ja",
    sentence_model=sentence_model,
    sentence_names=SENTENCE_FIELDS,
    sentence_fields=sentence_fields,
    vocab_model=vocab_model,
    vocab_names=VOCAB_FIELDS,
    vocab_key=vocab_key,
    vocab_fields=vocab_fields,
    cloze_model=cloze_model,
    cloze_names=CLOZE_FIELDS,
    cloze_fields=cloze_fields,
    cloze_word_fields=cloze_word_fields,
    sentences_deck_id=SENTENCES_DECK_ID,
    vocab_deck_id=VOCAB_DECK_ID,
    cloze_deck_id=CLOZE_DECK_ID,
    guid_sentence="ytmine-ja-sentence",
    guid_vocab="ytmine-ja-vocab",
    guid_cloze="ytmine-ja-cloze",
    guid_cloze_word="ytmine-ja-cloze-word",
    split_prefix="ja-",
)
