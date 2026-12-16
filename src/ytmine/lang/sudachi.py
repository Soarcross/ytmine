"""Sudachi's dictionary data for splitting Japanese into words, downloaded on first use.

The SudachiPy library is small and installed with ytmine. Its dictionary (Apache-2.0, 41 MB to
download, 115 MB on disk) is not: it is fetched into the cache directory only once Japanese is
switched on, so people learning another language never download it.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import zipfile
from pathlib import Path
from typing import NamedTuple

from ytmine import download

log = logging.getLogger(__name__)

# The "small" edition, pinned so that everyone gets the same word boundaries. PyPI hosts it as
# a wheel, which is a zip file; only the data file inside is used.
VERSION = "20261015"
WHEEL_URL = (
    "https://files.pythonhosted.org/packages/a7/e3/"
    "b6e1c3869ed6278cdae6bb237b886bac92531a9081d0877e08ebaa2423d4/"
    f"sudachidict_small-{VERSION}-py3-none-any.whl"
)
WHEEL_SHA256 = "37e4b4c15e483d84dcdfe8fb05545c9dd8fcab806fd2146eaa8c2e804b31d403"
WHEEL_MEMBER = "sudachidict_small/resources/system.dic"
RETRY_AFTER_SECONDS = 60


class Morph(NamedTuple):
    """One morpheme, the smallest piece Sudachi reports."""

    surface: str
    lemma: str  # dictionary form
    norm: str  # standard spelling of the dictionary form
    reading: str  # of the surface, in katakana
    pos: str  # part of speech, e.g. 動詞
    sub: str  # its subtype, e.g. 非自立可能
    form: str  # inflection form, e.g. 連用形-一般


class SudachiData:
    """Downloads the data once, then splits text. Thread-safe."""

    def __init__(self, cache_dir: Path):
        self.path = Path(cache_dir) / "sudachi" / f"small-{VERSION}.dic"
        self._lock = threading.Lock()
        self._tokenizer_lock = threading.Lock()  # a Sudachi tokenizer is not thread-safe
        self._finished = threading.Event()
        self._state = "none"
        self._error: str | None = None
        self._failed_at = 0.0
        self._received = self._total = 0
        self._tokenizer = None

    def start(self) -> None:
        """Begin loading in the background. Safe to call again; retries a while after a failure."""
        with self._lock:
            if self._state in ("loading", "ready"):
                return
            if self._state == "unavailable" and time.time() - self._failed_at < RETRY_AFTER_SECONDS:
                return
            self._state, self._error = "loading", None
            self._received = self._total = 0
            self._finished.clear()
        threading.Thread(target=self._load, daemon=True, name="sudachi-load").start()

    def _progress(self, received: int, total: int) -> None:
        self._received, self._total = received, total

    def _load(self) -> None:
        try:
            if not self.path.is_file():
                self._install()
            from sudachipy import Dictionary

            self._tokenizer = Dictionary(dict=str(self.path)).tokenizer()
            self._state = "ready"
        except Exception as exc:  # noqa: BLE001 - shown to the user, and retried later
            log.warning("Japanese word data is not available: %s", exc)
            self._error, self._state = str(exc), "unavailable"
            self._failed_at = time.time()
        finally:
            self._finished.set()

    def _install(self) -> None:
        wheel = self.path.with_name("sudachidict.whl")
        tmp = self.path.with_suffix(".tmp")
        try:
            download.fetch_file(WHEEL_URL, wheel, self._progress, sha256=WHEEL_SHA256)
            with zipfile.ZipFile(wheel) as archive, archive.open(WHEEL_MEMBER) as source:
                with tmp.open("wb") as out:
                    while chunk := source.read(1024 * 1024):
                        out.write(chunk)
            os.replace(tmp, self.path)
        finally:
            wheel.unlink(missing_ok=True)
            tmp.unlink(missing_ok=True)

    def wait(self, timeout: float | None = None) -> bool:
        self._finished.wait(timeout)
        return self.is_ready

    @property
    def is_ready(self) -> bool:
        return self._state == "ready"

    def status(self) -> dict:
        return {
            "state": self._state,
            "error": self._error,
            "received": self._received,
            "total": self._total,
        }

    def split(self, text: str) -> list[Morph]:
        with self._tokenizer_lock:
            return [
                Morph(
                    m.surface(), m.dictionary_form(), m.normalized_form(), m.reading_form(),
                    m.part_of_speech()[0], m.part_of_speech()[1], m.part_of_speech()[5],
                )
                for m in self._tokenizer.tokenize(text)
            ]  # fmt: skip
