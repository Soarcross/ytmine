"""Shared test helpers."""

from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixture_text():
    def read(name: str) -> str:
        return (FIXTURES / name).read_text(encoding="utf-8")

    return read


@pytest.fixture(autouse=True)
def whisper_not_installed(monkeypatch):
    """Tests behave the same whether or not faster-whisper is installed on this machine.

    Whisper tests pass their own fake backend, which this does not touch.
    """
    from ytmine import whisper

    monkeypatch.setattr(whisper.FasterWhisperBackend, "available", lambda self: False)


@pytest.fixture(autouse=True)
def no_network_dictionary(monkeypatch):
    """Tests never download CC-CEDICT. Tests that need a dictionary build one from a fixture."""
    from ytmine.lang import cedict

    def offline():
        raise OSError("network disabled in tests")

    monkeypatch.setattr(cedict, "download_cedict", offline)


@pytest.fixture(autouse=True)
def no_network_downloads(monkeypatch):
    """Tests never download the Japanese word data or a recommended dictionary.

    Both go through `download.fetch_file`, which looks the name up in the `download` module
    each time it is called, so replacing it there covers every caller. Tests of `fetch_file`
    itself import the real one at collection time, before this runs.
    """
    from ytmine import download

    def offline(*args, **kwargs):
        raise download.DownloadError("network disabled in tests")

    monkeypatch.setattr(download, "fetch_file", offline)


@pytest.fixture(autouse=True)
def private_user_dirs(monkeypatch, tmp_path_factory):
    """Tests never read the real data, config or Downloads folders of whoever runs them.

    A test that cares sets its own directories afterwards, which wins over these.
    """
    root = tmp_path_factory.mktemp("user")
    for name in ("DATA", "CACHE", "CONFIG", "DOWNLOADS"):
        folder = root / name.lower()
        folder.mkdir()
        monkeypatch.setenv(f"YTMINE_{name}_DIR", str(folder))
