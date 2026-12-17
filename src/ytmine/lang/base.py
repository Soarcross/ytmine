"""The interface every language module implements.

To add a language, subclass `Language`, implement `segment` and `reading`,
and register the class in `ytmine/lang/__init__.py`. Everything else
(transcript display, mining, export) goes through this interface.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import NamedTuple


class ClozeParts(NamedTuple):
    before: str
    target: str
    after: str


@dataclass(frozen=True)
class Entry:
    """One dictionary entry."""

    headword: str  # as written in the language's main script (simplified for Chinese)
    alt_form: str  # the other script's spelling (traditional for Chinese), "" if none
    reading: str  # pronunciation with tone marks
    definitions: tuple[str, ...] = field(default_factory=tuple)
    # word; chengyu, suyu or xiehouyu (Chinese); expression, yojijukugo, name or grammar (Japanese)
    kind: str = "word"
    source: str = ""  # an imported dictionary's title; "" for the built-in one
    pitch: tuple[int, ...] = ()  # Japanese pitch accent: the mora after which the pitch drops
    frequency: tuple[tuple[str, str], ...] = ()  # (list title, rank) pairs

    def to_dict(self) -> dict:
        data = asdict(self)
        data["definitions"] = list(self.definitions)
        for key in ("pitch", "frequency"):  # only there when a dictionary supplied them
            if data[key]:
                data[key] = [list(v) if isinstance(v, tuple) else v for v in data[key]]
            else:
                del data[key]
        return data


class Span(NamedTuple):
    """A multi-word expression found in a sentence, as character offsets into it."""

    start: int
    end: int  # exclusive
    text: str  # exactly text[start:end], punctuation inside included
    entries: tuple[Entry, ...]


class WordContext(NamedTuple):
    """A word as the tokenizer saw it in its sentence (see `Language.word_context`)."""

    pos: str  # the tokenizer's part of speech
    spelling: str = ""  # the standard spelling of its dictionary form, if it is one word
    has_object: bool = False  # the sentence gives it a direct object


class Language(ABC):
    code: str  # short code stored on each card, e.g. "zh"
    name: str  # human-readable name
    reading_name: str = "reading"  # what learners call the pronunciation line, e.g. "Pinyin"
    comma: str = "，"  # put between caption pieces that are joined into one sentence
    long_sentence: int = 30  # characters after which a card counts as long
    idiom_kinds: tuple[str, ...] = ()  # entry kinds worth a label, most special first
    blank: str = "[...]"  # what replaces the target word on the card front
    user_dictionaries = None  # set by the app: imported dictionaries looked up first
    # Used to rebuild sentences from captions that have no punctuation:
    # words a clause practically never ends on, and words that usually open one.
    continues_after: tuple[str, ...] = ()
    starts_sentence: tuple[str, ...] = ()

    @abstractmethod
    def segment(self, text: str) -> list[str]:
        """Split text into tokens (words and punctuation). Joining them must give `text` back."""

    @abstractmethod
    def reading(self, token: str) -> str:
        """Pronunciation of one token (pinyin for Chinese), or "" if it has none."""

    def setup(self, cache_dir: Path) -> None:  # noqa: B027 - optional hook, not abstract
        """Called once by the app. Languages with a dictionary start loading it here."""

    def wait_ready(self, timeout: float) -> bool:
        """Wait up to `timeout` seconds for the dictionary. True if it is usable."""
        return False

    def word_context(self, text: str, target: str, start: int | None = None) -> WordContext | None:
        """What the sentence says about `target`, None if the language does not need it.
        Passed to `lookup` so that homophones written in kana can be told apart."""
        return None

    def lookup(
        self, word: str, base: str | None = None, context: WordContext | None = None
    ) -> list[Entry]:
        """Dictionary entries for `word`. Languages without a dictionary return [].

        `base` is the word's dictionary form when the caller knows it from the sentence (see
        `base_form`). Languages without inflection ignore it, and `context` (see
        `word_context`).
        """
        return []

    def base_form(self, text: str, target: str, start: int | None = None) -> str | None:
        """The dictionary form of `target` as used in `text`, or None if it has no other form."""
        return None

    def card_entries(self, entries: list[Entry]) -> list[Entry]:
        """The entries worth saving on a card, out of everything `lookup` found."""
        return entries[:4]

    def characters(self, word: str) -> list[dict]:
        """What a character dictionary says about each character of `word`."""
        return []

    def clean_caption(self, text: str) -> str:
        """Drop rows of a caption that only repeat another row, before the rows are joined."""
        return text

    def tokens(self, text: str) -> list[list]:
        """The line as the page draws it: [text, reading, can be picked] for each token.

        A language can append two more: the reading split over the token as [text, reading]
        pieces (furigana), and the token's dictionary form.
        """
        return [[tok, self.reading(tok), self.is_word(tok)] for tok in self.segment(text)]

    def expressions(self, text: str) -> list[Span]:
        """Idioms and set phrases in `text` that span more than one token."""
        return []

    def dictionary_status(self) -> dict:
        """{"state": "ready" | "loading" | "unavailable" | "none", "error": str | None}."""
        return {"state": "none", "error": None}

    def is_word(self, token: str) -> bool:
        """True if the token can be picked as a cloze target."""
        return any(ch.isalnum() for ch in token)

    def reading_text(self, text: str) -> str:
        """Pronunciation of a whole sentence. Tokens without a reading are kept as written."""
        return " ".join(self.reading(tok) or tok for tok in self.segment(text) if tok.strip())

    def cloze(self, text: str, target: str, start: int | None = None) -> ClozeParts | None:
        """Split `text` around `target`.

        `start` is the target's character offset when known (it picks the right
        occurrence if the word appears twice). Returns None if the target is not
        in the text. Languages with inflection can override this to match word
        forms; the default matches the exact string.
        """
        if not target:
            return None
        if start is None or text[start : start + len(target)] != target:
            start = text.find(target)
        if start < 0:
            return None
        return ClozeParts(text[:start], target, text[start + len(target) :])

    def token_offset(self, text: str, index: int, expected: str) -> int | None:
        """Character offset of token number `index`, if it really is `expected`."""
        tokens = self.segment(text)
        if 0 <= index < len(tokens) and tokens[index] == expected:
            return sum(len(tok) for tok in tokens[:index])
        return None
