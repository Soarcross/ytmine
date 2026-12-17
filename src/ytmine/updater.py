"""Upgrade yt-dlp from the page, for when YouTube changes and downloads stop working.

Runs `python -m pip install --upgrade yt-dlp` with a fixed argument list: no shell and nothing
from the request goes into it. The running process keeps the old yt-dlp until it restarts.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_SECONDS = 180
WHISPER_TIMEOUT_SECONDS = 1800  # the CUDA libraries are well over a gigabyte
WHISPER_COMMAND = "pip install faster-whisper"
MANUAL_COMMAND = "pip install -U yt-dlp"
PIPX_COMMAND = "pipx runpip ytmine install -U yt-dlp"
_lock = threading.Lock()


@dataclass
class UpdateResult:
    ok: bool
    message: str
    old_version: str | None = None
    new_version: str | None = None
    changed: bool = False
    restart: bool = False

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "message": self.message,
            "old_version": self.old_version,
            "new_version": self.new_version,
            "changed": self.changed,
            "restart": self.restart,
        }


def busy() -> bool:
    return _lock.locked()


def installed_version() -> str | None:
    importlib.invalidate_caches()
    try:
        return importlib.metadata.version("yt-dlp")
    except importlib.metadata.PackageNotFoundError:
        return None


def python_for_pip() -> str:
    """`sys.executable`, or the python.exe beside it when running under pythonw."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        console = exe.with_name("python.exe")
        if console.is_file():
            return str(console)
    return str(exe)


def _command() -> list[str]:
    return [python_for_pip(), "-m", "pip", "install", "--upgrade", "yt-dlp"]


def _run(command: list[str], timeout: int = TIMEOUT_SECONDS) -> subprocess.CompletedProcess:
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(  # noqa: S603 - fixed argument list, no shell, no user input
        command,
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        **kwargs,
    )


def _manual(reason: str, old: str | None) -> UpdateResult:
    return UpdateResult(
        False,
        f"{reason} Run this in a terminal instead: {MANUAL_COMMAND} "
        f"(installed with pipx: {PIPX_COMMAND}). Then restart ytmine.",
        old_version=old,
    )


def update_ytdlp() -> UpdateResult:
    """Upgrade yt-dlp. Callers should check `busy()` first; a second call waits for no one."""
    if not _lock.acquire(blocking=False):
        return UpdateResult(False, "An update is already running.")
    try:
        old = installed_version()
        try:
            proc = _run(_command())
        except subprocess.TimeoutExpired:
            return UpdateResult(
                False,
                "The update took too long and was stopped. Check your internet connection "
                f"and try again, or run: {MANUAL_COMMAND}",
                old_version=old,
            )
        except OSError as exc:
            return _manual(f"Could not start pip ({exc}).", old)
        output = f"{proc.stdout or ''}\n{proc.stderr or ''}"
        if proc.returncode != 0:
            lowered = output.lower()
            if "no module named pip" in lowered:
                return _manual("pip is not available in ytmine's Python.", old)
            if "externally-managed-environment" in lowered or "externally managed" in lowered:
                return _manual(
                    "This Python is managed by the system, so pip will not install.", old
                )
            tail = (output.strip().splitlines() or ["no details"])[-1][:200]
            return UpdateResult(
                False,
                f"pip failed: {tail}. You can run it yourself: {MANUAL_COMMAND}",
                old_version=old,
            )
        new = installed_version()
        changed = new is not None and new != old
        if changed:
            message = (
                f"yt-dlp updated from {old or 'unknown'} to {new}. "
                "Restart ytmine to use it: Quit ytmine, then start it again."
            )
        else:
            message = f"yt-dlp is already up to date ({new or old or 'unknown'})."
        return UpdateResult(True, message, old, new, changed, restart=changed)
    finally:
        _lock.release()


def whisper_packages() -> list[str]:
    """What to install for speech recognition. On Windows with an NVIDIA GPU, also the CUDA 12
    libraries CTranslate2 loads (they are not bundled with it there)."""
    packages = ["faster-whisper>=1.1", "av<17"]  # av 17+ breaks its audio decoding
    if sys.platform == "win32" and shutil.which("nvidia-smi"):
        packages += ["nvidia-cublas-cu12", "nvidia-cudnn-cu12==9.*"]
    return packages


def install_whisper() -> UpdateResult:
    """Install faster-whisper with pip. Callers should check `busy()` first."""
    if not _lock.acquire(blocking=False):
        return UpdateResult(False, "An install or update is already running.")
    try:
        packages = whisper_packages()
        command = [python_for_pip(), "-m", "pip", "install", "--upgrade", *packages]
        manual = f"pip install {' '.join(repr(p) if '*' in p or '>' in p else p for p in packages)}"
        try:
            proc = _run(command, timeout=WHISPER_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            return UpdateResult(
                False,
                "The install took too long and was stopped. Check your internet connection "
                f"and try again, or run: {manual}",
            )
        except OSError as exc:
            return UpdateResult(False, f"Could not start pip ({exc}). Run this instead: {manual}")
        if proc.returncode != 0:
            output = f"{proc.stdout or ''}\n{proc.stderr or ''}"
            tail = (output.strip().splitlines() or ["no details"])[-1][:200]
            return UpdateResult(False, f"pip failed: {tail}. You can run it yourself: {manual}")
        return UpdateResult(
            True,
            "Speech recognition is installed. Quit ytmine and start it again to use it.",
            changed=True,
            restart=True,
        )
    finally:
        _lock.release()
