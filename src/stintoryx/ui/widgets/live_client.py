"""LIVE-SOURCE-01 L3: Qt side of the live reader (stintoryx.live) and of the synthetic demo producer.

Same isolated-process pattern as CatalogReader (kill on cancel, on owner destruction and on quit), but a
continuous stream: each JSON line is handed over at once (`item`). A reader silent for SILENCE_MS (it sends a
status heartbeat every second) is killed and reported as failed('silent'); nothing is retried automatically.
"""
from __future__ import annotations

import json

from PySide6.QtCore import QTimer, Signal
from shiboken6 import isValid

from stintoryx.ui.widgets.race_catalog_worker import CatalogReader


class LiveClient(CatalogReader):
    item = Signal(object)
    MODULE = 'stintoryx.live.__main__'
    BASE_TIMEOUT_MS = 24 * 3600 * 1000        # the stream has no total duration; silence is watched instead
    PER_ITEM_TIMEOUT_MS = 0
    SILENCE_MS = 5000
    MAX_LINE_BYTES = 1024 * 1024

    def __init__(self, parent=None):
        super().__init__(parent)
        self._silence = QTimer(self)
        self._silence.setSingleShot(True)
        self._silence.timeout.connect(self._on_silence)

    def start(self, payload, item_count=1):
        rid = super().start(payload, item_count)
        self._silence.start(self.SILENCE_MS)
        return rid

    def cancel(self, silent=False):
        self._silence.stop()
        super().cancel(silent)

    def _finished(self, process, request_id, code, status):
        if code == 3 and process is self._process and isValid(self):
            # The reader left because Stintoryx did not read for stall_s (stintoryx.live.__main__.STALL_EXIT_CODE).
            self._timer.stop()
            self._silence.stop()
            self._process = None
            self._release(process)
            self._buffer.clear()
            self._items = []
            self.failed.emit(request_id, 'consumer_stalled')
            return
        super()._finished(process, request_id, code, status)

    def _on_silence(self):
        if self.running:
            rid = self.request_id
            self.cancel(silent=True)
            self.failed.emit(rid, 'silent')

    def _read(self, process, request_id):
        if not isValid(self) or not isValid(process) or process is not self._process:
            return
        self._buffer.extend(bytes(process.readAllStandardOutput()))
        *lines, rest = bytes(self._buffer).split(b'\n')
        if len(rest) > self.MAX_LINE_BYTES:
            self.cancel(silent=True)
            self.failed.emit(request_id, 'too_large')
            return
        self._buffer = bytearray(rest)
        last = None
        for line in lines:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            self._silence.start(self.SILENCE_MS)
            last = item
            self.item.emit(item)
        if last is not None:
            self._items = [last]                # only the last line is kept: the stream is unbounded ('done' at end)


class SyntheticProducer(CatalogReader):
    """The demo producer process (stintoryx.live.synthetic). It writes only its own Stintoryx-Test-* mapping."""
    MODULE = 'stintoryx.live.synthetic'
    BASE_TIMEOUT_MS = 24 * 3600 * 1000
    PER_ITEM_TIMEOUT_MS = 0
    CLOSE_STDIN = False          # stdin open: the producer ends at EOF, also if Stintoryx dies unexpectedly
