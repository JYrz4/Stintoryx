"""AI-ENG-HOST-01: runs one offline-AI job off the GUI thread (cancellable, time-boxed, measured).

The job is a plain callable `job(cancel: threading.Event, timeout_s: float) -> dict` (the engine API is
synchronous and honours a cancel Event). One job at a time; a cancel or timeout sets the Event and the
GUI is told at once; a job that never returns is abandoned (daemon thread) and the worker stays blocked,
so a stuck model can never be started twice. Memory of our child processes (the E2 executable) is
sampled while the job runs, and their exit is checked afterwards ("unloaded").
"""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

SAMPLE_MS = 100


def _children_rss():
    try:
        import psutil
        total = 0
        for child in psutil.Process().children(recursive=True):
            try:
                total += child.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return total
    except Exception:            # measurement only: never breaks the job
        return None


class AiWorker(QObject):
    started = Signal(int)
    finished = Signal(int, object, object)     # job id, result dict, metrics dict
    failed = Signal(int, str, object)          # job id, code (cancelled | timeout | error:<Type> | busy), metrics
    idle = Signal()                            # a cancelled job has really ended: `busy` just became False

    def __init__(self, parent=None):
        super().__init__(parent)
        self._job_id = 0
        self._thread = None
        self._cancel = None
        self._deadline = None
        self._outcome = None
        self._metrics = {}
        self._draining = None      # a cancelled/timed-out job still finishing (never joined on the GUI thread)
        self._timer = QTimer(self)
        self._timer.setInterval(SAMPLE_MS)
        self._timer.timeout.connect(self._poll)

    @property
    def busy(self):
        return self._thread is not None or self._draining is not None

    def start(self, job, timeout_s):
        """Run `job` in a daemon thread; returns the job id, or 0 when a job is already running/stuck."""
        if self.busy:
            self.failed.emit(0, 'busy', {})
            return 0
        self._job_id += 1
        job_id = self._job_id
        self._cancel = threading.Event()
        self._outcome = None
        self._metrics = {'started': time.perf_counter(), 'peak_child_rss': 0, 'samples': 0}
        self._deadline = time.perf_counter() + timeout_s
        cancel, box = self._cancel, {}

        def run():
            try:
                box['result'] = job(cancel, timeout_s)
            except Exception as exc:     # reported as data, never raised into Qt
                box['error'] = type(exc).__name__ if not getattr(exc, 'code', None) else exc.code
            box['done'] = True
        self._box = box
        self._thread = threading.Thread(target=run, name='stintoryx-ai-engineer', daemon=True)
        self._thread.start()
        self._timer.start()
        self.started.emit(job_id)
        return job_id

    def cancel(self):
        if self._thread is not None and self._cancel is not None:
            self._cancel.set()
            self._finish('cancelled')

    def shutdown(self, wait_s=3.0):
        """The app is quitting: stop the model and let the engine remove its child and temporary files
        (a daemon thread is otherwise killed mid-cleanup). The only place the GUI waits, and it is bounded."""
        for thread in (self._thread, self._draining):
            if thread is not None and self._cancel is not None:
                self._cancel.set()
                thread.join(wait_s)

    def _poll(self):
        if self._thread is None:                      # draining a cancelled job: wait for it, without blocking
            if self._draining is not None and not self._draining.is_alive():
                self._draining = None
                self._timer.stop()
                self.idle.emit()
            return
        rss = _children_rss()
        if rss is not None:
            self._metrics['peak_child_rss'] = max(self._metrics['peak_child_rss'], rss)
            self._metrics['samples'] += 1
        if self._box.get('done'):
            if 'error' in self._box:
                self._finish(f"error:{self._box['error']}")
            else:
                self._finish(None, self._box.get('result'))
        elif time.perf_counter() > self._deadline:
            self._cancel.set()
            self._finish('timeout')

    def _finish(self, code, result=None):
        thread, job_id = self._thread, self._job_id
        self._thread = None
        m = dict(self._metrics, elapsed_ms=round((time.perf_counter() - self._metrics['started']) * 1000, 1))
        if thread is not None and thread.is_alive():
            self._draining = thread                   # the engine kills its child on the Event; until then
        else:                                         # no other model starts next to it (busy stays True)
            self._timer.stop()
        m['children_after'] = _children_rss()
        m['unloaded'] = m['children_after'] in (0, None)
        if code is None:
            self.finished.emit(job_id, result, m)
        else:
            self.failed.emit(job_id, code, m)
