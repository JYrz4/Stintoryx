"""Two laps on one distance axis: the figures behind Telemetry and Circuit.

The product's own `compare_laps` decides whether a pair can be compared and at which share of the lap each point lies.
The axis is the reference lap's distance; the compared lap is laid on it by share of the lap, exactly as that function does.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from functools import cached_property

from stintoryx.telemetry.race_telemetry import analyze_lap, compare_laps

from .relief import compare

DELTA = "delta"
CHANNELS = ("Ground Speed", "Brake Pos", "Throttle Pos", "Steering Pos", "Gear", "Engine RPM")
FINE_M = 8.                        # spacing of the accumulated difference; the samples themselves are further apart
FULL_THROTTLE = .98


def between(xs, ys, x):
    """Linear between two samples, held at the ends."""
    i = bisect_left(xs, x)
    if i <= 0:
        return ys[0]
    if i >= len(xs):
        return ys[-1]
    a, b = xs[i - 1], xs[i]
    return ys[i] if b == a else ys[i - 1] + (ys[i] - ys[i - 1]) * (x - a) / (b - a)


@dataclass(frozen=True)
class Channel:
    name: str
    unit: str
    step: bool          # a recorded state that holds until the next one, such as the gear
    hz: int
    at: tuple           # metres from the start of the lap
    values: tuple

    def value(self, metres):
        """The last recorded sample at that point; nothing is interpolated."""
        i = bisect_right(self.at, metres + 1e-6) - 1
        return self.values[i] if i >= 0 else None

    def window(self, lo, hi):
        """Indices to draw that window, one sample past each side."""
        return max(0, bisect_left(self.at, lo) - 1), min(len(self.at), bisect_right(self.at, hi) + 1)


class Lap:
    """One lap as the reader left it, with its channels laid on its own distance."""

    def __init__(self, number, trace, span=None, series=(), seconds=None, source="", uid=""):
        self.number, self.trace, self.span, self.seconds, self.source, self.uid = number, trace, span, seconds, source, uid
        first = trace.samples[0]
        self.metres = [s.distance_m - first.distance_m for s in trace.samples]
        self.clock = [s.time_s - first.time_s for s in trace.samples]
        self.series = {s.name: s for s in series} if span else {}

    @property
    def length(self):
        return self.metres[-1]

    @property
    def complete(self):
        return self.trace.complete_lap_verified

    def time_at(self, metres):
        return between(self.metres, self.clock, metres)

    def metres_at(self, seconds):
        return between(self.clock, self.metres, seconds)

    @cached_property
    def channels(self):
        """Every channel at its own rate when the recording has it on the common clock; else the three of the lap itself."""
        found = {}
        for name in CHANNELS:
            series = self.series.get(name)
            if series is None:
                continue
            lo, hi = self.span
            a, b = bisect_left(series.times, lo - 1e-6), bisect_right(series.times, hi + 1e-6)
            step = series.kind == "step"
            if step and a and (a == len(series.times) or series.times[a] > lo):
                a -= 1                                    # the state the lap starts with
            if b > a:
                found[name] = Channel(name, series.unit, step, series.hz or 0,
                                      tuple(self.metres_at(t - lo) for t in series.times[a:b]), tuple(series.values[a:b]))
        for name, unit, pick in (("Ground Speed", "km/h", lambda s: s.speed_mps * 3.6), ("Brake Pos", "%", lambda s: s.brake_0_1 * 100),
                                 ("Throttle Pos", "%", lambda s: s.throttle_0_1 * 100)):
            if name not in found:
                found[name] = Channel(name, unit, False, 0, tuple(self.metres), tuple(map(pick, self.trace.samples)))
        return found

    @cached_property
    def braking(self):
        """Braking zones of the product's analysis, in metres from the start of the lap."""
        origin = self.trace.samples[0].distance_m
        return tuple((z.start_distance_m - origin, z.end_distance_m - origin, z.minimum_speed_mps * 3.6)
                     for z in analyze_lap(self.trace).brake_zones
                     if z.end_distance_m - z.start_distance_m >= 1)            # not a stopped car holding the brake

    @cached_property
    def slowest(self):
        """The lowest recorded speed after each braking point: (metres, km/h)."""
        found = []
        for i, (start, end, _) in enumerate(self.braking):
            limit = min(end + 300, self.braking[i + 1][0] if i + 1 < len(self.braking) else self.length)
            a, b = bisect_left(self.metres, start), bisect_right(self.metres, limit)
            k = min(range(a, max(b, a + 1)), key=lambda n: self.trace.samples[n].speed_mps)
            found.append((self.metres[k], self.trace.samples[k].speed_mps * 3.6))
        return tuple(found)


class Pair:
    """A compared lap laid on the reference. Raises ValueError when the product does not accept the pair."""

    def __init__(self, reference, other):
        self.reference, self.other = reference, other
        self.total = compare_laps(reference.trace, other.trace, points=2).candidate_minus_reference_s
        self.scale = reference.length / other.length      # metres of the compared lap to metres of the axis
        self.zones = compare(reference.trace, other.trace)

    @property
    def gap(self):
        """Between the two lap times LMU recorded; without them, the end of the calculated line."""
        return self.other.seconds - self.reference.seconds if self.reference.seconds and self.other.seconds else self.total

    def delta(self, metres):
        """Time accumulated against the reference up to that point: positive is time lost."""
        return self.other.time_at(metres / self.scale) - self.reference.time_at(metres)

    @cached_property
    def line(self):
        count = max(2, round(self.reference.length / FINE_M))
        at = tuple(self.reference.length * i / count for i in range(count + 1))
        return Channel(DELTA, "s", False, 0, at, tuple(map(self.delta, at)))

    @cached_property
    def channels(self):
        """The compared lap's channels on the reference's axis."""
        return {name: Channel(c.name, c.unit, c.step, c.hz, tuple(m * self.scale for m in c.at), c.values)
                for name, c in self.other.channels.items()}

    def together(self, metres):
        """Where the compared lap was when the reference passed that point, on the reference's axis."""
        return self.other.metres_at(self.reference.time_at(metres)) * self.scale


@dataclass(frozen=True)
class Figure:
    name: str
    unit: str
    decimals: int
    reference: float
    other: float = None
    gap: float = None
    gap_unit: str = ""
    gap_decimals: int = 0


def figures(reference, pair, zone):
    """What each lap does between two points of the axis; the whole lap when `zone` is None."""
    lo, hi = (zone.start_m, zone.end_m) if zone else (0., reference.length)

    def read(lap, scale):
        a, b = lo / scale, hi / scale
        i, j = bisect_left(lap.metres, a), bisect_right(lap.metres, b)
        inside = lap.trace.samples[i:j] or lap.trace.samples[max(0, i - 1):i + 1]
        speed = lap.channels["Ground Speed"]
        flat = sum(n - m for m, n, s in zip(lap.metres[i:j], lap.metres[i + 1:j], inside) if s.throttle_0_1 >= FULL_THROTTLE)
        brake = next((start * scale for start, end, _ in lap.braking if start < b and end > a), None)     # may begin before
        return {"time": lap.time_at(b) - lap.time_at(a), "in": speed.value(a), "low": min(s.speed_mps for s in inside) * 3.6,
                "out": speed.value(b), "high": max(s.speed_mps for s in inside) * 3.6, "brake": brake,
                "flat": 100 * flat / max(1e-6, b - a)}
    ref = read(reference, 1.)
    other = read(pair.other, pair.scale) if pair else {}
    rows = [("time", "Tiempo", "s", 2, "s", 2)]
    if zone:
        rows += [("brake", "Empieza a frenar", "km", 3, "m", 0), ("in", "Velocidad al entrar", "km/h", 0, "km/h", 0),
                 ("low", "Velocidad mínima", "km/h", 0, "km/h", 0), ("out", "Velocidad al salir", "km/h", 0, "km/h", 0)]
    else:
        rows += [("low", "Velocidad mínima", "km/h", 0, "km/h", 0), ("high", "Velocidad máxima", "km/h", 0, "km/h", 0)]
    rows.append(("flat", "Distancia a fondo", "%", 0, "%", 0))
    found = []
    for key, name, unit, decimals, gap_unit, gap_decimals in rows:
        a, b = ref[key], other.get(key)
        if a is None and b is None:
            continue
        gap = None if a is None or b is None else b - a
        if key == "brake":
            a, b = (None if v is None else v / 1000 for v in (a, b))
        found.append(Figure(name, unit, decimals, a, b, gap, gap_unit, gap_decimals))
    return tuple(found)
