"""The overlay's own process, started by the Overlay page (stintoryx.ui.overlay.client).

It keeps the window, the capture and the only access to LMU's memory out of Stintoryx's main process. Commands arrive
as JSON lines on stdin and events leave as JSON lines on stdout; when stdin closes (Stintoryx ended), it ends too.
The LMU authorization arrives with a command and lives only in this process.
"""
from __future__ import annotations

import json
import os
import sys
import threading

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from stintoryx.i18n import set_current_language
from stintoryx.overlay.config import OverlayConfig
from stintoryx.overlay.demo import DemoSource
from stintoryx.overlay.history import InputHistory
from stintoryx.overlay.lmu_source import LmuInputSource
from stintoryx.overlay.samples import InputSampler
from stintoryx.ui.overlay import win32
from stintoryx.ui.overlay.window import InputOverlayWindow

HOTKEYS = {1: 'toggle_hotkey', 2: 'edit_hotkey'}


class CommandReader(QObject):
    received = Signal(dict)
    closed = Signal()

    def start(self) -> None:
        threading.Thread(target=self._read, name='overlay-commands', daemon=True).start()

    def _read(self) -> None:
        pending = b''
        try:
            # os.read: a daemon thread blocked in sys.stdin's buffer aborts the interpreter when it shuts down
            while chunk := os.read(0, 65536):
                *lines, pending = (pending + chunk).split(b'\n')
                for line in lines:
                    try:
                        command = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(command, dict):
                        self.received.emit(command)
        except OSError:
            pass
        self.closed.emit()


class OverlayProcess(QObject):
    def __init__(self, app, emit):
        super().__init__(app)
        self._app, self._emit = app, emit
        self.config = OverlayConfig()
        self.sampler = InputSampler(DemoSource(), InputHistory())
        self.window = InputOverlayWindow(self.config, self.sampler)
        self.window.geometry_committed.connect(lambda *geometry: emit({'geometry': geometry}))
        self.window.edit_mode_changed.connect(lambda on: emit({'edit': on}))
        self.window.visibility_changed.connect(self._visibility_changed)
        self.window.open_panel_requested.connect(self._open_panel)
        self.hotkeys = win32.GlobalHotkeyManager(app)
        self.hotkeys.triggered.connect(self._hotkey)
        self._registered = False
        self._lmu = None                          # {'headers': folder} once authorized
        self._watched, self._last_status = False, None
        self._report = QTimer(self)
        self._report.setInterval(500)
        self._report.timeout.connect(self._report_status)
        for signal in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
            signal.connect(lambda *_: self._screens_changed())
        for screen in app.screens():
            screen.geometryChanged.connect(lambda *_: self._screens_changed())
        app.screenAdded.connect(lambda screen: screen.geometryChanged.connect(lambda *_: self._screens_changed()))

    def _screens_changed(self) -> None:
        QTimer.singleShot(0, lambda: self.window.recover_position(persist=False))

    def handle(self, command: dict) -> None:
        if 'language' in command:
            set_current_language(command['language'])
        if 'config' in command:
            self._configure(OverlayConfig.from_dict(command['config']))
        if 'lmu' in command:
            self._lmu = command['lmu'] if isinstance(command['lmu'], dict) else None
            self._set_source()
        if 'watch' in command:
            self._watched = command['watch'] is True
        if 'visible' in command:
            self.window.set_overlay_visible(command['visible'] is True)
        if 'edit' in command:
            if command['edit'] is True:
                self.window.show_overlay()
            self.window.set_edit_mode(command['edit'] is True)
        if command.get('recover'):
            self.window.recover_position(force_default=True)

    def _configure(self, config: OverlayConfig) -> None:
        old, self.config = self.config, config
        self.sampler.capture_hz, self.sampler.stale_timeout_ms = config.capture_hz, config.stale_timeout_ms
        self.window.apply_config(config)
        if any(getattr(old, name) != getattr(config, name) for name in ('x', 'y', 'width', 'height')):
            self.window.recover_position(persist=False)
        # This process only: the overlay yields to the game when the processor is short
        win32.set_self_below_normal_priority(config.performance_profile == 'light')
        if old.channel_mode != config.channel_mode and self._lmu is not None:
            self._set_source()
        if not self._registered or any(getattr(old, name) != getattr(config, name) for name in HOTKEYS.values()):
            self._registered = True
            self.hotkeys.unregister_all()          # both first, so the two can swap their keys
            self._emit({'hotkeys': {name: self.hotkeys.register(number, getattr(config, name))
                                    for number, name in HOTKEYS.items()}})

    def _set_source(self) -> None:
        self.sampler.set_source(DemoSource() if self._lmu is None else LmuInputSource(
            authorized=True, headers_dir=self._lmu.get('headers'), channel_mode=self.config.channel_mode))

    def _open_panel(self) -> None:
        win32.let_others_take_focus()
        self._emit({'open_panel': True})

    def _hotkey(self, number: int) -> None:
        if HOTKEYS[number] == 'toggle_hotkey':
            self.window.set_overlay_visible(not self.window.shown)
        else:
            editing = not self.window.edit_mode
            self.window.show_overlay()
            self.window.set_edit_mode(editing)

    def _visibility_changed(self, visible: bool) -> None:
        self._last_status = None
        self._report.start() if visible else self._report.stop()
        self._emit({'visible': visible})

    def _report_status(self) -> None:
        status = self.sampler.status
        sample = status.sample
        now = {'state': status.state.value, 'reason': status.reason if sample is None else 'ok',
               'origin': sample.origin.value if sample else None, 'vehicle': sample.vehicle if sample else ''}
        if now != self._last_status:
            self._last_status = now
            self._emit({'status': now})
        if self._watched:
            self._emit({'diagnostics': self.window.diagnostics()})

    def shut_down(self) -> None:
        self._report.stop()
        self.hotkeys.unregister_all()
        self.window.shut_down()


def main() -> None:
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)

    def emit(event: dict) -> None:
        try:
            sys.stdout.write(json.dumps(event) + '\n')
            sys.stdout.flush()
        except (OSError, ValueError):
            app.quit()                             # nobody is listening any more

    process = OverlayProcess(app, emit)
    app.aboutToQuit.connect(process.shut_down)
    reader = CommandReader()
    reader.received.connect(process.handle)
    reader.closed.connect(app.quit)
    reader.start()
    code = app.exec()
    if code:
        raise SystemExit(code)


if __name__ == '__main__':
    main()
