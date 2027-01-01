"""Main-window side of the overlay process: starts it, talks to it and makes sure it never outlives Stintoryx."""
from __future__ import annotations

import json

from PySide6.QtCore import QObject, QProcess, Signal
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from stintoryx.core.paths import APP_DIR, worker_command
from stintoryx.ui.widgets.race_catalog_worker import _kill_if_alive

MAX_PENDING = 1 << 20


class OverlayClient(QObject):
    event = Signal(dict)
    stopped = Signal(bool)            # True: it ended without being asked to
    MODULE = 'stintoryx.ui.overlay.worker'

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process, self._buffer = None, b''
        QApplication.instance().aboutToQuit.connect(self.stop)

    @property
    def running(self) -> bool:
        return self._process is not None

    def process_id(self) -> int:
        return self._process.processId() if self._process is not None else 0

    def start(self, command: dict) -> None:
        # Unparented, as in CatalogReader: this object owns it explicitly
        process = self._process = QProcess()
        self._buffer = b''
        self.destroyed.connect(lambda *_: _kill_if_alive(process))
        process.setWorkingDirectory(str(APP_DIR))
        program, *args = worker_command(self.MODULE)
        process.setProgram(program)
        process.setArguments(args)
        process.readyReadStandardOutput.connect(lambda: self._read(process))
        process.readyReadStandardError.connect(lambda: process.readAllStandardError())
        process.finished.connect(lambda *_: self._ended(process))
        process.errorOccurred.connect(
            lambda error: self._ended(process) if error == QProcess.FailedToStart else None)
        process.start()
        self.send(command)                       # QProcess keeps it until the process is up

    def send(self, command: dict) -> None:
        if self._process is not None:
            self._process.write(json.dumps(command).encode('utf-8') + b'\n')

    def stop(self) -> None:
        """Close its stdin, which is its order to end; kill it only if it does not."""
        process, self._process = self._process, None
        if process is None or not isValid(process):
            return
        process.closeWriteChannel()
        if not process.waitForFinished(2000):
            process.kill()
            process.waitForFinished(1000)
        self._release(process)
        self.stopped.emit(False)

    def _read(self, process) -> None:
        if process is not self._process:
            return
        *lines, self._buffer = (self._buffer + bytes(process.readAllStandardOutput())).split(b'\n')
        if len(self._buffer) > MAX_PENDING:
            self._buffer = b''
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                self.event.emit(event)

    def _ended(self, process) -> None:
        if isValid(self) and process is self._process:
            self._process = None
            self._release(process)
            self.stopped.emit(True)

    @staticmethod
    def _release(process) -> None:
        for signal in (process.readyReadStandardOutput, process.readyReadStandardError, process.finished,
                       process.errorOccurred):
            signal.disconnect()
        process.deleteLater()
