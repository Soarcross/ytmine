"""KnownWords and CaptionFixes."""

import json

from ytmine.store import CaptionFixes, KnownWords, line_key


def test_line_key_is_milliseconds():
    assert line_key(1.5) == "1500" and line_key(0.0004) == "0"


def test_known_words_are_kept_per_language(tmp_path):
    known = KnownWords(tmp_path / "known.json")
    known.update({"学生"}, True)
    known.update({"学生", "食べる"}, True, "ja")
    assert known.all() == {"学生"}
    assert known.all("ja") == {"学生", "食べる"}
    known.update({"学生"}, False, "ja")
    assert known.all("ja") == {"食べる"} and known.all() == {"学生"}
    assert known.all("xx") == set()
    again = KnownWords(tmp_path / "known.json")
    assert again.all() == {"学生"} and again.all("ja") == {"食べる"}


def test_the_old_file_format_is_still_read_and_kept_for_chinese(tmp_path):
    path = tmp_path / "known.json"
    path.write_text(json.dumps({"words": ["你好", "学习"]}), encoding="utf-8")
    known = KnownWords(path)
    assert known.all() == {"你好", "学习"} and known.all("ja") == set()
    known.update({"食べる"}, True, "ja")
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == {"words": ["你好", "学习"], "languages": {"ja": ["食べる"]}}


def test_chinese_only_files_keep_the_old_shape(tmp_path):
    path = tmp_path / "known.json"
    known = KnownWords(path)
    known.update({"你好"}, True)
    assert json.loads(path.read_text(encoding="utf-8")) == {"words": ["你好"]}


def test_junk_in_the_file_is_ignored(tmp_path):
    path = tmp_path / "known.json"
    path.write_text(
        json.dumps({"words": ["ok", 3, None], "languages": {"ja": "nope", "xx": ["a"]}}),
        encoding="utf-8",
    )
    known = KnownWords(path)
    assert known.all() == {"ok"} and known.all("ja") == set() and known.all("xx") == {"a"}
    path.write_text("{broken", encoding="utf-8")
    assert KnownWords(path).all() == set()


def test_caption_fixes_round_trip(tmp_path):
    fixes = CaptionFixes(tmp_path / "fixes.json")
    fixes.set("vid", "1500", "新しい")
    assert CaptionFixes(tmp_path / "fixes.json").for_video("vid") == {"1500": "新しい"}
    fixes.clear("vid", "1500")
    assert fixes.for_video("vid") == {}
    assert json.loads((tmp_path / "fixes.json").read_text(encoding="utf-8")) == {}
