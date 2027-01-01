"""Demonstration source: a repeating 12 s corner cycle. The overlay always marks it as DEMO."""
from __future__ import annotations

import math

from stintoryx.overlay.samples import InputSample, Reading, SourceState


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


def _clamp11(value: float) -> float:
    return min(1.0, max(-1.0, value))


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 == edge0:
        return 0.0
    t = _clamp01((x - edge0) / (edge1 - edge0))
    return t * t * (3.0 - 2.0 * t)


def demo_inputs(t_s: float) -> tuple[float, float, float, float]:
    """Deterministic 12-second cornering cycle showcasing trail braking & overlap.

    Returns ``(throttle, brake, clutch, steering_norm)``.
    """
    p = t_s % 12.0
    throttle = 0.0
    brake = 0.0
    clutch = 0.0
    steer = 0.0

    # 0.0 - 2.2s: Full throttle straight + gentle steering micro-correction
    if p < 2.2:
        throttle = 1.0
        steer = 0.03 * math.sin(p * 3.0)
    # 2.2 - 2.45s: Lift and hit threshold brake cleanly
    elif p < 2.45:
        u = (p - 2.2) / 0.25
        throttle = max(0.0, 1.0 - 1.35 * u)
        brake = _smoothstep(0.0, 1.0, u) * 0.96
        steer = 0.02
    # 2.45 - 3.3s: Peak threshold braking + downshift clutch blips
    elif p < 3.3:
        u = (p - 2.45) / 0.85
        brake = 0.96 - 0.08 * u + 0.015 * math.sin(u * math.pi * 6.0)
        steer = 0.04 * u
        # Two crisp downshift blips
        if 0.20 <= u <= 0.34:
            clutch = math.sin(((u - 0.20) / 0.14) * math.pi) * 0.72
            throttle = math.sin(((u - 0.20) / 0.14) * math.pi) * 0.28
        elif 0.56 <= u <= 0.70:
            clutch = math.sin(((u - 0.56) / 0.14) * math.pi) * 0.65
            throttle = math.sin(((u - 0.56) / 0.14) * math.pi) * 0.24
    # 3.3 - 5.2s: Smooth curved trail-braking release while turning into apex (right)
    elif p < 5.2:
        u = (p - 3.3) / 1.9
        # Progressive curve from 0.88 down to 0.0
        brake = 0.88 * ((1.0 - u) ** 1.65)
        steer = 0.72 * _smoothstep(0.0, 0.72, u)
        # Intentional progressive throttle pickup overlap near apex
        if u > 0.68:
            throttle = 0.42 * _smoothstep(0.68, 1.0, u)
    # 5.2 - 7.4s: Corner exit progressive throttle + unwinding steering
    elif p < 7.4:
        u = (p - 5.2) / 2.2
        throttle = 0.42 + 0.58 * (u ** 0.75)
        brake = 0.0
        steer = 0.72 * (1.0 - _smoothstep(0.0, 0.78, u))
    # 7.4 - 8.2s: Short chute at full throttle
    elif p < 8.2:
        throttle = 1.0
        steer = -0.05 * _smoothstep(0.0, 1.0, (p - 7.4) / 0.8)
    # 8.2 - 10.2s: Left chicane entry (moderate trail brake + clear steering left)
    elif p < 10.2:
        u = (p - 8.2) / 2.0
        if u < 0.15:
            k = u / 0.15
            throttle = 1.0 - k
            brake = 0.74 * k
        elif u < 0.78:
            k = (u - 0.15) / 0.63
            brake = 0.74 * ((1.0 - k) ** 1.45)
            if k > 0.62:
                throttle = 0.52 * _smoothstep(0.62, 1.0, k)
        else:
            k = (u - 0.78) / 0.22
            brake = 0.0
            throttle = 0.52 + 0.48 * k
        steer = -0.68 * math.sin(u * math.pi)
    # 10.2 - 12.0s: Full throttle exit + small counter-steer settle
    else:
        u = (p - 10.2) / 1.8
        throttle = 1.0
        brake = 0.0
        steer = 0.18 * math.sin(u * math.pi) * (1.0 - u)

    return _clamp01(throttle), _clamp01(brake), _clamp01(clutch), _clamp11(steer)


class DemoSource:
    def __init__(self):
        self._start = None

    def start(self) -> None:
        self._start = None

    def stop(self) -> None:
        pass

    def read(self, now: float) -> Reading:
        if self._start is None:
            self._start = now
        return Reading(SourceState.CONNECTED, sample=InputSample(*demo_inputs(now - self._start)))
