"""RE-UX-02 A: Qt side of the read-only catalog reader (stintoryx.sessions.race_catalog_async).

One reader process per CatalogReader. Results reach the GUI thread through QProcess signals,
so no widget is ever touched from another thread. Every start() gets a new request id and
kills the previous process first: an older read can never deliver results afterwards.
"""
import json

from PySide6.QtCore import QObject, QProcess, QTimer, Signal
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid


def _kill_if_alive(process):
    if not isValid(process) or process.state() == QProcess.NotRunning:
        return
    # The owner is being destroyed: no callback may target its dead QObject.
    for signal in (process.started, process.readyReadStandardOutput,
                   process.readyReadStandardError, process.finished, process.errorOccurred):
        signal.disconnect()
    if process.state() != QProcess.NotRunning:
        process.kill()
        process.waitForFinished(1000)
    process.deleteLater()


class CatalogReader(QObject):
    progress = Signal(int, int, int)    # request_id, done, total
    finished = Signal(int, object)      # request_id, list of result dicts
    failed = Signal(int, str)           # request_id, reason code
    cancelled = Signal(int)             # request_id

    BASE_TIMEOUT_MS = 15000
    PER_ITEM_TIMEOUT_MS = 20000
    MAX_OUTPUT_BYTES = 64 * 1024 * 1024         # one pending line
    MAX_TOTAL_BYTES = 256 * 1024 * 1024         # everything one request may send, however many lines
    MODULE = 'stintoryx.sessions.race_catalog_async'
    CLOSE_STDIN = True   # False: the helper keeps stdin open and ends at EOF, i.e. when Stintoryx's process dies

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process = None
        self._request_id = 0
        self._buffer = bytearray()
        self._received = 0
        self._items = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.cancel)

    @property
    def running(self):
        return self._process is not None

    @property
    def request_id(self):
        return self._request_id

    def process_id(self):
        return self._process.processId() if self._process is not None else 0

    def start(self, payload, item_count=1):
        """Kill any running read and start a new one; returns its request id."""
        self.cancel(silent=True)
        self._request_id += 1
        request_id = self._request_id
        self._buffer.clear()
        self._received = 0
        self._items = []
        # Unparented on purpose: the reader owns it explicitly (see _release), so a reader
        # destroyed by Python GC never leaves a pending deleteLater on a dead child.
        process = QProcess()
        self._process = process
        # The window may be destroyed by Qt while a read is running: kill the helper with it.
        self.destroyed.connect(lambda *_: _kill_if_alive(process))
        from stintoryx.core.paths import APP_DIR, worker_command
        process.setWorkingDirectory(str(APP_DIR))
        program, *args = worker_command(self.MODULE)
        process.setProgram(program)
        process.setArguments(args)
        data = json.dumps(payload).encode('utf-8') + b'\n'

        def send():
            process.write(data)
            if self.CLOSE_STDIN:
                process.closeWriteChannel()
        process.started.connect(send)
        process.readyReadStandardOutput.connect(lambda: self._read(process, request_id))
        process.readyReadStandardError.connect(lambda: process.readAllStandardError())
        process.finished.connect(lambda code, status: self._finished(process, request_id, code, status))
        process.errorOccurred.connect(lambda error: self._errored(process, request_id, error))
        self._timer.start(self.BASE_TIMEOUT_MS + self.PER_ITEM_TIMEOUT_MS * max(1, item_count))
        process.start()
        return request_id

    def cancel(self, silent=False):
        self._timer.stop()
        process, self._process = self._process, None
        if process is None:
            return
        process.kill()  # Only our read-only helper; DuckDB handles die with it.
        process.waitForFinished(1000)
        self._release(process)
        self._buffer.clear()
        self._items = []
        if not silent:
            self.cancelled.emit(self._request_id)

    def _read(self, process, request_id):
        if not isValid(self) or not isValid(process) or process is not self._process:
            return
        data = bytes(process.readAllStandardOutput())
        self._buffer.extend(data)
        self._received += len(data)
        if len(self._buffer) > self.MAX_OUTPUT_BYTES or self._received > self.MAX_TOTAL_BYTES:
            self.cancel(silent=True)
            self.failed.emit(request_id, 'too_large')
            return
        *lines, rest = bytes(self._buffer).split(b'\n')
        self._buffer = bytearray(rest)
        for line in lines:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                item = {'type': 'error', 'reason': 'read_failed'}
            if item.get('type') == 'progress':
                self.progress.emit(request_id, int(item.get('done', 0)), int(item.get('total', 0)))
            else:
                self._items.append(item)

    def _errored(self, process, request_id, error):
        if error == QProcess.FailedToStart and process is self._process:
            self._finished(process, request_id, -1, QProcess.CrashExit)

    def _finished(self, process, request_id, code, status):
        if not isValid(self) or not isValid(process) or process is not self._process:
            return
        self._read(process, request_id)
        if not isValid(self) or not isValid(process) or process is not self._process:
            return
        self._timer.stop()
        self._process = None
        self._release(process)
        items, self._items = self._items, []
        errors = [item.get('reason') for item in items if item.get('type') == 'error']
        if errors:
            self.failed.emit(request_id, errors[0] or 'read_failed')
        elif code != 0 or status != QProcess.NormalExit or not items or items[-1].get('type') != 'done':
            self.failed.emit(request_id, 'read_failed')
        else:
            self.finished.emit(request_id, items[:-1])

    def _release(self, process):
        # Disconnect first: no late signal can reach this reader; deletion happens after the
        # current signal handler returns (deleteLater on an object Python no longer tracks).
        for signal in (process.started, process.readyReadStandardOutput, process.readyReadStandardError,
                       process.finished, process.errorOccurred):
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                pass
        process.deleteLater()

    def _on_timeout(self):
        request_id = self._request_id
        self.cancel(silent=True)
        self.failed.emit(request_id, 'timeout')
