"""Optional AI step: pick the dictionary sense that fits the sentence a word was mined from.

The dictionary lists a word's senses in a fixed order, so a card would otherwise lead with
whatever sense comes first. Given the sentence, the word and the numbered senses, a language
model picks the one that fits (or writes a short gloss if none does), the reading used here,
and a hint of up to three words for the cloze blank.

Off unless the user sets up a provider. Most providers speak the OpenAI chat-completions
format (OpenAI, OpenRouter, Gemini's compatible endpoint, DeepSeek, Qwen, Ollama, LM Studio);
Anthropic has its own Messages API. Only the standard library is used for HTTP.

The sentence and the word are sent to the provider the user chose. A local model (Ollama,
LM Studio) keeps them on the machine.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger(__name__)
PROMPT_VERSION = 1
TIMEOUT = 45  # seconds; local models on a CPU can be slow

# Starting points for the settings form. Model names are suggestions the user can change.
PROVIDERS = {
    "openai": {"label": "OpenAI", "kind": "openai", "base_url": "https://api.openai.com/v1",
               "model": "gpt-4.1-mini", "key": True},
    "anthropic": {"label": "Anthropic (Claude)", "kind": "anthropic",
                  "base_url": "https://api.anthropic.com/v1", "model": "claude-haiku-5-5",
                  "key": True},
    "gemini": {"label": "Google Gemini", "kind": "openai",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "model": "gemini-2.5-flash-lite", "key": True},
    "openrouter": {"label": "OpenRouter (many models, one key)", "kind": "openai",
                   "base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-4.1-mini",
                   "key": True},
    "deepseek": {"label": "DeepSeek", "kind": "openai", "base_url": "https://api.deepseek.com",
                 "model": "deepseek-chat", "key": True},
    "qwen": {"label": "Qwen (Alibaba Model Studio)", "kind": "openai",
             "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
             "model": "qwen-flash", "key": True},
    "ollama": {"label": "Ollama (on this computer)", "kind": "openai",
               "base_url": "http://localhost:11434/v1", "model": "qwen3:8b", "key": False},
    "lmstudio": {"label": "LM Studio (on this computer)", "kind": "openai",
                 "base_url": "http://localhost:1234/v1", "model": "", "key": False},
    "custom": {"label": "Other (OpenAI-compatible)", "kind": "openai", "base_url": "",
               "model": "", "key": False},
}  # fmt: skip

SYSTEM = (
    "You help a language learner make flashcards. Given a sentence, one word in it, "
    "and that word's dictionary senses, decide which sense the word has in this sentence. "
    "Answer with one JSON object and nothing else."
)


class AIError(Exception):
    """The provider could not be reached, refused, or answered something unusable."""


@dataclass(frozen=True)
class Provider:
    kind: str  # openai or anthropic
    base_url: str
    model: str
    api_key: str = ""

    @classmethod
    def from_settings(cls, ai: dict) -> Provider | None:
        if not ai.get("enabled") or not ai.get("base_url") or not ai.get("model"):
            return None
        preset = PROVIDERS.get(ai.get("provider", ""), PROVIDERS["custom"])
        return cls(preset["kind"], ai["base_url"].rstrip("/"), ai["model"], ai.get("api_key", ""))


def check_base_url(url: str) -> str | None:
    """An error message if `url` is not a usable provider address, else None.

    https anywhere, or plain http to this computer only (local models)."""
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return None
    if parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1"):
        return None
    return "Use an https:// address, or http://localhost for a model on this computer."


# -- the prompt ---------------------------------------------------------------------------


# language -> its name, the JSON key for the reading, and what a reading is there
PROMPT_WORDS = {
    "zh": ("Mandarin Chinese", "pinyin", "pinyin"),
    "ja": ("Japanese", "reading", "reading in hiragana"),
}


def senses(entries: list[dict]) -> list[tuple[str, str]]:
    """Every (reading, definition) from the dictionary entries, numbered in prompt order."""
    return [(e["reading"], d) for e in entries for d in e.get("definitions", [])][:24]


def build_prompt(
    sentence: str, word: str, offset: int | None, entries: list[dict], lang: str = "zh"
) -> str:
    name, key, kind = PROMPT_WORDS[lang]
    numbered = "\n".join(f"{i}. {r}: {d}" for i, (r, d) in enumerate(senses(entries)))
    readings = ", ".join(dict.fromkeys(e["reading"] for e in entries)) or "(none listed)"
    where = f" (character offset {offset})" if offset is not None else ""
    return (
        f"Language: {name}\n"
        f"Sentence: {sentence}\n"
        f"Word: {word}{where}\n"
        f"Dictionary senses:\n{numbered or '(the dictionary has no entry)'}\n"
        f"Readings in the dictionary: {readings}\n\n"
        "Reply with JSON only, in this shape:\n"
        '{"sense": <number of the listed sense that fits, or -1>, '
        '"gloss": "<the meaning here, in English, at most 8 words>", '
        '"hint": "<at most 3 English words that point to the word without giving it away>", '
        f'"{key}": "<the {kind} of the word\'s dictionary form as used in this sentence>", '
        '"note": "<optional: one short sentence on register or a likely misreading, else empty>"}\n'
        "Pick a listed sense when one fits. Use -1 only if none does. "
        f"The {key} must be one of the listed readings when there are any."
    )


# -- talking to the provider --------------------------------------------------------------


def _post(url: str, headers: dict, body: dict) -> dict:
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise AIError(f"The provider answered {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AIError(f"Could not reach the provider: {exc}") from exc
    except ValueError as exc:
        raise AIError("The provider's answer was not JSON.") from exc


def complete(provider: Provider, prompt: str) -> str:
    """Send one prompt and return the model's text."""
    if provider.kind == "anthropic":
        data = _post(
            f"{provider.base_url}/messages",
            {"x-api-key": provider.api_key, "anthropic-version": "2023-06-01"},
            {
                "model": provider.model,
                "max_tokens": 400,
                "system": SYSTEM,
                "messages": [{"role": "user", "content": prompt}],
            },
        )
        try:
            return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError) as exc:
            raise AIError("Unexpected answer from Anthropic.") from exc
    headers = {"Authorization": f"Bearer {provider.api_key}"} if provider.api_key else {}
    data = _post(
        f"{provider.base_url}/chat/completions",
        headers,
        {
            "model": provider.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": prompt},
            ],
        },
    )
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise AIError("Unexpected answer from the provider.") from exc


def _strip_marks(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def parse_answer(text: str, entries: list[dict]) -> dict:
    """Check the model's JSON and turn it into a `target_sense` record. Raises AIError."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)  # reasoning models
    match = re.search(r"\{.*\}", text, flags=re.S)
    if not match:
        raise AIError("The model did not answer with JSON.")
    try:
        data = json.loads(match.group(0))
    except ValueError as exc:
        raise AIError("The model's JSON could not be read.") from exc
    if not isinstance(data, dict):
        raise AIError("The model's JSON was not an object.")
    listed = senses(entries)
    index = data.get("sense", -1)
    if not isinstance(index, int) or isinstance(index, bool) or not -1 <= index < len(listed):
        index = -1

    def short(key: str, limit: int) -> str:
        value = data.get(key)
        return " ".join(value.split())[:limit] if isinstance(value, str) else ""

    gloss, hint, note = short("gloss", 80), short("hint", 40), short("note", 200)
    if len(hint.split()) > 3:
        hint = " ".join(hint.split()[:3])
    readings = list(dict.fromkeys(e["reading"] for e in entries))
    pinyin = short("pinyin", 40) or short("reading", 40)
    if readings:
        # Only accept a reading the dictionary has, so a made-up pronunciation never lands.
        found = {_strip_marks(r): r for r in readings}
        pinyin = found.get(_strip_marks(pinyin), listed[index][0] if index >= 0 else "")
    if index < 0 and not gloss:
        raise AIError("The model picked no sense and gave no meaning.")
    return {
        "sense": index,
        "definition": listed[index][1] if index >= 0 else gloss,
        "gloss": gloss,
        "hint": hint,
        "pinyin": pinyin,
        "note": note,
    }


# -- cache and the public entry point -----------------------------------------------------


class SenseCache:
    """Answers kept on disk, so mining or exporting again never pays twice."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        try:
            self._data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(self._data, dict):
                self._data = {}
        except (OSError, ValueError):
            self._data = {}

    def get(self, key: str) -> dict | None:
        return self._data.get(key)

    def put(self, key: str, value: dict) -> None:
        with self._lock:
            self._data[key] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)


def cache_key(provider: Provider, sentence: str, word: str, offset, entries: list[dict]) -> str:
    raw = json.dumps(
        [PROMPT_VERSION, provider.kind, provider.base_url, provider.model, sentence, word, offset,
         senses(entries)],
        ensure_ascii=False,
    )  # fmt: skip
    return hashlib.sha256(raw.encode()).hexdigest()


def pick_sense(
    provider: Provider,
    sentence: str,
    word: str,
    offset: int | None,
    entries: list[dict],
    cache: SenseCache | None = None,
    send=complete,
    lang: str = "zh",
) -> dict:
    """The sense of `word` in `sentence`, as a `target_sense` record. Raises AIError."""
    key = cache_key(provider, sentence, word, offset, entries)
    if cache is not None and (hit := cache.get(key)) is not None:
        return hit
    prompt = build_prompt(sentence, word, offset, entries, lang)
    result = parse_answer(send(provider, prompt), entries)
    result["source"] = provider.model
    if cache is not None:
        cache.put(key, result)
    return result


# -- "describe the card you want" ----------------------------------------------------------

FORMAT_KEYS = ("listening", "reading", "vocab_recognition", "vocab_production", "cloze")
FORMAT_PROMPT = """A learner describes the Anki cards they want from sentences mined
from YouTube videos. Choose settings for them from what ytmine can make:

- listening: front plays the clip and shows the sentence with the word blanked; back has
  the full sentence, its reading, meaning and English.
- reading: front shows the sentence with the word highlighted; back adds audio and details.
- vocab_recognition: one card per word: the word on the front, meaning and examples behind.
- vocab_production: one card per word: the meaning and a blanked sentence on the front,
  the word behind.
- cloze: an Anki cloze card: the sentence with the word as {{{{c1::word::hint}}}} on the front
  (plus the lines around it, and a screenshot if those are on); audio, reading, meaning and
  notes behind. cloze_layout "single" makes one card per sentence; "multi" puts every
  sentence mined for a word on one card, all blanked the same way.
- screenshots: a still frame from the video on each card (needs a small video download).

The learner wrote:
\"\"\"{description}\"\"\"

Reply with JSON only:
{{"card_types": {{"listening": bool, "reading": bool, "vocab_recognition": bool,
"vocab_production": bool, "cloze": bool}}, "cloze_layout": "single" or "multi",
"screenshots": bool, "explanation": "<two short sentences, to the learner>"}}
Turn on only what they asked for or clearly need. Keep at least one card type on."""


def recommend_format(provider: Provider, description: str, send=complete) -> dict:
    """Settings that match a plain-language description of the cards someone wants."""
    text = send(provider, FORMAT_PROMPT.format(description=description[:1500]))
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    match = re.search(r"\{.*\}", text, flags=re.S)
    try:
        data = json.loads(match.group(0)) if match else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("card_types"), dict):
        raise AIError("The model's answer could not be read. Try again, or pick a preset.")
    types = {k: data["card_types"].get(k) is True for k in FORMAT_KEYS}
    if not any(types.values()):
        raise AIError("The model switched every card type off. Try describing it again.")
    layout = (
        data.get("cloze_layout") if data.get("cloze_layout") in ("single", "multi") else "single"
    )
    explanation = data.get("explanation") if isinstance(data.get("explanation"), str) else ""
    return {
        "card_types": types,
        "cloze_layout": layout,
        "screenshots": data.get("screenshots") is True,
        "explanation": " ".join(explanation.split())[:400],
    }
