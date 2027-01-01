"""Bounded throttle and brake history shared by the sampler thread and the painter."""
from __future__ import annotations

import math
import threading
from array import array

NAN = math.nan


class InputHistory:
    """Ring of (time, throttle, brake). NaN marks a loss of signal, so the graph breaks instead of joining it.

    Samples are numbered for ever (`total`), so a reader asks only for what it has not seen yet, and the lock is held
    for three block copies, never for a Python loop.
    """

    def __init__(self, capacity: int = 2048):       # 15 s at 100 Hz, with margin
        self.capacity = capacity
        self._lock = threading.Lock()
        self._columns = tuple(array('d', [NAN]) * capacity for _ in range(3))
        self.total = 0
        self._first = 0                              # oldest sample still valid (clear() moves it)

    def append(self, ts: float, throttle: float | None, brake: float | None) -> None:
        with self._lock:
            index = self.total % self.capacity
            for column, value in zip(self._columns, (ts, throttle, brake)):
                column[index] = NAN if value is None else value
            self.total += 1

    def append_gap(self, ts: float) -> None:
        self.append(ts, None, None)

    def clear(self) -> None:
        with self._lock:
            self._first = self.total

    def read_since(self, number: int):
        """(first, oldest, times, throttle, brake): every kept sample numbered `number` or later.

        `first` is the number of the first one returned and `oldest` that of the oldest one kept.
        """
        with self._lock:
            oldest = max(self._first, self.total - self.capacity)
            first = max(number, oldest)
            start, count = first % self.capacity, self.total - first
            end = start + count
            if end <= self.capacity:
                blocks = [column[start:end] for column in self._columns]
            else:
                blocks = [column[start:] + column[:end - self.capacity] for column in self._columns]
        return first, oldest, *blocks
