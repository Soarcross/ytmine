# ytmine: what to work on next

Updated 2026-12-17. Most important first. Times are for Claude to build and test each one.

| # | Task | Time |
| --- | --- | --- |
| 1 | Publish: PyPI and the Chrome Web Store (needs the owner's accounts) | 30 min |
| 2 | Clean up Whisper captions on noisy videos | 30 min |
| 3 | Kana words that depend on meaning | 20 min |

## 1. Publish

Everything is prepared; the steps that need the owner's accounts are in `docs/releasing.md`.

- PyPI: add a trusted publisher for `release.yml` (environment `pypi`), create that environment on GitHub, bump the version in `src/ytmine/__init__.py` and `extension/manifest.json`, and push a `v*` tag. The workflow has never run.
- Chrome Web Store: 5 USD fee, upload the zip from `scripts/package_extension.py`, then add the store's extension ID to `STORE_EXTENSION_IDS` in `nativehost.py` and release again. Edge Add-ons takes the same zip for free.
- Then change the README install section to `pipx install ytmine`.

## 2. Whisper captions on noisy videos

On a vlog with background music (yCnfxAn0jZM) Whisper misheard several words and produced a few junk lines, such as a lone 的 lasting 0.2 s and a line split in the middle (我怎么 / 说?). Ideas: drop one-character lines shorter than half a second, join a short line onto the next when the gap is small, try `medium` against `large-v3-turbo` on the same video. Not tried yet: Japanese through Whisper, CPU-only machines, macOS, Linux, a video over an hour, and the Install Whisper button with a real pip run.

## 3. Kana words that depend on meaning

お金がいる gives いる/居る (should be 要る), 友だちにあった gives 有る (should be 会う), この薬はよくきく gives 聞く (should be 効く), and 花がさく gives 作 (should be 咲く). Only the sentence's meaning tells these apart, so the AI step may be the only fix. AI meanings for Japanese are untested.

## Done (2026-12-17)

- Captions by Whisper for videos without any, optional and not installed by default (Settings > Languages > Install Whisper, or the README's Captions with Whisper). Lines appear while it works; on an RTX 5080 laptop an 11-minute video was done 26 s after Load. It can also replace YouTube's auto-captions. The extension follows along.
- The hover popup looks kana words up with their sentence, so かえる in うちにかえる shows 帰る first.
- README screenshots.
- A release workflow for PyPI and GitHub releases, and a script that packs the extension for the stores.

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
