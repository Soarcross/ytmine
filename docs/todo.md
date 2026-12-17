# ytmine: what to work on next

Updated 2026-12-16. Most important first. Times are for Claude to build and test each one.

| # | Task | Time |
| --- | --- | --- |
| 1 | Finish picking the right word for Japanese written in kana | 15 min |
| 2 | Make ytmine easier to install | 25 min |
| 3 | Captions by speech recognition (Whisper). Do this last | 1 hour |

## 1. Finish picking the right word for Japanese written in kana

Cards now use the part of speech and spelling Sudachi gives the word in its sentence, whether を comes before it, and a short list of everyday words (`_EVERYDAY` in `src/ytmine/lang/userdict.py`). What is left:

- The hover popup looks a word up without its sentence, so かえる still shows 蛙 (frog) first, while the card gets 帰る. `/api/lookup` would need the sentence and the word's position, from both `app.js` and the extension.
- お金がいる gives いる/居る (should be 要る), 友だちにあった gives 有る (should be 会う), この薬はよくきく gives 聞く (should be 効く), and 花がさく gives 作 (should be 咲く). These depend on what the sentence means, so the AI step may be the only fix.
- AI meanings for Japanese are untested, because no provider was set up.

## 2. Make ytmine easier to install

New users need a terminal and have to load the extension by hand.

- README screenshots: `docs/screenshots/` is still empty.
- PyPI, so that `pipx install ytmine` works. Needs the owner's account.
- Chrome Web Store. Needs the owner's developer account and Google's review. The store's extension ID may have to be added to `allowed_origins` in `nativehost.py`.

## 3. Captions by speech recognition (Whisper)

Last on purpose: it is the biggest piece. 3 of 16 Japanese videos from a search had no usable captions, and auto-captions are often wrong. It should be optional, because the model is a large download.

## Done (2026-12-16)

- Chinese and Japanese cards are listed, sent and downloaded separately, on the page and in the extension's popup.
- The server keeps the last four videos, so several YouTube tabs can mine at once.
- Dictionaries can be reordered in Settings > Dictionaries.
- YouTube's own captions are hidden on the ytmine page.
- An "Update yt-dlp" button shows when a download fails.
- The GitHub tests install ffmpeg from each system's package manager.
- Japanese cards and the Lapis mapping were checked in a real Anki.
- The `{definition}` field has a space between the reading and the meaning in any note type.
- Old downloads are cleaned up: unused for 14 days, or the oldest once they pass 1 GB. `--clear-cache` keeps the language data.

## Undecided

- Whether `docs/research/` belongs in the public repo. It is not committed.
