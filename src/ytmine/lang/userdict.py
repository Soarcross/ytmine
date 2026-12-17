"""Dictionaries in Yomitan's (Yomichan's) zip format: importing them and looking words up.

Learners already collect dictionaries in this format. ytmine never bundles one: the user
imports what they have, or has ytmine download one from its publisher (see catalog.py).

A Yomitan zip holds `index.json` (title, format) and some of these, each a list of rows:

- `term_bank_N.json`: `[term, reading, definition tags, rules, score, glossary, sequence, term
  tags]` in format 3, or `[term, reading, tags, rules, score, gloss, gloss, ...]` in format 1.
  A glossary item is a string, or an object of type "text" or "structured-content".
- `term_meta_bank_N.json`: `[term, "pitch" | "freq" | ..., data]`.
- `kanji_bank_N.json`: `[character, onyomi, kunyomi, tags, meanings, stats]`.

Each import becomes a SQLite file in `<data dir>/dictionaries/<id>.sqlite`.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
import zipfile
from pathlib import Path

from ytmine.lang.base import Entry

MAX_MEMBERS = 5000
MAX_UNPACKED = 600 * 1024 * 1024  # bytes; refuses zip bombs
MAX_GLOSS = 600  # characters kept of one definition; some dictionaries hold whole articles
MAX_ENTRIES = 5  # entries shown from one dictionary for one word
_BANK_RE = re.compile(r"(^|/)(term|term_meta|kanji)_bank_\d+\.json$")
_KANA_RE = re.compile(r"[ぁ-ゖァ-ヺ]")
_KANA_ONLY_RE = re.compile(r"[ぁ-ゖァ-ヺー]+")

# What a dictionary holds, stored as "roles" in the settings. A dictionary can have several.
TERMS, GRAMMAR, NAMES, PITCH, FREQUENCY, KANJI = (
    "terms", "grammar", "names", "pitch", "frequency", "kanji",
)  # fmt: skip
ROLES = (TERMS, GRAMMAR, NAMES, PITCH, FREQUENCY, KANJI)


class DictionaryImportError(Exception):
    """The file is not a Yomitan dictionary ytmine can read."""


# -- reading definitions ---------------------------------------------------------------


def _flatten(content) -> str:
    """The text inside Yomitan structured content."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(_flatten(c) for c in content)
    if isinstance(content, dict):
        if content.get("tag") in ("img", "rt", "rp") or content.get("type") == "image":
            return ""
        inner = _flatten(content.get("content", ""))
        if content.get("tag") in ("li", "div", "p", "br", "tr"):
            inner += "; "
        return inner
    return ""


def _marked_glossaries(content) -> list:
    """The parts a dictionary marks as its glossary. JMdict and Jitendex mark them, and put
    example sentences, notes and cross references beside them."""
    if isinstance(content, list):
        return [g for c in content for g in _marked_glossaries(c)]
    if isinstance(content, dict):
        data = content.get("data")
        if isinstance(data, dict) and data.get("content") == "glossary":
            return [content.get("content", "")]
        return _marked_glossaries(content.get("content"))
    return []


def _tidy(text: str) -> str:
    lines = text.strip().split("\n")
    # Japanese dictionaries often repeat the headword on a line of its own first.
    if len(lines) > 1 and "【" in lines[0]:
        lines = lines[1:]
    text = re.sub(r"(;\s*)+", "; ", " ".join(" ".join(lines).split())).strip(" ;")
    return text if len(text) <= MAX_GLOSS else text[:MAX_GLOSS].rstrip() + "…"


def glosses(glossary) -> list[str]:
    out = []
    for item in glossary if isinstance(glossary, list) else [glossary]:
        if isinstance(item, str):
            text = item
        elif isinstance(item, dict) and item.get("type") == "text":
            text = str(item.get("text", ""))
        elif isinstance(item, dict) and item.get("type") == "structured-content":
            marked = _marked_glossaries(item.get("content"))
            out += [t for g in marked if (t := _tidy(_flatten(g)))]
            if marked:
                continue
            text = _flatten(item.get("content"))
        else:
            continue
        if text := _tidy(text):
            out.append(text)
    return out


_GRAMMAR_MEANING_RE = re.compile(r"\[意味\]\s*(.+?)\s*(?:\[|$)", re.S)


def _grammar_glosses(glossary) -> list[str]:
    """Grammar dictionaries explain at length. Keep the marked meaning when there is one."""
    raw = [g for g in glossary if isinstance(g, str)] if isinstance(glossary, list) else []
    short = [_tidy(m.group(1)) for g in raw if (m := _GRAMMAR_MEANING_RE.search(g))]
    return [g for g in short if g] or glosses(glossary)


def _term_rows(bank, version: int, grammar: bool):
    for row in bank:
        if not isinstance(row, list) or len(row) < 5 or not isinstance(row[0], str):
            continue
        tags = str(row[2] or "").split()
        if "forms" in tags:  # a table of spellings, not a meaning
            continue
        glossary = row[5] if version >= 3 and len(row) > 5 else row[5:]
        defs = _grammar_glosses(glossary) if grammar else glosses(glossary)
        if defs:
            reading = row[1] if isinstance(row[1], str) else ""
            score = row[4] if isinstance(row[4], (int, float)) else 0
            yield row[0], reading, " ".join(tags), score, json.dumps(defs, ensure_ascii=False)


def _frequency(data) -> tuple[str, float, str] | None:
    """(reading, number, text to show) from the several shapes a frequency can have."""
    reading = ""
    if isinstance(data, dict) and "frequency" in data:
        reading, data = str(data.get("reading") or ""), data["frequency"]
    if isinstance(data, dict):
        value = data.get("value")
        if not isinstance(value, (int, float)):
            return None
        return reading, value, str(data.get("displayValue") or value)
    if isinstance(data, (int, float)) and not isinstance(data, bool):
        return reading, data, str(data)
    if isinstance(data, str) and (match := re.search(r"\d+", data)):
        return reading, int(match.group(0)), data
    return None


def _positions(data) -> list[int]:
    pitches = data.get("pitches") if isinstance(data, dict) else None
    found = [p.get("position") for p in pitches or [] if isinstance(p, dict)]
    return list(dict.fromkeys(p for p in found if isinstance(p, int) and p >= 0))


_FREQUENCY_MODES = {"rank-based": "rank", "occurrence-based": "occurrence"}

# Sudachi's part of speech -> the kinds of entry that agree with it. JMdict's tags are sorted
# into the same kinds by `_kinds_of`.
_ACCEPTED = {
    "動詞": {"verb"}, "名詞": {"noun"}, "代名詞": {"pron", "noun"}, "形容詞": {"adj-i"},
    "形状詞": {"adj-na"}, "副詞": {"adv"}, "助詞": {"prt"}, "接続詞": {"conj"},
    "連体詞": {"adj-pn"}, "感動詞": {"int"}, "助動詞": {"aux"}, "接尾辞": {"suf", "noun"},
    "接頭辞": {"pref"},
}  # fmt: skip
_VERB_TAG_RE = re.compile(r"v(1|1-s|2.*|4.*|5.*|k|n|r|z|i|t|s-[a-z])|aux-v")
_TAG_KINDS = {
    "pn": "pron", "adj-i": "adj-i", "adj-ix": "adj-i", "adj-na": "adj-na", "adj-t": "adj-na",
    "adj-f": "adj-na", "adv": "adv", "adv-to": "adv", "prt": "prt", "conj": "conj",
    "adj-pn": "adj-pn", "int": "int", "aux": "aux", "cop": "aux", "aux-adj": "aux", "suf": "suf",
    "pref": "pref", "vs": "noun",
}  # fmt: skip


# Dictionaries score several homophones alike, and kana gives no other clue without a frequency
# dictionary. These are the ones an ordinary sentence most likely means.
_EVERYDAY = frozenset(
    "聞く 帰る 住む 会う 取る 書く 買う 着く 泣く 置く 引く 履く 降る 切る 開ける 閉める "
    "立つ 登る 直す 直る 打つ 貼る 咲く 髪 紙 早い 暑い".split()
)


def _kinds_of(tags: set[str]) -> set[str]:
    """What a JMdict entry's tags say it is: verb, noun, adj-i, ... (empty without POS tags)."""
    kinds = set()
    for tag in tags:
        if _VERB_TAG_RE.fullmatch(tag):
            kinds.add("verb")
        elif tag == "n" or tag.startswith("n-"):
            kinds.add("noun")
        elif tag in _TAG_KINDS:
            kinds.add(_TAG_KINDS[tag])
    return kinds


def _agreement(tags: set[str], pos: str) -> int:
    """0 if the entry is the kind of word Sudachi saw, 1 if it cannot tell, 2 if it differs."""
    wanted = _ACCEPTED.get(pos)
    kinds = _kinds_of(tags)
    if not wanted or not kinds:
        return 1 if wanted else 0
    return 0 if kinds & wanted else 2


# -- importing -------------------------------------------------------------------------


def _open_archive(zip_path: Path) -> tuple[zipfile.ZipFile, dict, dict[str, list[str]]]:
    """The zip, its index, and its bank files by kind. Raises DictionaryImportError."""
    try:
        archive = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise DictionaryImportError("That is not a zip file.") from exc
    try:
        members = archive.infolist()
        if len(members) > MAX_MEMBERS or sum(m.file_size for m in members) > MAX_UNPACKED:
            raise DictionaryImportError("That zip is too large to be a dictionary.")
        names = [m.filename for m in members]
        index_name = next((n for n in names if n.split("/")[-1] == "index.json"), None)
        if index_name is None:
            raise DictionaryImportError("No index.json: this is not a Yomitan dictionary.")
        try:
            index = json.loads(archive.read(index_name))
        except ValueError as exc:
            raise DictionaryImportError("index.json could not be read.") from exc
        if not isinstance(index, dict):
            raise DictionaryImportError("index.json could not be read.")
        banks: dict[str, list[str]] = {}
        for name in sorted(names):
            if match := _BANK_RE.search(name):
                banks.setdefault(match.group(2), []).append(name)
        if not banks:
            raise DictionaryImportError("No term banks: this dictionary has no words in it.")
        return archive, index, banks
    except BaseException:
        archive.close()
        raise


def _read_bank(archive: zipfile.ZipFile, name: str) -> list:
    try:
        bank = json.loads(archive.read(name))
    except ValueError as exc:
        raise DictionaryImportError(f"{name} could not be read.") from exc
    if not isinstance(bank, list):
        raise DictionaryImportError("A term bank is not a list.")
    return bank


def _language_of(index: dict, sample: list) -> str | None:
    """ "ja" or "zh" from what the dictionary says about itself, or from the kana in it."""
    declared = str(index.get("sourceLanguage") or "").lower().split("-")[0]
    if declared in ("ja", "zh"):
        return declared
    if declared in ("cmn", "yue"):
        return "zh"
    # Headwords and readings only: a Chinese dictionary's definitions may well mention kana.
    text = "".join(
        json.dumps(row[:3] if isinstance(row, list) else "", ensure_ascii=False)
        for row in sample[:500]
    )
    return "ja" if _KANA_RE.search(text) else "zh"


def describe(zip_path: Path) -> dict:
    """{title, lang, roles} of a Yomitan zip, without importing it."""
    archive, index, banks = _open_archive(zip_path)
    with archive:
        kind = next(k for k in ("term", "term_meta", "kanji") if k in banks)
        sample = _read_bank(archive, banks[kind][0])
        title = str(index.get("title") or "Imported dictionary")[:100]
        roles = _roles(title, banks)
        if "term_meta" in banks:
            rows = sample if kind == "term_meta" else _read_bank(archive, banks["term_meta"][0])
            kinds = {row[1] for row in rows if isinstance(row, list) and len(row) > 1}
            roles += [r for r, name in ((PITCH, "pitch"), (FREQUENCY, "freq")) if name in kinds]
        return {"title": title, "lang": _language_of(index, sample), "roles": roles}


def _roles(title: str, banks: dict) -> list[str]:
    roles = []
    if "term" in banks:
        low = title.lower()
        if "文法" in title or "grammar" in low or "文型" in title:
            roles.append(GRAMMAR)
        elif "jmnedict" in low or "人名" in title:
            roles.append(NAMES)
        else:
            roles.append(TERMS)
    if "kanji" in banks:
        roles.append(KANJI)
    return roles


_SCHEMA = """
create table entries (term text, reading text, tags text, score real, defs text);
create table pitch (term text, reading text, positions text);
create table frequency (term text, reading text, value real, display text);
create table kanji (ch text, onyomi text, kunyomi text, meanings text);
create table meta (key text, value text);
"""
_INDEXES = """
create index by_term on entries (term);
create index by_reading on entries (reading);
create index by_pitch on pitch (term);
create index by_frequency on frequency (term);
create index by_kanji on kanji (ch);
"""


def import_yomitan(zip_path: Path, folder: Path, lang: str | None = None) -> dict:
    """Read a Yomitan zip into a new SQLite file. Returns {id, title, entries, lang, roles}.

    `lang` overrides the detected language."""
    archive, index, banks = _open_archive(zip_path)
    with archive:
        version = index.get("format", index.get("version", 3))
        version = version if isinstance(version, int) else 3
        title = str(index.get("title") or "Imported dictionary")[:100]
        roles = _roles(title, banks)
        freq_mode = _FREQUENCY_MODES.get(str(index.get("frequencyMode") or ""))
        folder.mkdir(parents=True, exist_ok=True)
        dict_id = uuid.uuid4().hex[:12]
        path = folder / f"{dict_id}.sqlite"
        db = sqlite3.connect(path)
        count = 0
        try:
            db.executescript(_SCHEMA)
            if freq_mode:
                db.execute("insert into meta values ('frequency_mode', ?)", (freq_mode,))
            for name in banks.get("term", []):
                bank = _read_bank(archive, name)
                lang = lang or _language_of(index, bank)
                rows = list(_term_rows(bank, version, GRAMMAR in roles))
                db.executemany("insert into entries values (?, ?, ?, ?, ?)", rows)
                count += len(rows)
            for name in banks.get("term_meta", []):
                bank = _read_bank(archive, name)
                lang = lang or _language_of(index, bank)
                pitches, frequencies = [], []
                for row in bank:
                    if not isinstance(row, list) or len(row) < 3 or not isinstance(row[0], str):
                        continue
                    if row[1] == "pitch" and (found := _positions(row[2])):
                        reading = str(row[2].get("reading") or "")
                        pitches.append((row[0], reading, json.dumps(found)))
                    elif row[1] == "freq" and (freq := _frequency(row[2])):
                        frequencies.append((row[0], *freq))
                db.executemany("insert into pitch values (?, ?, ?)", pitches)
                db.executemany("insert into frequency values (?, ?, ?, ?)", frequencies)
                count += len(pitches) + len(frequencies)
                for role, rows in ((PITCH, pitches), (FREQUENCY, frequencies)):
                    if rows and role not in roles:
                        roles.append(role)
            for name in banks.get("kanji", []):
                bank = _read_bank(archive, name)
                lang = lang or _language_of(index, bank)
                rows = [
                    (r[0], str(r[1]), str(r[2]), json.dumps(r[4], ensure_ascii=False))
                    for r in bank
                    if isinstance(r, list) and len(r) >= 5 and isinstance(r[4], list)
                ]
                db.executemany("insert into kanji values (?, ?, ?, ?)", rows)
                count += len(rows)
            db.executescript(_INDEXES)
            db.commit()
        except BaseException:
            db.close()
            path.unlink(missing_ok=True)
            raise
        db.close()
    if count == 0:
        path.unlink(missing_ok=True)
        raise DictionaryImportError("No usable entries were found in that dictionary.")
    return {"id": dict_id, "title": title, "entries": count, "lang": lang or "zh", "roles": roles}


# -- looking words up ------------------------------------------------------------------


class UserDictionaries:
    """Lookups across one language's enabled dictionaries, in the order the user listed them."""

    def __init__(self, folder: Path, listing: list[dict], lang: str = "zh"):
        self.folder = folder
        self.listing = listing  # the settings list itself, so changes there show up here
        self.lang = lang
        self._local = threading.local()

    def enabled(self, *roles: str) -> list[dict]:
        """This language's switched-on dictionaries that have one of `roles` (default: any)."""
        return [
            d
            for d in list(self.listing)
            if d.get("enabled", True)
            and d.get("lang", "zh") == self.lang
            and (not roles or set(roles) & set(d.get("roles") or [TERMS]))
        ]

    def version(self) -> tuple[str, ...]:
        """Changes whenever the set of dictionaries in use does."""
        return tuple(d["id"] for d in self.enabled())

    def _db(self, dict_id: str) -> sqlite3.Connection | None:
        cache = getattr(self._local, "dbs", None)
        if cache is None:
            cache = self._local.dbs = {}
        if dict_id not in cache:
            path = self.folder / f"{dict_id}.sqlite"
            if not path.is_file():
                return None
            cache[dict_id] = sqlite3.connect(path)
        return cache[dict_id]

    def _query(self, item: dict, sql: str, args: tuple) -> list[tuple]:
        db = self._db(item["id"])
        return db.execute(sql, args).fetchall() if db is not None else []

    def forget(self, dict_id: str) -> None:
        cache = getattr(self._local, "dbs", {})
        db = cache.pop(dict_id, None)
        if db is not None:
            db.close()

    def _frequency_order(self, terms: set[str]) -> dict[tuple[str, str], float]:
        """(term, reading) -> sort value (smaller is more frequent), from the first frequency
        dictionary whose mode (rank or occurrences) was stored at import. {} if there is none."""
        for item in self.enabled(FREQUENCY):
            try:
                mode = self._query(item, "select value from meta where key = 'frequency_mode'", ())
            except sqlite3.OperationalError:  # imported before the mode was kept
                continue
            if not mode:
                continue
            sign = 1 if mode[0][0] == "rank" else -1
            wanted = tuple(terms)
            rows = self._query(
                item,
                "select term, reading, value from frequency where term in "
                f"({','.join('?' * len(wanted))})",
                wanted,
            )
            order: dict[tuple[str, str], float] = {}
            for term, reading, value in rows:
                key = (term, reading or "")
                order[key] = min(order.get(key, float("inf")), sign * value)
            return order
        return {}

    def lookup(
        self,
        word: str,
        written: str = "",
        roles: tuple[str, ...] = (TERMS,),
        pos: str = "",
        has_object: bool = False,
    ) -> list[Entry]:
        """Entries for `word`. A word in kana also finds the words read that way, with the
        spelling `written` (the tokenizer's guess) ahead of other homophones. `pos` is the
        tokenizer's part of speech (動詞...): entries of that kind come first, with verbs that
        take an object ahead if `has_object`, then the more frequent ones. Nothing is dropped."""
        entries: list[Entry] = []
        by_reading = bool(_KANA_ONLY_RE.fullmatch(word))
        where = "term = ? or reading = ?" if by_reading else "term = ?"
        args = (word, word) if by_reading else (word,)
        for item in self.enabled(*roles):
            rows = self._query(
                item,
                f"select term, reading, tags, score, defs from entries where {where} "
                "order by score desc limit 120",
                args,
            )
            if any(row[3] > 0 for row in rows):
                # Scores below zero mark rare and outdated spellings and readings.
                rows = [r for r in rows if r[3] >= 0 or (r[0] == written and r[0] != word)]
            grouped: dict[tuple[str, str], tuple[set[str], list[str]]] = {}
            main_tags: dict[tuple[str, str], set[str]] = {}  # of the first meaning only
            for term, reading, tags, _, defs in rows:
                seen_tags, seen_defs = grouped.setdefault((term, reading), (set(), []))
                seen_tags.update((tags or "").split())
                main_tags.setdefault((term, reading), set(seen_tags))
                seen_defs.extend(json.loads(defs))
            role = next(iter(item.get("roles") or [TERMS]))
            inf = float("inf")
            by_pos = by_reading and pos in _ACCEPTED
            freq = self._frequency_order({t for t, _ in grouped}) if by_pos and grouped else {}
            # Best first: spelled like this, the likely spelling, the kind of word the sentence
            # has, words usually written in kana ("uk"), the more frequent, the everyday one, and
            # otherwise the dictionary's own scores (the sort keeps that order).
            ranked = sorted(
                grouped.items(),
                key=lambda g: (
                    g[0][0] != word,
                    g[0][0] != written,
                    _agreement(g[1][0], pos) if by_pos else 0,
                    has_object and {"vi", "vt"} & main_tags[g[0]] == {"vi"},
                    "uk" not in g[1][0],
                    min(freq.get(g[0], inf), freq.get((g[0][0], ""), inf)) if freq else 0,
                    by_pos and g[0][0] not in _EVERYDAY,
                ),
            )
            for (term, reading), (tags, defs) in ranked[:MAX_ENTRIES]:
                unique = tuple(dict.fromkeys(defs))[:12]
                title = item.get("title", "")
                entries.append(Entry(term, "", reading, unique, _kind(role, tags), title))
        return entries

    def known_terms(
        self, words: set[str], roles: tuple[str, ...] = (TERMS, NAMES)
    ) -> dict[str, str]:
        """Which of `words` are headwords, each with its likeliest reading."""
        found: dict[str, str] = {}
        wanted = list(words)
        for item in self.enabled(*roles):
            for start in range(0, len(wanted), 400):
                part = tuple(wanted[start : start + 400])
                marks = ",".join("?" * len(part))
                for term, reading in self._query(
                    item,
                    f"select term, reading from entries where term in ({marks}) "
                    "order by score desc",
                    part,
                ):
                    found.setdefault(term, reading)
                # かもしれない is listed as かも知れない, "usually written in kana".
                kana = tuple(w for w in part if w not in found and _KANA_ONLY_RE.fullmatch(w))
                marks = ",".join("?" * len(kana))
                for (reading,) in self._query(
                    item,
                    f"select distinct reading from entries where reading in ({marks}) "
                    "and ' ' || tags || ' ' like '% uk %'",
                    kana,
                ):
                    found.setdefault(reading, reading)
        return found

    def pitch(self, word: str, reading: str) -> tuple[int, ...]:
        """Pitch accent positions: the mora after which the pitch drops, 0 for no drop."""
        for item in self.enabled(PITCH):
            for found, positions in self._query(
                item, "select reading, positions from pitch where term = ?", (word,)
            ):
                if not reading or not found or found == reading:
                    return tuple(json.loads(positions))
        return ()

    def frequency(self, word: str, reading: str) -> tuple[tuple[str, str], ...]:
        """(dictionary title, rank to show) from each frequency list that has the word."""
        out = []
        for item in self.enabled(FREQUENCY):
            rows = [
                (found == reading, value, display)
                for found, value, display in self._query(
                    item, "select reading, value, display from frequency where term = ?", (word,)
                )
                if not reading or not found or found == reading
            ]
            if rows:
                best = min(rows, key=lambda r: (not r[0], r[1]))
                out.append((item.get("title", ""), best[2]))
        return tuple(out)

    def kanji(self, text: str) -> list[dict]:
        """Readings and meanings of each character of `text` a kanji dictionary knows."""
        out = []
        for ch in dict.fromkeys(text):
            for item in self.enabled(KANJI):
                rows = self._query(
                    item, "select onyomi, kunyomi, meanings from kanji where ch = ?", (ch,)
                )
                if rows:
                    on, kun, meanings = rows[0]
                    out.append(
                        {
                            "character": ch,
                            "onyomi": on.split()[:4],
                            "kunyomi": kun.split()[:4],
                            "meanings": [str(m) for m in json.loads(meanings)][:4],
                        }
                    )
                    break
        return out


def _kind(role: str, tags: set[str]) -> str:
    if role == GRAMMAR:
        return "grammar"
    if role == NAMES:
        return "name"
    if "yoji" in tags:
        return "yojijukugo"
    return "expression" if "exp" in tags else "word"
