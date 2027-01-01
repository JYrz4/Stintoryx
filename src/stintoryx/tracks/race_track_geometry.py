"""RE-TRACK-REFERENCE-V2.1: contracts for future measured track geometry (CAD/survey). No importer.

What a future importer must deliver, so the viewer can draw REAL limits instead of the
illustrative surface:
  * a coordinate frame and its transform to Stintoryx's local metres (stintoryx.tracks.race_track_reference.Frame),
    estimated from control points with known positions in both systems (residuals reported);
  * elements: asphalt edges (left/right), kerbs, run-off areas, walls — each with provenance.
Nothing is invented: no width, height, elevation, kerb or wall exists unless a source measured
it. Elevation (z) stays None unless the source provides it. Widths are never stored: they follow
from two measured edges. Observed car paths can never become track limits.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

ELEMENT_KINDS = ("asphalt_left", "asphalt_right", "kerb", "runoff", "wall")
MEASURED_SOURCES = ("cad", "survey")          # may define physical elements
SOURCES = MEASURED_SOURCES + ("manual",)       # manual: reference marks only, never limits
RUNOFF_SURFACES = ("asphalt", "gravel", "grass", "other")
CONTROL_KINDS = ("survey_marker", "start_finish", "manual")


@dataclass(frozen=True)
class ControlPoint:
    """A point known in both systems: game frame (degrees) and source frame (metres)."""
    id: str
    game_latlon: tuple          # (lat, lon) in the LMU game frame
    source_xy: tuple            # (x, y) metres in the CAD/survey frame
    kind: str = "survey_marker"


@dataclass(frozen=True)
class SimilarityTransform:
    """source metres -> local metres: rotate, scale, translate (2D). Residuals in metres."""
    scale: float
    rotation_rad: float
    tx: float
    ty: float
    residual_rms_m: float
    control_ids: tuple

    def apply(self, x, y):
        c, s = math.cos(self.rotation_rad) * self.scale, math.sin(self.rotation_rad) * self.scale
        return c * x - s * y + self.tx, s * x + c * y + self.ty


@dataclass(frozen=True)
class Element:
    kind: str                           # ELEMENT_KINDS
    points: tuple                       # ((x, y), ...) source metres; polygon closed by ring for runoff
    source: str                         # SOURCES
    source_ref: str                     # file/layer/feature id in the source
    side: str | None = None             # left | right for edges and kerbs
    surface: str | None = None          # runoff only
    z: tuple | None = None              # measured elevations per point, else None
    height_m: float | None = None       # walls: measured height only


@dataclass(frozen=True)
class TrackGeometry:
    circuit: str
    layout: str
    source_frame: str                   # e.g. "ETRS89 / UTM 30N" or the CAD drawing frame name
    units: str = "m"
    control_points: tuple = ()
    transform: SimilarityTransform | None = None
    elements: tuple = field(default_factory=tuple)
    version: int = 1


def estimate_similarity(pairs):
    """Least-squares 2D similarity from [(id, (sx, sy), (lx, ly))] (source -> local metres).

    Needs at least two distinct points; returns None otherwise. Residuals are reported, never hidden.
    """
    pts = [(i, s, l) for i, s, l in pairs]
    if len(pts) < 2:
        return None
    n = len(pts)
    msx = sum(s[0] for _, s, _ in pts) / n
    msy = sum(s[1] for _, s, _ in pts) / n
    mlx = sum(l[0] for _, _, l in pts) / n
    mly = sum(l[1] for _, _, l in pts) / n
    a = b = var = 0.0
    for _, (sx, sy), (lx, ly) in pts:
        x, y, u, v = sx - msx, sy - msy, lx - mlx, ly - mly
        a += x * u + y * v
        b += x * v - y * u
        var += x * x + y * y
    if var <= 1e-12:
        return None
    rotation = math.atan2(b, a)
    scale = math.hypot(a, b) / var
    c, s = math.cos(rotation) * scale, math.sin(rotation) * scale
    tx, ty = mlx - (c * msx - s * msy), mly - (s * msx + c * msy)
    t = SimilarityTransform(scale, rotation, tx, ty, 0.0, tuple(i for i, _, _ in pts))
    residuals = [math.hypot(*(p - q for p, q in zip(t.apply(*sxy), lxy))) for _, sxy, lxy in pts]
    rms = math.sqrt(sum(r * r for r in residuals) / n)
    return SimilarityTransform(scale, rotation, tx, ty, rms, t.control_ids)


def _finite_points(points):
    return (isinstance(points, tuple) and len(points) >= 2
            and all(isinstance(p, tuple) and len(p) == 2 and all(isinstance(v, (int, float)) and math.isfinite(v)
                                                                   for v in p) for p in points))


def validate(geometry: TrackGeometry):
    """List of problem codes; empty means the contract is satisfied (nothing is repaired)."""
    problems = []
    if not (geometry.circuit and geometry.layout and geometry.source_frame):
        problems.append("identity_or_frame_missing")
    if geometry.units != "m":
        problems.append("units_not_metres")
    ids = [c.id for c in geometry.control_points]
    if len(ids) != len(set(ids)):
        problems.append("control_id_duplicated")
    if geometry.elements and geometry.transform is None:
        problems.append("transform_missing")
    if geometry.transform is not None:
        if len(geometry.transform.control_ids) < 2 or not set(geometry.transform.control_ids) <= set(ids):
            problems.append("transform_controls_invalid")
        if not math.isfinite(geometry.transform.residual_rms_m):
            problems.append("transform_residual_invalid")
    for n, e in enumerate(geometry.elements):
        where = f"element_{n}"
        if e.kind not in ELEMENT_KINDS:
            problems.append(f"{where}:kind")
        if e.source not in SOURCES:
            problems.append(f"{where}:source")
        elif e.source not in MEASURED_SOURCES:
            problems.append(f"{where}:not_measured")      # manual marks are never physical limits
        if not e.source_ref:
            problems.append(f"{where}:source_ref")
        if not _finite_points(e.points):
            problems.append(f"{where}:points")
        if e.kind in ("asphalt_left", "asphalt_right", "kerb") and e.side not in ("left", "right"):
            problems.append(f"{where}:side")
        if e.kind == "runoff" and e.surface not in RUNOFF_SURFACES:
            problems.append(f"{where}:surface")
        if e.kind != "runoff" and e.surface is not None:
            problems.append(f"{where}:surface_unexpected")
        if e.z is not None and (len(e.z) != len(e.points) or not all(isinstance(v, (int, float)) for v in e.z)):
            problems.append(f"{where}:z")
        if e.height_m is not None and (e.kind != "wall" or not (e.height_m > 0)):
            problems.append(f"{where}:height")
    return problems
