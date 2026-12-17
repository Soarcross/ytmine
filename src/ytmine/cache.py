"""Housekeeping for the download cache.

Downloaded audio, video and subtitles live in `<cache>/<video id>/`. Mined clips are kept
elsewhere, so anything here can be downloaded again. Only folders named like a YouTube id that
hold ytmine's own download files are ever touched by `prune`.
"""

from __future__ import annotations

import os
import re
import shutil
import time
from collections.abc import Iterable
from pathlib import Path

ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{11}")
# Language data and speech models: slow to download, never pruned.
KEEP_ON_CLEAR = ("cedict", "sudachi", "whisper-models")


def _is_download(name: str, video_id: str) -> bool:
    if name.startswith("whisper-") and name.endswith(".json"):
        return True  # a saved transcript goes with the folder
    return name.startswith(("audio.", "video.")) or (
        name.startswith(video_id + ".") and name.endswith(".vtt")
    )


def _scan(folder: Path) -> tuple[list[os.stat_result | None], list[Path], bool]:
    """The files directly in a folder, their stats, and whether it looks like a download folder."""
    paths: list[Path] = []
    stats: list[os.stat_result | None] = []
    found = False
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return [], [], False
    for entry in entries:
        try:
            stat = entry.stat(follow_symlinks=False)
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            continue
        if is_dir:
            continue
        paths.append(Path(entry.path))
        stats.append(stat)
        if _is_download(entry.name, folder.name):
            found = True
    return stats, paths, found


def _folders(cache_dir: Path) -> list[tuple[Path, list[Path], list[os.stat_result | None]]]:
    found = []
    try:
        children = list(os.scandir(cache_dir))
    except OSError:
        return []
    for child in children:
        try:
            if child.is_symlink() or not child.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        if not ID_PATTERN.fullmatch(child.name):
            continue
        stats, paths, ours = _scan(Path(child.path))
        if ours:
            found.append((Path(child.path), paths, stats))
    return found


def _remove(paths: list[Path], stats: list[os.stat_result | None]) -> int:
    freed = 0
    for path, stat in zip(paths, stats, strict=True):
        try:
            os.unlink(path)
        except OSError:
            continue  # in use, or not ours to delete: leave it
        freed += stat.st_size if stat is not None else 0
    try:
        paths[0].parent.rmdir()  # only works when empty
    except OSError:
        pass
    return freed


def prune(
    cache_dir: Path,
    keep: Iterable[str] = (),
    max_age_days: float = 14,
    max_bytes: int = 1_000_000_000,
    now: float | None = None,
) -> int:
    """Delete old download folders. Returns the bytes freed."""
    now = time.time() if now is None else now
    keep = set(keep)
    entries = []
    for folder, paths, stats in _folders(Path(cache_dir)):
        if not paths or folder.name in keep:
            continue
        last_used = max(s.st_mtime for s in stats if s is not None)
        size = sum(s.st_size for s in stats if s is not None)
        entries.append((last_used, size, paths, stats))

    freed = 0
    remaining = []
    cutoff = now - max_age_days * 86400
    for entry in entries:
        if entry[0] < cutoff:
            freed += _remove(entry[2], entry[3])
        else:
            remaining.append(entry)

    # Kept folders count towards the total but are never removed.
    total = sum(e[1] for e in remaining)
    for folder, _paths, stats in _folders(Path(cache_dir)):
        if folder.name in keep:
            total += sum(s.st_size for s in stats if s is not None)
    for _used, _size, paths, stats in sorted(remaining, key=lambda e: e[0]):
        if total <= max_bytes:
            break
        removed = _remove(paths, stats)
        freed += removed
        total -= removed
    return freed


def touch(cache_dir: Path, video_id: str) -> None:
    """Mark a video's folder as used now."""
    if not ID_PATTERN.fullmatch(video_id):
        return
    folder = Path(cache_dir) / video_id
    if folder.is_symlink():
        return
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        path = folder / name
        try:
            if not path.is_symlink():
                os.utime(path)
        except OSError:
            pass


def clear(cache_dir: Path) -> None:
    """Delete everything in the cache except the language data."""
    cache_dir = Path(cache_dir)
    try:
        children = list(cache_dir.iterdir())
    except OSError:
        return
    for child in children:
        if child.name in KEEP_ON_CLEAR:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass
