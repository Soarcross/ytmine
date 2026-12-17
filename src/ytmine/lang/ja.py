"""Japanese: Sudachi for word boundaries and readings, imported Yomitan dictionaries for meanings.

Sudachi splits finer than a learner wants (食べ + られ + なかっ + た). `_group` puts an inflected
word back together, so 食べられなかった is one word whose dictionary form is 食べる, and
`_compounds` joins nouns that the user's dictionaries list as one word (日本 + 語).
"""

from __future__ import annotations

import re
from dataclasses import replace
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import zip_longest
from pathlib import Path
from typing import NamedTuple

from ytmine.lang.base import Entry, Language, Span, WordContext
from ytmine.lang.sudachi import Morph, SudachiData
from ytmine.lang.userdict import GRAMMAR, NAMES, TERMS

_KANJI = "㐀-䶿一-鿿豈-﫿々〆ヶ"
_KANJI_RE = re.compile(f"[{_KANJI}]")
_RUNS_RE = re.compile(f"[{_KANJI}]+|[^{_KANJI}]+")
_KATAKANA = {code: code - 0x60 for code in range(ord("ァ"), ord("ヶ") + 1)}
# Pieces for when the word data is not there: runs of one kind of character.
_FALLBACK_RE = re.compile(rf"[{_KANJI}]+|[ぁ-ゖ]+|[ァ-ヺー]+|\w+|\s+|.", re.S)

MAX_COMPOUND = 6  # words joined into one compound at most
MAX_EXPRESSION = 7  # words an expression may span
_INFLECTING = ("動詞", "形容詞", "助動詞")
_NOMINAL = ("名詞", "代名詞", "接頭辞", "接尾辞", "形状詞")
_PARTICLE_LIKE = ("助詞", "助動詞")
_GAPS = ("補助記号", "空白", "記号")
# Sudachi gives the formal reading of these; this is how they are nearly always said.
_READINGS = {"私": "わたし", "日本": "にほん", "何人": "なんにん"}
# 何 is なに before these, and なん otherwise (何で, 何の, 何ですか, 何人).
_NANI_BEFORE = ("を", "が", "も", "は", "か", "に", "へ", "から", "まで", "より")
# Sentence openers that Sudachi sometimes splits, as in だ + から.
_OPENERS = ("だから", "ですから", "だけど", "ですけど", "だけれど", "だって", "だったら", "でも",
            "では", "なので", "なのに", "それでも", "それでは", "それから")  # fmt: skip


def hiragana(text: str) -> str:
    return text.translate(_KATAKANA)


def furigana(surface: str, reading: str) -> list[tuple[str, str]]:
    """Split `reading` (hiragana) over `surface`: [("食", "た"), ("べる", "")].

    Kana in the surface get no reading of their own. If the two cannot be lined up, the whole
    reading goes over the whole word.
    """
    if not _KANJI_RE.search(surface) or not reading:
        return [(surface, "")]
    runs = _RUNS_RE.findall(surface)
    pattern = "".join("(.+?)" if _KANJI_RE.match(run) else re.escape(hiragana(run)) for run in runs)
    match = re.fullmatch(pattern, reading)
    if match is None:
        return [(surface, reading)]
    given = iter(match.groups())
    return [(run, next(given) if _KANJI_RE.match(run) else "") for run in runs]


def _spells_out(row: str, other: str) -> bool:
    """True if `row` is `other` written in kana."""
    plain, written = (re.sub(r"[\W_]+", "", hiragana(t)) for t in (row, other))
    if _KANJI_RE.search(plain) or not _KANJI_RE.search(written):
        return False
    kana = _KANJI_RE.sub("", written)
    if len(kana) >= 8 and len(plain) > len(kana):
        # Hand-typed rows have slips, so a long row only has to share nearly all of the kana.
        blocks = SequenceMatcher(None, kana, plain, autojunk=False).get_matching_blocks()
        if sum(block.size for block in blocks) >= 0.8 * len(kana):
            return True
    parts = [".+?" if _KANJI_RE.match(run) else re.escape(run) for run in _RUNS_RE.findall(written)]
    return re.fullmatch("".join(parts), plain) is not None


class Word(NamedTuple):
    text: str
    base: str  # dictionary form
    norm: str  # standard spelling of the dictionary form
    pos: str
    ruby: tuple[tuple[str, str], ...]  # furigana pieces

    @property
    def reading(self) -> str:
        return "".join(ruby or hiragana(text) for text, ruby in self.ruby)

    @property
    def inflected(self) -> bool:
        return self.pos in _INFLECTING and self.base != self.text


def _continues(previous: Morph, piece: Morph) -> bool:
    """True if `piece` is an ending of the inflected word that `previous` is the tail of."""
    tail = previous.form
    if piece.pos == "助動詞":
        if piece.lemma in ("だ", "です", "じゃ", "や"):
            return False  # 行くです, いいです: a copula, its own word
        return True
    if piece.pos == "助詞":
        return piece.sub == "接続助詞" and piece.surface in ("て", "で", "ば", "ちゃ", "じゃ")
    if piece.pos == "形容詞":
        # 行き-たく-ない, 高く-ない: the negative, as opposed to お金が ない
        return piece.lemma in ("ない", "無い") and tail.startswith("連用形")
    if piece.pos == "動詞":
        # 食べて-いる, 読んで-い-ます
        return piece.lemma in ("いる", "居る") and previous.surface in ("て", "で")
    if piece.pos == "形状詞":
        # 美味し-そう, 降り-そう
        return piece.surface == "そう" and tail.startswith(("語幹", "連用形"))
    return False


def _join_openers(morphs: list[Morph]) -> list[Morph]:
    """Put だ + から back together where a clause starts. After a word (雨だから) they stay."""
    out: list[Morph] = []
    at = 0
    while at < len(morphs):
        if not out or out[-1].pos in _GAPS:
            for end in range(min(at + 4, len(morphs)), at + 1, -1):
                text = "".join(m.surface for m in morphs[at:end])
                if text in _OPENERS:
                    out.append(Morph(text, text, text, text, "接続詞", "*", "*"))
                    at = end
                    break
            else:
                out.append(morphs[at])
                at += 1
            continue
        out.append(morphs[at])
        at += 1
    return out


def _reading(morph: Morph, following: Morph | None) -> str:
    if morph.surface == "何" and (following is None or following.surface in _NANI_BEFORE):
        return "なに"
    return _READINGS.get(morph.surface) or hiragana(morph.reading)


def _group(morphs: list[Morph]) -> list[Word]:
    """Morphemes to words: inflected forms are put back together."""
    morphs = _join_openers([m for m in morphs if m.surface])
    readings = {id(m): _reading(m, n) for m, n in zip_longest(morphs, morphs[1:])}
    groups: list[list[Morph]] = []
    for morph in morphs:
        if morph.surface == "で" and groups and [m.surface for m in groups[-1]] == ["の"]:
            # ので ("because") comes back as の + で.
            groups[-1] = [Morph("ので", "ので", "ので", "ノデ", "助詞", "接続助詞", "*")]
            continue
        if groups and groups[-1][0].pos in _INFLECTING and _continues(groups[-1][-1], morph):
            groups[-1].append(morph)
        else:
            groups.append([morph])
    words = []
    for group in groups:
        head = group[0]
        ruby: list[tuple[str, str]] = []
        for morph in group:
            ruby += furigana(morph.surface, readings.get(id(morph)) or hiragana(morph.reading))
        text = "".join(m.surface for m in group)
        inflects = head.pos in _INFLECTING
        base = head.lemma if inflects else text
        words.append(Word(text, base, head.norm, head.pos, tuple(ruby)))
    return words


class Japanese(Language):
    code = "ja"
    name = "Japanese"
    reading_name = "Furigana"
    comma = "、"
    long_sentence = 45  # kana take more room than Chinese characters
    idiom_kinds = ("yojijukugo", "expression")
    continues_after = (
        "の", "を", "に", "は", "が", "と", "も", "で", "へ", "から", "まで", "より", "や",
        "って", "という", "っていう", "とか", "など", "て", "し", "けど", "けれど", "ので",
        "のに", "たら", "なら", "ば", "この", "その", "あの", "どの", "こんな", "そんな",
    )  # fmt: skip
    starts_sentence = (
        "でも", "だから", "それで", "そして", "しかし", "じゃあ", "では", "まあ", "はい", "うん",
        "えっと", "あと", "ちなみに", "ところで", "まず", "次に", "最後に", "つまり", "例えば",
        "皆さん", "みなさん", "さて", "ただ", "なので",
    )  # fmt: skip

    def __init__(self) -> None:
        self._data: SudachiData | None = None
        self._words = lru_cache(maxsize=4000)(self._analyze)

    # -- data --------------------------------------------------------------

    def setup(self, cache_dir: Path) -> None:
        self.use_data(SudachiData(cache_dir))

    def use_data(self, data) -> None:
        """Attach the word-splitting data (tests pass a stand-in) and start loading it."""
        self._data = data
        self._words.cache_clear()
        data.start()

    def wait_ready(self, timeout: float) -> bool:
        if self._data is None:
            return False
        self._data.start()  # try again if an earlier download failed
        return self._data.wait(timeout)

    def data_status(self) -> dict:
        """The state of the word-splitting data alone (see `dictionary_status` for both)."""
        return self._data.status() if self._data else {"state": "none", "error": None}

    def dictionary_status(self) -> dict:
        if self._data is None:
            return super().dictionary_status()
        data = self._data.status()
        if data["state"] != "ready":
            return data
        if not self.user_dictionaries or not self.user_dictionaries.enabled(TERMS):
            return {
                "state": "unavailable",
                "error": "No Japanese dictionary yet. Add one in Settings, under Dictionaries.",
            }
        return {"state": "ready", "error": None}

    def clean_caption(self, text: str) -> str:
        """Lesson videos often repeat each caption in kana on the next row. Keep the row with
        kanji: 皆さんは朝起きたら / みなさんは　あさおきたら."""
        rows = text.split("\n")
        kept = [
            row
            for i, row in enumerate(rows)
            if not any(_spells_out(row, other) for other in rows[max(0, i - 1) : i + 2])
        ]
        return "\n".join(kept)

    # -- words -------------------------------------------------------------

    def words(self, text: str) -> tuple[Word, ...]:
        dicts = self.user_dictionaries
        ready = self._data is not None and self._data.is_ready
        return self._words(text, dicts.version() if dicts else (), ready)

    def _analyze(self, text: str, _version: tuple, ready: bool) -> tuple[Word, ...]:
        if not ready:
            pieces = _FALLBACK_RE.findall(text)
            return tuple(Word(p, p, p, "", ((p, ""),)) for p in pieces)
        # Sudachi normalizes some characters, so make sure that nothing went missing.
        words = _group(self._data.split(text))
        if "".join(w.text for w in words) != text:
            return (Word(text, text, text, "", ((text, ""),)),) if text else ()
        return tuple(self._compounds(words))

    def _compounds(self, words: list[Word]) -> list[Word]:
        """Join neighbouring nouns that the dictionaries list as one word."""
        if not self.user_dictionaries:
            return words
        runs: dict[int, list[int]] = {}  # start -> possible ends, longest first
        for start, word in enumerate(words):
            end = start
            while end < len(words) and end - start < MAX_COMPOUND and words[end].pos in _NOMINAL:
                end += 1
            if end - start > 1 and word.pos in _NOMINAL:
                runs[start] = list(range(end, start + 1, -1))

        def joined(start: int, end: int) -> str:
            return "".join(w.text for w in words[start:end])

        candidates = {joined(s, e) for s, ends in runs.items() for e in ends}
        known = self.user_dictionaries.known_terms(candidates) if candidates else {}
        out, at = [], 0
        while at < len(words):
            end = next((e for e in runs.get(at, []) if e > at + 1 and joined(at, e) in known), None)
            if end is None:
                out.append(words[at])
                at += 1
                continue
            text = joined(at, end)
            reading = "".join(w.reading for w in words[at:end])
            if not text.startswith("何"):  # 何人 is なんにん far more often than なにじん
                reading = hiragana(known[text]) or reading
            out.append(Word(text, text, text, "名詞", tuple(furigana(text, reading))))
            at = end
        return out

    def segment(self, text: str) -> list[str]:
        return [word.text for word in self.words(text)]

    def tokens(self, text: str) -> list[list]:
        return [
            [w.text, w.reading if _KANJI_RE.search(w.text) else "", self.is_word(w.text),
             [list(piece) for piece in w.ruby], w.base]
            for w in self.words(text)
        ]  # fmt: skip

    def reading(self, token: str) -> str:
        if not _KANJI_RE.search(token):
            return ""
        return "".join(w.reading for w in self.words(token))

    def reading_text(self, text: str) -> str:
        """The sentence with furigana in Anki's notation: 昨日[きのう]は 何[なに]も 食[た]べた."""
        out = ""
        for word in self.words(text):
            for piece, ruby in word.ruby:
                # The space tells Anki where the reading starts.
                out += f"{' ' if out else ''}{piece}[{ruby}]" if ruby else piece
        return out

    # -- dictionary --------------------------------------------------------

    def _covered(self, text: str, target: str, start: int | None) -> list[Word]:
        """The words of `text` that make up `target` (empty if it does not line up)."""
        parts = self.cloze(text, target, start)
        if parts is None:
            return []
        begin, end, at = len(parts.before), len(parts.before) + len(target), 0
        covered = []
        for word in self.words(text):
            if begin <= at and at + len(word.text) <= end:
                covered.append(word)
            at += len(word.text)
        return covered if "".join(w.text for w in covered) == target else []

    def word_context(self, text: str, target: str, start: int | None = None) -> WordContext | None:
        """About the last word of `target` in `text`: its part of speech (動詞...), its spelling
        if it is the only word, and whether を comes before it in the same clause."""
        covered = self._covered(text, target, start)
        if not covered:
            return None
        before = self.cloze(text, target, start).before
        has_object, at = False, 0
        for word in self.words(text):
            if at >= len(before):
                break
            at += len(word.text)
            if word.pos == "動詞":
                has_object = False  # that を belonged to the earlier verb
            elif word.text == "を" and word.pos == "助詞":
                has_object = True
        spelling = covered[-1].norm if len(covered) == 1 else ""
        return WordContext(covered[-1].pos, spelling, has_object)

    def base_form(self, text: str, target: str, start: int | None = None) -> str | None:
        covered = self._covered(text, target, start)
        if not covered:
            return None
        base = "".join(w.text for w in covered[:-1]) + covered[-1].base
        return base if base != target else None

    def lookup(
        self, word: str, base: str | None = None, context: WordContext | None = None
    ) -> list[Entry]:
        dicts = self.user_dictionaries
        if not dicts:
            return []
        words = self.words(word)
        last = words[-1] if words else None
        guess = "".join(w.text for w in words[:-1]) + last.base if last else word
        written = last.norm if last and len(words) == 1 else ""
        if context is None:
            # On its own a kana word is always read as a noun (きく is 菊), so only an inflected
            # word (きいて) says anything about itself.
            context = WordContext(last.pos if last and last.inflected else "")
        else:
            # The sentence knows better than the word alone, which can be misread (あらう: 蟻).
            guess, written = base or word, context.spelling
        # The dictionary form first; the form in the sentence for what is listed as it stands.
        for candidate in dict.fromkeys(c for c in (base, guess, word, written) if c):
            found = dicts.lookup(candidate, written, pos=context.pos, has_object=context.has_object)
            if found:
                break
        else:
            candidate = base or guess
            found = dicts.lookup(candidate, roles=(NAMES,))
        grammar = [
            entry
            for form in dict.fromkeys((candidate, word))
            for entry in dicts.lookup(form, roles=(GRAMMAR,))[:2]
        ]
        return [self._with_extras(entry) for entry in found + grammar]

    def _with_extras(self, entry: Entry) -> Entry:
        if entry.kind == "grammar":
            return entry
        dicts, reading = self.user_dictionaries, entry.reading or entry.headword
        return replace(
            entry,
            pitch=dicts.pitch(entry.headword, reading),
            frequency=dicts.frequency(entry.headword, reading),
        )

    def card_entries(self, entries: list[Entry]) -> list[Entry]:
        """One dictionary's entries: several dictionaries would repeat the same meanings."""
        words = [e for e in entries if e.kind != "grammar"]
        return [e for e in words if e.source == words[0].source][:3] if words else []

    def characters(self, word: str) -> list[dict]:
        found = _KANJI_RE.findall(word)
        return self.user_dictionaries.kanji("".join(found)) if self.user_dictionaries else []

    def expressions(self, text: str) -> list[Span]:
        """Expressions the dictionaries list that cover several words, such as 気を付ける.

        The last word is matched by its dictionary form, so 気を付けて is found as well.
        """
        dicts = self.user_dictionaries
        if not dicts or not text:
            return []
        words = self.words(text)
        offsets, at = [], 0
        for word in words:
            offsets.append(at)
            at += len(word.text)
        spans: dict[tuple[int, int], list[str]] = {}
        for start, first in enumerate(words):
            if first.pos in _GAPS:
                continue
            for end in range(start + 1, min(start + MAX_EXPRESSION, len(words))):
                if words[end].pos in _GAPS:
                    break
                head = "".join(w.text for w in words[start:end])
                forms = list(dict.fromkeys((head + words[end].base, head + words[end].text)))
                # Particles side by side (には, ですか) are listed too, and are only noise.
                forms = [
                    f
                    for f in forms
                    if len(f) >= 5
                    or (len(f) >= 3 and _KANJI_RE.search(f) and first.pos not in _PARTICLE_LIKE)
                ]
                if forms:
                    spans[(start, end)] = forms
        wanted = {form for forms in spans.values() for form in forms}
        known = dicts.known_terms(wanted, roles=(TERMS,)) if wanted else {}
        out: list[Span] = []
        covered = -1
        for start in range(len(words)):
            for end in range(min(start + MAX_EXPRESSION, len(words)) - 1, start, -1):
                form = next((f for f in spans.get((start, end), []) if f in known), None)
                if form is None:
                    continue
                if end > covered:  # skip what lies inside a longer expression
                    stop = offsets[end] + len(words[end].text)
                    piece = text[offsets[start] : stop]
                    out.append(Span(offsets[start], stop, piece, tuple(dicts.lookup(form)[:4])))
                    covered = end
                break
        return out
