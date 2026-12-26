"""Stintoryx text language (Español / English) — Qt-free, usable from core and tools.

API compatible with the Phase 1 design (draft PR #7): keyed catalogs,
``translate(language, key)``, ``check_catalogs()`` and a Qt
``LanguageController``.

- Catalogs: ``i18n/locales/es_ES.py`` (reference) and ``i18n/locales/en_US.py``.
- Lookup: chosen language -> Spanish -> the key itself; never raises.
- ``tr(key)`` reads the process-wide active language, which the
  ``LanguageController`` (``ui/i18n.py``) sets once at start. A new choice
  is saved and applies on the next start, so the window and chat replies
  always share one language (see docs/IDIOMAS_ES_EN.md).
- The interface language never changes the language AI models reply in.
"""
from __future__ import annotations

import logging
import threading
from string import Formatter
from typing import Any

from stintoryx.i18n.locales import en_US, es_ES

logger = logging.getLogger(__name__)

DEFAULT_LANGUAGE = "es-ES"
SUPPORTED_LANGUAGES = ("es-ES", "en-US")
# Each language is named in itself so a user can always find their own.
LANGUAGE_NAMES = {"es-ES": "Español", "en-US": "English"}

_ES = es_ES.CATALOG
_EN = en_US.CATALOG
CATALOGS = {"es-ES": _ES, "en-US": _EN}

_lock = threading.Lock()
_current = DEFAULT_LANGUAGE


def normalize_language(value: object) -> str:
    """Return a supported code; also accepts "en", "EN", "en_us"... Else Spanish."""
    if not isinstance(value, str):
        return DEFAULT_LANGUAGE
    if value in SUPPORTED_LANGUAGES:
        return value
    prefix = value.strip().lower().replace("_", "-").split("-", 1)[0]
    for code in SUPPORTED_LANGUAGES:
        if code.lower().startswith(prefix + "-") and prefix:
            return code
    return DEFAULT_LANGUAGE


def translate(language: object, key: str, **values: Any) -> str:
    """Text for ``key`` in ``language``; Spanish then the key as fallback."""
    catalog = CATALOGS[normalize_language(language)]
    template = catalog.get(key)
    if template is None:
        template = _ES.get(key)
        if template is None:
            logger.warning("i18n: missing key %r", key)
            return key
    if not values:
        return template
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError, AttributeError) as exc:
        logger.warning("i18n: cannot format %r (%s)", key, exc)
        return template


def current_language() -> str:
    with _lock:
        return _current


def set_current_language(language: object) -> str:
    """Set the process-wide active language. Returns the code applied."""
    global _current
    code = normalize_language(language)
    with _lock:
        _current = code
    return code


def tr(key: str, **values: Any) -> str:
    """Translate into the active interface language."""
    return translate(current_language(), key, **values)


def has_key(key: str) -> bool:
    return key in _ES


def check_catalogs() -> list[str]:
    """Validate keys and placeholder names of every catalog against Spanish."""
    def fields(value: str) -> set[str]:
        return {name for _, name, _, _ in Formatter().parse(value) if name is not None}

    issues = []
    expected = set(_ES)
    for locale, catalog in CATALOGS.items():
        issues += [f"{locale}: missing {k}" for k in sorted(expected - set(catalog))]
        issues += [f"{locale}: unexpected {k}" for k in sorted(set(catalog) - expected)]
        for key in sorted(expected & set(catalog)):
            value = catalog[key]
            if not isinstance(value, str) or not value.strip():
                issues.append(f"{locale}: empty value for {key}")
                continue
            try:
                if fields(value) != fields(_ES[key]):
                    issues.append(f"{locale}: placeholders mismatch for {key}")
            except ValueError:
                issues.append(f"{locale}: malformed placeholders for {key}")
    return issues
