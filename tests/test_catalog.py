"""The recommended dictionaries: listing, the background installer and the Downloads scan."""

import shutil
import threading
import time

import pytest

import ja_stub
from ytmine import catalog, download
from ytmine.catalog import BY_KEY, ITEMS, Installer, find_local, is_installed, listing
from ytmine.download import DownloadError


def wait_for(installer, keys, states=("done", "error"), timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        status = installer.status()
        if all(status.get(k, {}).get("state") in states for k in keys):
            return status
        time.sleep(0.01)
    raise AssertionError(f"timed out: {installer.status()}")


@pytest.fixture
def zips(tmp_path):
    """Local copies for the fake download to serve, by catalog key."""
    folder = tmp_path / "served"
    folder.mkdir()
    return {
        "jmdict": ja_stub.jmdict_zip(folder / "jmdict.zip"),
        "kanjidic": ja_stub.kanji_zip(folder / "kanjidic.zip"),
    }


@pytest.fixture
def serve(monkeypatch, zips):
    """Replace the download: copy the zip for the asked URL."""
    asked = []

    def fetch(url, dest, progress=None, sha256=None):
        asked.append(url)
        key = next(k for k, item in BY_KEY.items() if item.url == url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(zips[key], dest)
        if progress:
            progress(5, 10)
            progress(10, 10)
        return dest

    monkeypatch.setattr(download, "fetch_file", fetch)
    return asked


def test_items_are_consistent():
    assert len({i.key for i in ITEMS}) == len(ITEMS) and set(BY_KEY) == {i.key for i in ITEMS}
    assert all(i.url.startswith("https://") and i.homepage.startswith("https://") for i in ITEMS)
    assert {i.key for i in ITEMS if i.default} == {"jmdict", "kanjidic"}
    assert {i.lang for i in ITEMS} == {"ja"}
    assert set(catalog.BUILT_IN) == {"zh", "ja"}


def test_installs_one_dictionary(tmp_path, serve):
    added = []
    folder = tmp_path / "dicts"
    installer = Installer(folder, added.append)
    installer.start(["jmdict"])
    status = wait_for(installer, ["jmdict"])
    assert status["jmdict"]["state"] == "done" and status["jmdict"]["error"] is None
    assert (status["jmdict"]["received"], status["jmdict"]["total"]) == (10, 10)
    assert len(added) == 1 and added[0]["lang"] == "ja" and added[0]["roles"] == ["terms"]
    assert (folder / f"{added[0]['id']}.sqlite").is_file()
    assert [p.suffix for p in folder.iterdir()] == [".sqlite"]  # the download is gone


def test_states_while_it_runs(tmp_path, monkeypatch, zips):
    release, seen = threading.Event(), {}
    installer = None

    def fetch(url, dest, progress=None, sha256=None):
        seen["during download"] = installer.status()["jmdict"]["state"]
        release.wait(10)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(zips["jmdict"], dest)
        return dest

    def add(record):
        seen["during import"] = installer.status()["jmdict"]["state"]

    monkeypatch.setattr(download, "fetch_file", fetch)
    installer = Installer(tmp_path / "d", add)
    installer.start(["jmdict"])
    assert installer.status()["jmdict"]["state"] in ("queued", "downloading")
    release.set()
    wait_for(installer, ["jmdict"])
    assert seen == {"during download": "downloading", "during import": "importing"}
    assert installer.status()["jmdict"]["state"] == "done"


def test_download_error_is_reported(tmp_path, monkeypatch):
    def fetch(*args, **kwargs):
        raise DownloadError("Download failed: offline")

    monkeypatch.setattr(download, "fetch_file", fetch)
    added = []
    installer = Installer(tmp_path / "d", added.append)
    installer.start(["jmdict"])
    status = wait_for(installer, ["jmdict"])
    assert status["jmdict"]["state"] == "error" and "offline" in status["jmdict"]["error"]
    assert added == []


def test_a_file_that_is_not_a_dictionary_is_an_error(tmp_path, monkeypatch):
    def fetch(url, dest, progress=None, sha256=None):
        dest.write_text("<html>not found</html>")
        return dest

    monkeypatch.setattr(download, "fetch_file", fetch)
    installer = Installer(tmp_path / "d", lambda record: None)
    installer.start(["jmdict"])
    status = wait_for(installer, ["jmdict"])
    assert status["jmdict"]["state"] == "error" and "zip" in status["jmdict"]["error"]
    assert list((tmp_path / "d").glob("*.zip")) == []


def test_an_unexpected_failure_does_not_kill_the_worker(tmp_path, serve):
    calls = []

    def add(record):
        calls.append(record)
        if len(calls) == 1:
            raise RuntimeError("settings could not be saved")

    installer = Installer(tmp_path / "d", add)
    installer.start(["jmdict", "kanjidic"])
    status = wait_for(installer, ["jmdict", "kanjidic"])
    assert status["jmdict"]["state"] == "error"
    assert "Could not install it" in status["jmdict"]["error"]
    assert status["kanjidic"]["state"] == "done"


def test_two_jobs_run_one_after_the_other(tmp_path, serve):
    added = []
    installer = Installer(tmp_path / "d", added.append)
    installer.start(["jmdict", "kanjidic"])
    status = wait_for(installer, ["jmdict", "kanjidic"])
    assert {k: v["state"] for k, v in status.items()} == {"jmdict": "done", "kanjidic": "done"}
    assert [r["roles"] for r in added] == [["terms"], ["kanji"]]
    assert serve == [BY_KEY["jmdict"].url, BY_KEY["kanjidic"].url]


def test_a_running_job_is_not_started_again_but_a_failed_one_is(tmp_path, monkeypatch, zips):
    release, calls = threading.Event(), []

    def fetch(url, dest, progress=None, sha256=None):
        calls.append(url)
        if len(calls) == 1:
            release.wait(10)
            raise DownloadError("first try fails")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(zips["jmdict"], dest)
        return dest

    monkeypatch.setattr(download, "fetch_file", fetch)
    installer = Installer(tmp_path / "d", lambda record: None)
    installer.start(["jmdict"])
    installer.start(["jmdict"])
    release.set()
    assert wait_for(installer, ["jmdict"])["jmdict"]["state"] == "error"
    assert len(calls) == 1
    installer.start(["jmdict"])
    assert wait_for(installer, ["jmdict"])["jmdict"]["state"] == "done"
    assert installer.status()["jmdict"]["error"] is None


def test_status_is_a_copy(tmp_path):
    installer = Installer(tmp_path, lambda record: None)
    installer.start([])
    assert installer.status() == {}


# -- the Downloads scan -----------------------------------------------------------------


def test_find_local_lists_dictionaries_not_imported_yet(tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    ja_stub.jmdict_zip(folder / "a.zip")
    ja_stub.kanji_zip(folder / "b.zip")
    ja_stub.write_zip(
        folder / "c.zip", "日本語文法", term=[["て", "て", "", "", 0, ["a particle"], 1, ""]]
    )
    (folder / "d.zip").write_text("not a zip")
    (folder / "notes.txt").write_text("hello")
    import zipfile

    with zipfile.ZipFile(folder / "e.zip", "w") as z:
        z.writestr("readme.txt", "just a zip")
    found = find_local(folder, [])
    assert [f["file"] for f in found] == ["a.zip", "b.zip", "c.zip"]
    assert found[0] == {
        "file": "a.zip", "title": "JMdict [test]", "lang": "ja", "roles": ["terms"]
    }  # fmt: skip
    assert found[2]["roles"] == ["grammar"]


def test_find_local_skips_what_is_imported_and_repeated_titles(tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    ja_stub.jmdict_zip(folder / "a.zip")
    ja_stub.jmdict_zip(folder / "a (1).zip")
    ja_stub.kanji_zip(folder / "b.zip")
    assert [f["file"] for f in find_local(folder, [{"title": "KANJIDIC [test]"}])] == ["a (1).zip"]
    assert [f["file"] for f in find_local(folder, [])] == ["a (1).zip", "b.zip"]
    assert find_local(folder, [{"title": "JMdict [test]"}, {"title": "KANJIDIC [test]"}]) == []


def test_find_local_with_a_missing_folder(tmp_path):
    assert find_local(tmp_path / "nope", []) == []


# -- the listing ----------------------------------------------------------------------


def test_listing_shape_and_installed():
    rows = listing([{"lang": "ja", "title": "JMdict (English) 2026-01"}], {})
    assert [r["key"] for r in rows] == [i.key for i in ITEMS]
    row = rows[0]
    assert set(row) == {
        "key", "lang", "title", "about", "megabytes", "homepage", "default", "installed", "job"
    }  # fmt: skip
    assert "url" not in row and "title_prefix" not in row
    assert {r["key"] for r in rows if r["installed"]} == {"jmdict"}
    assert all(r["job"] is None for r in rows)


def test_listing_carries_the_job():
    job = {"state": "downloading", "received": 3, "total": 9, "error": None}
    rows = {r["key"]: r for r in listing([], {"jpdb": job})}
    assert rows["jpdb"]["job"] == job and rows["jmdict"]["job"] is None


def test_is_installed_needs_the_same_language_and_title_start():
    jmdict = BY_KEY["jmdict"]
    assert is_installed(jmdict, [{"lang": "ja", "title": "JMdict"}])
    assert not is_installed(jmdict, [{"lang": "zh", "title": "JMdict"}])
    assert not is_installed(jmdict, [{"lang": "ja", "title": "JMnedict"}])
    assert not is_installed(jmdict, [{"lang": "ja"}, {"title": "JMdict"}])
    assert not is_installed(jmdict, [])
