"""Japanese without the 115 MB of Sudachi data: recorded morphemes and a tiny dictionary.

`fixtures/ja_morphs.json` holds Sudachi's real output for the texts the tests use. Any other
text comes back as one noun.
"""

import json
import zipfile
from pathlib import Path

from ytmine.lang.ja import Japanese
from ytmine.lang.sudachi import Morph
from ytmine.lang.userdict import UserDictionaries, import_yomitan

RECORDED = json.loads(
    (Path(__file__).parent / "fixtures" / "ja_morphs.json").read_text(encoding="utf-8")
)

TERMS = [
    # term, reading, tags, score, meanings
    ["食べる", "たべる", "v1 vt", 1999800, ["to eat"]],
    ["空く", "すく", "v5k vi", 999800, ["to become less crowded", "to be hungry"]],
    ["空く", "あく", "v5k vi", 989800, ["to open", "to be empty"]],
    ["お腹が空く", "おなかがすく", "exp v5k", 500, ["to become hungry"]],
    ["気を付ける", "きをつける", "exp v1", 989800, ["to be careful", "to pay attention"]],
    ["かも知れない", "かもしれない", "exp uk", 999800, ["may", "might", "perhaps"]],
    ["日本語", "にほんご", "n", 999800, ["Japanese (language)"]],
    ["学生", "がくせい", "n", 999800, ["student"]],
    ["私", "わたし", "pn", 1999800, ["I", "me"]],
    ["私", "わい", "pn", -200, ["I"]],
    ["掛ける", "かける", "v1 vt uk", 1999800, ["to hang", "to make (a phone call)"]],
    ["賭ける", "かける", "v1 vt", 2999800, ["to wager"]],
    ["三人", "さんにん", "n", 999800, ["three people"]],
]


class StubSudachi:
    """Stands in for ytmine.lang.sudachi.SudachiData."""

    is_ready = True

    def start(self):
        pass

    def wait(self, timeout=None):
        return True

    def status(self):
        return {"state": "ready", "error": None, "received": 0, "total": 0}

    def split(self, text):
        if text in RECORDED:
            return [Morph(*m) for m in RECORDED[text]]
        return [Morph(text, text, text, "", "名詞", "普通名詞", "*")] if text else []


def structured(meanings):
    """A glossary the way JMdict writes it, with an example sentence beside the meanings."""
    return [
        {
            "type": "structured-content",
            "content": [
                {"tag": "ul", "data": {"content": "glossary"},
                 "content": [{"tag": "li", "content": m} for m in meanings]},
                {"tag": "ul", "data": {"content": "examples"},
                 "content": [{"tag": "li", "content": "例文です。"}]},
            ],
        }
    ]  # fmt: skip


def write_zip(path: Path, title: str, **banks) -> Path:
    """A Yomitan zip. `banks` maps bank kind (term, term_meta, kanji) to its rows."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("index.json", json.dumps({"title": title, "format": 3}))
        for kind, rows in banks.items():
            z.writestr(f"{kind}_bank_1.json", json.dumps(rows, ensure_ascii=False))
    return path


def jmdict_zip(path: Path) -> Path:
    rows = [[t, r, tags, "", s, structured(d), 1, ""] for t, r, tags, s, d in TERMS]
    return write_zip(path, "JMdict [test]", term=rows)


def pitch_zip(path: Path) -> Path:
    rows = [["食べる", "pitch", {"reading": "たべる", "pitches": [{"position": 2}]}]]
    return write_zip(path, "Pitch [test]", term_meta=rows)


def frequency_zip(path: Path) -> Path:
    data = {"reading": "たべる", "frequency": {"value": 311, "displayValue": "311"}}
    return write_zip(path, "JPDB [test]", term_meta=[["食べる", "freq", data]])


def kanji_zip(path: Path) -> Path:
    rows = [["食", "ショク", "た.べる", "", ["eat", "food"], {}]]
    return write_zip(path, "KANJIDIC [test]", kanji=rows)


def install(folder: Path, tmp: Path) -> list[dict]:
    """Import all four into `folder`; returns the settings listing for them."""
    zips = [f(tmp / f"{f.__name__}.zip") for f in (jmdict_zip, pitch_zip, frequency_zip, kanji_zip)]
    return [{**import_yomitan(z, folder), "enabled": True} for z in zips]


def japanese(folder: Path, tmp: Path) -> Japanese:
    """A Japanese module with the recorded morphemes and the tiny dictionaries."""
    lang = Japanese()
    lang.user_dictionaries = UserDictionaries(folder, install(folder, tmp), "ja")
    lang.use_data(StubSudachi())
    return lang
