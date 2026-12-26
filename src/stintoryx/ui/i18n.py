"""Stintoryx interface language: Qt ``LanguageController`` on top of the ``i18n`` package.

The catalogs and lookup (``translate``, ``tr``, ``check_catalogs``...) live in
``i18n/`` so core services can translate chat replies without importing Qt.
They are re-exported here so UI code keeps using ``stintoryx.ui.i18n``.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject

from stintoryx.i18n import (  # noqa: F401  (re-exported for the UI)
    CATALOGS,
    DEFAULT_LANGUAGE,
    LANGUAGE_NAMES,
    SUPPORTED_LANGUAGES,
    check_catalogs,
    current_language,
    has_key,
    normalize_language,
    set_current_language,
    tr,
    translate,
)

if TYPE_CHECKING:
    from stintoryx.core.settings_service import SettingsService


class LanguageController(QObject):
    """Owns the interface language, persisted as ``ui_language`` in SettingsService.

    The language is fixed for the whole run: a new choice is saved and applies
    on the next start, so the window and chat replies never mix languages.
    """

    def __init__(self, settings: "SettingsService", parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings
        self._language = set_current_language(settings.get("ui_language", DEFAULT_LANGUAGE))

    @property
    def language(self) -> str:
        """The language this run uses."""
        return self._language

    @property
    def saved_language(self) -> str:
        """The language the next start will use."""
        return normalize_language(self._settings.get("ui_language", DEFAULT_LANGUAGE))

    def set_language(self, language: str) -> bool:
        """Save the choice for the next start; the running UI is not changed."""
        if language not in SUPPORTED_LANGUAGES:
            return False
        self._settings.set("ui_language", language)
        return True

    def tr(self, key: str, **values: Any) -> str:
        return translate(self._language, key, **values)
