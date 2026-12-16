"""SudachiData: the download of the word data and its states, with a fake download."""

import sys
import time
import types
import zipfile

import pytest

from ytmine import download
from ytmine.lang import sudachi
from ytmine.lang.sudachi import Morph, SudachiData

DIC = b"fake dictionary bytes"


class FakeMorpheme:
    def __init__(self, surface, lemma, norm, reading, pos):
        self._v = (surface, lemma, norm, reading, pos)

    def surface(self):
        return self._v[0]

    def dictionary_form(self):
        return self._v[1]

    def normalized_form(self):
        return self._v[2]

    def reading_form(self):
        return self._v[3]

    def part_of_speech(self):
        return (self._v[4], "一般", "*", "*", "*", "連用形-一般")


class FakeTokenizer:
    def tokenize(self, text):
        return [FakeMorpheme(ch, ch, ch, "ア", "名詞") for ch in text]


@pytest.fixture
def fake_sudachipy(monkeypatch):
    opened = []

    class FakeDictionary:
        def __init__(self, dict):
            opened.append(dict)

        def tokenizer(self):
            return FakeTokenizer()

    module = types.ModuleType("sudachipy")
    module.Dictionary = FakeDictionary
    monkeypatch.setitem(sys.modules, "sudachipy", module)
    return opened


@pytest.fixture
def fake_download(monkeypatch):
    calls = []

    def fetch(url, dest, progress=None, sha256=None):
        calls.append((url, dest.name, sha256))
        dest.parent.mkdir(parents=True, exist_ok=True)  # as the real fetch_file does
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr(sudachi.WHEEL_MEMBER, DIC)
        if progress:
            progress(10, 20)
            progress(20, 20)
        return dest

    monkeypatch.setattr(download, "fetch_file", fetch)
    return calls


def test_success_downloads_unpacks_and_opens(tmp_path, fake_download, fake_sudachipy):
    data = SudachiData(tmp_path)
    assert data.status()["state"] == "none" and not data.is_ready
    data.start()
    assert data.wait(10) is True and data.is_ready
    assert data.path.read_bytes() == DIC
    assert fake_sudachipy == [str(data.path)]
    ((url, name, sha),) = fake_download
    assert url == sudachi.WHEEL_URL and sha == sudachi.WHEEL_SHA256
    status = data.status()
    assert status["state"] == "ready" and status["error"] is None
    assert (status["received"], status["total"]) == (20, 20)
    # nothing but the data is left behind
    assert [p.name for p in data.path.parent.iterdir()] == [data.path.name]


def test_split_returns_morphs(tmp_path, fake_download, fake_sudachipy):
    data = SudachiData(tmp_path)
    data.start()
    assert data.wait(10)
    assert data.split("ab") == [
        Morph("a", "a", "a", "ア", "名詞", "一般", "連用形-一般"),
        Morph("b", "b", "b", "ア", "名詞", "一般", "連用形-一般"),
    ]
    assert data.split("") == []


def test_existing_data_is_not_downloaded_again(tmp_path, fake_download, fake_sudachipy):
    first = SudachiData(tmp_path)
    first.start()
    assert first.wait(10)
    second = SudachiData(tmp_path)
    second.start()
    assert second.wait(10)
    assert len(fake_download) == 1


def test_start_twice_while_loading_starts_one_load(tmp_path, fake_sudachipy, monkeypatch):
    release = __import__("threading").Event()
    calls = []

    def slow(url, dest, progress=None, sha256=None):
        calls.append(url)
        release.wait(10)
        dest.parent.mkdir(parents=True, exist_ok=True)  # as the real fetch_file does
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr(sudachi.WHEEL_MEMBER, DIC)
        return dest

    monkeypatch.setattr(download, "fetch_file", slow)
    data = SudachiData(tmp_path)
    data.start()
    data.start()
    assert data.status()["state"] == "loading"
    assert data.wait(0.05) is False
    release.set()
    assert data.wait(10)
    assert len(calls) == 1


def test_failure_is_unavailable_and_retried_after_the_wait(tmp_path, fake_sudachipy, monkeypatch):
    attempts = []

    def failing(url, dest, progress=None, sha256=None):
        attempts.append(1)
        raise download.DownloadError("Download failed: no route")

    monkeypatch.setattr(download, "fetch_file", failing)
    data = SudachiData(tmp_path)
    data.start()
    assert data.wait(10) is False
    status = data.status()
    assert status["state"] == "unavailable" and "no route" in status["error"]
    assert not data.path.exists()

    data.start()  # too soon: no new attempt
    time.sleep(0.05)
    assert len(attempts) == 1 and data.status()["state"] == "unavailable"

    data._failed_at -= sudachi.RETRY_AFTER_SECONDS + 1  # the wait is over
    data.start()
    assert data.wait(10) is False
    assert len(attempts) == 2


def test_a_retry_that_works_clears_the_error(tmp_path, fake_sudachipy, monkeypatch):
    monkeypatch.setattr(
        download, "fetch_file", lambda *a, **k: (_ for _ in ()).throw(download.DownloadError("x"))
    )
    data = SudachiData(tmp_path)
    data.start()
    assert not data.wait(10)

    def fetch(url, dest, progress=None, sha256=None):
        dest.parent.mkdir(parents=True, exist_ok=True)  # as the real fetch_file does
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr(sudachi.WHEEL_MEMBER, DIC)
        return dest

    monkeypatch.setattr(download, "fetch_file", fetch)
    data._failed_at -= sudachi.RETRY_AFTER_SECONDS + 1
    data.start()
    assert data.wait(10) is True
    assert data.status()["error"] is None


def test_a_wheel_without_the_data_file_is_unavailable(tmp_path, fake_sudachipy, monkeypatch):
    def fetch(url, dest, progress=None, sha256=None):
        dest.parent.mkdir(parents=True, exist_ok=True)  # as the real fetch_file does
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("other.txt", "x")
        return dest

    monkeypatch.setattr(download, "fetch_file", fetch)
    data = SudachiData(tmp_path)
    data.start()
    assert data.wait(10) is False
    assert data.status()["state"] == "unavailable"
    assert not data.path.exists()
    assert list(data.path.parent.iterdir()) == []


def test_the_pinned_download_is_over_https():
    assert sudachi.WHEEL_URL.startswith("https://")
    assert len(sudachi.WHEEL_SHA256) == 64
