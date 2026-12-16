"""What ytmine can download for each language, and the background downloader.

Nothing here is part of ytmine itself. Each item comes from its publisher, only after the user
picked its language and left it ticked. Only openly licensed dictionaries are listed; others
can be imported from a file the user already has.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from queue import SimpleQueue

from ytmine import download
from ytmine.lang.userdict import DictionaryImportError, describe, import_yomitan

log = logging.getLogger(__name__)
_JMDICT = "https://github.com/yomidevs/jmdict-yomitan/releases/latest/download"
_KUUUBE = "https://github.com/Kuuuube/yomitan-dictionaries/releases/download/yomitan-permalink"


@dataclass(frozen=True)
class Item:
    key: str
    lang: str
    title: str
    about: str
    url: str
    megabytes: int
    homepage: str
    title_prefix: str  # how an imported copy's own title starts, to see that it is there
    default: bool = False  # ticked when the language is first set up


ITEMS = (
    Item("jmdict", "ja", "JMdict", "Japanese to English, the standard free dictionary",
         f"{_JMDICT}/JMdict_english.zip", 16,
         "https://github.com/yomidevs/jmdict-yomitan", "JMdict", default=True),
    Item("kanjidic", "ja", "KANJIDIC", "Readings and meanings of single kanji",
         f"{_JMDICT}/KANJIDIC_english.zip", 1,
         "https://github.com/yomidevs/jmdict-yomitan", "KANJIDIC", default=True),
    Item("jitendex", "ja", "Jitendex",
         "Japanese to English, based on JMdict with fuller entries. Use it instead of JMdict",
         "https://github.com/stephenmk/stephenmk.github.io/releases/latest/download/"
         "jitendex-yomitan.zip", 39, "https://jitendex.org", "Jitendex"),
    Item("jmnedict", "ja", "JMnedict", "Names of people and places",
         f"{_JMDICT}/JMnedict.zip", 12,
         "https://github.com/yomidevs/jmdict-yomitan", "JMnedict"),
    Item("jpdb", "ja", "JPDB frequency", "How common a word is in anime, novels and games",
         f"{_KUUUBE}/JPDB_v2.2_Frequency_Kana.zip", 6,
         "https://github.com/Kuuuube/yomitan-dictionaries", "JPDB"),
    Item("bccwj", "ja", "BCCWJ frequency", "How common a word is in written Japanese",
         f"{_KUUUBE}/BCCWJ_SUW_LUW_combined.zip", 19,
         "https://github.com/Kuuuube/yomitan-dictionaries", "BCCWJ"),
)  # fmt: skip
BY_KEY = {item.key: item for item in ITEMS}

# Downloaded by the language modules themselves, as soon as their language is switched on.
BUILT_IN = {
    "zh": [{"title": "CC-CEDICT", "about": "Chinese to English dictionary", "megabytes": 4}],
    "ja": [{"title": "Sudachi", "about": "Finds where words begin and end", "megabytes": 41}],
}


def is_installed(item: Item, dictionaries: list[dict]) -> bool:
    return any(
        d.get("lang") == item.lang and str(d.get("title", "")).startswith(item.title_prefix)
        for d in dictionaries
    )


class Installer:
    """Downloads and imports dictionaries one at a time in the background.

    `add` is called with each imported dictionary's record once it is usable.
    """

    def __init__(self, folder: Path, add: Callable[[dict], None]):
        self.folder = folder
        self._add = add
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._queue: SimpleQueue = SimpleQueue()
        self._worker: threading.Thread | None = None

    def status(self) -> dict[str, dict]:
        with self._lock:
            return {key: dict(job) for key, job in self._jobs.items()}

    def _set(self, key: str, **changes) -> None:
        with self._lock:
            self._jobs.setdefault(key, {}).update(changes)

    def start(self, keys: list[str]) -> None:
        for key in keys:
            with self._lock:
                if self._jobs.get(key, {}).get("state") in ("queued", "downloading", "importing"):
                    continue
                self._jobs[key] = {"state": "queued", "received": 0, "total": 0, "error": None}
            self._queue.put(key)
        with self._lock:
            if keys and self._worker is None:
                self._worker = threading.Thread(target=self._run, daemon=True)
                self._worker.start()

    def _run(self) -> None:
        while True:
            key = self._queue.get()
            try:
                self._install(BY_KEY[key])
            except (download.DownloadError, DictionaryImportError) as exc:
                self._set(key, state="error", error=str(exc))
            except Exception as exc:  # noqa: BLE001 - report it instead of killing the worker
                log.exception("could not install %s", key)
                self._set(key, state="error", error=f"Could not install it: {exc}")

    def _install(self, item: Item) -> None:
        self._set(item.key, state="downloading")
        tmp = self.folder / f"download-{uuid.uuid4().hex}.zip"
        try:
            download.fetch_file(
                item.url, tmp, lambda got, total: self._set(item.key, received=got, total=total)
            )
            self._set(item.key, state="importing")
            self._add(import_yomitan(tmp, self.folder, lang=item.lang))
            self._set(item.key, state="done")
        finally:
            tmp.unlink(missing_ok=True)


def find_local(folder: Path, dictionaries: list[dict]) -> list[dict]:
    """Yomitan dictionaries lying in `folder` (the user's Downloads) that are not imported yet."""
    have = {d.get("title") for d in dictionaries}
    found = []
    try:
        zips = sorted(folder.glob("*.zip"))
    except OSError:
        return []
    for path in zips:
        try:
            info = describe(path)
        except (DictionaryImportError, OSError, RuntimeError, NotImplementedError):
            continue  # some other zip
        if info["title"] not in have:
            found.append({"file": path.name, **info})
            have.add(info["title"])
    return found


def listing(dictionaries: list[dict], jobs: dict[str, dict]) -> list[dict]:
    """The recommended dictionaries as the page shows them."""
    out = []
    for item in ITEMS:
        row = {k: v for k, v in asdict(item).items() if k not in ("url", "title_prefix")}
        installed = is_installed(item, dictionaries)
        out.append({**row, "installed": installed, "job": jobs.get(item.key)})
    return out
