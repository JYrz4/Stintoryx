"""Input readings, their sources and the sampler thread that feeds the overlay at 100 Hz."""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from stintoryx.overlay.history import InputHistory


class SourceState(Enum):
    CONNECTED = 'connected'
    WAITING = 'waiting'
    PAUSED = 'paused'
    STALE = 'stale'
    DISCONNECTED = 'disconnected'
    INCOMPATIBLE = 'incompatible'
    BLOCKED = 'blocked'


class InputOrigin(Enum):
    DEMO = 'demo'
    LMU_RECEIVED = 'lmu_received'         # mUnfiltered*: what LMU receives from the device
    LMU_PROCESSED = 'lmu_processed'       # mFiltered*: after LMU's own filters


@dataclass(frozen=True, slots=True)
class InputSample:
    """Pedals 0..1 and steering -1 (left) .. +1 (right); None: not available. LMU gives no accredited degrees."""
    throttle: float | None
    brake: float | None
    clutch: float | None
    steering: float | None
    origin: InputOrigin = InputOrigin.DEMO
    vehicle: str = ''
    track: str = ''


@dataclass(frozen=True, slots=True)
class Reading:
    """One poll. CONNECTED without a sample: the source is there, but it has published nothing new."""
    state: SourceState
    reason: str = 'ok'
    sample: InputSample | None = None
    session_reset: bool = False


class InputSource(Protocol):
    def start(self) -> None: ...
    def read(self, now: float) -> Reading: ...
    def stop(self) -> None: ...


@dataclass(frozen=True, slots=True)
class SamplerStatus:
    state: SourceState
    reason: str
    sample: InputSample | None = None


class InputSampler:
    """Polls one source from its own thread. `status` is replaced whole, so readers need no lock.

    A source is only ever used by the sampling thread, or by the caller while that thread is stopped: closing the
    game's mapping during a read would end the process.
    """

    def __init__(self, source: InputSource, history: InputHistory, capture_hz=100, stale_timeout_ms=400):
        self._source, self.history = source, history
        self.capture_hz, self.stale_timeout_ms = capture_hz, stale_timeout_ms
        self.status = SamplerStatus(SourceState.WAITING, 'starting')
        self._stop, self._thread = threading.Event(), None
        self._last_fresh = time.perf_counter()
        self._gap = True                       # nothing to break yet
        self._fresh = deque(maxlen=120)

    @property
    def running(self) -> bool:
        return self._thread is not None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._last_fresh = time.perf_counter()
        self._source.start()
        self._thread = threading.Thread(target=self._loop, name='overlay-sampler', daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop capturing and release the source (for LMU: unmap its memory)."""
        thread, self._thread = self._thread, None
        if thread is not None:
            self._stop.set()
            thread.join()                      # one poll and one 10 ms sleep at most
            self._source.stop()
            self._lost(time.perf_counter(), SourceState.WAITING, 'stopped')

    def set_source(self, source: InputSource) -> None:
        running = self.running
        self.stop()
        self._source = source
        self.history.clear()
        self._gap = True
        if running:
            self.start()

    def _lost(self, now, state, reason) -> None:
        if not self._gap:
            self.history.append_gap(now)
            self._gap = True
            self._fresh.clear()
        self.status = SamplerStatus(state, reason)

    def poll_once(self, now: float) -> SamplerStatus:
        try:
            reading = self._source.read(now)
        except Exception as exc:               # a source fault must show as "no signal", never as old data
            reading = Reading(SourceState.DISCONNECTED, f'source_error:{type(exc).__name__}')
        sample = reading.sample
        if reading.state == SourceState.CONNECTED and sample is not None:
            if reading.session_reset and not self._gap:
                self.history.append_gap(now)   # never join two sessions with a line
            self.history.append(now, sample.throttle, sample.brake)
            self._last_fresh, self._gap = now, False
            self._fresh.append(now)
            self.status = SamplerStatus(SourceState.CONNECTED, reading.reason, sample)
        elif reading.state != SourceState.CONNECTED:
            self._lost(now, reading.state, reading.reason)
        elif now - self._last_fresh >= self.stale_timeout_ms / 1000:
            self._lost(now, SourceState.STALE, 'no_new_samples')
        return self.status

    def _loop(self) -> None:
        due = time.perf_counter()
        while not self._stop.is_set():
            self.poll_once(time.perf_counter())
            due += 1.0 / self.capture_hz
            wait = due - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            else:
                due = time.perf_counter()      # late: resume the cadence, no burst to catch up

    def source_hz(self) -> float:
        """Rate at which the source really delivers new samples (diagnostics)."""
        times = list(self._fresh)
        return (len(times) - 1) / (times[-1] - times[0]) if len(times) > 1 and times[-1] > times[0] else 0.0
