"""Optional local speech recognition (faster-whisper) for videos with no usable captions.

Nothing here imports faster_whisper until a transcription starts. A `Job` collects the lines
while the recognition runs, so the page can show them as they arrive. `Whisper` runs one job at
a time on a worker thread; the model itself sits behind `FasterWhisperBackend`, which tests
replace with a fake.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ytmine.subtitles import Line

log = logging.getLogger(__name__)

MODELS = ("auto", "small", "medium", "large-v3-turbo")
DEFAULT_SETTINGS = {"enabled": True, "model": "auto"}
SOURCE = "Whisper"
SOURCE_SAVED = "Whisper (saved)"

# Prompts steer the output towards punctuated, simplified Chinese and punctuated Japanese.
PROMPTS = {"zh": "以下是普通话的句子，使用简体中文。", "ja": "以下は日本語の文です。"}

# Lines Whisper makes up on silence or music. These are credits from its training data.
_HALLUCINATIONS = re.compile(
    r"字幕由.*(提供|制作)|字幕.*志愿者|请不吝点赞|优优独播剧场|Amara\.org|"
    r"明镜与点点栏目|ご視聴ありがとう|チャンネル登録|Subtitles by|Thanks for watching",
    re.I,
)
# Polite endings that are real speech in the middle of a video but invented at its end.
_SIGN_OFF = re.compile(
    r"ご視聴ありがとうございました|ありがとうございました|谢谢观看|感谢观看|谢谢大家|谢谢收看"
)


_SENTENCE_END = tuple("。！？!?；;…﹒")
_COMMA = tuple("，、,﹐﹑")
MAX_SENTENCE_SECONDS = 8.0
MIN_PIECE_SECONDS = 1.0
GAP_SPLIT_SECONDS = 1.0


def split_words(words) -> list[tuple[float, float, str]]:
    """Cut one long recognised segment into sentence-sized pieces using word timestamps.

    Whisper often returns 20 to 30 seconds as one segment, too long for a card. Pieces end at
    sentence punctuation, at a long pause, or at a comma once they pass MAX_SENTENCE_SECONDS.
    A piece shorter than MIN_PIECE_SECONDS carries on into the next one.
    """
    pieces: list[tuple[float, float, str]] = []
    text, start, end = "", None, 0.0

    def flush() -> None:
        nonlocal text, start
        if text.strip() and start is not None:
            pieces.append((start, end, text.strip()))
        text, start = "", None

    for word in words:
        if start is not None and word.start - end > GAP_SPLIT_SECONDS:
            flush()
        if start is None:
            start = word.start
        text += word.word
        end = word.end
        piece = text.strip()
        long_enough = end - start >= MIN_PIECE_SECONDS
        if piece.endswith(_SENTENCE_END) and long_enough:
            flush()
        elif piece.endswith(_COMMA) and end - start >= MAX_SENTENCE_SECONDS:
            flush()
    flush()
    return pieces


class WhisperError(Exception):
    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.code = code


# -- model choice ---------------------------------------------------------------------------


def resolve_model(setting: str, device: str) -> str:
    """The model to load: "auto" is the best one that runs faster than playback here."""
    if setting == "auto":
        return "large-v3-turbo" if device == "cuda" else "small"
    return setting


def compute_type(device: str) -> str:
    return "float16" if device == "cuda" else "int8"


# -- cleaning segments ----------------------------------------------------------------------


def _norm(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?…「」]+", "", text)


class Cleaner:
    """Turns recognised segments into lines, one at a time, dropping the usual junk.

    A sign-off such as ご視聴ありがとうございました is held back until the next segment: when it
    is the last one it is Whisper's habit on silence, otherwise it was really said.
    """

    def __init__(self) -> None:
        self._previous = ""
        self._held: tuple[float, float, str] | None = None

    def feed(self, start: float, end: float, text: str) -> list[Line]:
        out: list[Line] = []
        if self._held is not None:
            held, self._held = self._held, None
            out.extend(self._accept(*held))
        text = " ".join((text or "").split())
        if not text or _HALLUCINATIONS.search(text) or not _norm(text):
            return out
        if _SIGN_OFF.search(text) and len(_norm(text)) < 20:
            self._held = (start, end, text)
            return out
        out.extend(self._accept(start, end, text))
        return out

    def finish(self) -> list[Line]:
        """Drop the held sign-off: Whisper makes it up at the end of a video."""
        self._held = None
        return []

    def _accept(self, start: float, end: float, text: str) -> list[Line]:
        key = _norm(text)
        if key == self._previous:
            return []
        self._previous = key
        return [Line(start, max(end, start), text)]


# -- the engine -----------------------------------------------------------------------------


def _nvidia_bin_dirs() -> list[str]:
    """The `bin` folders of pip-installed cuBLAS and cuDNN (nvidia-*-cu12 wheels)."""
    try:
        spec = importlib.util.find_spec("nvidia")
    except (ImportError, ValueError):
        return []
    if spec is None or not spec.submodule_search_locations:
        return []
    found = []
    for base in spec.submodule_search_locations:
        for sub in sorted(Path(base).glob("*/bin")):
            if sub.is_dir():
                found.append(str(sub))
    return found


def prepare_cuda_dlls() -> None:
    """Windows: let CTranslate2 find the cuBLAS and cuDNN DLLs that pip installed."""
    if sys.platform != "win32":
        return
    for folder in _nvidia_bin_dirs():
        try:
            os.add_dll_directory(folder)
        except (OSError, AttributeError):
            pass
        if folder not in os.environ.get("PATH", ""):
            os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")


@dataclass
class Segment:
    start: float
    end: float
    text: str


class FasterWhisperBackend:
    """The real thing. Everything that touches faster_whisper or ctranslate2 is in here."""

    def __init__(self) -> None:
        self._available: bool | None = None
        self._cuda: bool | None = None
        self._model = None
        self._loaded: tuple[str, str] | None = None  # (model name, device)

    def available(self) -> bool:
        if self._available is None:
            try:
                self._available = importlib.util.find_spec("faster_whisper") is not None
            except (ImportError, ValueError):
                self._available = False
        return self._available

    def device(self) -> str:
        """ "cuda" when CTranslate2 sees an NVIDIA GPU, else "cpu". Loads no model."""
        if self._cuda is None:
            self._cuda = False
            if self.available():
                prepare_cuda_dlls()
                try:
                    import ctranslate2

                    self._cuda = ctranslate2.get_cuda_device_count() > 0
                except Exception:  # noqa: BLE001 - a broken install means "no GPU"
                    log.exception("could not ask CTranslate2 for a GPU")
        return "cuda" if self._cuda else "cpu"

    def model_cached(self, name: str, root: Path) -> bool:
        try:
            from faster_whisper.utils import download_model

            download_model(name, cache_dir=str(root), local_files_only=True)
            return True
        except Exception:  # noqa: BLE001
            return False

    def load(
        self,
        setting: str,
        root: Path,
        report: Callable[[str], None],
        force_cpu: bool = False,
    ) -> tuple[str, str]:
        """Load (and, the first time, download) the model. Returns (device, model name)."""
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model

        device = "cpu" if force_cpu else self.device()
        attempts = [device] if device == "cpu" else ["cuda", "cpu"]
        last: Exception | None = None
        for dev in attempts:
            name = resolve_model(setting, dev)
            if self._loaded == (name, dev):
                return dev, name
            try:
                report("loading_model" if self.model_cached(name, root) else "downloading_model")
                path = download_model(name, cache_dir=str(root))
                report("loading_model")
                self._model = None  # free the old one before the new one takes its memory
                self._model = WhisperModel(path, device=dev, compute_type=compute_type(dev))
                self._loaded = (name, dev)
                return dev, name
            except Exception as exc:  # noqa: BLE001
                last = exc
                if dev == "cuda":
                    log.warning("could not load %s on the GPU, using the CPU: %s", name, exc)
                    self._cuda = False
        raise WhisperError(f"Could not load the speech model: {last}") from last

    def load_audio(self, path: Path):
        from faster_whisper import decode_audio

        return decode_audio(str(path), sampling_rate=16000)

    def detect(self, audio, languages: tuple[str, ...]) -> str | None:
        """The mined language the first 30 seconds are in, or None if it is another one."""
        _, _, probs = self._model.detect_language(audio[: 30 * 16000])
        best = max(probs, key=lambda p: p[1])[0] if probs else None
        codes = {"zh": ("zh", "yue"), "ja": ("ja",)}
        for lang in languages:
            if best in codes.get(lang, (lang,)):
                return lang
        return None

    def transcribe(
        self, audio, language: str, device: str
    ) -> tuple[Iterator[Segment], float | None]:
        segments, info = self._model.transcribe(
            audio,
            language=language,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            word_timestamps=True,
            condition_on_previous_text=False,
            beam_size=5 if device == "cuda" else 1,
            initial_prompt=PROMPTS.get(language),
        )

        def generate() -> Iterator[Segment]:
            for seg in segments:
                words = getattr(seg, "words", None)
                pieces = split_words(words) if words else []
                if len(pieces) > 1 and seg.end - seg.start > MAX_SENTENCE_SECONDS / 2:
                    for start, end, text in pieces:
                        yield Segment(start, end, text)
                else:
                    yield Segment(seg.start, seg.end, seg.text)

        return generate(), getattr(info, "duration", None)


# -- jobs -----------------------------------------------------------------------------------


@dataclass
class Job:
    """One video's transcription. `lines` is the list the page's video uses, filled as it runs."""

    video_id: str
    fix: Callable[[Line, int], None] | None = None  # applied to each new line, under the lock
    state: str = "waiting_audio"
    error: str | None = None
    error_code: str | None = None
    done_seconds: float = 0.0
    duration: float | None = None
    device: str | None = None
    language: str | None = None
    lines: list[Line] = field(default_factory=list)
    originals: dict[int, str] = field(default_factory=dict)  # fixed index -> recognised text
    lock: threading.RLock = field(default_factory=threading.RLock)
    started: bool = False
    on_language: Callable[[str], None] | None = None

    @property
    def running(self) -> bool:
        return self.state not in ("done", "error")

    def add(self, line: Line) -> None:
        with self.lock:
            if self.fix is not None:
                self.fix(line, len(self.lines))
            self.lines.append(line)

    def fail(self, message: str, code: str | None = None) -> None:
        self.error, self.error_code, self.state = message, code, "error"

    def tail(self, start: int) -> list[Line]:
        with self.lock:
            return self.lines[start:]


def cache_file(cache_dir: Path, video_id: str, model: str) -> Path:
    return Path(cache_dir) / video_id / f"whisper-{model}.json"


def read_transcript(path: Path) -> tuple[list[Line], str | None] | None:
    """(lines, language) from a saved transcript, or None if there is none or it is damaged."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        lines = [Line(float(d["start"]), float(d["end"]), str(d["text"])) for d in data["lines"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    language = data.get("language")
    return lines, language if isinstance(language, str) else None


def write_transcript(path: Path, job: Job, model: str) -> None:
    with job.lock:
        rows = [
            {
                "start": round(ln.start, 3),
                "end": round(ln.end, 3),
                "text": job.originals.get(i, ln.text),
            }
            for i, ln in enumerate(job.lines)
        ]
    data = {"version": 1, "model": model, "language": job.language, "lines": rows}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


class Whisper:
    """Runs transcriptions one at a time and keeps the jobs by video id."""

    def __init__(self, backend=None) -> None:
        self.backend = backend or FasterWhisperBackend()
        self._jobs: dict[str, Job] = {}
        self._jobs_lock = threading.Lock()
        self._run_lock = threading.Lock()

    def available(self) -> bool:
        return self.backend.available()

    def device(self) -> str | None:
        return self.backend.device() if self.available() else None

    def model_name(self, setting: str) -> str:
        return resolve_model(setting, self.device() or "cpu")

    def job(self, video_id: str) -> Job | None:
        with self._jobs_lock:
            return self._jobs.get(video_id)

    def job_for(self, video_id: str, fix=None) -> Job:
        """The video's running or finished job, or a new one (a failed job is replaced)."""
        with self._jobs_lock:
            job = self._jobs.get(video_id)
            if job is None or job.state == "error":
                job = self._jobs[video_id] = Job(video_id, fix=fix)
            return job

    def start(
        self,
        job: Job,
        audio: Path,
        languages: tuple[str, ...],
        setting: str,
        models_dir: Path,
        cache_dir: Path,
        language: str | None = None,
    ) -> None:
        """Begin on a worker thread. Does nothing if this job already began."""
        with job.lock:
            if job.started:
                return
            job.started = True
            job.language = language or job.language
        threading.Thread(
            target=self._work,
            args=(job, audio, languages, setting, models_dir, cache_dir),
            daemon=True,
        ).start()

    def _work(self, job, audio, languages, setting, models_dir, cache_dir) -> None:
        with self._run_lock:  # a second video waits here, still "waiting_audio"
            try:
                self._transcribe(job, audio, languages, setting, models_dir, cache_dir)
            except WhisperError as exc:
                job.fail(exc.message, exc.code)
            except Exception as exc:  # noqa: BLE001 - tell the user instead of dying silently
                log.exception("transcription failed")
                job.fail(f"Speech recognition failed: {exc}")

    def _transcribe(self, job, audio, languages, setting, models_dir, cache_dir) -> None:
        backend = self.backend
        job.state = "loading_model"
        device, model = backend.load(setting, models_dir, lambda s: setattr(job, "state", s))
        job.device = device
        job.state = "running"
        samples = backend.load_audio(audio)
        language = job.language
        if language is None:
            language = backend.detect(samples, tuple(languages))
            if language is None:
                raise WhisperError(
                    "This video does not seem to be in a language you mine.", "not_chinese"
                )
            job.language = language
        if job.on_language:
            job.on_language(language)

        segments, duration = backend.transcribe(samples, language, device)
        job.duration = duration
        cleaner = Cleaner()
        try:
            first = next(segments, None)
        except Exception as exc:  # noqa: BLE001 - CUDA libraries often fail only here
            if device != "cuda":
                raise
            log.warning("transcribing on the GPU failed, using the CPU: %s", exc)
            device, model = backend.load(
                setting, models_dir, lambda s: setattr(job, "state", s), force_cpu=True
            )
            job.device, job.state = device, "running"
            segments, duration = backend.transcribe(samples, language, device)
            job.duration = duration
            first = next(segments, None)

        def emit(seg: Segment) -> None:
            job.done_seconds = max(job.done_seconds, seg.end)
            for line in cleaner.feed(seg.start, seg.end, seg.text):
                job.add(line)

        if first is not None:
            emit(first)
        for seg in segments:
            emit(seg)
        cleaner.finish()
        try:
            write_transcript(cache_file(cache_dir, job.video_id, model), job, model)
        except OSError:
            log.exception("could not save the transcript")
        if job.duration:
            job.done_seconds = job.duration
        job.state = "done"


default = Whisper()
