"""RE-TRACK-REFERENCE-V2.1: spatial references and trajectory comparison (no Qt, no DuckDB).

Three things are kept apart (see also stintoryx.tracks.race_track_scene):
  * the illustrative road surface (approximate, never used for track-limit claims);
  * the REFERENCE path (another recorded lap, the best registered lap or a manual reference);
  * the analysed path of the car (the recording loaded in Analyze).

Reference kinds (never "ideal line"; a slow lap is never promoted):
  observed         any recorded path used for spatial comparison, whatever its D1 tier;
  best_registered  the D1-verified lap with the lowest OFFICIAL LMU lap time among the candidates;
  manual           a path the user saved earlier (may be invalid for time comparison);
  A/B validated    a capability, not a source: both laps D1-verified and identities equal.

Frames: LMU "GPS" channels are a planar game frame in degrees. build_track() projects each
recording around its own mean position, so two recordings do not share metres. Here every path
is projected with ONE explicit origin (the analysed recording's, reproduced from the same
samples build_track used), and a second recording is accepted only when its declared
circuit/layout match AND its path overlaps the analysed one (gross frame mismatch -> rejected).
Sub-15 m systematic offsets between recordings cannot be detected without control points.

Correspondence works on distance travelled along the reference: a match is tracked
monotonically in arc length, opposite headings are rejected and, when two reference stretches
are both plausible (hairpins, close parallel straights), the result is "not available".
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from stintoryx.tracks.race_spatial_track import EARTH_RADIUS_M, build_track
from stintoryx.tracks.race_track_scene import HEADING_WINDOW_M, _cumulative, _tangents

KINDS = ("observed", "best_registered", "manual")
SEARCH_M = 25.0            # candidate radius around an analysed sample
# Beyond this a match is not a lateral deviation but another road (e.g. a pit lane parallel to
# the straight, ~20 m away at Fuji in real recordings): reported as "far", never as a deviation.
# Heuristic without measured track limits (see core.race_track_geometry for future CAD edges).
LATERAL_LIMIT_M = 12.0
HEADING_COS = 0.5          # max 60 deg between directions of travel
REACQUIRE_MARGIN_M = 8.0   # a re-acquired match must beat the next plausible stretch by this
CLUSTER_GAP_M = 40.0       # candidates further apart along the reference are distinct stretches
LAP_DIST_WINDOW_M = 80.0   # Lap Dist prior: same lap distance +- this
NEAR_M = 15.0              # frame accreditation: "on the same road"
OVERLAP_MIN = 0.6
MEDIAN_MAX_M = 6.0
SEG_GAP_S = 1.0e6          # arc-length gap between reference segments (never bridged)
ZONE_THRESHOLD_M = 1.5
ZONE_EXIT_RATIO = 0.6
ZONE_MIN_LENGTH_M = 10.0
_CELL_M = 25.0


# -- frames and paths -------------------------------------------------------------
@dataclass(frozen=True)
class Frame:
    """Equirectangular local metres around (lat0, lon0) of the game's degree frame."""
    lat0: float
    lon0: float

    def project(self, lat, lon):
        scale_x = EARTH_RADIUS_M * math.cos(math.radians(self.lat0))
        return scale_x * math.radians(lon - self.lon0), EARTH_RADIUS_M * math.radians(lat - self.lat0)

    @classmethod
    def of_track(cls, track, spatial):
        """The origin build_track() used: mean of every sample kept in its segments."""
        indices = [i for s in track["segments"] for i in s["indices"]]
        lats, lons = spatial["latitude"], spatial["longitude"]
        return cls(sum(lats[i] for i in indices) / len(indices), sum(lons[i] for i in indices) / len(indices))


@dataclass
class Path:
    """A projected path: segments never bridged, with arc length, heading and per-sample data."""
    segments: list                         # dicts: points, indices, tangents, s (local arc length)
    times: list | None = None              # spatial index -> measured tick
    lap_dist: dict = field(default_factory=dict)   # spatial index -> Lap Dist (m)
    offsets: list = field(default_factory=list)    # global arc-length offset of each segment

    @property
    def length_m(self):
        return sum(seg["s"][-1] for seg in self.segments if seg["s"])


def path_from_spatial(spatial, frame: Frame, *, span=None, lap_dist=None):
    """Validated path (build_track rules: invalid samples dropped, jumps split, never closed).

    span=(t0, t1) keeps only samples with a measured time inside it. lap_dist: list aligned with
    the spatial samples (None where absent). Returns None when no usable path remains.
    """
    if not isinstance(spatial, dict) or spatial.get("status") != "ready":
        return None
    times = spatial.get("times")
    if span is not None:
        if not isinstance(times, list):
            return None
        t0, t1 = span
        keep = [i for i, t in enumerate(times) if t is not None and t0 - 1e-9 <= t <= t1 + 1e-9]
        sub = dict(spatial, latitude=[spatial["latitude"][i] for i in keep],
                   longitude=[spatial["longitude"][i] for i in keep], times=[times[i] for i in keep])
        dist = None if lap_dist is None else [lap_dist[i] for i in keep]
        return path_from_spatial(sub, frame, lap_dist=dist)
    track = build_track(spatial)
    if track.get("status") != "ready":
        return None
    lats, lons = spatial["latitude"], spatial["longitude"]
    segments, offsets, offset = [], [], 0.0
    for seg in track["segments"]:
        points = [frame.project(lats[i], lons[i]) for i in seg["indices"]]
        s = _cumulative(points)
        segments.append({"points": points, "indices": list(seg["indices"]),
                         "tangents": _tangents(points, s, HEADING_WINDOW_M), "s": s})
        offsets.append(offset)
        offset += s[-1] + SEG_GAP_S
    dist = {}
    if lap_dist is not None:
        dist = {i: v for i, v in enumerate(lap_dist) if isinstance(v, (int, float)) and math.isfinite(v)}
    return Path(segments, times if track.get("timed") else None, dist, offsets)


# -- references ----------------------------------------------------------------------
@dataclass
class TrackReference:
    kind: str                       # KINDS
    label: str                      # file · lap, or the manual name (not translated)
    identity: tuple                 # (circuit, layout, car) as declared; '' when absent
    source_sha256: str
    spatial: dict                   # raw game-frame samples (latitude, longitude, hz, times)
    lap_dist: list | None = None
    lap_uid: str | None = None
    d1_status: str = "none"         # verified | plausible | ambiguous | not_eligible | none
    recorded_lap_time_s: float | None = None
    span: tuple | None = None       # GPS Time span inside `spatial`, when a lap
    same_recording: bool = False

    @property
    def complete(self):
        """Complete D1-verified lap: the only reference that may centre the surface."""
        return self.d1_status == "verified"


def declared(value):
    return isinstance(value, str) and bool(value.strip())


def same_place(a, b):
    """Circuit and layout declared on both sides and equal (missing is never equal)."""
    return all(declared(x) and declared(y) and x.strip().casefold() == y.strip().casefold()
               for x, y in zip(a[:2], b[:2]))


def best_registered(candidates):
    """The verified lap with the lowest official LMU lap time, or None. Never 'ideal'."""
    timed = [c for c in candidates if c.get("d1_status") == "verified"
             and isinstance(c.get("recorded_lap_time_s"), (int, float)) and c["recorded_lap_time_s"] > 0]
    return min(timed, key=lambda c: (c["recorded_lap_time_s"], str(c.get("lap_uid")))) if timed else None


def ab_validated(analyzed_d1, reference: TrackReference, analyzed_identity):
    """Temporal A/B comparison allowed: both laps D1-verified and declared identity equal."""
    return (analyzed_d1 == "verified" and reference.d1_status == "verified"
            and (reference.same_recording or same_place(analyzed_identity, reference.identity)))


# -- spatial index ---------------------------------------------------------------------
class _Grid:
    """Edges of a path in square cells for radius queries."""

    def __init__(self, path: Path, cell=_CELL_M):
        self.cell, self.path, self.cells = cell, path, {}
        for s_id, seg in enumerate(path.segments):
            pts = seg["points"]
            for k in range(len(pts) - 1):
                (ax, ay), (bx, by) = pts[k], pts[k + 1]
                for cx in range(int(math.floor(min(ax, bx) / cell)), int(math.floor(max(ax, bx) / cell)) + 1):
                    for cy in range(int(math.floor(min(ay, by) / cell)), int(math.floor(max(ay, by) / cell)) + 1):
                        self.cells.setdefault((cx, cy), []).append((s_id, k))

    def near(self, x, y, radius):
        """[(distance, global_s, (qx, qy), tangent, seg, k)] of edges within radius of (x, y)."""
        out, seen = [], set()
        r = int(math.ceil(radius / self.cell))
        cx, cy = int(math.floor(x / self.cell)), int(math.floor(y / self.cell))
        for i in range(cx - r, cx + r + 1):
            for j in range(cy - r, cy + r + 1):
                for edge in self.cells.get((i, j), ()):
                    if edge in seen:
                        continue
                    seen.add(edge)
                    s_id, k = edge
                    seg = self.path.segments[s_id]
                    (ax, ay), (bx, by) = seg["points"][k], seg["points"][k + 1]
                    dx, dy = bx - ax, by - ay
                    length2 = dx * dx + dy * dy
                    f = 0.0 if length2 <= 1e-12 else min(max(((x - ax) * dx + (y - ay) * dy) / length2, 0.0), 1.0)
                    qx, qy = ax + dx * f, ay + dy * f
                    d = math.hypot(x - qx, y - qy)
                    if d > radius:
                        continue
                    if length2 > 1e-12:
                        n = math.sqrt(length2)
                        tangent = (dx / n, dy / n)
                    else:
                        tangent = seg["tangents"][k]
                    s = self.path.offsets[s_id] + seg["s"][k] + f * (seg["s"][k + 1] - seg["s"][k])
                    out.append((d, s, (qx, qy), tangent, s_id, k))
        return out


# -- accreditation -------------------------------------------------------------------
@dataclass
class Accreditation:
    ok: bool
    reason: str               # same_frame | frame_compatible | identity_unverified | frame_incompatible | no_path
    overlap: float | None = None
    median_m: float | None = None
    p90_m: float | None = None


def _sample_every(path: Path, step_m=10.0):
    for seg in path.segments:
        next_s = 0.0
        for p, s in zip(seg["points"], seg["s"]):
            if s >= next_s:
                yield p
                next_s = s + step_m


def accredit(analyzed: Path, reference: Path, *, same_recording, identity_a, identity_r) -> Accreditation:
    """Can these two paths be compared in metres? Same recording: same frame by construction."""
    if analyzed is None or reference is None:
        return Accreditation(False, "no_path")
    if same_recording:
        return Accreditation(True, "same_frame")
    if not same_place(identity_a, identity_r):
        return Accreditation(False, "identity_unverified")
    grid_r, grid_a = _Grid(reference), _Grid(analyzed)
    near_a = [min(c[0] for c in cands) for p in _sample_every(analyzed)
              if (cands := grid_r.near(p[0], p[1], NEAR_M))] or []
    total_a = sum(1 for _ in _sample_every(analyzed)) or 1
    near_r = sum(1 for p in _sample_every(reference) if grid_a.near(p[0], p[1], NEAR_M))
    total_r = sum(1 for _ in _sample_every(reference)) or 1
    overlap = max(len(near_a) / total_a, near_r / total_r)
    if not near_a:
        return Accreditation(False, "frame_incompatible", overlap, None, None)
    near_a.sort()
    median = near_a[len(near_a) // 2]
    p90 = near_a[min(len(near_a) - 1, int(len(near_a) * 0.9))]
    ok = overlap >= OVERLAP_MIN and median <= MEDIAN_MAX_M
    return Accreditation(ok, "frame_compatible" if ok else "frame_incompatible", overlap, median, p90)


# -- correspondence ------------------------------------------------------------------
@dataclass
class Match:
    status: str                     # ok | ambiguous | no_match | far
    lateral_m: float | None = None  # + left of the reference direction of travel, - right
    ref_s: float | None = None      # distance along the reference (global arc length)
    ref_xy: tuple | None = None
    ref_lap_dist: float | None = None


def _clusters(cands):
    cands = sorted(cands, key=lambda c: c[1])
    groups, current = [], [cands[0]]
    for c in cands[1:]:
        if c[1] - current[-1][1] > CLUSTER_GAP_M:
            groups.append(current)
            current = [c]
        else:
            current.append(c)
    groups.append(current)
    return [min(g, key=lambda c: c[0]) for g in groups]


def correspond(analyzed: Path, reference: Path) -> dict:
    """{analysed spatial index: Match}. Monotonic in reference distance; ambiguous -> not available."""
    grid = _Grid(reference)
    ref_dist = reference.lap_dist
    out = {}
    for seg in analyzed.segments:
        prev = None                                      # (global ref s, analysed s)
        for p, t, index, s_a in zip(seg["points"], seg["tangents"], seg["indices"], seg["s"]):
            raw = grid.near(p[0], p[1], SEARCH_M)
            cands = [c for c in raw if c[3][0] * t[0] + c[3][1] * t[1] >= HEADING_COS]
            if not cands:
                out[index] = Match("no_match")
                prev = None
                continue
            chosen = None
            if prev is not None:
                ref_prev, a_prev = prev
                advance = max(s_a - a_prev, 0.0)
                window = [c for c in cands if ref_prev - 5.0 <= c[1] <= ref_prev + advance * 1.5 + 10.0]
                if window:
                    best = min(window, key=lambda c: c[0])
                    if best[0] <= LATERAL_LIMIT_M:
                        chosen = best
            if chosen is None:
                groups = _clusters(cands)
                lap = analyzed.lap_dist.get(index)
                if lap is not None and ref_dist:
                    def ref_lap(c):
                        s_id, k = c[4], c[5]
                        return ref_dist.get(reference.segments[s_id]["indices"][k])
                    priored = [g for g in groups if ref_lap(g) is not None and abs(ref_lap(g) - lap) <= LAP_DIST_WINDOW_M]
                    if priored:
                        groups = priored
                groups.sort(key=lambda c: c[0])
                unique = len(groups) == 1 or groups[1][0] - groups[0][0] >= REACQUIRE_MARGIN_M
                if not unique:
                    out[index] = Match("ambiguous")
                    prev = None
                    continue
                if groups[0][0] > LATERAL_LIMIT_M:
                    out[index] = Match("far")
                    prev = None
                    continue
                chosen = groups[0]
            d, s_ref, q, tr, s_id, k = chosen
            lateral = tr[0] * (p[1] - q[1]) - tr[1] * (p[0] - q[0])
            ref_index = reference.segments[s_id]["indices"][k]
            out[index] = Match("ok", lateral, s_ref, q, ref_dist.get(ref_index))
            prev = (s_ref, s_a)
    return out


# -- separation zones ------------------------------------------------------------------
@dataclass
class Zone:
    side: str                 # left | right (of the reference direction of travel)
    start_index: int          # analysed spatial indices
    end_index: int
    start_s: float            # along the reference
    end_s: float
    peak_m: float             # signed
    peak_index: int
    rejoined: bool            # ended back within the threshold (False: data interrupted)
    separated: bool = True    # the separation itself was observed (False: arrived from outside the
                              # reference, e.g. a pit exit merging; no separation point is claimed)


def separation_zones(analyzed: Path, matches: dict, threshold_m=ZONE_THRESHOLD_M,
                     min_length_m=ZONE_MIN_LENGTH_M):
    """Where the path leaves the reference by more than threshold and where it comes back."""
    zones = []
    for seg in analyzed.segments:
        open_zone = None
        close_before = False                                  # previous sample: reliable and within threshold
        for index, s_a in zip(seg["indices"], seg["s"]):
            m = matches.get(index)
            if m is None or m.status != "ok":
                if open_zone:
                    zones.append((open_zone, False))
                open_zone = None
                close_before = False
                continue
            side = "left" if m.lateral_m > 0 else "right"
            if open_zone is None:
                if abs(m.lateral_m) >= threshold_m:
                    open_zone = {"side": side, "start": index, "start_s": m.ref_s, "a0": s_a,
                                 "end": index, "end_s": m.ref_s, "a1": s_a, "peak": m.lateral_m, "peak_i": index,
                                 "separated": close_before}
                close_before = abs(m.lateral_m) < threshold_m
                continue
            if side == open_zone["side"] and abs(m.lateral_m) >= threshold_m * ZONE_EXIT_RATIO:
                open_zone.update(end=index, end_s=m.ref_s, a1=s_a)
                if abs(m.lateral_m) > abs(open_zone["peak"]):
                    open_zone.update(peak=m.lateral_m, peak_i=index)
                continue
            open_zone.update(end=index, end_s=m.ref_s, a1=s_a)
            zones.append((open_zone, True))
            open_zone = None
            close_before = abs(m.lateral_m) < threshold_m
            if abs(m.lateral_m) >= threshold_m:              # crossed straight to the other side
                open_zone = {"side": side, "start": index, "start_s": m.ref_s, "a0": s_a,
                             "end": index, "end_s": m.ref_s, "a1": s_a, "peak": m.lateral_m, "peak_i": index,
                             "separated": True}
        if open_zone:
            zones.append((open_zone, False))
    return [Zone(z["side"], z["start"], z["end"], z["start_s"], z["end_s"], z["peak"], z["peak_i"], rejoined,
                 z["separated"])
            for z, rejoined in zones if z["a1"] - z["a0"] >= min_length_m]


def summary(matches: dict):
    """Share of analysed samples with a reliable match and lateral statistics (metres)."""
    ok = [m.lateral_m for m in matches.values() if m.status == "ok"]
    if not matches:
        return {"matched": 0.0, "mean_abs_m": None, "p95_abs_m": None, "ambiguous": 0}
    magnitudes = sorted(abs(v) for v in ok)
    return {"matched": len(ok) / len(matches),
            "mean_abs_m": sum(magnitudes) / len(magnitudes) if magnitudes else None,
            "p95_abs_m": magnitudes[min(len(magnitudes) - 1, int(len(magnitudes) * 0.95))] if magnitudes else None,
            "ambiguous": sum(1 for m in matches.values() if m.status == "ambiguous")}
