"""The Flask app: a small JSON API plus the static frontend.

ytmine is a single-user local tool, so the server keeps one "current video" in
memory. Mined cards are saved to disk through `History`.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import platformdirs
from flask import Flask, Response, abort, jsonify, request, send_file, send_from_directory

from ytmine import ai, ankiconnect, cache, catalog, clips, customsend, export, updater
from ytmine import whisper as whisper_mod
from ytmine.config import (
    CLOZE_LAYOUTS,
    DECK_SPLITS,
    DEFAULT_CARD_TYPES,
    LANGUAGE_CODES,
    MAX_CLOZE_SENTENCES,
    WHISPER_MODELS,
    Settings,
)
from ytmine.deps import ffmpeg_install_help, find_ffmpeg
from ytmine.fetch import (
    SPOKEN,
    WHISPER_HINT,
    FetchError,
    VideoData,
    download_audio,
    download_video,
    fetch_video,
    probe_video,
    watch_url,
)
from ytmine.history import History, card_key
from ytmine.lang import LANGUAGES, Language, get_language
from ytmine.lang.userdict import DictionaryImportError, UserDictionaries, import_yomitan
from ytmine.pairing import TOKEN_HEADER, is_extension_origin, load_or_create_token, token_matches
from ytmine.store import CaptionFixes, KnownWords, line_key
from ytmine.subtitles import (
    Cue,
    Line,
    align_translation,
    clean_cues,
    is_unpunctuated,
    join_span,
    parse_vtt,
)

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
AUDIO_WAIT_SECONDS = 120
MAX_KEPT_VIDEOS = 4  # loaded videos the server keeps, so several tabs can work at once
VIDEO_WAIT_SECONDS = 900  # a screenshot waits this long for the video stream at most
DICTIONARY_WAIT_SECONDS = 30  # how long /api/load waits for a first-run dictionary download
MAX_SPAN_LINES = 6  # a card can cover at most this many transcript lines
MAX_SPAN_SECONDS = 30.0
CONTEXT_BEFORE = 2  # caption lines kept before a mined line, for context on cloze cards
CONTEXT_AFTER = 1
CONTEXT_SECONDS = 15.0  # and only lines this close to it
KNOWN_WORDS_FOR_HINT = 20  # below this many known words, counting "new" words means nothing


@dataclass
class Services:
    """The things that touch the outside world, swappable in tests."""

    fetch_video: Callable[..., VideoData] = fetch_video
    probe_video: Callable[..., str | None] = probe_video
    download_audio: Callable[[str, Path], Path] = download_audio
    cut_clip: Callable[..., None] = clips.cut_clip
    download_video: Callable[[str, Path], Path] = download_video
    grab_frame: Callable[..., Path] = clips.grab_frame
    ask_ai: Callable[[ai.Provider, str], str] = ai.complete
    find_ffmpeg: Callable[[], str | None] = find_ffmpeg
    whisper: whisper_mod.Whisper = whisper_mod.default


@dataclass
class CurrentVideo:
    data: VideoData
    lines: list[Line]
    audio_ready: threading.Event = field(default_factory=threading.Event)
    audio_path: Path | None = None
    audio_error: str | None = None
    audio_error_code: str | None = None
    originals: dict[int, str] = field(default_factory=dict)  # line index -> caption as downloaded
    # The small video-only stream for screenshots, fetched only when screenshots are on.
    video_ready: threading.Event = field(default_factory=threading.Event)
    video_started: bool = False
    video_path: Path | None = None
    video_error: str | None = None
    # Speech recognition running for a video without captions; `lines` is its list.
    transcript: whisper_mod.Job | None = None


def create_app(settings: Settings | None = None, services: Services | None = None) -> Flask:
    settings = settings or Settings.load()
    settings.ensure_dirs()
    services = services or Services()
    modules: dict[str, Language] = {}
    activated: set[str] = set()
    modules_lock = threading.Lock()
    dict_lock = threading.RLock()  # guards every change to the imported-dictionary list

    def module(code: str) -> Language:
        """The language module for `code`, with its imported dictionaries attached. This does
        not start any download: cards of a language that is switched off still need it."""
        with modules_lock:
            if code not in modules:
                lang = get_language(code)
                lang.user_dictionaries = UserDictionaries(
                    settings.dictionaries_dir, settings.dictionaries, code
                )
                modules[code] = lang
            return modules[code]

    def activate(code: str) -> Language:
        """Switch a language on: load its module and start its own data downloading."""
        lang = module(code)
        with modules_lock:
            first = code not in activated
            activated.add(code)
        if first:
            lang.setup(settings.cache_dir)  # starts loading in the background
        return lang

    for code in settings.languages:
        activate(code)
    history = History(settings.history_path)
    fixes = CaptionFixes(settings.fixes_path)
    known = KnownWords(settings.known_path)
    sense_cache = ai.SenseCache(settings.cache_dir / "ai_senses.json")
    session_id = uuid.uuid4().hex[:12]
    current: dict[str, CurrentVideo | None] = {"video": None}  # the most recently loaded
    kept: dict[str, CurrentVideo] = {}  # the last few loaded, oldest use first (for several tabs)
    kept_lock = threading.Lock()

    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024  # dictionary uploads
    pairing_token = load_or_create_token(settings.token_file)
    app.config["PAIRING_TOKEN"] = pairing_token

    # -- protect the local server -----------------------------------------

    @app.before_request
    def only_local_pages():
        """Reject requests from other websites (DNS rebinding and cross-site POSTs)."""
        if urlsplit("//" + request.host).hostname not in ("localhost", "127.0.0.1", "::1"):
            abort(403)
        given = request.headers.get(TOKEN_HEADER)
        has_token = token_matches(given, pairing_token)
        if given is not None and not has_token:
            abort(403)  # a token that is present must be right, whatever else the request says
        origin = request.headers.get("Origin")
        if not origin:
            # Browsers leave Origin off GET requests that are same-origin, plain navigations and
            # no-cors loads (<img>, <script>), and Chrome leaves it off an extension's GETs too.
            # The Sec-Fetch headers tell these apart. A request that is clearly from some other
            # context needs the token; curl-style clients (no Sec-Fetch headers), navigations and
            # our own page do not.
            site = request.headers.get("Sec-Fetch-Site")
            mode = request.headers.get("Sec-Fetch-Mode")
            outside = (site in ("cross-site", "same-site") and mode != "navigate") or (
                site == "none" and mode == "cors"
            )
            if outside and not has_token:
                abort(403)
            return None
        if urlsplit(origin).netloc == request.host:
            return None  # our own page
        # A browser extension is the one other caller. It must be paired: Origin
        # chrome-extension:// or moz-extension:// plus the token. A web page never qualifies,
        # whatever it sends, and neither does an extension without the token.
        if is_extension_origin(origin):
            if request.method == "OPTIONS":
                # The browser's preflight cannot carry the token. It gets only CORS headers,
                # no data, and the real request that follows is checked.
                request.environ["ytmine.cors_origin"] = origin
                return Response(status=204)
            if has_token:
                request.environ["ytmine.cors_origin"] = origin
                return None
        abort(403)

    @app.after_request
    def allow_paired_extension(response):
        origin = request.environ.get("ytmine.cors_origin")
        if origin:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Headers"] = f"Content-Type, {TOKEN_HEADER}"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE"
            response.headers["Vary"] = "Origin"
        return response

    @app.errorhandler(403)
    def forbidden(_):
        return jsonify(
            error="Forbidden: ytmine only answers requests from its own page "
            "and from the paired browser extension."
        ), 403

    # -- helpers -----------------------------------------------------------

    def error(message: str, status: int = 400, hint: str | None = None, code: str | None = None):
        return jsonify(error=message, hint=hint, code=code), status

    def pick_video(wanted):
        """(video, None) for the video a request means, or (None, 412 response).

        The server keeps the last MAX_KEPT_VIDEOS loaded videos. A client that names its video
        gets that one; one that names none gets the most recently loaded (or None).
        """
        if not wanted:
            return current["video"], None
        wanted = str(wanted)
        with kept_lock:
            video = kept.get(wanted)
            if video is not None:
                kept[wanted] = kept.pop(wanted)  # most recently used
        if video is None:
            return None, error(
                "ytmine no longer has this video loaded (it keeps the last few). Reload this page.",
                412,
            )
        return video, None

    def whisper_on() -> bool:
        return bool(settings.whisper["enabled"]) and services.whisper.available()

    def whisper_args() -> dict:
        """Extra arguments for fetch and probe. Passed only when speech recognition is on, so
        a fetch function that does not know about it is called exactly as before."""
        if not whisper_on():
            return {}
        if settings.whisper.get("replace_auto"):
            return {"whisper": True, "replace_auto": True}
        return {"whisper": True}

    def fetch_failure(exc: FetchError):
        """The error response for a failed fetch. A video without captions gets a pointer to
        Whisper when it is not in use."""
        hint = exc.hint
        if exc.captionless and not whisper_on():
            hint = f"{hint or ''} {WHISPER_HINT}".strip()
        return error(exc.message, exc.status, hint, exc.code)

    def card_code(card: dict) -> str:
        return card.get("lang", "zh")

    def card_lang(card: dict) -> Language:
        return module(card.get("lang", "zh"))

    def default_code() -> str:
        """The language a request means when it does not say: the loaded video's, else the
        first one the user mines."""
        video = current["video"]
        if video is not None:
            return video.data.lang
        return settings.languages[0] if settings.languages else "zh"

    def lang_from(code: str | None):
        """(language module, None) for a request's `lang` value, or (None, error response)."""
        code = code or default_code()
        if code not in LANGUAGE_CODES:
            return None, error(f"Unknown language '{code}'.")
        return module(code), None

    def word_key(card: dict) -> str:
        """The headword a card mined (simplified and traditional share it), or ""."""
        entries = card.get("target_entries") or []
        word = entries[0]["headword"] if entries else card.get("target") or ""
        return card_key(word, card.get("lang", "zh"))

    def count_characters(text: str, code: str) -> int:
        """How long a sentence is for the long-sentence hint (kana count for Japanese)."""
        if code == "ja":
            return sum(1 for ch in text if "一" <= ch <= "鿿" or "ぁ" <= ch <= "ヿ")
        return sum(1 for ch in text if "一" <= ch <= "鿿")

    def card_hints(cards: list[dict]):
        """Hints from the sentence-mining method, for the card list: how many sentences each
        word has, how long a sentence is, and how many other words in it are new (i+1)."""
        per_word: dict[str, int] = {}
        for card in history.cards():
            if card.get("target"):
                key = word_key(card)
                per_word[key] = per_word.get(key, 0) + 1
        familiar: dict[str, set[str]] = {}
        enough: dict[str, bool] = {}

        def known_for(code: str) -> set[str]:
            if code not in familiar:
                familiar[code] = set(known.all(code)) | set(vocab_view(code)["mined"])
                enough[code] = len(known.all(code)) >= KNOWN_WORDS_FOR_HINT
            return familiar[code]

        def hints(card: dict) -> dict:
            lang = card_lang(card)
            chars = count_characters(card["sentence"], lang.code)
            new = None
            seen = known_for(lang.code)
            if enough[lang.code]:
                target = card.get("target") or ""
                new = sum(
                    1
                    for tok in lang.tokens(card["sentence"])
                    if tok[2]
                    and tok[0] != target
                    and tok[0] not in seen
                    and (len(tok) < 5 or tok[4] not in seen)
                )
            return {
                "characters": chars,
                "long": chars > lang.long_sentence,
                "word_sentences": per_word.get(word_key(card), 0) if card.get("target") else 0,
                "new_words": new,
            }

        return hints

    def card_view(card: dict, hints=None) -> dict:
        parts = card_lang(card).cloze(
            card["sentence"], card.get("target") or "", card.get("target_start")
        )
        return {
            **card,
            "lang": card.get("lang", "zh"),
            "hints": hints(card) if hints else None,
            "audio_url": f"/api/cards/{card['id']}/audio" if card.get("audio_file") else None,
            "image_url": f"/api/cards/{card['id']}/image" if card.get("image_file") else None,
            "link": watch_url(card["video_id"], card["start"]),
            "parts": parts._asdict() if parts else None,
        }

    def top_kind(lang: Language, kinds) -> str:
        """The most idiom-like kind among `kinds` (the language's own order), else "word"."""
        kinds = set(kinds)
        for kind in lang.idiom_kinds:
            if kind in kinds:
                return kind
        return "word"

    def target_info(lang: Language, sentence: str, target: str, start: int | None) -> dict:
        """What the dictionary says about a target word, saved on the card when it is mined.

        Saved so a deck can be exported later without the dictionary (it may be offline).
        """
        if not target:
            return {"target_entries": [], "target_kind": "", "target_base": None}
        base = lang.base_form(sentence, target, start)
        context = lang.word_context(sentence, target, start)
        entries = [e.to_dict() for e in lang.card_entries(lang.lookup(target, base, context))]
        return {
            "target_entries": entries,
            "target_kind": top_kind(lang, (e["kind"] for e in entries)) if entries else "",
            "target_base": base,
        }

    def line_view(
        line: Line,
        index: int,
        lang: Language,
        covered: list[tuple[float, float]] = (),
        video: CurrentVideo | None = None,
    ) -> dict:
        video = video or current["video"]
        return {
            "edited": video is not None and index in video.originals,
            "index": index,
            "start": round(line.start, 3),
            "end": round(line.end, 3),
            "text": line.text,
            "english": line.english,
            "tokens": lang.tokens(line.text),
            "expressions": [
                {
                    "start": s.start,
                    "end": s.end,
                    "text": s.text,
                    "kind": top_kind(lang, (e.kind for e in s.entries)),
                }
                for s in lang.expressions(line.text)
            ],
            "mined": history.has_sentence(line.text, lang.code)
            or any(start - 0.01 <= line.start and line.end <= end + 0.01 for start, end in covered),
        }

    def fetch_audio_in_background(video: CurrentVideo) -> None:
        try:
            video.audio_path = services.download_audio(video.data.video_id, settings.cache_dir)
        except FetchError as exc:
            video.audio_error = f"{exc.message} {exc.hint or ''}".strip()
            video.audio_error_code = exc.code
        except Exception as exc:  # noqa: BLE001 - report anything to the user instead of dying
            log.exception("audio download failed")
            video.audio_error = f"Audio download failed: {exc}"
        finally:
            video.audio_ready.set()
        job = video.transcript
        if job is None:
            return
        if video.audio_path is None:
            job.fail(video.audio_error or "No audio to transcribe.", video.audio_error_code)
            return
        services.whisper.start(
            job,
            video.audio_path,
            tuple(settings.languages),
            settings.whisper["model"],
            settings.whisper_models_dir,
            settings.cache_dir,
            language=video.data.lang if video.data.language_known else None,
        )

    def fetch_video_in_background(video: CurrentVideo) -> None:
        try:
            video.video_path = services.download_video(video.data.video_id, settings.cache_dir)
        except FetchError as exc:
            video.video_error = f"{exc.message} {exc.hint or ''}".strip()
        except Exception as exc:  # noqa: BLE001
            log.exception("video download failed")
            video.video_error = f"Video download failed: {exc}"
        finally:
            video.video_ready.set()

    def start_video_download(video: CurrentVideo) -> None:
        if not video.video_started:
            video.video_started = True
            threading.Thread(target=fetch_video_in_background, args=(video,), daemon=True).start()

    def screenshot_later(video: CurrentVideo, card_id: str, at: float, ffmpeg: str) -> None:
        """Add a screenshot to a card once the video stream is here. Runs in a thread, so
        mining never waits for the video download."""
        if not video.video_ready.wait(VIDEO_WAIT_SECONDS) or video.video_path is None:
            return
        try:
            out = services.grab_frame(
                ffmpeg,
                video.video_path,
                settings.media_dir / f"ytmine_{card_id}.webp",
                at,
                crop=settings.screenshot_crop,
            )
        except clips.ClipError as exc:
            log.warning("screenshot for %s failed: %s", card_id, exc)
            return
        if history.get(card_id) is None:  # deleted meanwhile
            out.unlink(missing_ok=True)
            return
        history.update(card_id, {"image_file": out.name})

    def ai_provider() -> ai.Provider | None:
        return ai.Provider.from_settings(settings.ai)

    def check_sense(card_id: str) -> dict | None:
        """Ask the AI which sense the card's target word has, and save the answer on the card."""
        provider, card = ai_provider(), history.get(card_id)
        if provider is None or card is None or not card.get("target"):
            return card
        try:
            sense = ai.pick_sense(
                provider,
                card["sentence"],
                card["target"],
                card.get("target_start"),
                card.get("target_entries") or [],
                cache=sense_cache,
                send=services.ask_ai,
                lang=card.get("lang", "zh"),
            )
        except ai.AIError as exc:
            log.warning("AI sense for %s failed: %s", card_id, exc)
            return history.update(card_id, {"sense_state": "error", "sense_error": str(exc)})
        if history.get(card_id) is None:
            return None
        return history.update(
            card_id, {"target_sense": sense, "sense_state": "done", "sense_error": None}
        )

    def check_sense_later(card_id: str) -> None:
        threading.Thread(target=check_sense, args=(card_id,), daemon=True).start()

    def cards_for(scope: str, lang: str | None = None) -> list[dict]:
        """`new`: cards not exported yet (or edited since). `all`: every card. `session`: this
        run's cards (older clients ask for it). `lang` keeps one language's cards."""
        if scope == "all":
            cards = history.cards()
        elif scope == "session":
            cards = history.cards(session_id)
        else:
            cards = history.unexported()
        if lang:
            cards = [c for c in cards if c.get("lang", "zh") == lang]
        return cards

    def bad_lang(lang):
        """An error response for a `lang` that is given but unknown, else None."""
        if lang is None or lang in LANGUAGES:
            return None
        return error(f"Unknown language: {lang}.")

    # -- pages and status --------------------------------------------------

    @app.get("/")
    def index():
        return send_from_directory(STATIC_DIR, "index.html")

    @app.get("/static/<path:name>")
    def static_files(name: str):
        return send_from_directory(STATIC_DIR, name)

    @app.get("/api/pairing")
    def pairing():
        """The pairing token, for ytmine's own page only.

        The extension's helper script on this page reads it here and saves it, so users never
        have to copy it by hand. Handing it to our own page gives nothing away: that page can
        already use the whole API without a token. Everything else is refused, including
        navigations, other sites, extensions and header-less clients (which can read the file).
        """
        same_page = request.headers.get("Sec-Fetch-Site") == "same-origin"
        if not same_page or request.headers.get("Sec-Fetch-Mode") == "navigate":
            abort(403)
        response = jsonify(token=pairing_token)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/update-ytdlp")
    def update_ytdlp():
        """Upgrade yt-dlp with pip. Installs software, so only ytmine's own page may ask."""
        same_page = request.headers.get("Sec-Fetch-Site") == "same-origin"
        if not same_page or request.headers.get("Sec-Fetch-Mode") == "navigate":
            abort(403)
        if updater.busy():
            return error("An update is already running.", 409)
        return jsonify(updater.update_ytdlp().as_dict())

    @app.post("/api/whisper/install")
    def install_whisper():
        """Install faster-whisper with pip. Installs software, so only ytmine's own page may ask."""
        same_page = request.headers.get("Sec-Fetch-Site") == "same-origin"
        if not same_page or request.headers.get("Sec-Fetch-Mode") == "navigate":
            abort(403)
        if updater.busy():
            return error("An install or update is already running.", 409)
        result = updater.install_whisper()
        return jsonify(ok=result.ok, message=result.message, restart=result.restart)

    @app.post("/api/shutdown")
    def shutdown():
        """Stop the server (`ytmine --stop`). Always needs the token, whoever asks."""
        if not token_matches(request.headers.get(TOKEN_HEADER), pairing_token):
            abort(403)
        stop = app.config.get("SHUTDOWN")
        if stop is None:
            return error("This server cannot be stopped from here.", 503)
        threading.Timer(0.2, stop).start()  # let this answer go out first
        return jsonify(ok=True)

    @app.get("/api/info")
    def info():
        ffmpeg = services.find_ffmpeg()
        statuses = {code: module(code).dictionary_status() for code in settings.languages}
        main = statuses.get(default_code()) or next(
            iter(statuses.values()), {"state": "none", "error": None}
        )
        return jsonify(
            ffmpeg=bool(ffmpeg),
            ffmpeg_help=None if ffmpeg else ffmpeg_install_help(),
            session_id=session_id,
            deck_name=settings.deck_name,
            dictionary=main,
            dictionaries=statuses,
            languages=list(settings.languages),
            setup_needed=not settings.languages,
        )

    @app.get("/api/lookup")
    def lookup():
        """Dictionary entries for a word or expression: reading, definitions, kind, other script."""
        query = request.args.get("q", "").strip()
        if not query or len(query) > 60:
            return error("Give a word or phrase in ?q=.")
        lang, problem = lang_from(request.args.get("lang"))
        if problem:
            return problem
        base = request.args.get("base", "").strip()[:60] or None
        # With the sentence and where the word sits in it, kana homophones are told apart.
        context = None
        sentence = request.args.get("sentence", "")
        start = request.args.get("start", type=int)
        if (
            sentence
            and len(sentence) <= 300
            and start is not None
            and start >= 0
            and sentence.startswith(query, start)
        ):
            context = lang.word_context(sentence, query, start)
        entries = lang.lookup(query, base, context)
        return jsonify(
            query=query,
            entries=[e.to_dict() for e in entries],
            characters=lang.characters(query),
            dictionary=lang.dictionary_status(),
        )

    # -- loading a video ---------------------------------------------------

    @app.post("/api/probe")
    def probe():
        """Whether a video is in a language the user mines, without downloading anything. The
        extension asks this first so it stays silent on the user's other videos.

        `chinese` keeps its old name for older extensions: it means "a language I mine"."""
        url = str((request.get_json(silent=True) or {}).get("url", "")).strip()
        if not url:
            return error("No video URL given.")
        if not settings.languages:
            return jsonify(chinese=False, language=None)
        try:
            code = services.probe_video(url, tuple(settings.languages), **whisper_args())
        except FetchError as exc:
            return error(exc.message, exc.status, exc.hint, exc.code)
        # "" means no captions and an unknown language: Whisper listens and decides.
        return jsonify(chinese=code is not None, language=code or None)

    def data_problem(lang: Language):
        """An error response if a language's word-splitting data is not there yet, else None."""
        status_of = getattr(lang, "data_status", None)
        if status_of is None:
            return None
        status = status_of()
        if status["state"] == "ready":
            return None
        name = SPOKEN[lang.code].name
        if status["state"] == "loading":
            total = status.get("total") or 0
            progress = (
                f" ({status.get('received', 0) / 1e6:.0f} of {total / 1e6:.0f} MB)" if total else ""
            )
            message = f"The {name} word data is still downloading{progress}. Try again in a moment."
        elif status["state"] == "unavailable":
            message = (
                f"The {name} word data could not be downloaded: {status.get('error')}. "
                "Try again in a moment."
            )
        else:
            message = f"The {name} word data has not been downloaded. Turn {name} on in Settings."
        return error(message, 503, code="loading_data")

    @app.post("/api/load")
    def load():
        url = str((request.get_json(silent=True) or {}).get("url", "")).strip()
        if not url:
            return error("Paste a YouTube URL first.")
        if not settings.languages:
            return error("Choose the language you are learning first.", 409, code="setup_needed")
        try:
            data = services.fetch_video(
                url, settings.cache_dir, tuple(settings.languages), **whisper_args()
            )
        except FetchError as exc:
            return fetch_failure(exc)

        job = None
        saved_transcript = None
        transcribing = False
        if data.needs_transcript:
            job = services.whisper.job(data.video_id)
            if job is None or job.state == "error":
                path = whisper_mod.cache_file(
                    settings.cache_dir,
                    data.video_id,
                    services.whisper.model_name(settings.whisper["model"]),
                )
                saved_transcript = whisper_mod.read_transcript(path)
            if saved_transcript is not None:
                job = None
                data.target_source = whisper_mod.SOURCE_SAVED
                if saved_transcript[1] in LANGUAGE_CODES:
                    data.lang = saved_transcript[1]
            else:
                saved_fixes = fixes.for_video(data.video_id)

                def fix_new_line(line: Line, index: int) -> None:
                    fixed = saved_fixes.get(line_key(line.start))
                    if fixed and fixed != line.text:
                        fix_job.originals[index] = line.text
                        line.text = fixed

                fix_job = job = job or services.whisper.job_for(data.video_id, fix_new_line)
                job.on_language = lambda code, d=data: setattr(d, "lang", code)
                if job.language in LANGUAGE_CODES:
                    data.lang = job.language
                elif data.language_known:
                    job.language = data.lang
        # The first run downloads the dictionary. Segmentation depends on it, so give it a moment.
        lang = module(data.lang)
        lang.wait_ready(DICTIONARY_WAIT_SECONDS)
        if (problem := data_problem(lang)) is not None:
            return problem
        unpunctuated = False
        if job is not None:
            lines = job.lines  # grows while the recognition runs
            transcribing = job.running
            data.target_source = whisper_mod.SOURCE
        elif saved_transcript is not None:
            lines = saved_transcript[0]
            for line in lines:
                line.text = lang.clean_caption(line.text) or line.text
        else:
            cues = [
                Cue(cue.start, cue.end, lang.clean_caption(cue.text))
                for cue in parse_vtt(data.target_vtt)
            ]
            unpunctuated = is_unpunctuated(clean_cues(cues, merge=False))
            lines = clean_cues(
                cues,
                continues_after=lang.continues_after,
                starts_sentence=lang.starts_sentence,
                comma=lang.comma,
                segment=lang.segment,
            )
            if not lines:
                return error(
                    f"The {SPOKEN[lang.code].name} subtitles were empty after cleaning.", 422
                )
            if data.en_vtt:
                align_translation(lines, clean_cues(parse_vtt(data.en_vtt), merge=False))

        # A multi-line card matches no single line's text, so also mark lines by time.
        covered = [
            (c["start"], c["end"]) for c in history.cards() if c.get("video_id") == data.video_id
        ]
        video = CurrentVideo(data=data, lines=lines, transcript=job)
        if job is not None:
            video.originals = job.originals
        else:
            # Re-apply corrections the user made to this video's captions earlier.
            saved = fixes.for_video(data.video_id)
            for i, line in enumerate(lines):
                fixed = saved.get(line_key(line.start))
                if fixed and fixed != line.text:
                    video.originals[i] = line.text
                    line.text = fixed
        with kept_lock:
            kept.pop(data.video_id, None)  # reloading the same video replaces its entry
            kept[data.video_id] = video
            while len(kept) > MAX_KEPT_VIDEOS:
                del kept[next(iter(kept))]
            current["video"] = video
        cache.touch(settings.cache_dir, data.video_id)

        def prune_cache():
            with kept_lock:  # whatever is kept by the time this runs
                keep = {data.video_id} | set(kept)
            try:
                cache.prune(settings.cache_dir, keep=keep)
            except Exception:
                logging.getLogger(__name__).exception("Could not clean the cache")

        threading.Thread(target=prune_cache, daemon=True).start()
        threading.Thread(target=fetch_audio_in_background, args=(video,), daemon=True).start()
        if settings.screenshots:
            start_video_download(video)

        return jsonify(
            video_id=data.video_id,
            title=data.title,
            duration=data.duration,
            lang=lang.code,
            language_name=SPOKEN[lang.code].name,
            reading_name=lang.reading_name,
            zh_source=data.target_source,
            en_source=data.en_source,
            unpunctuated=unpunctuated,
            transcribing=transcribing,
            dictionary=lang.dictionary_status(),
            lines=[line_view(line, i, lang, covered, video) for i, line in enumerate(list(lines))],
        )

    @app.get("/api/transcript")
    def transcript():
        """Lines the speech recognition has produced so far, from line `from` on."""
        video, problem = pick_video(request.args.get("video_id"))
        if problem is not None:
            return problem
        if video is None:
            return error("Load a video first.")
        try:
            start = max(0, int(request.args.get("from", 0)))
        except ValueError:
            return error("from must be a whole number.")
        job = video.transcript
        lang = module(video.data.lang)
        covered = [
            (c["start"], c["end"])
            for c in history.cards()
            if c.get("video_id") == video.data.video_id
        ]
        new = job.tail(start) if job is not None else video.lines[start:]
        done_seconds = job.done_seconds if job else video.data.duration or 0.0
        return jsonify(
            state=job.state if job else "done",
            lines=[line_view(line, start + i, lang, covered, video) for i, line in enumerate(new)],
            done_seconds=done_seconds,
            duration=(job.duration if job and job.duration else video.data.duration),
            error=job.error if job else None,
            code=job.error_code if job else None,
            device=job.device if job else None,
            lang=video.data.lang,
        )

    @app.get("/api/audio-status")
    def audio_status():
        video, problem = pick_video(request.args.get("video_id"))
        if problem is not None:
            return problem
        if video is None:
            return jsonify(state="none")
        if settings.screenshots and video.video_started and not video.video_ready.is_set():
            shots = "downloading"
        elif video.video_error:
            shots = "error"
        else:
            shots = "ready" if video.video_path else "off"
        extra = {"screenshots": shots}
        if not video.audio_ready.is_set():
            return jsonify(state="downloading", **extra)
        if video.audio_error:
            return jsonify(
                state="error", error=video.audio_error, code=video.audio_error_code, **extra
            )
        return jsonify(state="ready", **extra)

    @app.get("/api/audio")
    def current_audio():
        """The full audio track, for playback when YouTube refuses to embed the video."""
        video, problem = pick_video(request.args.get("video_id") or request.args.get("v"))
        if problem is not None:
            abort(404)
        if video is None or not video.audio_ready.is_set() or video.audio_path is None:
            abort(404)
        return send_file(video.audio_path, conditional=True)

    # -- mining ------------------------------------------------------------

    @app.post("/api/mine")
    def mine():
        body = request.get_json(silent=True) or {}
        video, problem = pick_video(body.get("video_id"))
        if problem is not None:
            return problem
        if video is None:
            return error("Load a video first.")
        index = body.get("line_index")
        if not isinstance(index, int) or not 0 <= index < len(video.lines):
            return error("Unknown line.")
        last = body.get("line_end", index)
        if not isinstance(last, int) or not index <= last < len(video.lines):
            return error("Unknown line range.")
        span = video.lines[index : last + 1]
        if len(span) > MAX_SPAN_LINES or span[-1].end - span[0].start > MAX_SPAN_SECONDS:
            return error(
                f"A card can cover at most {MAX_SPAN_LINES} lines or "
                f"{MAX_SPAN_SECONDS:.0f} seconds."
            )
        lang = module(video.data.lang)
        sentence, offsets = join_span([line.text for line in span], comma=lang.comma)
        start, end = span[0].start, span[-1].end
        english = " ".join(line.english for line in span if line.english)

        existing = history.find_by_sentence(sentence, lang.code)
        if existing:
            return jsonify(error="Already mined.", duplicate=True, card_id=existing["id"]), 409

        ffmpeg = services.find_ffmpeg()
        if not ffmpeg:
            return error("ffmpeg is not installed.", 503, ffmpeg_install_help())
        if not video.audio_ready.wait(AUDIO_WAIT_SECONDS):
            return error("The audio is still downloading. Try again in a moment.", 503)
        if video.audio_error or video.audio_path is None:
            return error(video.audio_error or "No audio available.", 502)

        target, target_start = "", None
        if body.get("target_text"):
            target_line = body.get("target_line", index)
            token_index = body.get("target_index")
            offset = None
            if isinstance(target_line, int) and index <= target_line <= last:
                line_text = video.lines[target_line].text
                if isinstance(token_index, int):
                    offset = lang.token_offset(line_text, token_index, body["target_text"])
                if offset is None and isinstance(body.get("target_offset"), int):
                    # An expression span (an idiom, or a saying with punctuation in it). Also
                    # the way back when dictionaries changed after the page was drawn and the
                    # token numbers no longer match.
                    given, text = body["target_offset"], body["target_text"]
                    if given >= 0 and line_text[given : given + len(text)] == text:
                        offset = given
            if offset is None:
                return error("The selected word does not match this line.")
            target = body["target_text"]
            target_start = offsets[target_line - index] + offset

        start_ms = int(round(start * 1000))
        card_id = f"{video.data.video_id}_{start_ms}"
        if last > index:  # multi-line cards get their end too, so ids never collide
            card_id += f"_{int(round(end * 1000))}"
        audio_file = f"ytmine_{card_id}.mp3"
        following = video.lines[last + 1].start if last + 1 < len(video.lines) else None
        context_before = [
            line.text
            for line in video.lines[max(0, index - CONTEXT_BEFORE) : index]
            if start - line.start <= CONTEXT_SECONDS
        ]
        context_after = [
            line.text
            for line in video.lines[last + 1 : last + 1 + CONTEXT_AFTER]
            if line.end - end <= CONTEXT_SECONDS
        ]
        clip_start, clip_length = clips.clip_window(
            start, end, settings.padding, video.data.duration, next_start=following
        )
        try:
            services.cut_clip(
                ffmpeg, video.audio_path, settings.media_dir / audio_file, clip_start, clip_length
            )
        except clips.ClipError as exc:
            return error(str(exc), 500)

        card = {
            "id": card_id,
            "lang": lang.code,
            "video_id": video.data.video_id,
            "title": video.data.title,
            "start": round(start, 3),
            "end": round(end, 3),
            "sentence": sentence,
            "pinyin": lang.reading_text(sentence),
            "english": english,
            "target": target,
            "target_start": target_start,
            "audio_file": audio_file,
            "session_id": session_id,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "note_v": 2,  # new note types; cards without this stay on the original one
            "channel": video.data.channel,
            "context_before": context_before,
            "context_after": context_after,
            **target_info(lang, sentence, target, target_start),
        }
        use_ai = bool(target) and ai_provider() is not None
        if use_ai:
            card["sense_state"] = "pending"
        history.add(card)
        if use_ai:
            check_sense_later(card_id)
        if settings.screenshots:
            start_video_download(video)
            threading.Thread(
                target=screenshot_later,
                args=(video, card_id, clips.frame_time(start, end), ffmpeg),
                daemon=True,
            ).start()
        return jsonify(card_view(card)), 201

    # -- the card list -----------------------------------------------------

    @app.get("/api/cards")
    def list_cards():
        scope = request.args.get("scope", "new")
        lang = request.args.get("lang") or None
        if problem := bad_lang(lang):
            return problem
        cards = cards_for(scope, lang)
        hints = card_hints(cards)
        return jsonify(cards=[card_view(c, hints) for c in reversed(cards)])

    @app.patch("/api/cards/<card_id>")
    def edit_card(card_id: str):
        card = history.get(card_id)
        if card is None:
            return error("Card not found.", 404)
        lang = card_lang(card)
        body = request.get_json(silent=True) or {}
        changes: dict = {}

        for key in ("sentence", "english", "pinyin", "target"):
            if key in body:
                if not isinstance(body[key], str):
                    return error(f"'{key}' must be text.")
                changes[key] = body[key].strip()
        if not changes:
            return error("Nothing to change.")

        sentence = changes.get("sentence", card["sentence"])
        if not sentence:
            return error("The sentence cannot be empty.")
        if sentence != card["sentence"]:
            clash = history.find_by_sentence(sentence, lang.code)
            if clash and clash["id"] != card_id:
                return error("Another card already has that sentence.", 409)
            if "pinyin" not in changes:
                changes["pinyin"] = lang.reading_text(sentence)
        target = changes.get("target", card.get("target") or "")
        if target:
            parts = lang.cloze(sentence, target, None)
            if parts is None:
                return error("The target word is not in the sentence.")
            changes["target_start"] = len(parts.before)
        else:
            changes["target_start"] = None
        retarget = target != (card.get("target") or "")
        if retarget or sentence != card["sentence"]:
            # A new sentence can change the word's base form and the entry that fits it.
            info = target_info(lang, sentence, target, changes["target_start"])
            if retarget or info["target_entries"]:  # else keep the meanings the card has
                changes.update(info)
            changes.update(target_sense=None, sense_state=None, sense_error=None)
        updated = history.update(card_id, changes)
        if (retarget or sentence != card["sentence"]) and target and ai_provider() is not None:
            updated = history.update(card_id, {"sense_state": "pending"})
            check_sense_later(card_id)
        return jsonify(card_view(updated))

    @app.post("/api/cards/<card_id>/sense")
    def recheck_sense(card_id: str):
        """Ask the AI again for this card's sense (after an error, or a provider change)."""
        card = history.get(card_id)
        if card is None:
            return error("Card not found.", 404)
        if not card.get("target"):
            return error("This card has no target word.")
        if ai_provider() is None:
            return error("Set up an AI provider in Settings first.")
        updated = check_sense(card_id)
        if updated and updated.get("sense_state") == "error":
            return error(updated.get("sense_error") or "The AI step failed.", 502)
        return jsonify(card_view(updated))

    @app.delete("/api/cards/<card_id>")
    def delete_card(card_id: str):
        removed = history.delete(card_id)
        if removed is None:
            return error("Card not found.", 404)
        for key in ("audio_file", "image_file"):
            if removed.get(key):
                (settings.media_dir / removed[key]).unlink(missing_ok=True)
        return jsonify(ok=True)

    @app.get("/api/cards/<card_id>/image")
    def card_image(card_id: str):
        card = history.get(card_id)
        if card is None or not card.get("image_file"):
            abort(404)
        path = settings.media_dir / card["image_file"]
        if not path.is_file():
            abort(404)
        return send_file(path)

    @app.get("/api/cards/<card_id>/audio")
    def card_audio(card_id: str):
        card = history.get(card_id)
        if card is None or not card.get("audio_file"):
            abort(404)
        path = settings.media_dir / card["audio_file"]
        if not path.is_file():
            abort(404)
        return send_file(path, mimetype="audio/mpeg")

    # -- caption fixes -----------------------------------------------------

    @app.patch("/api/lines/<int:index>")
    def fix_line(index: int):
        """Correct the text of one caption line. Auto-captions often get words wrong."""
        body = request.get_json(silent=True) or {}
        video, problem = pick_video(body.get("video_id"))
        if problem is not None:
            return problem
        if video is None or not 0 <= index < len(video.lines):
            return error("Unknown line.", 404)
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            return error("The caption cannot be empty.")
        text = " ".join(text.split())
        if len(text) > 300:
            return error("That caption is too long (300 characters at most).")
        line = video.lines[index]
        original = video.originals.get(index, line.text)
        key = line_key(line.start)
        if text == original:  # changed back: forget the fix
            video.originals.pop(index, None)
            fixes.clear(video.data.video_id, key)
        else:
            video.originals[index] = original
            fixes.set(video.data.video_id, key, text)
        line.text = text
        return jsonify(line_view(line, index, module(video.data.lang), video=video))

    # -- mined and known words ---------------------------------------------

    def relevant_entries(lang: Language, entries: list, *names: str | None) -> list:
        """The entries that a word stands for. Chinese words keep all of theirs. In Japanese a
        kana word has many homophones, so only the entries whose headword is one of `names`
        count, or else the first entry."""
        if lang.code == "zh":
            return entries
        named = [e for e in entries if _field(e, "headword") in names]
        return named or entries[:1]

    def _field(entry, name: str) -> str:
        return entry[name] if isinstance(entry, dict) else getattr(entry, name)

    def word_forms(lang: Language, word: str, base: str | None = None) -> set[str]:
        """The word as written, its dictionary form, and its other spellings."""
        forms = {word}
        if base:
            forms.add(base)
        for entry in relevant_entries(lang, lang.lookup(word, base or None), word, base):
            forms |= {entry.headword, entry.alt_form} - {""}
        return forms

    def vocab_view(code: str) -> dict:
        mined: set[str] = set()
        for card in history.cards():
            target = card.get("target")
            if not target or card.get("lang", "zh") != code:
                continue
            mined.add(target)
            if card.get("target_base"):
                mined.add(card["target_base"])
            entries = card.get("target_entries") or []
            for entry in relevant_entries(module(code), entries, target, card.get("target_base")):
                mined |= {entry["headword"], entry.get("alt_form", "")} - {""}
        return {"mined": sorted(mined), "known": sorted(known.all(code))}

    @app.get("/api/vocab")
    def get_vocab():
        lang, problem = lang_from(request.args.get("lang"))
        if problem:
            return problem
        return jsonify(vocab_view(lang.code))

    @app.post("/api/known")
    def set_known():
        body = request.get_json(silent=True) or {}
        word = body.get("word")
        if not isinstance(word, str) or not word.strip() or len(word) > 60:
            return error("Give the word to mark.")
        base = body.get("base")
        if base is not None and (not isinstance(base, str) or len(base) > 60):
            return error("base must be text.")
        lang, problem = lang_from(body.get("lang"))
        if problem:
            return problem
        known.update(
            word_forms(lang, word.strip(), (base or "").strip() or None),
            bool(body.get("known", True)),
            lang.code,
        )
        return jsonify(vocab_view(lang.code))

    # -- settings ----------------------------------------------------------

    def settings_view() -> dict:
        return {
            "card_types": settings.card_types,
            "deck_split": settings.deck_split,
            "deck_name": settings.deck_name,
            "deck_names": {code: settings.deck_for(code) for code in LANGUAGE_CODES},
            "languages": list(settings.languages),
            "cloze_layout": settings.cloze_layout,
            "cloze_max_sentences": settings.cloze_max_sentences,
            "screenshots": settings.screenshots,
            "screenshot_crop": settings.screenshot_crop,
            "ai": {
                **{k: v for k, v in settings.ai.items() if k != "api_key"},
                "has_key": bool(settings.ai.get("api_key")),
            },
            "whisper": {
                **settings.whisper,
                "installed": services.whisper.available(),
                "device": services.whisper.device(),
                "models": list(WHISPER_MODELS),
            },
            "ai_providers": ai.PROVIDERS,
            "custom_send": settings.custom_send,
            "custom_sends": {code: settings.custom_send_for(code) for code in LANGUAGE_CODES},
            "markers": customsend.MARKERS,
        }

    @app.get("/api/settings")
    def get_settings():
        return jsonify(settings_view())

    def bad_deck_name(name) -> bool:
        return not isinstance(name, str) or not name.strip() or "::" in name

    @app.put("/api/settings")
    def put_settings():
        body = request.get_json(silent=True) or {}
        types = body.get("card_types", {})
        if not isinstance(types, dict) or any(
            k not in DEFAULT_CARD_TYPES or not isinstance(v, bool) for k, v in types.items()
        ):
            return error(
                "card_types must map listening, reading, vocab_recognition, "
                "vocab_production and cloze to true or false."
            )
        split = body.get("deck_split", settings.deck_split)
        if split not in DECK_SPLITS:
            return error(f"deck_split must be one of: {', '.join(DECK_SPLITS)}.")
        deck_name = body.get("deck_name", settings.deck_name)
        if bad_deck_name(deck_name):
            return error("The deck name cannot be empty or contain '::'.")
        new_decks: dict[str, str] = {}
        if "deck_names" in body:
            given = body["deck_names"]
            if not isinstance(given, dict) or any(k not in LANGUAGE_CODES for k in given):
                return error("deck_names must map language codes (zh, ja) to deck names.")
            if any(bad_deck_name(v) for v in given.values()):
                return error("A deck name cannot be empty or contain '::'.")
            new_decks = {k: v.strip() for k, v in given.items()}
        new_languages = None
        if "languages" in body:
            given = body["languages"]
            if (
                not isinstance(given, list)
                or not given
                or any(c not in LANGUAGE_CODES for c in given)
            ):
                return error(f"languages must list at least one of: {', '.join(LANGUAGE_CODES)}.")
            new_languages = [c for c in LANGUAGE_CODES if c in given]
        layout = body.get("cloze_layout", settings.cloze_layout)
        if layout not in CLOZE_LAYOUTS:
            return error(f"cloze_layout must be one of: {', '.join(CLOZE_LAYOUTS)}.")
        most = body.get("cloze_max_sentences", settings.cloze_max_sentences)
        if (
            not isinstance(most, int)
            or isinstance(most, bool)
            or not 1 <= most <= MAX_CLOZE_SENTENCES
        ):
            return error(f"cloze_max_sentences must be 1 to {MAX_CLOZE_SENTENCES}.")
        flags = {}
        for key in ("screenshots", "screenshot_crop"):
            if key in body:
                if not isinstance(body[key], bool):
                    return error(f"{key} must be true or false.")
                flags[key] = body[key]
        new_ai = dict(settings.ai)
        if "ai" in body:
            given = body["ai"]
            if not isinstance(given, dict):
                return error("ai must be an object.")
            for key in ("enabled",):
                if key in given:
                    if not isinstance(given[key], bool):
                        return error(f"ai.{key} must be true or false.")
                    new_ai[key] = given[key]
            for key in ("provider", "base_url", "model", "api_key"):
                if key in given and given[key] is not None:
                    if not isinstance(given[key], str) or len(given[key]) > 500:
                        return error(f"ai.{key} must be text.")
                    new_ai[key] = given[key].strip()
            if new_ai["provider"] and new_ai["provider"] not in ai.PROVIDERS:
                return error("Unknown AI provider.")
            if new_ai["base_url"] and (problem := ai.check_base_url(new_ai["base_url"])):
                return error(problem)
            if new_ai["enabled"] and not (new_ai["base_url"] and new_ai["model"]):
                return error("Fill in the address and the model before turning the AI on.")
        new_whisper = dict(settings.whisper)
        if "whisper" in body:
            given = body["whisper"]
            if not isinstance(given, dict):
                return error("whisper must be an object.")
            if "enabled" in given:
                if not isinstance(given["enabled"], bool):
                    return error("whisper.enabled must be true or false.")
                new_whisper["enabled"] = given["enabled"]
            if "replace_auto" in given:
                if not isinstance(given["replace_auto"], bool):
                    return error("whisper.replace_auto must be true or false.")
                new_whisper["replace_auto"] = given["replace_auto"]
            if "model" in given:
                if given["model"] not in WHISPER_MODELS:
                    return error(f"whisper.model must be one of: {', '.join(WHISPER_MODELS)}.")
                new_whisper["model"] = given["model"]
        send_lang, new_send = "zh", None
        if "custom_send" in body:
            given = body["custom_send"]
            if not isinstance(given, dict):
                return error("custom_send must be an object.")
            send_lang = given.get("lang", "zh")
            if send_lang not in LANGUAGE_CODES:
                return error(f"custom_send.lang must be one of: {', '.join(LANGUAGE_CODES)}.")
            current_send = settings.custom_send_for(send_lang)
            new_send = dict(current_send, fields=dict(current_send["fields"]))
            if "enabled" in given:
                if not isinstance(given["enabled"], bool):
                    return error("custom_send.enabled must be true or false.")
                new_send["enabled"] = given["enabled"]
            for key in ("model", "deck"):
                if key in given:
                    if not isinstance(given[key], str) or len(given[key]) > 200:
                        return error(f"custom_send.{key} must be text.")
                    new_send[key] = given[key].strip()
            if "fields" in given:
                fields = given["fields"]
                if not isinstance(fields, dict) or not all(
                    isinstance(k, str) and isinstance(v, str) and len(v) < 2000
                    for k, v in fields.items()
                ):
                    return error("custom_send.fields must map field names to text.")
                bad = sorted({m for v in fields.values() for m in customsend.unknown_markers(v)})
                if bad:
                    return error(f"Unknown marker: {', '.join('{' + m + '}' for m in bad)}.")
                new_send["fields"] = fields
            if new_send["enabled"] and not (
                new_send["model"]
                and new_send["deck"]
                and any(v.strip() for v in new_send["fields"].values())
            ):
                return error("Pick a note type and a deck, and fill at least one field.")
        if new_send is not None:
            settings.set_custom_send(send_lang, new_send)
        settings.ai = new_ai
        settings.whisper = new_whisper
        settings.card_types.update(types)
        settings.deck_split, settings.deck_name = split, deck_name.strip()
        for code, name in new_decks.items():
            settings.set_deck(code, name)
        settings.cloze_layout, settings.cloze_max_sentences = layout, most
        for key, value in flags.items():
            setattr(settings, key, value)
        if new_languages is not None:
            settings.languages = new_languages
            for code in new_languages:
                activate(code)  # a language switched on now starts its data download
        try:
            settings.save_card_settings()
        except OSError as exc:
            return error(f"Could not save the settings: {exc}", 500)
        return jsonify(settings_view())

    # -- first-run setup and imported dictionaries -------------------------

    def add_installed(info: dict) -> None:
        """Called by the background installer when a download has been imported."""
        with dict_lock:
            settings.dictionaries.append(
                {
                    "id": info["id"],
                    "title": info["title"],
                    "enabled": True,
                    "entries": info["entries"],
                    "lang": info["lang"],
                    "roles": info["roles"],
                }
            )
            try:
                settings.save_card_settings()
            except OSError:
                log.exception("could not save the settings after a dictionary download")

    installer = catalog.Installer(settings.dictionaries_dir, add_installed)

    def downloads_dir() -> Path:
        return Path(
            app.config.get("DOWNLOADS_DIR")
            or os.environ.get("YTMINE_DOWNLOADS_DIR")
            or platformdirs.user_downloads_path()
        )

    def save_settings_or_error():
        try:
            settings.save_card_settings()
        except OSError as exc:
            return error(f"Could not save the settings: {exc}", 500)
        return None

    def resources_view() -> list[dict]:
        """The data each switched-on language downloads for itself, and how far it is."""
        out = []
        for code in settings.languages:
            lang = module(code)
            status = getattr(lang, "data_status", lang.dictionary_status)()
            built = catalog.BUILT_IN[code][0]
            out.append(
                {
                    "lang": code,
                    "title": built["title"],
                    "about": built["about"],
                    "megabytes": built["megabytes"],
                    "state": status.get("state", "none"),
                    "error": status.get("error"),
                    "received": status.get("received", 0),
                    "total": status.get("total", 0),
                }
            )
        return out

    def dictionaries_view(status: int = 200, **extra):
        with dict_lock:
            listing = [dict(d) for d in settings.dictionaries]
        rows = catalog.listing(listing, installer.status())
        return (
            jsonify(
                dictionaries=listing,
                recommended=[r for r in rows if r["lang"] in settings.languages],
                resources=resources_view(),
                **extra,
            ),
            status,
        )

    def queue_downloads(keys, languages) -> str | None:
        """Start catalog downloads. Returns an error message, or None."""
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            return "downloads must be a list of names."
        unknown = [k for k in keys if k not in catalog.BY_KEY]
        if unknown:
            return f"Unknown download: {unknown[0]}."
        wrong = [k for k in keys if catalog.BY_KEY[k].lang not in languages]
        if wrong:
            return f"{catalog.BY_KEY[wrong[0]].title} is for a language that is not switched on."
        with dict_lock:
            todo = [
                k
                for k in keys
                if not catalog.is_installed(catalog.BY_KEY[k], settings.dictionaries)
            ]
        installer.start(todo)
        return None

    @app.get("/api/setup")
    def get_setup():
        rows = catalog.listing(list(settings.dictionaries), installer.status())
        return jsonify(
            languages=list(settings.languages),
            available=[
                {
                    "code": code,
                    "name": LANGUAGES[code],
                    "built_in": catalog.BUILT_IN[code],
                    "recommended": [r for r in rows if r["lang"] == code],
                }
                for code in LANGUAGE_CODES
            ],
        )

    @app.post("/api/setup")
    def post_setup():
        """The first-run choice: which languages to learn and which dictionaries to fetch."""
        body = request.get_json(silent=True) or {}
        given = body.get("languages")
        if not isinstance(given, list) or not given or any(c not in LANGUAGE_CODES for c in given):
            return error(f"Choose at least one language: {', '.join(LANGUAGE_CODES)}.")
        chosen = [c for c in LANGUAGE_CODES if c in given]
        if problem := queue_downloads(body.get("downloads", []), chosen):
            return error(problem)
        settings.languages = chosen
        if (problem := save_settings_or_error()) is not None:
            return problem
        for code in chosen:
            activate(code)
        return dictionaries_view()

    @app.get("/api/dictionaries")
    def list_dictionaries():
        return dictionaries_view()

    @app.post("/api/dictionaries/download")
    def download_dictionaries():
        keys = (request.get_json(silent=True) or {}).get("keys")
        if not keys:
            return error("Choose what to download.")
        if problem := queue_downloads(keys, settings.languages):
            return error(problem)
        return dictionaries_view()

    @app.get("/api/dictionaries/local")
    def local_dictionaries():
        folder = downloads_dir()
        with dict_lock:
            found = catalog.find_local(folder, settings.dictionaries)
        return jsonify(folder=str(folder), found=found)

    @app.post("/api/dictionaries/local")
    def import_local_dictionaries():
        """Import Yomitan zips from the Downloads folder. Only files the scan lists count."""
        files = (request.get_json(silent=True) or {}).get("files")
        if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
            return error("Choose the files to import.")
        folder = downloads_dir()
        with dict_lock:
            offered = {f["file"]: f for f in catalog.find_local(folder, settings.dictionaries)}
        added, errors = [], []
        for name in dict.fromkeys(files):
            if name not in offered:
                errors.append(
                    {"file": name, "error": "That file is not in the Downloads folder list."}
                )
                continue
            try:
                info = import_yomitan(
                    folder / name, settings.dictionaries_dir, lang=offered[name]["lang"]
                )
            except (DictionaryImportError, OSError) as exc:
                errors.append({"file": name, "error": str(exc)})
                continue
            add_installed(info)
            added.append(info)
        return dictionaries_view(added=added, errors=errors)

    @app.post("/api/dictionaries")
    def add_dictionary():
        upload = request.files.get("file")
        if upload is None or not upload.filename:
            return error("Choose a Yomitan dictionary (.zip) to import.")
        code = request.form.get("lang") or None
        if code is not None and code not in LANGUAGE_CODES:
            return error(f"lang must be one of: {', '.join(LANGUAGE_CODES)}.")
        tmp = settings.dictionaries_dir / f"upload-{uuid.uuid4().hex}.zip"
        settings.dictionaries_dir.mkdir(parents=True, exist_ok=True)
        upload.save(tmp)
        try:
            info = import_yomitan(tmp, settings.dictionaries_dir, lang=code)
        except DictionaryImportError as exc:
            return error(str(exc), 422)
        finally:
            tmp.unlink(missing_ok=True)
        add_installed(info)
        return dictionaries_view(201, added=info)

    @app.patch("/api/dictionaries/<dict_id>")
    def toggle_dictionary(dict_id: str):
        enabled = (request.get_json(silent=True) or {}).get("enabled")
        with dict_lock:
            item = next((d for d in settings.dictionaries if d["id"] == dict_id), None)
            if item is None:
                return error("No such dictionary.", 404)
            if not isinstance(enabled, bool):
                return error("enabled must be true or false.")
            item["enabled"] = enabled
            if (problem := save_settings_or_error()) is not None:
                return problem
        return dictionaries_view()

    @app.put("/api/dictionaries/order")
    def order_dictionaries():
        """Put one language's dictionaries in the given order. The first enabled one decides
        what goes on cards. `ids` must be exactly that language's dictionaries."""
        body = request.get_json(silent=True) or {}
        code, ids = body.get("lang"), body.get("ids")
        if code not in LANGUAGE_CODES:
            return error(f"lang must be one of: {', '.join(LANGUAGE_CODES)}.")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            return error("ids must be a list of dictionary ids.")
        with dict_lock:
            slots = [i for i, d in enumerate(settings.dictionaries) if d.get("lang", "zh") == code]
            mine = {settings.dictionaries[i]["id"]: settings.dictionaries[i] for i in slots}
            if len(set(ids)) != len(ids) or set(ids) != set(mine):
                return error(
                    "ids must list each of this language's dictionaries once. "
                    "Reload the page and try again."
                )
            before = list(settings.dictionaries)
            # In place: UserDictionaries shares this list.
            for slot, dict_id in zip(slots, ids, strict=True):
                settings.dictionaries[slot] = mine[dict_id]
            if (problem := save_settings_or_error()) is not None:
                settings.dictionaries[:] = before
                return problem
        return dictionaries_view()

    @app.delete("/api/dictionaries/<dict_id>")
    def remove_dictionary(dict_id: str):
        with dict_lock:
            item = next((d for d in settings.dictionaries if d["id"] == dict_id), None)
            if item is None:
                return error("No such dictionary.", 404)
            settings.dictionaries.remove(item)
            module(item.get("lang", "zh")).user_dictionaries.forget(dict_id)
            try:
                (settings.dictionaries_dir / f"{dict_id}.sqlite").unlink(missing_ok=True)
            except OSError:
                pass  # still open in another thread; the file is orphaned but unused
            if (problem := save_settings_or_error()) is not None:
                return problem
        return dictionaries_view()

    @app.post("/api/card-helper")
    def card_helper():
        """Recommend card settings from a plain-language description. Nothing is applied here:
        the page shows the suggestion and saves it only when the user agrees."""
        description = (request.get_json(silent=True) or {}).get("description")
        if not isinstance(description, str) or not description.strip():
            return error("Describe the cards you want first.")
        provider = ai_provider()
        if provider is None:
            return error("This needs an AI provider. Answer the questions instead.", code="no_ai")
        try:
            return jsonify(ai.recommend_format(provider, description, send=services.ask_ai))
        except ai.AIError as exc:
            return error(str(exc), 502)

    @app.post("/api/ai/test")
    def test_ai():
        """Try the saved provider on a sample sentence, so the user knows the setup works."""
        provider = ai_provider()
        if provider is None:
            return error("Turn the AI on and fill in the address and model first.")
        if "zh" in settings.languages or "ja" not in settings.languages:
            code, sentence, word, offset = "zh", "这个办法不行。", "行", 5
            entries = [
                {"headword": "行", "alt_form": "", "reading": "xíng",
                 "definitions": ["to walk", "to go", "capable", "OK; all right"], "kind": "word"},
                {"headword": "行", "alt_form": "", "reading": "háng",
                 "definitions": ["row", "line", "profession"], "kind": "word"},
            ]  # fmt: skip
        else:
            code, sentence, word, offset = "ja", "お腹が空いている", "空いている", 3
            entries = [
                {"headword": "空く", "alt_form": "", "reading": "すく",
                 "definitions": ["to become less crowded", "to be hungry"], "kind": "word"},
                {"headword": "空く", "alt_form": "", "reading": "あく",
                 "definitions": ["to open", "to be empty"], "kind": "word"},
            ]  # fmt: skip
        try:
            sense = ai.pick_sense(
                provider, sentence, word, offset, entries, send=services.ask_ai, lang=code
            )
        except ai.AIError as exc:
            return error(str(exc), 502)
        return jsonify(sentence=sentence, word=word, sense=sense)

    # -- export ------------------------------------------------------------

    def deck_names_for(cards: list[dict]) -> dict[str, str]:
        return {code: settings.deck_for(code) for code in {c.get("lang", "zh") for c in cards}}

    def build_export(scope: str, cards: list[dict] | None = None, lang: str | None = None):
        """Build the package for `scope`, or return an error response."""
        cards = cards_for(scope, lang) if cards is None else cards
        if not cards:
            if scope == "new" and [c for c in history.cards() if not lang or card_code(c) == lang]:
                return (
                    None,
                    None,
                    error(
                        "Every card is already in Anki. Mine new lines, or tick "
                        "'also cards Anki already has' to export them again."
                    ),
                )
            return None, None, error("No cards to export yet. Mine a line first.")
        package = export.build_package(
            cards,
            settings.media_dir,
            settings.deck_name,
            export.ExportOptions.from_settings(settings),
            # Vocab notes list every card that mined the word, not just the ones exported now,
            # or Anki would replace a word's note with one that lost its older examples.
            vocab_context=history.cards(),
            deck_names=deck_names_for(cards),
        )
        if export.note_count(package) == 0:
            return None, None, error("Every card type is switched off in the settings.")
        return package, [c["id"] for c in cards], None

    @app.get("/api/export.apkg")
    def export_deck():
        lang = request.args.get("lang") or None
        if problem := bad_lang(lang):
            return problem
        package, card_ids, problem = build_export(request.args.get("scope", "new"), lang=lang)
        if problem:
            return problem
        name = f"ytmine-{time.strftime('%Y%m%d-%H%M%S')}.apkg"
        path = settings.exports_dir / name
        package.write_to_file(str(path))
        history.mark_exported(card_ids)
        return send_file(path, as_attachment=True, download_name=name)

    def anki_call(action: str, **params):
        try:
            return ankiconnect.invoke(settings.ankiconnect_url, action, **params), None
        except ankiconnect.AnkiConnectError as exc:
            return None, error(str(exc), 502)

    @app.get("/api/anki/models")
    def anki_models():
        models, problem = anki_call("modelNames")
        if problem:
            return problem
        decks, problem = anki_call("deckNames")
        if problem:
            return problem
        return jsonify(models=sorted(models or []), decks=sorted(decks or []))

    @app.get("/api/anki/fields")
    def anki_fields():
        model = request.args.get("model", "")
        if not model:
            return error("Give a note type in ?model=.")
        names, problem = anki_call("modelFieldNames", modelName=model)
        if problem:
            return problem
        names = names or []
        return jsonify(fields=names, suggested=customsend.suggest_mapping(names))

    @app.post("/api/anki/send")
    def send_to_anki():
        """Have Anki import the same .apkg the Download button gives you. A language whose
        user set up their own note type is filled into that note type instead."""
        body = request.get_json(silent=True) or {}
        scope = body.get("scope", "new")
        lang = body.get("lang") or None
        if problem := bad_lang(lang):
            return problem
        cards = cards_for(scope, lang)
        custom = {
            code: settings.custom_send_for(code)
            for code in {c.get("lang", "zh") for c in cards}
            if settings.custom_send_for(code).get("enabled")
        }
        own = [c for c in cards if c.get("lang", "zh") in custom and export.is_v2(c)]
        rest = [c for c in cards if c.get("lang", "zh") not in custom]
        if not rest and not own:
            if cards:  # only older cards, in a language that sends to the user's own note type
                return error("No cards to send. Mine a line first.")
            return build_export(scope, cards, lang)[2]  # says why there is nothing to send
        package = card_ids = None
        if rest:
            package, card_ids, problem = build_export(scope, rest, lang)
            if problem:
                return problem

        sent: list[str] = []  # what already went through, for an error that comes later

        def failed(exc: Exception):
            message = str(exc)
            if sent:
                message += f" (Already sent to Anki before this failed: {'; '.join(sent)}.)"
            return error(message, 502)

        counts = {"added": 0, "updated": 0, "skipped": 0}
        for code, config in custom.items():
            mine = [c for c in own if c.get("lang", "zh") == code]
            if not mine:
                continue
            try:
                part = customsend.send_cards(
                    mine,
                    config,
                    settings.ankiconnect_url,
                    settings.media_dir,
                    card_lang,
                    lambda card_id, note_id, model: history.annotate(
                        card_id, {"anki_note_id": note_id, "anki_model": model}
                    ),
                )
            except ankiconnect.AnkiConnectError as exc:
                return failed(exc)
            history.mark_exported([c["id"] for c in mine])
            for key in counts:
                counts[key] += part[key]
            sent.append(
                f"{part['added'] + part['updated']} {LANGUAGES[code]} notes in your own note type"
            )
        result: dict = {}
        if own:
            result.update(counts)
        imported = 0
        if package is not None:
            path = settings.exports_dir / f"ytmine-send-{time.strftime('%Y%m%d-%H%M%S')}.apkg"
            package.write_to_file(str(path))
            try:
                ankiconnect.import_package(path, settings.ankiconnect_url)
            except ankiconnect.AnkiConnectError as exc:
                return failed(exc)
            history.mark_exported(card_ids)
            imported = export.note_count(package)
            result["imported"] = imported
        return jsonify(notes=imported + counts["added"] + counts["updated"], **result)

    return app
