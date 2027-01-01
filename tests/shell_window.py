"""The classic Stintoryx window with a fake PC monitor, for the page tests that need the real shell around them."""
from __future__ import annotations


class _NoMonitor:
    def start(self):
        pass

    def stop(self):
        pass


def build_window(tmp, language: str):
    from stintoryx.core.settings_service import SettingsService
    from stintoryx.ui import i18n
    from stintoryx.ui.stintoryx_window import MainWindow
    settings = SettingsService(path=tmp / f'settings-{language}.json')
    settings.set('ui_language', language)
    settings.set('race_catalog_lmu_auto_watch', True)   # never watch the real LMU folder from here
    i18n.set_current_language(language)
    window = MainWindow(settings=settings, monitor_factory=lambda _settings: _NoMonitor())
    window.resize(1280, 820)
    window.show()
    return window


def apply_theme(app, theme: str):
    from stintoryx.ui.appearance import palette
    from stintoryx.ui.theme import build_stylesheet
    app.setStyleSheet(build_stylesheet(palette(theme), theme_id=theme))
