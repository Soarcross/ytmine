"""Language registry. Add new languages here.

Modules are imported only when their language is used, so someone who learns one language
never loads another one's libraries or data.
"""

from __future__ import annotations

from importlib import import_module

from ytmine.lang.base import ClozeParts, Language

# code -> (module, class)
_REGISTRY: dict[str, tuple[str, str]] = {
    "zh": ("ytmine.lang.zh", "Chinese"),
    "ja": ("ytmine.lang.ja", "Japanese"),
}
_INSTANCES: dict[str, Language] = {}

LANGUAGES = {"zh": "Mandarin Chinese", "ja": "Japanese"}

__all__ = ["LANGUAGES", "ClozeParts", "Language", "get_language"]


def get_language(code: str = "zh") -> Language:
    """Return the (cached) language module for `code`."""
    if code not in _REGISTRY:
        known = ", ".join(sorted(_REGISTRY))
        raise ValueError(f"Unsupported language '{code}'. Available: {known}")
    if code not in _INSTANCES:
        module, name = _REGISTRY[code]
        _INSTANCES[code] = getattr(import_module(module), name)()
    return _INSTANCES[code]
