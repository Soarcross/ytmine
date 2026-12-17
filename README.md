# ytmine

ytmine is a local web app for sentence mining Mandarin and Japanese from YouTube videos. You paste a video URL, watch it next to a scrolling transcript, press one key to mine a line, and get Anki cards with audio. The first time you start it, it asks which of the two languages you want.

It runs on your own computer. There is no account, no server, no tracking and no analytics.

## What it does

- Plays the video in the page with the YouTube player and shows the subtitles beside it. The current line is highlighted and scrolls into view.
- Mines a line with one keypress. ytmine cuts a short mp3 clip, adds pinyin (furigana for Japanese), and attaches the English line when the video has English subtitles.
- Lets you click any word to blank it out (a cloze card). Word boundaries come from jieba for Chinese and Sudachi for Japanese.
- Looks words up in the CC-CEDICT dictionary (pinyin, definitions, simplified and traditional forms) and recognises idioms (chengyu) and sayings, so 一举两得 stays one unit and a saying with a comma in it is found as a whole. Without the dictionary everything else still works. Japanese words are looked up in the dictionaries you import or download, see Japanese below.
- Cleans up messy subtitles: removes the repeated text in auto-captions, strips tags and sound cues like [音乐], and joins sentences that were split across cues.
- Exports an Anki `.apkg` file with the audio included, or has a running Anki import it through AnkiConnect. Mined lines become sentence cards (listening and reading), and a clicked word also becomes a vocab card, filed in `Sentences` and `Vocab` subdecks with tags.
- Remembers what you have mined in a history file, so the same sentence is never mined twice.

## Languages

The first time ytmine starts, it asks what you want to learn: Mandarin, Japanese or both. It downloads data only for the languages you tick, and you can change the choice later in Settings. Everything you mine is kept per language, so the same sentence in Chinese and in Japanese are two different cards, and each language has its own known words, deck name and Send to Anki setup.

What gets downloaded:

| Language | Data | Size |
| --- | --- | --- |
| Mandarin | CC-CEDICT dictionary | 4 MB |
| Japanese | Sudachi word data, which finds where words begin and end | 41 MB |
| Japanese | JMdict, a Japanese to English dictionary | 16 MB |
| Japanese | KANJIDIC, readings and meanings of single kanji | 1 MB |

jieba's small segmentation library and the SudachiPy library come with the install either way. Everything else is fetched from its publisher when you switch the language on, and Japanese does not work until the Sudachi data has arrived.

### Japanese

- Furigana go above the kanji, per word, and cards store them in Anki's notation (`食[た]べる`).
- Inflected words stay in one piece: 食べられなかった is a single word, and ytmine looks it up as 食べる. Idioms such as 気を付ける are found even when the end is inflected.
- Japanese has no dictionary built in. ytmine lists some openly licensed ones to download when you set it up and in Settings > Dictionaries: JMdict (ticked by default), KANJIDIC (ticked by default), Jitendex (a fuller dictionary based on JMdict, use it instead of JMdict), JMnedict (names), and the JPDB and BCCWJ frequency lists. Each comes from its publisher and is not part of ytmine.
- You can also import Yomitan dictionaries you already have: a `.zip` through Settings > Dictionaries, or the "Look in my Downloads folder" button, which lists the Yomitan zips lying in your Downloads folder and imports the ones you pick. ytmine reads the dictionary's own index to tell Japanese from Chinese, and whether it holds words, grammar, names, pitch accent, frequencies or kanji.
- Pitch accent and word frequency show up only if you import a dictionary that has them. The recommended list has two frequency lists and no pitch accent dictionary, because ytmine lists only openly licensed ones. Import a pitch accent dictionary yourself if you want it.
- Japanese cards use their own note types ("ytmine Japanese sentence", "ytmine Japanese vocab" and "ytmine Japanese cloze") and the deck `ytmine Japanese`. The layout is the same as for Chinese, with furigana in place of pinyin. Nothing in your Chinese decks changes.
- If you use a note type such as Lapis, Settings > Anki > "Send into my own note type" lets you set it up for Japanese on its own, separate from the Chinese one. See Into a note type you already have below.

## Screenshots

The video with ytmine's captions, the transcript with pinyin, and the cards mined so far:

![ytmine with a Chinese video, its transcript and the card panel](https://raw.githubusercontent.com/Soarcross/ytmine/main/docs/screenshots/main.png)

Hovering a word on the video pauses it and shows the dictionary entry. Click the word to mine the line with that word blanked out:

![The dictionary popup for 天花板 over the video](https://raw.githubusercontent.com/Soarcross/ytmine/main/docs/screenshots/cloze.png)

The back of the vocabulary card in Anki:

![An Anki card for 天花板 with its meaning and example sentence](https://raw.githubusercontent.com/Soarcross/ytmine/main/docs/screenshots/anki-card.png)

## Install

You need Python 3.10 or newer and ffmpeg. ffmpeg is only used to cut the audio clips.

Once ytmine is on PyPI (it is not yet): `pipx install ytmine`. Until then, use the GitHub route for your system below.

### Windows

```powershell
winget install Gyan.FFmpeg
winget install Python.Python.3.12
pip install pipx
pipx ensurepath
pipx install git+https://github.com/Soarcross/ytmine.git
```

Open a new terminal after installing so the updated PATH is picked up. If you prefer Chocolatey or Scoop, `choco install ffmpeg` and `scoop install ffmpeg` work too.

### macOS

```bash
brew install ffmpeg pipx
pipx ensurepath
pipx install git+https://github.com/Soarcross/ytmine.git
```

### Linux

Debian and Ubuntu:

```bash
sudo apt install ffmpeg pipx
pipx ensurepath
pipx install git+https://github.com/Soarcross/ytmine.git
```

On Fedora use `sudo dnf install ffmpeg-free pipx`, on Arch `sudo pacman -S ffmpeg python-pipx`.

### From a clone (any system)

```bash
git clone https://github.com/Soarcross/ytmine.git
cd ytmine
pip install .
```

### Updating

YouTube changes often, and yt-dlp, the library that talks to it, needs frequent updates. If a download fails, the ytmine page shows an Update yt-dlp button. Click it, then quit and restart ytmine. You can also run:

```bash
pipx runpip ytmine install -U yt-dlp   # installed with pipx
pip install -U yt-dlp                  # installed with pip
```

## Usage

Start the app:

```bash
ytmine
# or
python -m ytmine
```

Your browser opens at `http://127.0.0.1:8787`. If the port is busy, ytmine picks the next free one, or you can choose one with `--port 9000`.

### Start it without a terminal

You only need the terminal once. Run this to add a ytmine icon:

```bash
ytmine --create-shortcut
```

On Windows the icon goes on the desktop and in the Start menu, on macOS into Applications (in your home folder), and on Linux into the app menu. Click it to start ytmine. It runs in the background with no window and opens its page. Clicking it again while ytmine runs only opens the page.

To have ytmine start by itself whenever you log in, so the browser extension always works, run:

```bash
ytmine --autostart on
```

It then opens no browser tab at login. Open the page with the icon, or with open ytmine in the extension's menu.

If you use the browser extension, you can let the extension start ytmine for you instead:

```bash
ytmine --browser-start on
```

Then restart the browser. From now on the extension starts ytmine in the background when the browser starts, and again whenever it finds ytmine not running. It also connects by itself, so you never need the pairing token. This works in Chrome, Edge, Chromium and Brave, and should work in Firefox (not tested yet). It registers a small helper with each browser: a registry entry under your user on Windows, or a file in the browser's profile folder on macOS and Linux.

To stop ytmine, press Quit ytmine at the top of its page, or run `ytmine --stop`. `ytmine --remove-shortcut`, `ytmine --autostart off` and `ytmine --browser-start off` undo the commands above. A ytmine running in the background writes its messages to `ytmine.log` in your cache directory (see Where your data lives).

1. Paste a YouTube URL and press Load. The video needs to be spoken in one of your languages and have subtitles in it. Manual subtitles are preferred, and auto-captions are the fallback. YouTube's machine-translated captions on videos in other languages are not used. The status line under the video tells you which kind was used.
2. Play the video. Press `M` when you hear a sentence you want.
3. To blank out a word, click it in the transcript before pressing `M`. Click it again to undo.
4. When you are done, press Send to Anki, or press Download file and open the file with Anki.

Audio downloads in the background after you load a video. The first mine may wait a few seconds for it.

### Hotkeys

| Key | Action |
| --- | --- |
| M | Mine the current line. If the line changed in the last 1.5 seconds, mine the previous line instead, since you are usually a beat late. A line you clicked is always mined as is. |
| R | Replay the line you just mined (within 8 seconds), otherwise the current line. |
| Space | Play or pause. |
| Left / Right | Jump to the previous or next line. |
| Shift+Left / Shift+Right | Add the previous or next line to the card, for sentences split over several lines (up to 6 lines or 30 seconds). Shift+click a line does the same. |
| Esc | Clear the line selection and the blanked word. |
| F | Go fullscreen, or leave it. |

Click a line to seek to it. Click a word to set it as the blank. If you scroll the transcript yourself, auto-scroll pauses until you press Resume auto-scroll. The Pinyin checkbox shows pinyin above the characters.

A thin blue bar on the left of a line shows which line `M` would mine right now. A green check marks lines you have already mined.

Some channels upload subtitles with no punctuation, cut every few seconds. ytmine notices this and joins the pieces back into sentences, using words a Chinese clause rarely ends on (一个, 的, 和) and words that usually start one (但是, 所以). The status line tells you when it did this. If a card still cuts a sentence in half, add lines with Shift+Left or Shift+Right before pressing M.

### Captions on the video

ytmine also draws the current line over the video. The small buttons at the top right of the video turn the captions on and off (CC), show pinyin (拼), show the English line (EN), colour words by status (●), and go fullscreen (⛶). They are faint until you point at them, and ytmine remembers your choices.

- Rest the mouse on a word for a moment and the video pauses. A popup shows the word's pinyin and definitions, and for idioms and sayings what kind they are. Move the mouse away and playback resumes. If you had paused the video yourself, it stays paused.
- Idioms, sayings and set phrases are underlined with a dotted line. When a word is part of one, the popup lists the longest match first and the shorter words below it.
- Click a word to mine the line with that word as the target. That makes the sentence card and the vocab card. If the word is part of a highlighted expression, the longest match is used, and the popup has a Mine button for each shorter one. Click the caption outside a word, or the + button, to mine the line with no target. Shift+click adds the next line to the card. A short message confirms each card, and the word is marked as mined.
- The popup's Known button marks a word you already know. With ● switched on, new words are underlined in blue, mined words turn green and known words fade.
- The pencil at the end of a line lets you correct the caption. Press Enter to save. Auto-captions get words wrong (一席崩塌 can come out as 一夕, for example). The corrected text is used for the transcript, the dictionary and the card, and ytmine remembers it the next time you load that video.
- `F` or the ⛶ button goes fullscreen with the captions, popup and messages still showing. The YouTube player's own fullscreen button is hidden, because it would show only the video and leave the captions behind.

The M key and the other hotkeys work the same as before.

### Cards and decks

Each mined line becomes a sentence note. If you clicked a word first, it also becomes a vocab note for that word.

Sentence notes have two cards:

- Listening: the audio and the sentence with your chosen word blanked. The back shows the full sentence, the word, pinyin, English, the definition and a link to the video at that moment.
- Reading: the sentence with the word highlighted and no audio. The audio plays on the back.

Vocab notes (one per word, not one per sentence) have a recognition card, which shows the word and answers with pinyin, definition and your example sentence with its audio, and an optional production card, which shows the definition and the sentence with the word blanked. If you mine the same word again from another video, ytmine keeps the first note and adds the new sentence to it as an extra example.

Cloze is the only card type switched on by default. Each sentence becomes an Anki cloze card: the whole sentence on the front with the word as `{{c1::word::hint}}`, where the hint is up to three English words so the blank has one right answer. You say the word, then turn the card over for the audio, pinyin, the meaning, and a Nuance line that warns about other readings (多音字) and register (vulgar, slang, literary and so on, from CC-CEDICT's labels). The two caption lines before the sentence and the one after it are shown around the blank for context. Under Layout you can choose one card per sentence, or one card per word that holds up to six of its sentences (you can change the number), all blanked as the same `c1` so no sentence gives the answer away. Cards without a chosen word make no cloze note.

Open Settings (the ⋯ menu, or "Card settings" above the card list) to switch card types on or off. Listening, Reading and the two vocab cards are off by default. You can also put sentences into subdecks by channel or by video. "Not sure? Help me choose" suggests settings from a few questions, or from a description of the card you want if you have set up an AI provider. Nothing changes until you press "Use these settings". Choices are saved in `config.json`.

### Screenshots

Under Settings > Screenshots, ytmine can add a still frame from the video to each new card. It downloads a small video-only copy (360p at most; a 21-minute talking-head video came to 8 MB) next to the audio, and takes the frame a second into the line. By default the bottom fifth of the picture is cut off, so subtitles burned into the video do not show the answer on a cloze card. Pictures are WebP (JPEG if your ffmpeg has no WebP encoder), 640 pixels wide. Cards mined while the video is still downloading get their picture when it arrives.

### Captions with Whisper

Some videos have no captions at all. ytmine can make its own with Whisper, a free speech recognizer that runs on your computer. Whisper is not part of the normal install, so ytmine stays small for people who don't need it, but it is worth adding if you often find videos without captions.

To add it, open Settings > Languages and click Install Whisper, then quit and start ytmine again. On Windows with an NVIDIA graphics card, the button also installs the two NVIDIA libraries Whisper needs to use the card. To install it by hand instead:

```bash
pipx inject ytmine faster-whisper "av<17"   # installed with pipx
pip install "faster-whisper>=1.1" "av<17"   # installed with pip, or pip install ".[whisper]" in a clone
```

When you load a video without captions, the transcript fills in while you watch, and the status line shows how far Whisper has got. The first time, ytmine downloads the speech model from Hugging Face (about 0.5 GB for the small model, 1.6 GB for the best one); after that nothing leaves your computer. With an NVIDIA card it uses the best model, and an 11-minute video was fully transcribed 26 seconds after clicking Load, with the first lines after 15. Without one it uses the small model on the processor, which takes roughly 3 to 4 seconds per minute of video on a recent laptop. The lines are saved, so loading the video again is instant.

Whisper usually does better than YouTube's auto-captions. Tick "Also use Whisper instead of YouTube's auto-captions" in the same settings to use it for those videos too. Subtitles written by the uploader are always kept as they are. Whisper still mishears words, especially over loud music, and you can fix a line with the pencil as usual.

### Meanings that fit the sentence (optional AI)

A dictionary lists every meaning of a word in a fixed order, so a card would otherwise lead with the first one. Under Settings > Meanings you can connect an AI that picks the meaning used in your sentence, the reading used there, and the hint for the cloze blank. It is off until you set it up.

- Cloud providers: OpenAI, Anthropic (Claude), Google Gemini, OpenRouter, DeepSeek, Qwen, or any other OpenAI-compatible address. You paste your own API key, which is stored in `config.json` on your computer and never shown again. A small model costs well under a dollar per 1,000 cards.
- On your own computer: Ollama or LM Studio. Nothing leaves your machine. Suggested sizes: `qwen3:4b` with 8 GB of memory, `qwen3:8b` with 16 GB or a graphics card with 8 GB, `qwen3:14b` with 12 GB of graphics memory.

Only the sentence, the word and its dictionary entries are sent, and only to the provider you chose. The AI may only pick a reading the dictionary lists. When it is unreachable the card keeps the dictionary's meanings and shows a Retry button. Answers are cached, so exporting again never asks twice. The model names in the form are suggestions; providers rename models often.

### Your own dictionaries

Under Settings > Dictionaries you can import dictionaries in Yomitan's format (a `.zip` with `index.json` and `term_bank_N.json` files), such as the Chinese builds Yomitan users share. Words found in them are listed before CC-CEDICT's, in the hover popup and on cards. With several dictionaries for one language, the Up and Down buttons set their order, and the first one switched on decides what goes on cards. Dictionaries are grouped by language, and a dictionary only applies to its own language. ytmine does not ship any of these; check the licence of what you import. For Japanese, see Languages above.

### Hints while you mine

The card list shows a few hints from the sentence-mining method: how many sentences you have for each word (three to five, each showing a different use, is a good target), a flag on sentences over 30 characters, and, once you have marked at least 20 words as known, how many other new words a sentence has (ideally none besides the target). Before you export more than 40 cards at once, ytmine asks first, because a big batch turns into a pile of reviews.

Decks are laid out as `<deck name>::Sentences` and `<deck name>::Vocab`, with `<deck name>::Sentences::<channel>` if you split by channel. Notes are tagged `ytmine`, `ytmine::video::<id>` and `ytmine::channel::<name>`, and idioms and sayings also get `ytmine::kind::chengyu` or `ytmine::kind::suyu`, so you can filter by them in Anki's browser. The card styling follows Anki's night mode.

### Sending cards to Anki

Download file gives you an .apkg file to import. The deck and note type IDs are fixed, so importing a newer export updates the same deck and notes instead of making copies.

An export holds only the cards Anki does not have yet: cards you have never exported, and cards you edited in ytmine after exporting them. The card list shows the same cards. Tick "also cards Anki already has" to see and export all of them. A card counts as exported once its .apkg is downloaded, even if you never import the file, so import each download you make. A vocab note always lists every sentence you mined for that word, even when only one of them is new.

Send to Anki makes the same file and asks Anki to import it through the [AnkiConnect](https://ankiweb.net/shared/info/2055492159) add-on (code 2055492159). Anki must be running. Both routes use the same note types and the same note IDs, so you can use either one, or both, without getting duplicates. Anki reads the file from your disk, so if Anki runs in a sandbox that cannot see it (Flatpak or Snap), Send to Anki reports an error. Use Download file in that case.

#### Into a note type you already have

Under Settings > Anki you can tick "Send into my own note type". Press "Load my note types from Anki", pick a note type and a deck, and say what goes in each field using markers such as `{cloze}`, `{sentence}`, `{word}`, `{reading}`, `{definition}`, `{hint}`, `{nuance}`, `{english}`, `{audio}`, `{screenshot}`, `{context_before}` and `{context_after}` (the dialog lists them all, and guesses a first mapping from the field names). Send to Anki then adds notes to that note type with AnkiConnect instead of importing ytmine's file, and sending an edited card again updates its note. Download file still uses ytmine's own note types.

Each note in an `.apkg` carries the time the card was mined or last edited in ytmine. When you import a newer export, Anki only replaces notes you have not changed in Anki since then, so your edits in Anki are kept. A vocab note counts as changed when you mine another example for it.

### If you used an earlier version

Cards mined before the vocab and subdeck update stay on the original "ytmine Mandarin sentence" note type and in the original deck, and they keep exporting that way. Nothing in your existing Anki collection is changed or moved. New mining goes to the new note types, in the `Sentences` and `Vocab` subdecks.

The first export after updating to a version that skips already exported cards includes every card, because older versions did not record what was exported. Importing it is safe and adds no duplicates (with the exception below). After that, exports hold only new and edited cards.

If you used Send to Anki before, those notes were added one by one with random IDs. Sending those cards again now imports them with a stable ID, which Anki does not match to the old copies, so you would get a second copy. Delete the old copies in Anki first if you want a single one.

### Where your data lives

| What | Where |
| --- | --- |
| Mined history and cards | `mined_history.json` in your user data directory |
| Audio clips, screenshots, exported decks | `media/` and `exports/` in the same directory |
| Imported dictionaries | `dictionaries/` in the same directory |
| Downloaded audio, video for screenshots, subtitles, the CC-CEDICT dictionary, the Japanese word data, cached AI answers and `ytmine.log` | your user cache directory (ytmine removes downloads for videos you have not opened in 14 days, and keeps the total under 1 GB; `ytmine --clear-cache` removes all downloads but keeps the dictionaries) |
| Caption corrections, words marked as known | `caption_fixes.json` and `known_words.json` in your user data directory |
| Optional settings, extension pairing token | `config.json`, `pairing_token` and, while ytmine runs, `server.json` in your user config directory |

The exact directories are chosen by [platformdirs](https://pypi.org/project/platformdirs/). ytmine prints the data directory when it starts. You can override the locations with the `YTMINE_DATA_DIR`, `YTMINE_CACHE_DIR` and `YTMINE_CONFIG_DIR` environment variables.

`config.json` accepts these keys, all optional:

```json
{
  "padding": 0.3,
  "deck_name": "ytmine Mandarin",
  "ankiconnect_url": "http://127.0.0.1:8765",
  "deck_split": "none",
  "card_types": {
    "listening": true,
    "reading": true,
    "vocab_recognition": true,
    "vocab_production": false,
    "cloze": false
  },
  "cloze_layout": "single",
  "cloze_max_sentences": 6,
  "screenshots": false,
  "screenshot_crop": true
}
```

The Settings dialog also writes `languages` (`["zh"]`, `["ja"]` or both), `deck_names` (a deck name for Japanese, such as `{"ja": "ytmine Japanese"}`; `deck_name` stays the Mandarin one), `ai` (provider, address, model and API key), `custom_send` and `custom_sends` (your own note type and field mapping, for Chinese and for the other languages) and `dictionaries` here.

`padding` is the number of seconds of audio added before and after each line. `ankiconnect_url` must point at localhost. `deck_split` is `none`, `channel` or `video`. The Settings dialog writes `card_types`, `deck_split` and the cloze and screenshot options here. `cloze_layout` is `single` or `multi`.

## Browser extension: mine on youtube.com

The extension puts the same captions, hover dictionary and click-to-mine on youtube.com itself, including in YouTube's own fullscreen. It is only the display. The ytmine program on your computer still gets the subtitles, looks words up, cuts the audio and builds the cards, so ytmine has to be running while you watch. On videos that are not in Chinese the extension stays out of the way and shows nothing.

It is not on any extension store. You load it from the `extension` folder of this repository.

### Install in Chrome (and Edge, Brave and other Chromium browsers)

1. Download or clone this repository. You need the `extension` folder.
2. Open `chrome://extensions`, switch on Developer mode, press Load unpacked and choose the `extension` folder.
3. Start ytmine. Its page opens in your browser, and the extension connects to it by itself. The extension's options page (it opens when you install the extension) turns green and says "Connected". If ytmine was already running, press Open ytmine there, or reload the ytmine page.
4. Open a YouTube video that has Chinese subtitles. The captions appear over the video after a few seconds.

If it does not connect by itself, pair it by hand: on the ytmine page, open Browser extension (under the card list) and press Copy pairing token. Then open the extension's options (right-click its icon, then Options), open Manual setup, paste the token and press Save and test. `ytmine --show-token` also prints the token.

### Install in Firefox

1. Open `about:debugging#/runtime/this-firefox` and press Load Temporary Add-on.
2. Choose `extension/manifest.json`.
3. Start ytmine or reload its page. It connects as above.

Firefox removes a temporary add-on when it closes, so you repeat step 1 each time. The Firefox version has not been tested yet.

### Using it

It works as the captions on the ytmine page do (see Captions on the video above): hover a word to pause and look it up, click a word to mine it, Shift+click to add the next line, click the pencil to fix a caption. The buttons at the top right of the video turn captions on and off, show pinyin and English, colour words by status, and show or hide YouTube's own captions. By default YouTube's captions are hidden while ytmine's are showing.

The hotkeys use letters YouTube does not use, so they do not fight its own shortcuts:

| Key | Action |
| --- | --- |
| Q | Mine the current line. |
| R | Replay the current line. |
| A / D | Previous or next line. |
| E | Add the next line to the card. |

You can change them in the options page. They do nothing while you are typing in a text box. Mining is mostly by click, so you may never need them.

The toolbar icon opens the list of cards not yet in Anki, with Edit and Delete, plus Send to Anki and Download file.

On a video that is not in one of your languages the extension shows nothing at all. It checks the video's language and caption tracks first, and YouTube's machine-translated captions on a video in another language do not count.

If ytmine is not running and you have not turned on `ytmine --browser-start`, the video shows "Start ytmine on your computer". If the extension is not connected yet, the video says so and has an Open ytmine button. Once the ytmine page has opened, the video loads by itself.

### What the extension is allowed to do

- It runs on `https://www.youtube.com/`, plus a small helper on pages at `127.0.0.1` and `localhost` that does nothing unless the page is ytmine's own. It can talk only to `127.0.0.1` and `localhost`. It asks for two permissions: `storage` for its settings, and `nativeMessaging` so it can start ytmine. Native messaging reaches only the helper that `ytmine --browser-start on` registers, and does nothing until you run that command.
- The ytmine server still refuses every web page, youtube.com included. The extension does not call the server from the YouTube page. A background worker in the extension makes the requests, so they come from the extension and not from youtube.com, and they carry the pairing token.
- The token is a random value made the first time ytmine runs and saved in your config directory (`pairing_token`, next to `config.json`). Anyone who has it and runs an extension on your computer can use ytmine, so treat it like a password. Delete the file and restart ytmine to get a new one. The extension picks up the new token the next time the ytmine page opens.
- The extension gets the token from ytmine's own page. The server gives it only to that page, which could already use ytmine without it, and refuses every other website and extension.
- The extension sends the token only to the server address in its options, and refuses an address that is not on your computer.
- Cards, history and audio stay on your computer, as before. The extension makes no other network requests.

## FAQ

Which videos work?
Any public video spoken in Mandarin or Japanese (as far as you switched them on) that has manual subtitles or auto-captions in that language. Videos in other languages are refused even when YouTube offers machine-translated captions for them, because those are a translation and not what is said. Age-restricted, private and members-only videos will not load. Subtitles that are part of the picture (burned in) cannot be read. A video with no caption track works if you add Whisper (see Captions with Whisper).

The video says "This video is unavailable".
The owner has blocked it from playing outside YouTube. ytmine switches to the audio it downloaded, so the transcript, hotkeys and mining still work; you just don't see the picture.

Why does a card's audio start or end a little off?
Subtitle timing is only as good as the uploader made it. Auto-captions are looser than manual ones. A caption often ends at a pause before the sentence is finished, so ytmine lets each clip run up to 1.2 seconds past the caption into the quiet gap, stopping just before the next caption starts. Raise `padding` in `config.json` if clips still cut off too early. Cards you mined before this change keep their old clips; delete and mine them again to recut them.

The Chinese came from auto-captions and has mistakes. What now?
Auto-caption text is machine generated, and it does get words wrong: it can turn 一席崩塌 into 一夕, for example. Dictionary lookups and idiom detection work on the text as captioned, so a wrong word gives a wrong lookup. Click the pencil on the video caption to correct a line before you mine it. To fix a card you already mined, use the Edit button in the card panel.

Do I need to click on the page for the hotkeys to work?
Hotkeys work whenever the page has focus. If you click inside the video, ytmine takes focus back so the keys keep working. Typing in a text field disables the hotkeys while you type.

Can I mine a sentence again?
Delete its card in the panel. That also removes it from the history.

It says ffmpeg was not found.
Install it with the commands in the Install section and restart your terminal. ytmine checks for it at startup and shows the instructions for your system.

A video will not load and the message mentions yt-dlp.
Update yt-dlp (see Updating above). If that does not help, YouTube may be rate limiting you. Wait a few minutes and try again.

Does it work for other languages?
Mandarin and Japanese only. Word segmentation, readings and cloze live in `src/ytmine/lang/`, behind a small interface, so adding a language is a contained change. See CONTRIBUTING.md.

What does it send over the network?
Three things, plus one you can add. yt-dlp talks to YouTube to fetch subtitles and audio (and a small video copy if you turn screenshots on), and your browser loads the YouTube player (from youtube-nocookie.com) to play the video. When you switch a language on, ytmine also downloads its data into your cache directory: for Mandarin the CC-CEDICT dictionary (about 4 MB) from mdbg.net, which is re-checked about every three months, and for Japanese the Sudachi word data (about 41 MB) from PyPI. The Japanese dictionaries you tick in the setup (JMdict and KANJIDIC by default, from GitHub) are downloaded once and kept. If a download fails, ytmine works without that data and tries again later. The optional Send to Anki button talks to AnkiConnect on localhost. If you add Whisper, it downloads its speech model from Hugging Face once. If you set up an AI provider under Settings > Meanings, each mined sentence and its word go to that provider; with Ollama or LM Studio that stays on your computer. There is no analytics, telemetry or update check. The server only listens on 127.0.0.1 and rejects requests from other websites. The one exception is the browser extension you pair with it (see above), which has to present the pairing token.

## Personal study use only

ytmine is a tool for your own language study. It does not host, store for others or redistribute any video, audio or subtitle content. Audio clips and subtitles are saved on your computer for your personal use, and the repository contains no YouTube content. Your cards and exported decks contain material from videos you chose, so keep them private and do not share or publish them.

You are responsible for following YouTube's Terms of Service and the copyright rules that apply where you live. ytmine is not affiliated with or endorsed by YouTube, Google or Anki.

## Development

```bash
git clone https://github.com/Soarcross/ytmine.git
cd ytmine
pip install -e ".[dev]"
pytest
ruff check .
ruff format --check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the project layout and how to add a language.

## License

MIT. See [LICENSE](LICENSE).

Dictionary data comes from [CC-CEDICT](https://cc-cedict.org/) (distributed by MDBG), which is licensed under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). ytmine downloads it at run time and does not include it in this repository.

The Japanese word data is [SudachiDict](https://github.com/WorksApplications/SudachiDict) by Works Applications, used through [SudachiPy](https://github.com/WorksApplications/SudachiPy), both under the Apache License 2.0. The recommended Japanese dictionaries are [JMdict and KANJIDIC](https://www.edrdg.org/), the property of the Electronic Dictionary Research and Development Group and used under its [licence](https://www.edrdg.org/edrdg/licence.html), in the Yomitan builds from [yomidevs/jmdict-yomitan](https://github.com/yomidevs/jmdict-yomitan). JMnedict is from the same group. Jitendex, JPDB and BCCWJ come from their own publishers under their own terms. ytmine downloads them at run time on your request and does not include any of them in this repository.
