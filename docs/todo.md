# ytmine: what to work on next

Written 2026-12-16, after Japanese support was pushed (commit b67c553). Most important first. Times are for Claude to build and test each one.

| # | Task | Time |
| --- | --- | --- |
| 1 | Pick the right word for Japanese written in kana | 10 min |
| 2 | Support two YouTube tabs | 10 min |
| 3 | Reorder dictionaries | 10 min |
| 4 | Hide YouTube's own captions on the ytmine page | 5 min |
| 5 | Test Japanese cards and Lapis in a real Anki | 5 min |
| 6 | Make ytmine easier to install | 25 min |
| 7 | "Update yt-dlp" button | 10 min |
| 8 | Make the GitHub tests more reliable | 5 min |
| 9 | Captions by speech recognition (Whisper). Do this last | 1 hour |

## 1. Pick the right word for Japanese written in kana

音楽をきいています is saved as 菊 (chrysanthemum) instead of 聞く, and うちにかえる as 蛙 (frog). The wrong word goes on the card and also decides which vocab note the sentence joins.

- `Japanese.lookup` in `src/ytmine/lang/ja.py` ignores the part of speech. Sudachi reports it, and JMdict's tags (`v1`, `v5r`, `n`, `adj-i`) can be matched against it.
- Frequency ranks, when a frequency dictionary is installed, can order what is left.
- More sentences that go wrong: 日本にすんでいます (gives 澄む, should be 住む), お金がいる (gives いる/居る, should be 要る), 友だちにあった (read as ある, should be 会う). The last two need the sentence, so the AI step may be the only full fix.
- In `edit_card` (`src/ytmine/app.py`), changing the sentence but not the word leaves the old `target_base`.

Until this is fixed, check the word on the card after clicking a Japanese verb written only in kana.

## 2. Support two YouTube tabs

The server keeps one loaded video (`current["video"]` in `app.py`). Loading a second one makes mining in the first tab answer 412 until that tab is reloaded. Keep the last few videos by id and use the `video_id` the extension already sends.

## 3. Reorder dictionaries

The first enabled dictionary decides what goes on cards, and the order is the order they were added. Add up and down buttons in Settings > Dictionaries and a route that saves the order.

## 4. Hide YouTube's own captions on the ytmine page

On some videos YouTube's captions show under ytmine's. The extension already hides them; the web page's embedded player does not.

## 5. Test Japanese cards and Lapis in a real Anki

Anki has to be open. Check that Send to Anki puts Japanese cards into "ytmine Japanese", and that the Lapis field mapping fills a Lapis note correctly. AI meanings for Japanese are also untested, because no provider was set up.

## 6. Make ytmine easier to install

New users need a terminal and have to load the extension by hand.

- README screenshots: `docs/screenshots/` is still empty.
- PyPI, so that `pipx install ytmine` works. Needs the owner's account.
- Chrome Web Store. Needs the owner's developer account and Google's review. The store's extension ID may have to be added to `allowed_origins` in `nativehost.py`.

## 7. "Update yt-dlp" button

When YouTube changes something, the fix is a terminal command today. Offer it in the page when a download fails.

## 8. Make the GitHub tests more reliable

The `setup-ffmpeg` action failed once while fetching ffmpeg, before any test ran; a rerun passed. Install ffmpeg from the system's package manager instead.

## 9. Captions by speech recognition (Whisper)

Last on purpose: it is the biggest piece. 3 of 16 Japanese videos from a search had no usable captions, and auto-captions are often wrong. It should be optional, because the model is a large download.

## Done

- Old downloads are cleaned up (2026-12-16): unused for 14 days, or the oldest once they pass 1 GB. `--clear-cache` keeps the language data.

## Undecided

- Whether `docs/research/` belongs in the public repo. It is not committed.
