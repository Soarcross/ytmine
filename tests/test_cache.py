import os
import time

from ytmine import cache

DAY = 86400
NOW = 2_000_000_000.0


def make(root, name, age_days, size=10, files=("audio.m4a",)):
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    for fname in files:
        f = folder / fname
        f.write_bytes(b"x" * size)
        t = NOW - age_days * DAY
        os.utime(f, (t, t))
    return folder


def test_old_folder_removed_recent_kept(tmp_path):
    old = make(tmp_path, "aaaaaaaaaaa", 30)
    new = make(tmp_path, "bbbbbbbbbbb", 1)
    freed = cache.prune(tmp_path, now=NOW)
    assert freed == 10
    assert not old.exists()
    assert new.exists()


def test_last_use_is_newest_file(tmp_path):
    folder = make(tmp_path, "aaaaaaaaaaa", 30, files=("audio.m4a", "video.mp4"))
    t = NOW - DAY
    os.utime(folder / "video.mp4", (t, t))
    cache.prune(tmp_path, now=NOW)
    assert folder.exists()


def test_keep_is_respected(tmp_path):
    old = make(tmp_path, "aaaaaaaaaaa", 30)
    cache.prune(tmp_path, keep=["aaaaaaaaaaa"], max_bytes=0, now=NOW)
    assert old.exists()


def test_size_limit_removes_least_recently_used_first(tmp_path):
    a = make(tmp_path, "aaaaaaaaaaa", 5, size=100)
    b = make(tmp_path, "bbbbbbbbbbb", 3, size=100)
    c = make(tmp_path, "ccccccccccc", 1, size=100)
    freed = cache.prune(tmp_path, max_bytes=150, now=NOW)
    assert freed == 200
    assert not a.exists() and not b.exists()
    assert c.exists()


def test_vtt_named_after_id_counts(tmp_path):
    f = make(tmp_path, "aaaaaaaaaaa", 30, files=("aaaaaaaaaaa.zh.vtt",))
    cache.prune(tmp_path, now=NOW)
    assert not f.exists()


def test_other_things_untouched(tmp_path):
    for name in ("cedict", "sudachi"):
        make(tmp_path, name, 100, files=("audio.m4a",))
    (tmp_path / "ai_senses.json").write_text("{}")
    (tmp_path / "ytmine.log").write_text("log")
    make(tmp_path, "short", 100)  # not an 11-character name
    unrelated = make(tmp_path, "ddddddddddd", 100, files=("notes.txt", "data.sqlite"))
    for p in tmp_path.rglob("*"):
        if p.is_file():
            os.utime(p, (NOW - 100 * DAY,) * 2)
    cache.prune(tmp_path, max_bytes=0, now=NOW)
    assert (tmp_path / "cedict" / "audio.m4a").exists()
    assert (tmp_path / "sudachi" / "audio.m4a").exists()
    assert (tmp_path / "ai_senses.json").exists()
    assert (tmp_path / "ytmine.log").exists()
    assert (tmp_path / "short" / "audio.m4a").exists()
    assert (unrelated / "notes.txt").exists()


def test_undeletable_file_is_skipped(tmp_path, monkeypatch):
    folder = make(tmp_path, "aaaaaaaaaaa", 30, files=("audio.m4a", "video.mp4"))
    real = os.unlink

    def unlink(path, *a, **k):
        if str(path).endswith("video.mp4"):
            raise PermissionError("in use")
        return real(path, *a, **k)

    monkeypatch.setattr(os, "unlink", unlink)
    freed = cache.prune(tmp_path, now=NOW)
    assert freed == 10
    assert (folder / "video.mp4").exists()
    assert not (folder / "audio.m4a").exists()


def test_clear_keeps_language_data(tmp_path):
    make(tmp_path, "aaaaaaaaaaa", 0)
    (tmp_path / "cedict").mkdir()
    (tmp_path / "cedict" / "cedict.sqlite").write_text("db")
    (tmp_path / "sudachi").mkdir()
    (tmp_path / "ytmine.log").write_text("log")
    cache.clear(tmp_path)
    assert not (tmp_path / "aaaaaaaaaaa").exists()
    assert not (tmp_path / "ytmine.log").exists()
    assert (tmp_path / "cedict" / "cedict.sqlite").exists()
    assert (tmp_path / "sudachi").exists()


def test_touch_marks_folder_used(tmp_path):
    folder = make(tmp_path, "aaaaaaaaaaa", 30)
    old = time.time() - 30 * DAY
    for file in folder.iterdir():
        os.utime(file, (old, old))
    cache.touch(tmp_path, "aaaaaaaaaaa")
    assert (folder / "audio.m4a").stat().st_mtime > time.time() - 60
    assert cache.prune(tmp_path) == 0
    cache.touch(tmp_path, "zzzzzzzzzzz")  # missing folder: no error
