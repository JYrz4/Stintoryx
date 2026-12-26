"""RE-TRACK-3D-HOST-01: 3D scene data for the recorded path (no Qt, no OpenGL here).

MEASURED (from the reader contracts, never altered):
  * the planar path in metres (stintoryx.tracks.race_spatial_track.build_track: GPS Latitude/Longitude of the
    game frame, local projection, segments split at gaps/jumps, never closed);
  * sample times (measured reference ticks) and channel values (Ground Speed, Throttle Pos,
    Brake Pos, Gear, Lap Dist) read at those times as the last real sample;
  * verified lap spans (D1 catalog, GPS Time).
APPROXIMATED, and labelled so in the UI:
  * the surface: a flat (Z = 0, no altitude is recorded) ribbon of configurable width CENTRED ON
    THE CAR'S PATH. It is not the official track width nor its real edges;
  * heading: direction of travel from neighbouring samples (about +-4 m), not a measured yaw;
  * animation position BETWEEN two consecutive real samples (linear, display only);
  * delta A/B: time of lap B at the same Lap Dist as lap A, linear between B's samples.
Nothing else is drawn: no kerbs, banking, elevation, buildings or game assets.
"""
from __future__ import annotations

import itertools
import math
from array import array
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field

VERTEX_FLOATS = 10                  # x y z  nx ny nz  r g b a
DEFAULT_WIDTH_M = 12.0              # APPROXIMATION for the surface, never an official width
MIN_WIDTH_M, MAX_WIDTH_M = 4.0, 30.0
LINE_WIDTH_M = 0.9                  # drawn racing line (the car's path)
EDGE_WIDTH_M = 0.35
SURFACE_STEP_M = 1.5                # surface resolution along the path
HEADING_WINDOW_M = 4.0
SURFACE_WINDOW_M = 6.0
GRID_STEP_M = 50.0
BROADCAST_SPACING_M = 220.0
BROADCAST_OFFSET_M = 30.0
BROADCAST_HEIGHT_M = 9.0
CAR_LENGTH_M, CAR_WIDTH_M, CAR_HEIGHT_M = 4.8, 1.95, 1.05   # generic prototype proportions

SURFACE_RGB = (0.20, 0.21, 0.24)
EDGE_RGB = (0.80, 0.82, 0.86)
GROUND_RGB = (0.07, 0.09, 0.10)
GRID_RGB = (0.14, 0.17, 0.19)
NO_DATA_RGB = (0.45, 0.47, 0.50)
START_RGB, END_RGB = (0.20, 0.85, 0.95), (0.95, 0.35, 0.85)
COLOR_MODES = ("speed", "throttle", "brake", "delta", "lateral")
REFERENCE_RGB = (0.80, 0.45, 1.00)          # V2.1: reference path (never the car's own line)
ZONE_START_RGB, ZONE_END_RGB = (1.00, 0.62, 0.15), (0.20, 0.90, 0.75)
REFERENCE_WIDTH_M = 0.6
LATERAL_LEFT_RGB, LATERAL_RIGHT_RGB = (0.25, 0.55, 1.00), (1.00, 0.55, 0.15)
SPEED_STOPS = ((0.0, (0.15, 0.35, 0.95)), (0.35, (0.10, 0.85, 0.95)), (0.6, (0.35, 0.95, 0.35)),
               (0.8, (1.00, 0.85, 0.15)), (1.0, (1.00, 0.25, 0.15)))


@dataclass
class Channel:
    """Real samples of one channel; ``at`` returns the last real value (no interpolation)."""
    times: list
    values: list
    hz: float | None = None
    step: bool = False

    def at(self, t):
        i = bisect_right(self.times, t + 1e-9) - 1
        if i < 0:
            return None
        if not self.step and self.hz and t - self.times[i] > 1.0 / self.hz + 1e-9:
            return None
        return self.values[i]


@dataclass
class Lap:
    uid: str
    number: int
    start: float      # GPS Time of the first sample
    end: float
    verified: bool


@dataclass
class Pose:
    x: float
    y: float
    heading: float    # radians, direction of travel (approximation)
    index: int        # last real sample at or before t
    interpolated: bool


@dataclass
class Scene:
    width_m: float
    segments: list = field(default_factory=list)   # per segment: points, indices, tangents, dist
    bounds: tuple = (0.0, 0.0, 0.0, 0.0)
    surface: array = field(default_factory=lambda: array("f"))
    edges: array = field(default_factory=lambda: array("f"))
    ground: array = field(default_factory=lambda: array("f"))
    grid: array = field(default_factory=lambda: array("f"))
    markers: array = field(default_factory=lambda: array("f"))
    cameras: list = field(default_factory=list)    # broadcast positions (x, y, z)
    times: list | None = None                      # spatial index -> measured tick
    hz: float | None = None
    timed_times: list = field(default_factory=list)
    timed_index: list = field(default_factory=list)
    where: dict = field(default_factory=dict)      # spatial index -> (segment, position)
    surface_centre: str = "car_path"               # car_path | reference (V2.1)

    @property
    def center(self):
        x0, y0, x1, y1 = self.bounds
        return (x0 + x1) / 2, (y0 + y1) / 2

    @property
    def extent(self):
        x0, y0, x1, y1 = self.bounds
        return max(x1 - x0, y1 - y0, 1.0)


# -- geometry helpers -----------------------------------------------------------
def _cumulative(points):
    dist = [0.0]
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        dist.append(dist[-1] + math.hypot(bx - ax, by - ay))
    return dist


def _tangents(points, dist, window):
    """Unit direction of travel at each point from the points about +-window metres away."""
    n = len(points)
    out = []
    lo = hi = 0
    for i in range(n):
        while lo < i and dist[i] - dist[lo] > window:
            lo += 1
        hi = max(hi, i)
        while hi < n - 1 and dist[hi] - dist[i] < window:
            hi += 1
        a, b = points[lo], points[hi]
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        out.append((dx / length, dy / length) if length > 1e-6 else (out[-1] if out else (1.0, 0.0)))
    return out


def _vertex(buf, x, y, z, rgb, alpha=1.0, normal=(0.0, 0.0, 1.0)):
    buf.extend((x, y, z, normal[0], normal[1], normal[2], rgb[0], rgb[1], rgb[2], alpha))


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _strip(buf, left, right, z, colors, alpha=1.0, alphas=None):
    """Two triangles per step between the left and right polylines (flat, normal up).

    V2.2: each quad takes the diagonal that keeps both triangles facing the strip's direction
    (the concave quad at the inside of a tight bend no longer folds over); folded or degenerate
    triangles are skipped; `alphas` gives per-point opacity. REAL-TRACK-DRIVING-01: `z` may be a
    per-point list (data draped on a physical track surface).
    """
    zs = z if isinstance(z, (list, tuple)) else None
    for k in range(len(left) - 1):
        l0, r0, l1, r1 = left[k], right[k], left[k + 1], right[k + 1]
        a0 = alpha if alphas is None else alphas[k]
        a1 = alpha if alphas is None else alphas[k + 1]
        z0, z1 = (z, z) if zs is None else (zs[k], zs[k + 1])
        L0, R0 = (l0, colors[k], a0, z0), (r0, colors[k], a0, z0)
        L1, R1 = (l1, colors[k + 1], a1, z1), (r1, colors[k + 1], a1, z1)
        # Orientation of the strip here: rung l0->r0 against the movement of its midpoint.
        mx, my = l1[0] + r1[0] - l0[0] - r0[0], l1[1] + r1[1] - l0[1] - r0[1]
        sign = 1.0 if (r0[0] - l0[0]) * my - (r0[1] - l0[1]) * mx >= 0 else -1.0
        tris = ((L0, R0, L1), (R0, R1, L1))
        good = [sign * _cross(t[0][0], t[1][0], t[2][0]) > 1e-6 for t in tris]
        if not all(good):
            other = ((L0, R0, R1), (L0, R1, L1))
            other_good = [sign * _cross(t[0][0], t[1][0], t[2][0]) > 1e-6 for t in other]
            if all(other_good):
                tris, good = other, other_good
        for tri, ok in zip(tris, good):
            if ok:
                for (x, y), c, a, zz in tri:
                    _vertex(buf, x, y, zz, c, a)


def _unfold(points, tangents):
    """Offset polyline without backward folds: a point behind its predecessor collapses onto it.

    On the inside of a bend tighter than the offset, plain offsets cross over themselves; here
    they stop moving instead, so no triangle flips over and no edge crosses itself.
    """
    out = [points[0]]
    for p, (tx, ty) in zip(points[1:], tangents[1:]):
        prev = out[-1]
        out.append(p if (p[0] - prev[0]) * tx + (p[1] - prev[1]) * ty > 0.02 else prev)
    return out


def _offset(points, tangents, distance):
    return [(x - ty * distance, y + tx * distance) for (x, y), (tx, ty) in zip(points, tangents)]


def _box(buf, cx, cy, cz, sx, sy, sz, rgb, alpha=1.0):
    """Axis-aligned box centred at (cx, cy, cz) with sizes (sx, sy, sz), lit faces."""
    hx, hy, hz = sx / 2, sy / 2, sz / 2
    faces = (((1, 0, 0), [(hx, -hy, -hz), (hx, hy, -hz), (hx, hy, hz), (hx, -hy, hz)]),
             ((-1, 0, 0), [(-hx, hy, -hz), (-hx, -hy, -hz), (-hx, -hy, hz), (-hx, hy, hz)]),
             ((0, 1, 0), [(hx, hy, -hz), (-hx, hy, -hz), (-hx, hy, hz), (hx, hy, hz)]),
             ((0, -1, 0), [(-hx, -hy, -hz), (hx, -hy, -hz), (hx, -hy, hz), (-hx, -hy, hz)]),
             ((0, 0, 1), [(-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)]),
             ((0, 0, -1), [(-hx, hy, -hz), (hx, hy, -hz), (hx, -hy, -hz), (-hx, -hy, -hz)]))
    for normal, quad in faces:
        for k in (0, 1, 2, 0, 2, 3):
            x, y, z = quad[k]
            _vertex(buf, cx + x, cy + y, cz + z, rgb, alpha, normal)


def car_mesh(rgb, alpha=1.0):
    """Generic closed-wheel prototype in local metres (x forward, y left, z up). Not a game model."""
    buf = array("f")
    dark = (0.06, 0.06, 0.07)
    glass = (0.10, 0.14, 0.20)
    L, W = CAR_LENGTH_M, CAR_WIDTH_M
    _box(buf, 0.0, 0.0, 0.32, L * 0.92, W * 0.96, 0.34, rgb, alpha)            # floor and body
    _box(buf, 0.55, 0.0, 0.56, L * 0.40, W * 0.72, 0.18, rgb, alpha)           # front deck
    _box(buf, -0.35, 0.0, 0.78, 1.55, 1.05, 0.50, glass, alpha)                # cockpit canopy
    _box(buf, -1.35, 0.0, 0.70, 1.20, 0.30, 0.55, rgb, alpha)                  # engine cover fin
    _box(buf, -2.25, 0.0, CAR_HEIGHT_M - 0.05, 0.38, W * 0.98, 0.07, dark, alpha)   # rear wing
    for side in (-1, 1):                                                       # wing endplates
        _box(buf, -2.25, side * W * 0.47, 0.82, 0.42, 0.04, 0.42, dark, alpha)
    _box(buf, 2.30, 0.0, 0.16, 0.30, W * 0.96, 0.08, dark, alpha)              # splitter
    for x in (1.55, -1.55):                                                    # wheels
        for side in (-1, 1):
            _box(buf, x, side * (W / 2 - 0.12), 0.36, 0.72, 0.32, 0.72, dark, alpha)
    return buf


def _post(buf, x, y, rgb, height=3.0, size=0.6):
    _box(buf, x, y, height / 2, size, size, height, rgb)


# -- scene ----------------------------------------------------------------------
COVER_CELL_M = 10.0
SELF_COVER_GAP_M = 60.0     # the same polyline only covers itself after this much arc length


def _covered(cover, poly_id, s, p, t, radius):
    """Is p (heading t) already under a surface drawn earlier (another lap over the same road)?"""
    cx, cy = int(math.floor(p[0] / COVER_CELL_M)), int(math.floor(p[1] / COVER_CELL_M))
    for i in (cx - 1, cx, cx + 1):
        for j in (cy - 1, cy, cy + 1):
            for x, y, tx, ty, pid, ps in cover.get((i, j), ()):
                if (pid != poly_id or s - ps > SELF_COVER_GAP_M) and tx * t[0] + ty * t[1] > 0.7 \
                        and (x - p[0]) ** 2 + (y - p[1]) ** 2 < radius * radius:
                    return True
    return False


def _surface(scene, points, half, cover=None, poly_id=0):
    """Illustrative ribbon (and its edges) along one centre polyline; decimated and smoothed.

    V2.2: stretches already covered by an earlier lap over the same road are not drawn again
    (one clean surface instead of N overlapping ones), and offsets never fold back in tight bends.
    The surface stays an approximation centred on a path: never measured track limits.
    """
    dist = _cumulative(points)
    keep = [0]
    for k in range(1, len(points)):
        if dist[k] - dist[keep[-1]] >= SURFACE_STEP_M:
            keep.append(k)
    if keep[-1] != len(points) - 1:
        keep.append(len(points) - 1)
    if len(keep) < 2:
        return
    centre = [points[k] for k in keep]
    arc = [dist[k] for k in keep]
    smooth = _tangents(centre, arc, SURFACE_WINDOW_M)
    cover = {} if cover is None else cover
    runs, current = [], []
    for k, (p, t, s) in enumerate(zip(centre, smooth, arc)):
        if _covered(cover, poly_id, s, p, t, half * 0.8):
            if current:
                current.append(k)                  # close the run on the first covered point
                runs.append(current)
            current = []
        else:
            current.append(k)
        cell = (int(math.floor(p[0] / COVER_CELL_M)), int(math.floor(p[1] / COVER_CELL_M)))
        cover.setdefault(cell, []).append((p[0], p[1], t[0], t[1], poly_id, s))
    if current:
        runs.append(current)
    for run in runs:
        if len(run) < 2:
            continue
        pts, tans = [centre[k] for k in run], [smooth[k] for k in run]
        left = _unfold(_offset(pts, tans, half), tans)
        right = _unfold(_offset(pts, tans, -half), tans)
        _strip(scene.surface, left, right, 0.0, [SURFACE_RGB] * len(pts))
        for side in (half, -half):
            grow = EDGE_WIDTH_M / 2 if side > 0 else -EDGE_WIDTH_M / 2
            outer = _unfold(_offset(pts, tans, side + grow), tans)
            inner = _unfold(_offset(pts, tans, side - grow), tans)
            _strip(scene.edges, outer, inner, 0.02, [EDGE_RGB] * len(pts))


def build_scene(track: dict, width_m: float = DEFAULT_WIDTH_M, centre=None) -> Scene:
    """Static geometry from a ready build_track() result. Raises ValueError if not usable.

    V2.1: `centre` (list of point lists in the SAME local frame, e.g. a complete verified
    reference lap) centres the illustrative surface on it instead of on the car's own path.
    The car path, poses and racing line always come from `track`.
    """
    if not track or track.get("status") != "ready":
        raise ValueError("track_unavailable")
    width_m = min(max(float(width_m), MIN_WIDTH_M), MAX_WIDTH_M)
    scene = Scene(width_m=width_m, bounds=tuple(track["bounds"]), hz=track.get("hz"))
    half = width_m / 2
    cover = {}                                       # shared: later laps never redraw covered road
    for s_id, segment in enumerate(track["segments"]):
        points, indices = segment["points"], segment["indices"]
        dist = _cumulative(points)
        tangents = _tangents(points, dist, HEADING_WINDOW_M)
        scene.segments.append({"points": points, "indices": indices, "tangents": tangents, "dist": dist})
        for pos, index in enumerate(indices):
            scene.where[index] = (s_id, pos)
        if centre is None:
            _surface(scene, points, half, cover, s_id)
    for n, points in enumerate(centre or ()):
        if len(points) >= 2:
            _surface(scene, points, half, cover, n)
    scene.surface_centre = "reference" if centre else "car_path"
    if not scene.segments:
        raise ValueError("track_unavailable")
    # Path start and end posts (the recording's, never a start/finish line).
    first, last = scene.segments[0]["points"][0], scene.segments[-1]["points"][-1]
    _post(scene.markers, first[0], first[1], START_RGB)
    _post(scene.markers, last[0], last[1], END_RGB)
    _ground(scene)
    _broadcast_cameras(scene)
    if track.get("timed"):
        scene.times = track["times"]
        scene.timed_times = track["timed_times"]
        scene.timed_index = track["timed_index"]
    return scene


def _ground(scene):
    x0, y0, x1, y1 = scene.bounds
    margin = max(200.0, 0.15 * scene.extent)
    gx0 = math.floor((x0 - margin) / GRID_STEP_M) * GRID_STEP_M
    gy0 = math.floor((y0 - margin) / GRID_STEP_M) * GRID_STEP_M
    gx1 = math.ceil((x1 + margin) / GRID_STEP_M) * GRID_STEP_M
    gy1 = math.ceil((y1 + margin) / GRID_STEP_M) * GRID_STEP_M
    for x, y in ((gx0, gy0), (gx1, gy0), (gx1, gy1), (gx0, gy0), (gx1, gy1), (gx0, gy1)):
        _vertex(scene.ground, x, y, -0.05, GROUND_RGB)
    x = gx0
    while x <= gx1 + 1e-6:
        _vertex(scene.grid, x, gy0, -0.03, GRID_RGB)
        _vertex(scene.grid, x, gy1, -0.03, GRID_RGB)
        x += GRID_STEP_M
    y = gy0
    while y <= gy1 + 1e-6:
        _vertex(scene.grid, gx0, y, -0.03, GRID_RGB)
        _vertex(scene.grid, gx1, y, -0.03, GRID_RGB)
        y += GRID_STEP_M


def _broadcast_cameras(scene):
    """Trackside camera spots every ~220 m, on the outside of the bend (deterministic)."""
    for segment in scene.segments:
        points, tangents, dist = segment["points"], segment["tangents"], segment["dist"]
        target = 0.0
        for k, d in enumerate(dist):
            if d < target:
                continue
            target = d + BROADCAST_SPACING_M
            a = tangents[max(0, k - 5)]
            b = tangents[min(len(tangents) - 1, k + 5)]
            turn = a[0] * b[1] - a[1] * b[0]              # > 0: bending left -> camera on the right
            side = -1.0 if turn > 0 else 1.0
            (x, y), (tx, ty) = points[k], tangents[k]
            off = side * (scene.width_m / 2 + BROADCAST_OFFSET_M)
            scene.cameras.append((x - ty * off, y + tx * off, BROADCAST_HEIGHT_M))


# -- racing line --------------------------------------------------------------------
def _gradient(stops, u):
    u = min(max(u, 0.0), 1.0)
    for (u0, c0), (u1, c1) in zip(stops, stops[1:]):
        if u <= u1:
            f = 0.0 if u1 == u0 else (u - u0) / (u1 - u0)
            return tuple(a + (b - a) * f for a, b in zip(c0, c1))
    return stops[-1][1]


def sample_colors(scene: Scene, mode: str, channels: dict, delta: dict | None = None):
    """Per-sample RGB of the racing line and the legend range (lo, hi, unit).

    Values are the last real sample at each position's measured time; a position without a time
    or without a value is grey (no data), never filled in.
    """
    if mode not in COLOR_MODES:
        raise ValueError("mode")
    colors = {}
    times = scene.times
    if mode == "delta":
        values = delta or {}
        span = max((abs(v) for v in values.values()), default=0.0) or 1.0
        for index, value in values.items():
            u = 0.5 + 0.5 * max(-1.0, min(1.0, value / span))
            colors[index] = _gradient(((0.0, (0.15, 0.90, 0.45)), (0.5, (0.92, 0.93, 0.95)),
                                       (1.0, (1.00, 0.25, 0.25))), u)
        return colors, (-span, span, "s")
    if mode == "lateral":
        # V2.1: signed lateral distance to the reference (+ left, - right); only reliable matches.
        values = delta or {}
        span = min(max(max((abs(v) for v in values.values()), default=0.0), 1.0), 6.0)
        for index, value in values.items():
            u = 0.5 - 0.5 * max(-1.0, min(1.0, value / span))
            colors[index] = _gradient(((0.0, LATERAL_LEFT_RGB), (0.5, (0.92, 0.93, 0.95)),
                                       (1.0, LATERAL_RIGHT_RGB)), u)
        return colors, (span, -span, "m")
    name, unit = {"speed": ("Ground Speed", "km/h"), "throttle": ("Throttle Pos", "%"),
                  "brake": ("Brake Pos", "%")}[mode]
    channel = channels.get(name)
    raw = {}
    if channel is not None and times is not None:
        for segment in scene.segments:
            for index in segment["indices"]:
                if index < len(times):
                    value = channel.at(times[index])
                    if value is not None:
                        raw[index] = value
    if mode == "speed":
        lo, hi = (min(raw.values()), max(raw.values())) if raw else (0.0, 1.0)
        span = (hi - lo) or 1.0
        colors = {i: _gradient(SPEED_STOPS, (v - lo) / span) for i, v in raw.items()}
        return colors, (lo, hi, unit)
    on = (0.20, 0.95, 0.45) if mode == "throttle" else (1.00, 0.20, 0.25)
    off = (0.22, 0.24, 0.27)
    colors = {i: tuple(a + (b - a) * min(max(v / 100.0, 0.0), 1.0) for a, b in zip(off, on))
              for i, v in raw.items()}
    return colors, (0.0, 100.0, unit)


OUTLINE_RGB = (0.03, 0.035, 0.045)
OUTLINE_EXTRA_M = 0.45        # dark border around data ribbons: legible on asphalt and edges
FOCUS_Z_M = 0.062             # focused lap above dimmed laps (0.05) and below the reference (0.07)


def _ribbon(buf, points, tangents, width_m, z, cols, alphas=None, outline=True, heights=None):
    """`heights` (per point, metres) lifts the ribbon onto a measured/physical surface."""
    lift = (lambda dz: z + dz) if heights is None else (lambda dz: [h + z + dz for h in heights])
    if outline:   # drawn first and slightly lower: the coloured ribbon always sits on top of it
        outer = width_m + OUTLINE_EXTRA_M * max(1.0, width_m / LINE_WIDTH_M) ** 0.5
        _strip(buf, _offset(points, tangents, outer / 2), _offset(points, tangents, -outer / 2), lift(-0.006),
               [OUTLINE_RGB] * len(points), 0.85, None if alphas is None else [0.85 * a for a in alphas])
    _strip(buf, _offset(points, tangents, width_m / 2), _offset(points, tangents, -width_m / 2), lift(0.0), cols,
           1.0, alphas)


def racing_line(scene: Scene, colors: dict, width_m: float = LINE_WIDTH_M, alpha: dict | None = None,
                outline: bool = True, heights: dict | None = None) -> array:
    """The car's recorded path as a coloured ribbon just above the surface.

    `width_m` only changes legibility (a wider ribbon for distant overview cameras); `alpha`
    (index -> opacity) dims laps other than the one being analysed; a dark outline separates the
    data from the illustrative surface.
    """
    buf = array("f")
    for segment in scene.segments:
        points, tangents = segment["points"], segment["tangents"]
        if len(points) < 2:
            continue
        cols = [colors.get(i, NO_DATA_RGB) for i in segment["indices"]]
        zs = None if heights is None else [heights.get(i, 0.0) for i in segment["indices"]]
        if alpha is None:
            _ribbon(buf, points, tangents, width_m, 0.05, cols, None, outline, zs)
            continue
        alphas = [alpha.get(i, 1.0) for i in segment["indices"]]
        # The lap in focus sits slightly higher: overlapping dimmed laps (same road) never cover it.
        start = 0
        for focused, run in itertools.groupby(alphas, key=lambda a: a >= 1.0):
            end = start + len(list(run))
            part = slice(start, min(end + 1, len(points)))        # one shared point: no gap
            if part.stop - part.start >= 2:
                _ribbon(buf, points[part], tangents[part], width_m, FOCUS_Z_M if focused else 0.05,
                        cols[part], alphas[part], outline, None if zs is None else zs[part])
            start = end
    return buf


def lap_pieces(scene: Scene, colors: dict, group_of: dict, width_m: float = LINE_WIDTH_M, focused: bool = False,
               heights: dict | None = None, only=None) -> dict:
    """PERF-03: the racing line split by lap ({group key: buffer}), each piece at one opacity.

    The focused lap's piece (focused=True) joined with the other laps' dimmed pieces draws what
    racing_line() draws for that focus (same ribbons, runs and shared boundary points), so a lap change
    is an array join instead of rebuilding a whole stint (~0.5 s for 22 648 positions). `group_of`:
    index -> lap key (indices missing from it form the None group); `only` limits it to one key.
    """
    out = {}
    a, z = (1.0, FOCUS_Z_M) if focused else (0.25, 0.05)
    for segment in scene.segments:
        points, tangents, indices = segment["points"], segment["tangents"], segment["indices"]
        if len(points) < 2:
            continue
        cols = [colors.get(i, NO_DATA_RGB) for i in indices]
        zs = None if heights is None else [heights.get(i, 0.0) for i in indices]
        start = 0
        for key, run in itertools.groupby(indices, key=lambda i: group_of.get(i)):
            end = start + len(list(run))
            part = slice(start, min(end + 1, len(points)))        # one shared point: no gap
            if (only is None or key == only) and part.stop - part.start >= 2:
                _ribbon(out.setdefault(key, array("f")), points[part], tangents[part], width_m, z, cols[part],
                        [a] * (part.stop - part.start), True, None if zs is None else zs[part])
            start = end
    return out


def reference_line(segments, width_m: float = REFERENCE_WIDTH_M, outline: bool = True, height_at=None) -> array:
    """The reference path (list of point lists, scene frame) as a violet ribbon above the surface."""
    buf = array("f")
    for points in segments:
        if len(points) < 2:
            continue
        tangents = _tangents(points, _cumulative(points), HEADING_WINDOW_M)
        zs = None if height_at is None else [height_at(x, y) for x, y in points]
        _ribbon(buf, points, tangents, width_m, 0.07, [REFERENCE_RGB] * len(points), None, outline, zs)
    return buf


# -- V2.2 vehicles ----------------------------------------------------------------------
VEHICLE_CATEGORIES = ("hypercar", "lmp2", "lmgt3")
# Illustrative outer dimensions (length, width, height) in metres for each category silhouette;
# typical of the class, never measured from a specific car.
VEHICLE_DIMENSIONS = {"hypercar": (5.00, 2.00, 1.10), "lmp2": (4.75, 1.90, 1.05), "lmgt3": (4.60, 2.00, 1.30),
                      "generic": (CAR_LENGTH_M, CAR_WIDTH_M, CAR_HEIGHT_M)}


def vehicle_category(car_class):
    """Category from the DECLARED car class only (never guessed from the car name), else None."""
    if not isinstance(car_class, str):
        return None
    key = "".join(ch for ch in car_class.lower() if ch.isalnum())
    if key in ("hyper", "hypercar", "lmh", "lmdh"):
        return "hypercar"
    if key.startswith("lmp2"):
        return "lmp2"
    if key in ("gt3", "lmgt3"):
        return "lmgt3"
    return None


def vehicle_mesh(category, rgb, alpha=1.0) -> array:
    """HOST vertices of the category silhouette (TRACK-VEHICLE-MESH-01) or the generic car."""
    if category in VEHICLE_CATEGORIES:
        from stintoryx.tracks.race_vehicle_mesh import build_vehicle_mesh
        return build_vehicle_mesh(category, dimensions=VEHICLE_DIMENSIONS[category], rgb=rgb,
                                  alpha=alpha).to_host_vertices()
    return car_mesh(rgb, alpha)


def vehicle_shadow(category) -> array:
    """Soft contact shadow under the car (decoration of the car model, not track geometry)."""
    length, width, _ = VEHICLE_DIMENSIONS.get(category, VEHICLE_DIMENSIONS["generic"])
    buf = array("f")
    rings = ((0.0, 0.42), (0.35, 0.22), (0.7, 0.0))   # (extra margin m, alpha): darker under the car
    for (m0, a0), (m1, a1) in zip(rings, rings[1:]):
        def quad(m):
            hx, hy = length / 2 + m, width / 2 + m
            return [(hx, hy), (-hx, hy), (-hx, -hy), (hx, -hy), (hx, hy)]
        inner, outer = quad(m0), quad(m1)
        for k in range(4):
            for (x, y), a in ((inner[k], a0), (outer[k], a1), (outer[k + 1], a1),
                              (inner[k], a0), (outer[k + 1], a1), (inner[k + 1], a0)):
                _vertex(buf, x, y, 0.025, (0.0, 0.0, 0.0), a)
    hx, hy = length / 2, width / 2
    for x, y in ((hx, hy), (-hx, hy), (-hx, -hy), (hx, hy), (-hx, -hy), (hx, -hy)):
        _vertex(buf, x, y, 0.025, (0.0, 0.0, 0.0), rings[0][1])
    return buf


def zone_markers(starts, ends) -> array:
    """Posts where the car leaves the reference (amber) and where it rejoins it (teal)."""
    buf = array("f")
    for x, y in starts:
        _post(buf, x, y, ZONE_START_RGB, height=2.2, size=0.5)
    for x, y in ends:
        _post(buf, x, y, ZONE_END_RGB, height=2.2, size=0.5)
    return buf


def overview_line_width(scene: Scene) -> float:
    """Ribbon width that stays visible from an overview camera (display only)."""
    return min(max(LINE_WIDTH_M, scene.extent / 350.0, scene.width_m * 0.35), scene.width_m * 0.8)


# -- time ---------------------------------------------------------------------------
def pose_at(scene: Scene, t) -> Pose | None:
    """Car pose at time t: the last real sample, blended towards the next one only for display."""
    if t is None or not scene.timed_times:
        return None
    k = bisect_right(scene.timed_times, t + 1e-9) - 1
    if k < 0:
        return None
    index, t0 = scene.timed_index[k], scene.timed_times[k]
    s_id, pos = scene.where[index]
    segment = scene.segments[s_id]
    (x, y), (tx, ty) = segment["points"][pos], segment["tangents"][pos]
    period = 1.0 / scene.hz if scene.hz else 0.0
    if k + 1 < len(scene.timed_index):
        nxt, t1 = scene.timed_index[k + 1], scene.timed_times[k + 1]
        if scene.where.get(nxt) == (s_id, pos + 1) and 0 < t1 - t0 <= 1.5 * period + 1e-9:
            f = min(max((t - t0) / (t1 - t0), 0.0), 1.0)
            (x2, y2), (tx2, ty2) = segment["points"][pos + 1], segment["tangents"][pos + 1]
            return Pose(x + (x2 - x) * f, y + (y2 - y) * f,
                        math.atan2(ty + (ty2 - ty) * f, tx + (tx2 - tx) * f), index, f > 0)
    if t - t0 > period + 1e-9:
        return None                                    # no real sample recent enough
    return Pose(x, y, math.atan2(ty, tx), index, False)


def step_time(scene: Scene, t, direction: int):
    """Measured tick of the next (direction=1) or previous (-1) real sample."""
    ticks = scene.timed_times
    if not ticks:
        return None
    if t is None:
        return ticks[0] if direction > 0 else ticks[-1]
    k = bisect_right(ticks, t + 1e-9) if direction > 0 else bisect_left(ticks, t - 1e-9) - 1
    return ticks[min(max(k, 0), len(ticks) - 1)]


# -- ghost lap and delta ------------------------------------------------------------------
def _lap_distance(channel: Channel, lap: Lap):
    a = bisect_left(channel.times, lap.start - 1e-9)
    b = bisect_right(channel.times, lap.end + 1e-9)
    taus = [t - lap.start for t in channel.times[a:b]]
    dists = list(channel.values[a:b])
    if len(taus) < 2 or any(d2 < d1 for d1, d2 in zip(dists, dists[1:])):
        return None                                    # needs monotonic distance (verified laps)
    return taus, dists


def ghost_ready(laps, a_uid, b_uid, channels) -> str | None:
    """None when the pair can be overlaid, else a reason code."""
    pick = {lap.uid: lap for lap in laps}
    verified = [lap for lap in laps if lap.verified]
    if len(verified) < 2:
        return "ghost_need_two"
    if a_uid not in pick or b_uid not in pick or a_uid == b_uid:
        return "ghost_pick_two"
    if not (pick[a_uid].verified and pick[b_uid].verified):
        return "ghost_not_verified"
    if "Lap Dist" not in channels:
        return "ghost_no_distance"
    return None


def lap_delta(channels: dict, lap_a: Lap, lap_b: Lap):
    """{tau_a: B - A seconds} at A's Lap Dist samples; time of B at that distance is interpolated."""
    channel = channels.get("Lap Dist")
    if channel is None:
        return None
    a, b = _lap_distance(channel, lap_a), _lap_distance(channel, lap_b)
    if a is None or b is None:
        return None
    taus_b, dists_b = b
    out = []
    for tau, d in zip(*a):
        k = bisect_left(dists_b, d)
        if k == 0 or k >= len(dists_b):
            continue                                   # outside B's measured distance range
        d0, d1 = dists_b[k - 1], dists_b[k]
        tb = taus_b[k - 1] + (taus_b[k] - taus_b[k - 1]) * ((d - d0) / (d1 - d0) if d1 > d0 else 0.0)
        out.append((tau, tb - tau))
    return out or None


def delta_at(delta, tau):
    """Last computed delta at or before tau (None outside the lap)."""
    if not delta or tau is None or tau < delta[0][0]:
        return None
    k = bisect_right([d[0] for d in delta], tau + 1e-9) - 1
    return delta[k][1] if k >= 0 else None


def delta_colors_by_index(scene: Scene, lap_a: Lap, delta) -> dict:
    """Map the A-lap delta onto spatial samples of lap A (others stay 'no data')."""
    if not delta or scene.times is None:
        return {}
    taus = [d[0] for d in delta]
    out = {}
    for segment in scene.segments:
        for index in segment["indices"]:
            if index < len(scene.times):
                t = scene.times[index]
                if lap_a.start <= t <= lap_a.end:
                    k = bisect_right(taus, t - lap_a.start + 1e-9) - 1
                    if k >= 0:
                        out[index] = delta[k][1]
    return out
