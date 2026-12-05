"""Tiny translation layer: ``t("menu.start")`` -> text in the current language."""

from game.lang import en, sr

TABLES = {"en": en.STRINGS, "sr": sr.STRINGS}
LANGUAGE_NAMES = {"en": "English", "sr": "Srpski"}

_current = "en"


def set_language(code: str) -> None:
    global _current
    _current = code if code in TABLES else "en"


def get_language() -> str:
    return _current


def t(key: str, /, **kwargs) -> str:
    """Translate ``key``; falls back to English, then to the key itself."""
    text = TABLES.get(_current, {}).get(key)
    if text is None:
        text = TABLES["en"].get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return text
    return text
