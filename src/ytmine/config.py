"""Where ytmine keeps its files, and the few settings a user can change.

Everything lives in per-user directories chosen by platformdirs, so nothing is
written inside the repository or the install location. Two environment
variables override the defaults (handy for tests and portable installs):

    YTMINE_DATA_DIR   mined history, audio clips, exported decks
    YTMINE_CACHE_DIR  downloaded subtitles and full audio tracks
    YTMINE_CONFIG_DIR config.json and the extension pairing token
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import platformdirs

APP_NAME = "ytmine"
log = logging.getLogger(__name__)

DEFAULT_CARD_TYPES = {
    "listening": False,
    "reading": False,
    "vocab_recognition": False,
    "vocab_production": False,
    "cloze": True,
}
DECK_SPLITS = ("none", "channel", "video")
CLOZE_LAYOUTS = ("single", "multi")  # one sentence per note, or one note per word
MAX_CLOZE_SENTENCES = 12
DEFAULT_AI = {"enabled": False, "provider": "", "base_url": "", "model": "", "api_key": ""}
WHISPER_MODELS = ("auto", "small", "medium", "large-v3-turbo")
DEFAULT_WHISPER = {"enabled": True, "model": "auto", "replace_auto": False}
DEFAULT_CUSTOM_SEND = {"enabled": False, "model": "", "deck": "", "fields": {}}
LANGUAGE_CODES = ("zh", "ja")
DEFAULT_DECK_NAMES = {"zh": "ytmine Mandarin", "ja": "ytmine Japanese"}


@dataclass
class Settings:
    data_dir: Path
    cache_dir: Path
    # The languages the user mines. Empty until they choose on the first run: nothing is
    # downloaded for a language that is not in here.
    languages: list[str] = field(default_factory=lambda: ["zh"])
    padding: float = 0.3  # seconds of audio added before and after each clip
    ankiconnect_url: str = "http://127.0.0.1:8765"
    deck_name: str = DEFAULT_DECK_NAMES["zh"]  # the Chinese deck
    # The same two settings for the other languages, by language code.
    deck_names: dict[str, str] = field(default_factory=dict)
    custom_sends: dict[str, dict] = field(default_factory=dict)
    # Which Anki card types to generate. Listening and Reading are the two sentence cards,
    # Recognition and Production the two vocab cards. Only Cloze is on by default.
    card_types: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_CARD_TYPES))
    deck_split: str = "none"  # none, channel or video: extra subdecks under Sentences
    # Cloze cards: "single" makes one note per mined sentence, "multi" one note per word with
    # up to `cloze_max_sentences` of its sentences, all blanked as the same c1.
    cloze_layout: str = "single"
    cloze_max_sentences: int = 6
    # A still frame from the video on each new card (downloads a small video-only stream).
    screenshots: bool = False
    screenshot_crop: bool = True  # cut off the bottom, where burned-in subtitles would give it away
    # An optional AI provider that picks the dictionary sense that fits the sentence.
    ai: dict = field(default_factory=lambda: dict(DEFAULT_AI))
    # Optional local speech recognition for videos with no captions (needs faster-whisper).
    whisper: dict = field(default_factory=lambda: dict(DEFAULT_WHISPER))
    # Send to Anki into a note type the user already has, instead of ytmine's own .apkg.
    # This one is for Chinese; `custom_sends` has the other languages.
    custom_send: dict = field(default_factory=lambda: dict(DEFAULT_CUSTOM_SEND, fields={}))
    # Imported dictionaries: [{"id", "title", "enabled", "entries", "lang", "roles"}]; files live
    # in data_dir/dictionaries.
    dictionaries: list = field(default_factory=list)
    config_file: Path | None = None  # where changes made in the web UI are saved
    token_file: Path | None = None  # the extension pairing token (None: kept in memory only)

    @property
    def whisper_models_dir(self) -> Path:
        return self.cache_dir / "whisper-models"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def known_path(self) -> Path:
        return self.data_dir / "known_words.json"

    @property
    def fixes_path(self) -> Path:
        return self.data_dir / "caption_fixes.json"

    @property
    def dictionaries_dir(self) -> Path:
        return self.data_dir / "dictionaries"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def history_path(self) -> Path:
        return self.data_dir / "mined_history.json"

    def deck_for(self, lang: str) -> str:
        if lang == "zh":
            return self.deck_name
        return self.deck_names.get(lang) or DEFAULT_DECK_NAMES[lang]

    def set_deck(self, lang: str, name: str) -> None:
        if lang == "zh":
            self.deck_name = name
        else:
            self.deck_names[lang] = name

    def custom_send_for(self, lang: str) -> dict:
        """How Send to Anki fills the user's own note type, for one language. Kept apart so
        that Japanese cards never land in a note type made for Chinese."""
        if lang == "zh":
            return self.custom_send
        return self.custom_sends.get(lang) or dict(DEFAULT_CUSTOM_SEND, fields={})

    def set_custom_send(self, lang: str, value: dict) -> None:
        if lang == "zh":
            self.custom_send = value
        else:
            self.custom_sends[lang] = value

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.cache_dir, self.media_dir, self.exports_dir):
            path.mkdir(parents=True, exist_ok=True)

    @classmethod
    def load(cls) -> Settings:
        """Build settings from the environment plus an optional config.json."""
        data_env = os.environ.get("YTMINE_DATA_DIR")
        cache_env = os.environ.get("YTMINE_CACHE_DIR")
        settings = cls(
            data_dir=Path(data_env) if data_env else platformdirs.user_data_path(APP_NAME, False),
            cache_dir=Path(cache_env)
            if cache_env
            else platformdirs.user_cache_path(APP_NAME, False),
        )
        settings.config_file = config_path()
        settings.token_file = config_path().parent / "pairing_token"
        # A first run has neither settings nor cards, and starts with the language question.
        # Everyone who used ytmine before it had other languages was mining Chinese.
        if not settings.config_file.is_file() and not settings.history_path.is_file():
            settings.languages = []
        settings._apply_config_file(settings.config_file)
        return settings

    def _apply_config_file(self, path: Path) -> None:
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("Ignoring unreadable config file %s: %s", path, exc)
            return
        if not isinstance(data, dict):
            log.warning("Ignoring config file %s: expected a JSON object", path)
            return
        if isinstance(data.get("padding"), (int, float)) and 0 <= data["padding"] <= 5:
            self.padding = float(data["padding"])
        for key in ("ankiconnect_url", "deck_name"):
            if isinstance(data.get(key), str) and data[key].strip():
                setattr(self, key, data[key].strip())
        if isinstance(data.get("languages"), list):
            self.languages = [c for c in LANGUAGE_CODES if c in data["languages"]]
        for lang, name in (data.get("deck_names") or {}).items():
            if lang in LANGUAGE_CODES and isinstance(name, str) and name.strip():
                self.deck_names[lang] = name.strip()
        if data.get("deck_split") in DECK_SPLITS:
            self.deck_split = data["deck_split"]
        if isinstance(data.get("card_types"), dict):
            for key in DEFAULT_CARD_TYPES:
                if isinstance(data["card_types"].get(key), bool):
                    self.card_types[key] = data["card_types"][key]
        if data.get("cloze_layout") in CLOZE_LAYOUTS:
            self.cloze_layout = data["cloze_layout"]
        n = data.get("cloze_max_sentences")
        if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= MAX_CLOZE_SENTENCES:
            self.cloze_max_sentences = n
        for key in ("screenshots", "screenshot_crop"):
            if isinstance(data.get(key), bool):
                setattr(self, key, data[key])
        if isinstance(data.get("ai"), dict):
            for key, default in DEFAULT_AI.items():
                if isinstance(data["ai"].get(key), type(default)):
                    self.ai[key] = data["ai"][key]
        if isinstance(data.get("whisper"), dict):
            given = data["whisper"]
            if isinstance(given.get("enabled"), bool):
                self.whisper["enabled"] = given["enabled"]
            if isinstance(given.get("replace_auto"), bool):
                self.whisper["replace_auto"] = given["replace_auto"]
            if given.get("model") in WHISPER_MODELS:
                self.whisper["model"] = given["model"]
        if isinstance(data.get("custom_send"), dict):
            self.custom_send = _read_custom_send(data["custom_send"])
        for lang, given in (data.get("custom_sends") or {}).items():
            if lang in LANGUAGE_CODES and isinstance(given, dict):
                self.custom_sends[lang] = _read_custom_send(given)
        if isinstance(data.get("dictionaries"), list):
            self.dictionaries = [
                {
                    "id": d["id"],
                    "title": str(d.get("title") or d["id"]),
                    "enabled": d.get("enabled") is not False,
                    "entries": d.get("entries") if isinstance(d.get("entries"), int) else None,
                    "lang": d.get("lang") if d.get("lang") in LANGUAGE_CODES else "zh",
                    "roles": [r for r in d.get("roles") or [] if isinstance(r, str)] or ["terms"],
                }
                for d in data["dictionaries"]
                # The id names a file, so only ids ytmine itself makes are accepted.
                if isinstance(d, dict) and re.fullmatch(r"[0-9a-f]{12}", str(d.get("id")))
            ]

    def save_card_settings(self) -> None:
        """Write the card options back into config.json, keeping any other keys the user set."""
        if self.config_file is None:
            return
        data: dict = {}
        if self.config_file.is_file():
            try:
                loaded = json.loads(self.config_file.read_text(encoding="utf-8"))
                data = loaded if isinstance(loaded, dict) else {}
            except (OSError, ValueError):
                data = {}
        data.update(
            card_types=self.card_types,
            deck_split=self.deck_split,
            deck_name=self.deck_name,
            cloze_layout=self.cloze_layout,
            cloze_max_sentences=self.cloze_max_sentences,
            screenshots=self.screenshots,
            screenshot_crop=self.screenshot_crop,
            ai=self.ai,
            whisper=self.whisper,
            custom_send=self.custom_send,
            custom_sends=self.custom_sends,
            deck_names=self.deck_names,
            languages=self.languages,
            dictionaries=self.dictionaries,
        )
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.config_file.with_name(self.config_file.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.config_file)


def _read_custom_send(given: dict) -> dict:
    out = dict(DEFAULT_CUSTOM_SEND, fields={})
    if isinstance(given.get("enabled"), bool):
        out["enabled"] = given["enabled"]
    for key in ("model", "deck"):
        if isinstance(given.get(key), str):
            out[key] = given[key]
    if isinstance(given.get("fields"), dict):
        out["fields"] = {str(k): v for k, v in given["fields"].items() if isinstance(v, str)}
    return out


def config_path() -> Path:
    override = os.environ.get("YTMINE_CONFIG_DIR")
    base = Path(override) if override else platformdirs.user_config_path(APP_NAME, False)
    return base / "config.json"
