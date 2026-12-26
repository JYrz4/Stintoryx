"""Stintoryx main window: Race Engineer (the product), PC performance and Settings."""
from __future__ import annotations

import logging
import logging.handlers
import sys

from stintoryx.core.paths import APP_NAME, USER_DIR
from stintoryx.core.version import VERSION

log = logging.getLogger('stintoryx')


def _setup_logging() -> None:
    folder = USER_DIR / 'logs'
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(folder / 'stintoryx.log', maxBytes=2_000_000, backupCount=3,
                                                   encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s'))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def run(argv) -> int:
    _setup_logging()
    log.info('%s %s starting (data: %s)', APP_NAME, VERSION, USER_DIR)
    from PySide6.QtWidgets import QApplication

    app = QApplication([sys.argv[0]])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setApplicationVersion(VERSION)
    if sys.platform == 'win32':
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f'{APP_NAME}.App')
        except (AttributeError, OSError):
            pass
    if '--classic-ui' in argv:
        from stintoryx.ui.theme import APP_STYLESHEET
        from stintoryx.ui.stintoryx_window import MainWindow
        app.setStyleSheet(APP_STYLESHEET)
        window = MainWindow()
    else:
        from stintoryx.ui.studio.skin import COLORS
        from stintoryx.ui.studio.window import StudioWindow
        from stintoryx.ui.theme import build_stylesheet
        app.setStyle('Fusion')
        app.setStyleSheet(build_stylesheet(COLORS))
        window = StudioWindow()
    window.show()
    from PySide6.QtCore import QTimer
    QTimer.singleShot(0, window.maybe_welcome)
    code = app.exec()
    log.info('%s exit %s', APP_NAME, code)
    return code
