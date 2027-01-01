"""Decides which timer ticks repaint the overlay. Capture keeps its own rate; only identical redraws are skipped."""
from __future__ import annotations

from stintoryx.overlay.samples import SamplerStatus, SourceState

# smallest change of (throttle, brake, clutch, steering) that counts as movement
EPSILON = (0.008, 0.008, 0.015, 0.006)
HANG_S = 0.25                 # stay at full rate this long after the last movement
IDLE_HZ = 5.0
SLACK = 0.88                  # accept a tick slightly early rather than lose a whole one


class RefreshGate:
    def __init__(self):
        self.enabled, self.active_hz, self.steady_hz = True, 60.0, 20.0
        self.regime = 'active'
        self._rendered = self._moved = float('-inf')
        self._values = self._state = None

    def configure(self, *, enabled: bool, active_hz: float, steady_hz: float) -> None:
        self.enabled, self.active_hz, self.steady_hz = enabled, active_hz, min(active_hz, steady_hz)

    def should_render(self, now: float, status: SamplerStatus, *, edit_mode=False, scrolling=True) -> bool:
        """`scrolling`: the graph still shows past inputs, so the picture changes even without new ones."""
        changed, self._state = status.state != self._state, status.state
        sample = status.sample
        if edit_mode or not self.enabled:
            self.regime, hz = 'fixed', self.active_hz
        elif status.state != SourceState.CONNECTED or sample is None:
            self.regime, hz, self._values = 'idle', IDLE_HZ, None
            if not scrolling and not changed:
                return False                          # the same picture as last time
        else:
            values = (sample.throttle or 0.0, sample.brake or 0.0, sample.clutch or 0.0, sample.steering or 0.0)
            if self._values is None or any(abs(a - b) > e for a, b, e in zip(values, self._values, EPSILON)):
                self._values, self._moved = values, now
            active = now - self._moved <= HANG_S
            self.regime, hz = ('active', self.active_hz) if active else ('steady', self.steady_hz)
        if changed or now - self._rendered >= SLACK / hz:
            self._rendered = now
            return True
        return False
