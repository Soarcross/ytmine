"""Download subtitles and audio from YouTube with yt-dlp.

This is the only module that talks to YouTube. Choosing which subtitle track to
use is a separate pure function (`choose_track`) so it can be tested without
the network.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

UPDATE_HINT = (
    "YouTube changes often and yt-dlp needs regular updates. "
    "Try: pip install -U yt-dlp (installed with pipx: pipx runpip ytmine install -U yt-dlp)."
)

# Subtitle language preferences, best first. Manual tracks beat auto-captions.
ZH_MANUAL = ("zh-Hans", "zh-CN", "zh", "zh-Hant", "zh-TW", "zh-HK")
ZH_AUTO = ("zh-orig", "zh-Hans", "zh", "zh-CN", "zh-Hant", "zh-TW")
EN_MANUAL = ("en", "en-US", "en-GB")
EN_AUTO = ("en-orig", "en")


class FetchError(Exception):
    """A problem the user should see, with an optional suggestion."""

    def __init__(
        self, message: str, hint: str | None = None, status: int = 502, code: str | None = None
    ):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.status = status
        self.code = code  # machine-readable reason, e.g. "not_chinese"
        self.captionless = False  # True: a mined language, but no usable captions


WHISPER_HINT = (
    "ytmine can make captions itself with Whisper, a free speech recognizer that runs on your "
    "computer: see Settings > Languages, or "
    "https://github.com/Soarcross/ytmine#captions-with-whisper"
)

# "Not in a language the user mines." The value is from when that was only Chinese, and stays
# because the browser extension hides its banner on it.
NOT_CHINESE = "not_chinese"
# yt-dlp failed to download or extract: updating yt-dlp may fix it.
DOWNLOAD_FAILED = "download_failed"
DOWNLOAD_ATTEMPTS = 4


class Spoken(NamedTuple):
    """How YouTube labels a language that ytmine can mine."""

    name: str
    codes: tuple[str, ...]  # video languages that count as this one, the subtitle prefix first
    manual: tuple[str, ...]  # subtitle preferences, best first
    auto: tuple[str, ...]


SPOKEN = {
    "zh": Spoken("Chinese", ("zh", "cmn", "yue"), ZH_MANUAL, ZH_AUTO),
    "ja": Spoken("Japanese", ("ja",), ("ja", "ja-JP"), ("ja-orig", "ja")),
}
_KANA_RE = re.compile(r"[ぁ-ゖァ-ヺ]")
_SAYS_JAPANESE_RE = re.compile(r"\b(japanese|nihongo)\b|日本語", re.I)
_SAYS_CHINESE_RE = re.compile(r"\b(chinese|mandarin|putonghua)\b|中文|汉语|漢語|普通话|國語", re.I)


class Track(NamedTuple):
    lang: str
    is_auto: bool

    @property
    def label(self) -> str:
        return f"{'auto-captions' if self.is_auto else 'manual'} ({self.lang})"


@dataclass
class VideoData:
    video_id: str
    title: str
    duration: float | None
    target_vtt: str  # subtitles in the language being learned
    target_source: str
    en_vtt: str | None = None
    en_source: str | None = None
    channel: str = ""  # uploader name, used for tags and optional subdecks
    lang: str = "zh"
    # No usable captions: the page transcribes the audio with Whisper while the video plays.
    needs_transcript: bool = False
    # False when the language was only a guess; the transcription then listens to the audio.
    language_known: bool = True


_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_URL_ID_RES = (
    re.compile(
        r"(?:youtube\.com|youtube-nocookie\.com)/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/|v/)([A-Za-z0-9_-]{11})"
    ),
    re.compile(r"youtu\.be/([A-Za-z0-9_-]{11})"),
)


def parse_video_id(url: str) -> str:
    """Extract the 11-character video id from a YouTube URL (or a bare id)."""
    url = url.strip()
    if _ID_RE.match(url):
        return url
    for pattern in _URL_ID_RES:
        match = pattern.search(url)
        if match:
            return match.group(1)
    raise FetchError(
        "That doesn't look like a YouTube video URL.",
        "Paste a link like https://www.youtube.com/watch?v=... or https://youtu.be/...",
        status=400,
    )


def watch_url(video_id: str, start: float | None = None) -> str:
    """Canonical YouTube link, optionally jumping to `start` seconds."""
    url = f"https://www.youtube.com/watch?v={video_id}"
    return url if start is None else f"{url}&t={int(start)}s"


def choose_track(
    manual: dict,
    auto: dict,
    manual_prefs: tuple[str, ...],
    auto_prefs: tuple[str, ...],
    prefix: str,
) -> Track | None:
    """Pick the best subtitle track from yt-dlp's `subtitles` / `automatic_captions` dicts.

    Order: preferred manual codes, any manual code starting with `prefix`,
    preferred auto codes, any auto code starting with `prefix`.
    """
    manual = {k: v for k, v in (manual or {}).items() if v and k != "live_chat"}
    auto = {k: v for k, v in (auto or {}).items() if v}
    for pool, prefs, is_auto in ((manual, manual_prefs, False), (auto, auto_prefs, True)):
        for lang in prefs:
            if lang in pool:
                return Track(lang, is_auto)
        for lang in sorted(pool):
            if lang.startswith(prefix):
                return Track(lang, is_auto)
    return None


def _language_of_code(code: str) -> str | None:
    """ "zh" or "ja" for a YouTube language code such as "zh-Hant", "cmn" or "ja"."""
    base = code.lower().split("-")[0]
    return next((lang for lang, rules in SPOKEN.items() if base in rules.codes), None)


def _guess_from_title(info: dict) -> str | None:
    """The spoken language a title gives away, for videos whose language is not set.

    Chinese titles do not use kana. Lesson videos name the language they teach, often in
    English. A title that points both ways says nothing.
    """
    title = info.get("title") or ""
    japanese = bool(_KANA_RE.search(title) or _SAYS_JAPANESE_RE.search(title))
    chinese = bool(_SAYS_CHINESE_RE.search(title))
    if japanese == chinese:
        return None
    return "ja" if japanese else "zh"


def _names(languages) -> str:
    return " or ".join(SPOKEN[lang].name for lang in languages)


def spoken_track(info: dict, languages: tuple[str, ...] | list[str] = ("zh",)) -> tuple[str, Track]:
    """(language, subtitle track) for a video in one of `languages`, or a FetchError with the
    code `not_chinese` if it is in none of them.

    yt-dlp's `info` gives three hints. `language` is the video language the uploader set
    (often missing). `automatic_captions` lists YouTube's speech recognition as `<lang>-orig`
    plus machine translations of it (or of a manual track) into every language. So English
    videos usually "have" zh-Hans and ja auto-captions, which are only a translation of the
    English. Auto-captions count only when the recognised speech is in that language, or when
    there is nothing a translation could have come from.
    """
    declared = info.get("language") or ""
    if declared:
        spoken_in = _language_of_code(declared)
        if spoken_in not in languages:
            raise FetchError(
                f"This video is not in {_names(languages)} "
                f"(YouTube lists its language as '{declared}').",
                f"ytmine is set up for videos spoken in {_names(languages)}. "
                "You can change the languages in Settings.",
                status=422,
                code=NOT_CHINESE,
            )
        languages = (spoken_in,)
    manual = {k: v for k, v in (info.get("subtitles") or {}).items() if v and k != "live_chat"}
    auto = {k: v for k, v in (info.get("automatic_captions") or {}).items() if v}
    heard = {_language_of_code(k[: -len("-orig")]) for k in auto if k.endswith("-orig")}
    # Without a declared language, a Japanese video with Chinese subtitles (or the other way
    # round) must not pass for a Chinese one. Go by the recognised speech, then by the title.
    guess = None if declared or heard & set(SPOKEN) else _guess_from_title(info)
    ordered = [lang for lang in languages if guess in (None, lang)]
    ordered.sort(key=lambda lang: lang not in heard)
    for lang in ordered:
        rules = SPOKEN[lang]
        if track := choose_track(manual, {}, rules.manual, rules.auto, rules.codes[0]):
            return lang, track
    dropped = False
    for lang in ordered:
        rules = SPOKEN[lang]
        track = choose_track({}, auto, rules.manual, rules.auto, rules.codes[0])
        # Without a speech track, captions next to a manual track were translated from it.
        translated = lang not in heard if heard else bool(manual)
        if track and not translated:
            return lang, track
        dropped = dropped or track is not None
    error = FetchError(
        f"This video has no {_names(languages)} subtitles or auto-captions.",
        "If you can see subtitles in the picture, they are burned into the video and "
        "ytmine cannot read them. Try a video with a CC (closed captions) track."
        + (
            f" YouTube's machine-translated {_names(languages)} captions are not used."
            if dropped
            else ""
        ),
        status=422,
        code=NOT_CHINESE,
    )
    error.captionless = True
    raise error


def whisper_language(info: dict, languages) -> tuple[str, bool] | None:
    """(language, certain) for a video without usable captions that Whisper could transcribe,
    or None when the video is in a language the user does not mine.

    Uses the same hints as `spoken_track`. With none of them the first mined language is
    returned as a guess (`certain` False) and the audio decides later.
    """
    declared = info.get("language") or ""
    if declared:
        spoken_in = _language_of_code(declared)
        return (spoken_in, True) if spoken_in in languages else None
    auto = info.get("automatic_captions") or {}
    heard = [k[: -len("-orig")] for k in auto if k.endswith("-orig")]
    if heard:  # YouTube recognised the speech: believe it
        for code in heard:
            if (spoken_in := _language_of_code(code)) in languages:
                return spoken_in, True
        return None
    guess = _guess_from_title(info)
    if guess in languages:
        return guess, True
    return (languages[0], False) if languages else None


# yt-dlp metadata by video id, so a probe followed by a load asks YouTube only once.
_INFO_TTL = 600.0
_INFO_MAX = 32
_info_cache: dict[str, tuple[float, dict]] = {}
_info_lock = threading.Lock()


def video_info(video_id: str) -> dict:
    """yt-dlp's metadata for a video (no download), cached for a few minutes."""
    now = time.monotonic()
    with _info_lock:
        hit = _info_cache.get(video_id)
        if hit and now - hit[0] < _INFO_TTL:
            return hit[1]
    try:
        import yt_dlp
        from yt_dlp.utils import DownloadError, ExtractorError
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise FetchError("yt-dlp is not installed.", "Run: pip install -U yt-dlp") from exc
    try:
        with yt_dlp.YoutubeDL(_base_options()) as ydl:
            info = ydl.extract_info(watch_url(video_id), download=False)
    except (DownloadError, ExtractorError) as exc:
        raise _wrap_download_error(exc) from exc
    with _info_lock:
        for key in [k for k, (t, _) in _info_cache.items() if now - t >= _INFO_TTL]:
            del _info_cache[key]
        while len(_info_cache) >= _INFO_MAX:
            del _info_cache[next(iter(_info_cache))]
        _info_cache[video_id] = (now, info)
    return info


def probe_video(url: str, languages=("zh",), whisper: bool = False) -> str | None:
    """Which of `languages` the video is in and can be loaded for, or None. Raises FetchError on
    other problems. With `whisper`, a video without captions counts too: its language code, or ""
    when the language is unknown and the audio has to decide."""
    info = video_info(parse_video_id(url))
    try:
        return spoken_track(info, languages)[0]
    except FetchError as exc:
        if exc.code != NOT_CHINESE:
            raise
        if whisper and (found := whisper_language(info, languages)):
            return found[0] if found[1] else ""  # "": Whisper will listen and decide
        return None


def _wrap_download_error(exc: Exception) -> FetchError:
    detail = str(exc).replace("ERROR: ", "").strip().splitlines()[-1][:300]
    return FetchError(
        f"yt-dlp could not fetch this video: {detail}", UPDATE_HINT, code=DOWNLOAD_FAILED
    )


def _base_options() -> dict:
    return {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 3,
    }


def _find_subtitle_file(directory: Path, video_id: str, lang: str) -> Path:
    exact = directory / f"{video_id}.{lang}.vtt"
    if exact.is_file():
        return exact
    for candidate in sorted(directory.glob(f"{video_id}.*.vtt")):
        if candidate.name.split(".")[-2] == lang:
            return candidate
    raise FetchError(
        f"yt-dlp did not save the '{lang}' subtitles.",
        "YouTube may be rate limiting subtitle downloads. Wait a minute and retry. " + UPDATE_HINT,
        code=DOWNLOAD_FAILED,
    )


def fetch_video(
    url: str,
    cache_dir: Path,
    languages=("zh",),
    whisper: bool = False,
    replace_auto: bool = False,
) -> VideoData:
    """Fetch video info plus the subtitles in one of `languages` (and, if present, English).

    With `whisper`, a video that has no usable captions in a language the user mines comes back
    with `needs_transcript` set and no subtitles, instead of an error. With `replace_auto` too,
    a video whose best track is YouTube's auto-captions is transcribed as well; manual
    subtitles are always used as they are.
    """
    video_id = parse_video_id(url)
    page = watch_url(video_id)
    work_dir = cache_dir / video_id
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        import yt_dlp
        from yt_dlp.utils import DownloadError, ExtractorError
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise FetchError("yt-dlp is not installed.", "Run: pip install -U yt-dlp") from exc

    info = video_info(video_id)
    manual, auto = info.get("subtitles") or {}, info.get("automatic_captions") or {}
    try:
        lang, spoken = spoken_track(info, languages)
    except FetchError as exc:
        found = whisper_language(info, languages) if whisper and exc.code == NOT_CHINESE else None
        if found is None:
            raise
        return VideoData(
            video_id=video_id,
            title=info.get("title") or video_id,
            duration=info.get("duration"),
            target_vtt="",
            target_source="Whisper",
            channel=str(info.get("channel") or info.get("uploader") or ""),
            lang=found[0],
            needs_transcript=True,
            language_known=found[1],
        )
    if whisper and replace_auto and spoken.is_auto:
        return VideoData(
            video_id=video_id,
            title=info.get("title") or video_id,
            duration=info.get("duration"),
            target_vtt="",
            target_source="Whisper",
            channel=str(info.get("channel") or info.get("uploader") or ""),
            lang=lang,
            needs_transcript=True,
        )
    en = choose_track(manual, auto, EN_MANUAL, EN_AUTO, "en")

    options = _base_options() | {
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": [spoken.lang] + ([en.lang] if en else []),
        "subtitlesformat": "vtt",
        "outtmpl": str(work_dir / "%(id)s.%(ext)s"),
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.extract_info(page, download=True)
    except (DownloadError, ExtractorError) as exc:
        # YouTube often refuses the (optional) English track after sending the main one.
        try:
            _find_subtitle_file(work_dir, video_id, spoken.lang)
        except FetchError:
            raise _wrap_download_error(exc) from exc

    text = _find_subtitle_file(work_dir, video_id, spoken.lang).read_text(encoding="utf-8")
    en_text = None
    if en:
        try:
            en_text = _find_subtitle_file(work_dir, video_id, en.lang).read_text(encoding="utf-8")
        except FetchError:
            en = None  # English is optional; carry on without it

    return VideoData(
        video_id=video_id,
        title=info.get("title") or video_id,
        duration=info.get("duration"),
        target_vtt=text,
        target_source=spoken.label,
        en_vtt=en_text,
        en_source=en.label if en else None,
        channel=str(info.get("channel") or info.get("uploader") or ""),
        lang=lang,
    )


def _download_stream(video_id: str, options: dict) -> None:
    """Download one stream. YouTube answers some downloads with a 403 at random, and a new
    request gets a new address that usually works, so that error is tried again."""
    import yt_dlp
    from yt_dlp.utils import DownloadError, ExtractorError

    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                ydl.extract_info(watch_url(video_id), download=True)
            return
        except (DownloadError, ExtractorError) as exc:
            if attempt == DOWNLOAD_ATTEMPTS or "403" not in str(exc):
                raise _wrap_download_error(exc) from exc
            time.sleep(attempt)


def download_audio(video_id: str, cache_dir: Path) -> Path:
    """Download the best audio-only stream (no re-encoding) and return its path."""
    work_dir = cache_dir / video_id
    work_dir.mkdir(parents=True, exist_ok=True)

    def existing() -> Path | None:
        files = [p for p in work_dir.glob("audio.*") if p.suffix not in (".part", ".ytdl")]
        return files[0] if files else None

    if (found := existing()) is not None:
        return found

    options = _base_options() | {
        # m4a first: it plays in every browser, including Safari, when the
        # YouTube player is blocked and ytmine plays this file itself.
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": str(work_dir / "audio.%(ext)s"),
    }
    _download_stream(video_id, options)
    if (found := existing()) is None:
        raise FetchError(
            "yt-dlp finished but no audio file was saved.", UPDATE_HINT, code=DOWNLOAD_FAILED
        )
    return found


def download_video(video_id: str, cache_dir: Path) -> Path:
    """Download a small video-only stream (360p at most) for screenshots, and return its path.

    Talking-head videos come to a few MB at this size (about 0.4 MB a minute for a 21-minute
    test video); busier videos are larger.
    """
    work_dir = cache_dir / video_id
    work_dir.mkdir(parents=True, exist_ok=True)

    def existing() -> Path | None:
        files = [p for p in work_dir.glob("video.*") if p.suffix not in (".part", ".ytdl")]
        return files[0] if files else None

    if (found := existing()) is not None:
        return found

    options = _base_options() | {
        "format": "bv*[height<=360][ext=mp4]/bv*[height<=360]/wv*",
        "outtmpl": str(work_dir / "video.%(ext)s"),
    }
    _download_stream(video_id, options)
    if (found := existing()) is None:
        raise FetchError(
            "yt-dlp finished but no video file was saved.", UPDATE_HINT, code=DOWNLOAD_FAILED
        )
    return found
