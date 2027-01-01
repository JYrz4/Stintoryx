"""Stintoryx main window: side navigation over Engineer (the Race Engineer view), PC performance and Settings."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton, QScrollArea, QStackedWidget,
                               QVBoxLayout, QWidget)

from stintoryx.core.paths import APP_DIR, APP_NAME, UI_ASSETS, USER_DIR
from stintoryx.core.settings_service import SettingsService
from stintoryx.core.version import VERSION
from stintoryx.ui.i18n import LanguageController
from stintoryx.ui.stintoryx_texts import text
from stintoryx.ui.theme import COLORS

log = logging.getLogger(__name__)
ICON = UI_ASSETS / 'stintoryx.ico'
FIRST_RUN_KEY = 'stintoryx_welcomed'

SHELL_QSS = f"""
#NavRail {{ background:{COLORS['bg_panel']}; border-right:1px solid {COLORS['border']}; }}
#Brand {{ font-size:18px; font-weight:700; color:{COLORS['text']}; }}
#Tagline, #Note {{ color:{COLORS['text_dim']}; }}
QPushButton#NavItem {{ text-align:left; padding:10px 14px; border:none; border-radius:8px;
    color:{COLORS['text_dim']}; background:transparent; font-size:14px; }}
QPushButton#NavItem:hover {{ background:{COLORS['bg_hover']}; color:{COLORS['text']}; }}
QPushButton#NavItem:checked {{ background:{COLORS['bg_active']}; color:{COLORS['text']};
    border-left:3px solid {COLORS['accent']}; }}
#Section {{ background:{COLORS['bg_panel']}; border:1px solid {COLORS['border']}; border-radius:10px; }}
#SectionTitle {{ font-size:15px; font-weight:600; }}
#PageTitle {{ font-size:22px; font-weight:700; }}
#Version {{ color:{COLORS['text_dim']}; font-size:11px; }}
"""


def _open(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True) if not path.suffix else None
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _section(title: str, note: str = '') -> tuple:
    box = QFrame()
    box.setObjectName('Section')
    lay = QVBoxLayout(box)
    lay.setContentsMargins(18, 14, 18, 14)
    head = QLabel(title)
    head.setObjectName('SectionTitle')
    lay.addWidget(head)
    if note:
        label = QLabel(note)
        label.setObjectName('Note')
        label.setWordWrap(True)
        lay.addWidget(label)
    return box, lay


class SettingsPage(QScrollArea):
    def __init__(self, settings, language: LanguageController, monitor_toggled, parent=None, *, history=None):
        super().__init__(parent)
        from stintoryx.core.lmu_paths import LmuFolders
        self._history = history
        self._lmu = history.lmu_folders if history is not None else LmuFolders(settings)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self._settings, self._language = settings, language
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(14)
        title = QLabel(text('settings.title'))
        title.setObjectName('PageTitle')
        lay.addWidget(title)

        box, inner = _section(text('settings.language'), text('settings.language_note'))
        self.language_box = QComboBox()
        for code, name in (('es-ES', 'Español'), ('en-US', 'English')):
            self.language_box.addItem(name, code)
        self.language_box.setCurrentIndex(max(0, self.language_box.findData(language.saved_language)))
        self.language_box.currentIndexChanged.connect(
            lambda _i: language.set_language(self.language_box.currentData()))
        self.language_box.setMaximumWidth(260)
        inner.addWidget(self.language_box)
        lay.addWidget(box)

        box, inner = _section(text('settings.lmu'))
        self.lmu_label = QLabel()
        self.lmu_label.setWordWrap(True)
        inner.addWidget(self.lmu_label)
        choose = QPushButton(text('settings.lmu_choose'))
        choose.clicked.connect(self._choose_lmu)
        inner.addWidget(choose, 0, Qt.AlignLeft)
        lay.addWidget(box)
        self._refresh_lmu()
        if self._history is not None:
            self._history.lmu_install_changed.connect(self._refresh_lmu)

        box, inner = _section(text('nav.pc'), text('pc.note'))
        self.monitor_box = QCheckBox(text('pc.toggle'))
        self.monitor_box.setChecked(bool(settings.get('pc_monitor_enabled', True)))
        self.monitor_box.toggled.connect(monitor_toggled)
        inner.addWidget(self.monitor_box)
        lay.addWidget(box)

        box, inner = _section(text('settings.data'), text('settings.data_note'))
        path = QLabel(str(USER_DIR))
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        inner.addWidget(path)
        row = QHBoxLayout()
        opener = QPushButton(text('settings.open_data'))
        opener.clicked.connect(lambda: _open(USER_DIR))
        backup = QPushButton(text('settings.backup'))
        backup.clicked.connect(self._backup)
        row.addWidget(opener)
        row.addWidget(backup)
        row.addStretch(1)
        inner.addLayout(row)
        self.backup_label = QLabel()
        self.backup_label.setObjectName('Note')
        self.backup_label.setWordWrap(True)
        inner.addWidget(self.backup_label)
        lay.addWidget(box)

        box, _ = _section(text('settings.updates'), text('settings.updates_note', version=VERSION))
        lay.addWidget(box)
        box, _ = _section(text('settings.privacy'), text('settings.privacy_note'))
        lay.addWidget(box)
        box, inner = _section(text('settings.legal'), text('settings.disclaimer'))
        legal = QPushButton(text('settings.open_legal'))
        # installed: <program>/licenses; from source: packaging/licenses
        legal.clicked.connect(lambda: _open(next(p for p in (APP_DIR / 'licenses', APP_DIR / 'packaging' / 'licenses')
                                                 if p.is_dir())))
        inner.addWidget(legal, 0, Qt.AlignLeft)
        lay.addWidget(box)
        lay.addStretch(1)
        self.setWidget(body)

    def _refresh_lmu(self):
        install = self._lmu.install(refresh=True)
        if install.root is None:
            self.lmu_label.setText(text('settings.lmu_none'))
        else:
            self.lmu_label.setText(text(f'settings.lmu_{"manual" if install.source == "manual" else "steam"}',
                                        path=install.root))

    def _choose_lmu(self):
        folder = QFileDialog.getExistingDirectory(self, text('settings.lmu_choose'), str(self._lmu.install().root or ''))
        if not folder:
            return
        choose = self._history.locate_lmu if self._history is not None else self._lmu.choose_install
        if not choose(folder):
            self.lmu_label.setText(text('settings.lmu_bad'))
            return
        self._refresh_lmu()

    def _backup(self):
        from stintoryx.core import user_data
        try:
            dest = user_data.backup('manual')
        except (OSError, ValueError) as exc:
            self.backup_label.setText(text('settings.backup_fail', why=type(exc).__name__))
            return
        self.backup_label.setText(text('settings.backup_done', path=dest))


class PcPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        title = QLabel(text('pc.title'))
        title.setObjectName('PageTitle')
        lay.addWidget(title)
        note = QLabel(text('pc.note'))
        note.setObjectName('Note')
        note.setWordWrap(True)
        lay.addWidget(note)
        self.off = QLabel(text('pc.off'))
        self.off.setObjectName('Note')
        lay.addWidget(self.off)
        from stintoryx.ui.widgets.game_performance_view import GamePerformancePanel
        self.panel = GamePerformancePanel()
        lay.addWidget(self.panel, 1)

    def set_enabled(self, on: bool):
        self.off.setVisible(not on)


class WelcomeDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle(text('welcome.title'))
        self.setMinimumWidth(620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 18)
        title = QLabel(text('welcome.title'))
        title.setObjectName('PageTitle')
        lay.addWidget(title)
        body = QLabel(text('welcome.body', data=USER_DIR))
        body.setWordWrap(True)
        body.setTextFormat(Qt.RichText)
        lay.addWidget(body)
        from stintoryx.core.lmu_paths import LmuFolders
        install = LmuFolders(settings).install()
        lmu = QLabel(text('welcome.lmu_found', path=install.root) if install.root else text('welcome.lmu_missing'))
        lmu.setObjectName('Note')
        lmu.setWordWrap(True)
        lay.addWidget(lmu)
        buttons = QDialogButtonBox()
        buttons.addButton(text('welcome.start'), QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        lay.addWidget(buttons)


class ProductWindow(QMainWindow):
    def __init__(self, settings=None, monitor_factory=None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        if ICON.is_file():
            self.setWindowIcon(QIcon(str(ICON)))
        self._settings = settings or SettingsService()
        self._language = LanguageController(self._settings, self)
        self._monitor_factory = monitor_factory or self._default_monitor
        self._monitor = None

        self.race = None

    def _initialize_product(self):
        from stintoryx.ui.widgets.race_engineer import RaceEngineerView
        self.race = RaceEngineerView(self, settings=self._settings)
        self.pc = PcPage()
        from stintoryx.ui.overlay.page import OverlayPage
        self.overlay = OverlayPage(self.race.history_panel.lmu_folders)
        self.overlay.open_requested.connect(self._open_overlay_page)
        self.settings_page = SettingsPage(self._settings, self._language, self._set_monitor,
                                          history=self.race.history_panel)

    def _open_overlay_page(self):
        """Asked from the overlay's own menu: bring this window to the front on its page."""
        self._show_overlay_page()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    @staticmethod
    def _default_monitor(settings):
        from stintoryx.system.pc_monitor import PcMonitor
        return PcMonitor(settings)

    def _start_monitor(self):
        self._set_monitor(bool(self._settings.get('pc_monitor_enabled', True)), save=False)

    def _set_monitor(self, on: bool, save: bool = True):
        if save:
            self._settings.set('pc_monitor_enabled', bool(on))
        if on and self._monitor is None:
            try:
                self._monitor = self._monitor_factory(self._settings)
                self._monitor.start()
            except Exception:
                log.exception('PC monitor failed to start')
                self._monitor = None
        elif not on and self._monitor is not None:
            self._monitor.stop()
            self._monitor = None
        self.pc.set_enabled(self._monitor is not None)

    def maybe_welcome(self):
        if self._settings.get(FIRST_RUN_KEY, False) or os.environ.get('STINTORYX_NO_WELCOME'):
            return
        self.show_welcome()

    def show_welcome(self):
        WelcomeDialog(self._settings, self).exec()
        self._settings.set(FIRST_RUN_KEY, True)

    def closeEvent(self, event):
        if self.race is not None:
            self.race.shutdown()
            self.overlay.shutdown()
        if self._monitor is not None:
            self._monitor.stop()
            self._monitor = None
        super().closeEvent(event)


class MainWindow(ProductWindow):
    """Classic Stintoryx shell, available as a rollback over the same profile."""

    def __init__(self, settings=None, monitor_factory=None):
        super().__init__(settings, monitor_factory)
        self.resize(1480, 920)
        self.setStyleSheet(SHELL_QSS)
        self._initialize_product()

        root = QWidget()
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        rail = QFrame()
        rail.setObjectName('NavRail')
        rail.setFixedWidth(220)
        nav = QVBoxLayout(rail)
        nav.setContentsMargins(14, 18, 14, 14)
        nav.setSpacing(4)
        brand_row = QHBoxLayout()
        if ICON.is_file():
            logo = QLabel()
            from stintoryx.ui.studio.parts import mark
            logo.setPixmap(mark(30))
            brand_row.addWidget(logo)
        brand = QLabel(APP_NAME)
        brand.setObjectName('Brand')
        brand_row.addWidget(brand)
        brand_row.addStretch(1)
        nav.addLayout(brand_row)
        tagline = QLabel(text('tagline'))
        tagline.setObjectName('Tagline')
        tagline.setWordWrap(True)
        nav.addWidget(tagline)
        nav.addSpacing(16)

        self._stack = QStackedWidget()
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for index, (key, page) in enumerate((('nav.engineer', self.race), ('nav.overlay', self.overlay), ('nav.pc', self.pc),
                                              ('nav.settings', self.settings_page))):
            self._stack.addWidget(page)
            button = QPushButton(text(key))
            button.setObjectName('NavItem')
            button.setCheckable(True)
            button.setAccessibleName(text(key))
            self._group.addButton(button, index)
            nav.addWidget(button)
        self._group.idClicked.connect(self._stack.setCurrentIndex)
        self._group.button(0).setChecked(True)
        nav.addStretch(1)
        version = QLabel(f'v{VERSION}')
        version.setObjectName('Version')
        nav.addWidget(version)
        outer.addWidget(rail)
        outer.addWidget(self._stack, 1)
        self.setCentralWidget(root)
        self._start_monitor()

    def _show_overlay_page(self):
        self._group.button(self._stack.indexOf(self.overlay)).click()
