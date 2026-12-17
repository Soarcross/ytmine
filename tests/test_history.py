import json

from ytmine.history import History, sentence_key


def card(card_id="v_1000", sentence="你好，世界！", session="s1"):
    return {"id": card_id, "sentence": sentence, "session_id": session}


def test_sentence_key_ignores_spacing_punctuation_and_case():
    assert sentence_key("你好， 世界！") == sentence_key("你好世界")
    assert sentence_key("Hello, World") == sentence_key("hello world")


def test_add_and_detect_duplicates(tmp_path):
    history = History(tmp_path / "mined_history.json")
    history.add(card())
    assert history.has_sentence("你好 世界")
    assert not history.has_sentence("再见")


def test_history_persists_between_runs(tmp_path):
    path = tmp_path / "mined_history.json"
    History(path).add(card())
    assert History(path).get("v_1000")["sentence"] == "你好，世界！"
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 1


def test_delete_lets_a_sentence_be_mined_again(tmp_path):
    history = History(tmp_path / "h.json")
    history.add(card())
    history.delete("v_1000")
    assert not history.has_sentence("你好世界")


def test_cards_can_be_filtered_by_session(tmp_path):
    history = History(tmp_path / "h.json")
    history.add(card("a", "一", "s1"))
    history.add(card("b", "二", "s2"))
    assert [c["id"] for c in history.cards("s1")] == ["a"]
    assert len(history.cards()) == 2


def test_update_changes_fields(tmp_path):
    history = History(tmp_path / "h.json")
    history.add(card())
    history.update("v_1000", {"english": "hi"})
    assert history.get("v_1000")["english"] == "hi"


def test_corrupt_file_is_set_aside(tmp_path):
    path = tmp_path / "h.json"
    path.write_text("{not json", encoding="utf-8")
    history = History(path)
    assert history.cards() == []
    assert (tmp_path / "h.json.corrupt").exists()


def test_add_and_update_stamp_modified_at(tmp_path):
    history = History(tmp_path / "h.json")
    history.add(card())
    first = history.get("v_1000")["modified_at"]
    updated = history.update("v_1000", {"english": "hello"})
    assert updated["modified_at"] >= first


def test_duplicate_index_follows_edits_and_deletes(tmp_path):
    history = History(tmp_path / "h.json")
    history.add(card(sentence="我很忙"))
    history.update("v_1000", {"sentence": "我不忙"})
    assert not history.has_sentence("我很忙")
    assert history.has_sentence("我不忙。")
    history.delete("v_1000")
    assert not history.has_sentence("我不忙")


def test_duplicates_are_checked_per_language(tmp_path):
    history = History(tmp_path / "h.json")
    history.add({"id": "a", "sentence": "学生です", "session_id": "s"})
    history.add({"id": "b", "sentence": "学生です", "session_id": "s", "lang": "ja"})
    assert history.has_sentence("学生です") and history.has_sentence("学生です", "ja")
    history.delete("a")
    assert not history.has_sentence("学生です") and history.has_sentence("学生です", "ja")
    assert history.find_by_sentence("学生です", "ja")["id"] == "b"
    assert history.find_by_sentence("学生です") is None


def test_a_japanese_sentence_is_not_a_chinese_duplicate_and_the_reverse(tmp_path):
    history = History(tmp_path / "h.json")
    history.add({"id": "a", "sentence": "今日は天気がいい。", "session_id": "s", "lang": "ja"})
    assert not history.has_sentence("今日は天気がいい")
    assert history.has_sentence("今日は天気がいい", "ja")
    assert history.has_sentence("今日は、天気が　いい！", "ja")  # spacing and punctuation
    history.add({"id": "b", "sentence": "你好", "session_id": "s"})  # no lang: Chinese
    assert history.has_sentence("你好") and not history.has_sentence("你好", "ja")


def test_the_duplicate_index_is_rebuilt_per_language_on_load(tmp_path):
    path = tmp_path / "h.json"
    first = History(path)
    first.add({"id": "a", "sentence": "学生", "session_id": "s", "lang": "ja"})
    first.add({"id": "b", "sentence": "学生", "session_id": "s"})
    again = History(path)
    assert again.has_sentence("学生") and again.has_sentence("学生", "ja")
    again.update("a", {"sentence": "先生"})
    assert not again.has_sentence("学生", "ja") and again.has_sentence("先生", "ja")
    assert again.has_sentence("学生")


def test_card_key_does_not_change_chinese_keys():
    from ytmine.history import card_key

    assert card_key("你好，世界！", "zh") == sentence_key("你好，世界！")
    assert card_key("你好", "ja") == "ja:" + sentence_key("你好")


def test_an_edit_in_the_same_clock_tick_as_the_export_still_counts(tmp_path, monkeypatch):
    """Windows clocks can give two moments the same time."""
    monkeypatch.setattr("ytmine.history.time.time", lambda: 1000.0)
    history = History(tmp_path / "mined_history.json")
    history.add(card())
    history.mark_exported(["v_1000"])
    assert history.unexported() == []
    history.update("v_1000", {"english": "changed"})
    assert [c["id"] for c in history.unexported()] == ["v_1000"]
