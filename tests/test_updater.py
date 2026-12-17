"""yt-dlp updater and its route. subprocess is always stubbed: pip never really runs."""

import subprocess
import threading

import pytest

from ytmine import updater
from ytmine.app import Services, create_app
from ytmine.config import Settings
from ytmine.fetch import FetchError


def completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


@pytest.fixture
def versions(monkeypatch):
    """installed_version() returns these in turn."""
    seq = ["2025.1.1", "2025.2.2"]
    monkeypatch.setattr(
        updater, "installed_version", lambda: seq.pop(0) if len(seq) > 1 else seq[0]
    )
    return seq


def test_command_is_fixed_list(monkeypatch, versions):
    seen = {}

    def fake_run(command):
        seen["command"] = command
        return completed()

    monkeypatch.setattr(updater, "_run", fake_run)
    updater.update_ytdlp()
    assert seen["command"][1:] == ["-m", "pip", "install", "--upgrade", "yt-dlp"]


def test_run_uses_no_shell_and_hides_window(monkeypatch):
    seen = {}

    def fake_subprocess_run(command, **kwargs):
        seen["command"], seen["kwargs"] = command, kwargs
        return completed()

    monkeypatch.setattr(updater.subprocess, "run", fake_subprocess_run)
    updater._run(["x"])
    assert "shell" not in seen["kwargs"] or not seen["kwargs"]["shell"]
    assert seen["kwargs"]["timeout"] == updater.TIMEOUT_SECONDS
    if updater.sys.platform == "win32":
        assert seen["kwargs"]["creationflags"] == subprocess.CREATE_NO_WINDOW


def test_changed_version(monkeypatch, versions):
    monkeypatch.setattr(updater, "_run", lambda c: completed())
    result = updater.update_ytdlp()
    assert result.ok and result.changed and result.restart
    assert (result.old_version, result.new_version) == ("2025.1.1", "2025.2.2")
    assert "Restart ytmine" in result.message


def test_unchanged_version(monkeypatch):
    monkeypatch.setattr(updater, "installed_version", lambda: "2025.1.1")
    monkeypatch.setattr(updater, "_run", lambda c: completed())
    result = updater.update_ytdlp()
    assert result.ok and not result.changed and not result.restart
    assert "up to date" in result.message


@pytest.mark.parametrize(
    "stderr",
    [
        "/usr/bin/python: No module named pip",
        "error: externally-managed-environment",
    ],
)
def test_pip_missing_or_managed_gives_command(monkeypatch, stderr):
    monkeypatch.setattr(updater, "installed_version", lambda: "1")
    monkeypatch.setattr(updater, "_run", lambda c: completed(1, "", stderr))
    result = updater.update_ytdlp()
    assert not result.ok
    assert "pip install -U yt-dlp" in result.message


def test_other_pip_failure(monkeypatch):
    monkeypatch.setattr(updater, "installed_version", lambda: "1")
    monkeypatch.setattr(updater, "_run", lambda c: completed(1, "", "boom\nNetwork down"))
    result = updater.update_ytdlp()
    assert not result.ok and "Network down" in result.message


def test_timeout(monkeypatch):
    def slow(command):
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(updater, "installed_version", lambda: "1")
    monkeypatch.setattr(updater, "_run", slow)
    result = updater.update_ytdlp()
    assert not result.ok and "too long" in result.message


def test_cannot_start_pip(monkeypatch):
    def broken(command):
        raise FileNotFoundError("nope")

    monkeypatch.setattr(updater, "installed_version", lambda: "1")
    monkeypatch.setattr(updater, "_run", broken)
    assert "pip install -U yt-dlp" in updater.update_ytdlp().message


def test_pythonw_swaps_to_python_exe(monkeypatch, tmp_path):
    (tmp_path / "pythonw.exe").write_bytes(b"")
    (tmp_path / "python.exe").write_bytes(b"")
    monkeypatch.setattr(updater.sys, "executable", str(tmp_path / "pythonw.exe"))
    assert updater.python_for_pip().endswith("python.exe")


def test_pythonw_without_python_exe_keeps_executable(monkeypatch, tmp_path):
    monkeypatch.setattr(updater.sys, "executable", str(tmp_path / "pythonw.exe"))
    assert updater.python_for_pip().endswith("pythonw.exe")


# -- route -------------------------------------------------------------------------------

OWN_PAGE = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors"}


@pytest.fixture
def client(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data", cache_dir=tmp_path / "cache", token_file=tmp_path / "token"
    )
    app = create_app(settings, Services(find_ffmpeg=lambda: None))
    app.config["TOKEN"] = app.config["PAIRING_TOKEN"]
    return app.test_client()


def test_route_returns_result(client, monkeypatch):
    monkeypatch.setattr(
        updater, "update_ytdlp", lambda: updater.UpdateResult(True, "ok", "1", "2", True, True)
    )
    response = client.post("/api/update-ytdlp", headers=OWN_PAGE)
    assert response.status_code == 200
    body = response.get_json()
    assert body["changed"] is True and body["new_version"] == "2" and body["restart"] is True


def test_route_refuses_when_not_own_page(client, monkeypatch):
    called = []
    monkeypatch.setattr(updater, "update_ytdlp", lambda: called.append(1))
    # curl-style: no Sec-Fetch headers at all
    assert client.post("/api/update-ytdlp").status_code == 403
    # extension with a valid token
    token = client.application.config["PAIRING_TOKEN"]
    ext = {
        "Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop",
        "X-Ytmine-Token": token,
        "Sec-Fetch-Site": "cross-site",
    }
    from ytmine.pairing import TOKEN_HEADER

    ext.pop("X-Ytmine-Token")
    ext[TOKEN_HEADER] = token
    assert client.post("/api/update-ytdlp", headers=ext).status_code == 403
    # same-origin but a navigation
    nav = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "navigate"}
    assert client.post("/api/update-ytdlp", headers=nav).status_code == 403
    assert not called


def test_route_409_while_running(client, monkeypatch):
    started, release = threading.Event(), threading.Event()

    def slow_run(command):
        started.set()
        release.wait(5)
        return completed()

    monkeypatch.setattr(updater, "_run", slow_run)
    monkeypatch.setattr(updater, "installed_version", lambda: "1")
    thread = threading.Thread(target=lambda: client.post("/api/update-ytdlp", headers=OWN_PAGE))
    thread.start()
    assert started.wait(5)
    try:
        assert client.post("/api/update-ytdlp", headers=OWN_PAGE).status_code == 409
    finally:
        release.set()
        thread.join(5)
    assert client.post("/api/update-ytdlp", headers=OWN_PAGE).status_code == 200


def test_download_failures_carry_a_code():
    from ytmine.fetch import _wrap_download_error

    err = _wrap_download_error(Exception("ERROR: Sign in to confirm"))
    assert isinstance(err, FetchError) and err.code == "download_failed"
