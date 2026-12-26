"""REAL-TRACK-DRIVING-01: automatic LMU -> physical circuit calibration by RIGID shape fit.

What is estimated: one 2D similarity (uniform scale, rotation, translation; a mirror is tested,
never assumed) from the LMU game frame to the physical model frame, fitted by trimmed ICP between
the samples of D1-VERIFIED laps and the physical centreline (1 m profile of the cartographic model).
The recorded trajectory is never deformed: every LMU point moves with the same transform, so the
car keeps its own line (lateral offsets from the centreline are real, not errors to remove).

Labels: the car position on the physical model is ESTIMATED (this transform), the telemetry is
MEASURED. Acceptance thresholds are explicit; a rejected fit is reported, never used.
Independent check: the start/finish line crossing of each verified lap (D1 lap boundary, not used
in the fit) is compared with the physical start/finish marker.
"""
from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass, field, asdict
from pathlib import Path

EARTH_RADIUS_M = 6_371_008.8
CENTERLINE = "centerline.json"
SAMPLE_STEP_M = 4.0
MAX_ITERATIONS = 60
TRIM = 0.9                       # fit on the closest 90 % (pit entries, off-track moments)
ACCEPT = {"rms_m": 6.0, "p95_m": 12.0, "scale_min": 0.95, "scale_max": 1.05, "coverage_min": 0.9,
          "sf_error_m": 25.0}


# -- physical centreline ---------------------------------------------------------------------
def write_centerline(folder: Path, profile_csv: Path, origin_xy, z_ref: float, start_marker) -> Path:
    """[x, y, z] every metre in the physical model frame (Z relative to z_ref) from the profile."""
    points = []
    with open(profile_csv, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            points.append([round(float(row["x_l93"]) - origin_xy[0], 3), round(float(row["y_l93"]) - origin_xy[1], 3),
                           round(float(row["z_track_surface_ign69"]) - z_ref, 3)])
    data = {"kind": "nexo_track_centerline", "version": 1, "step_m": 1.0, "points": points,
            "start_finish": list(start_marker), "source": str(Path(profile_csv).name)}
    path = Path(folder) / CENTERLINE
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@dataclass
class Centerline:
    points: list                 # [(x, y, z)]
    start_finish: tuple          # physical (x, y) of the start/finish marker
    cell: float = 25.0
    _grid: dict = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, folder: Path) -> "Centerline":
        data = json.loads((Path(folder) / CENTERLINE).read_text(encoding="utf-8"))
        if data.get("kind") != "nexo_track_centerline" or len(data.get("points", ())) < 100:
            raise ValueError("centerline_invalid")
        line = cls([tuple(map(float, p)) for p in data["points"]], tuple(data["start_finish"][:2]))
        for i, (x, y, _) in enumerate(line.points):
            line._grid.setdefault((math.floor(x / line.cell), math.floor(y / line.cell)), []).append(i)
        return line

    @property
    def length(self) -> float:
        return sum(math.dist(a[:2], b[:2]) for a, b in zip(self.points, self.points[1:]))

    def nearest(self, x, y, max_ring: int = 40):
        """(index, distance) of the closest centreline point (expanding ring search)."""
        cx, cy = math.floor(x / self.cell), math.floor(y / self.cell)
        best, best_d = None, math.inf
        for ring in range(max_ring + 1):
            for i in range(cx - ring, cx + ring + 1):
                for j in range(cy - ring, cy + ring + 1):
                    if max(abs(i - cx), abs(j - cy)) != ring:
                        continue
                    for k in self._grid.get((i, j), ()):
                        px, py, _ = self.points[k]
                        d = (px - x) ** 2 + (py - y) ** 2
                        if d < best_d:
                            best, best_d = k, d
            if best is not None and math.sqrt(best_d) <= ring * self.cell:
                break
        return best, math.sqrt(best_d)


# -- game frame --------------------------------------------------------------------------
def project(lat, lon, lat0, lon0):
    return (EARTH_RADIUS_M * math.cos(math.radians(lat0)) * math.radians(lon - lon0),
            EARTH_RADIUS_M * math.radians(lat - lat0))


def unproject(x, y, lat0, lon0):
    lat = lat0 + math.degrees(y / EARTH_RADIUS_M)
    return lat, lon0 + math.degrees(x / (EARTH_RADIUS_M * math.cos(math.radians(lat0))))


# -- transform ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Similarity:
    """game-frame metres (around lat0/lon0) -> physical metres; mirror flips x before rotating."""
    scale: float
    rotation_rad: float
    tx: float
    ty: float
    mirror: bool = False

    def apply(self, x, y):
        if self.mirror:
            x = -x
        c, s = math.cos(self.rotation_rad) * self.scale, math.sin(self.rotation_rad) * self.scale
        return c * x - s * y + self.tx, s * x + c * y + self.ty

    def inverse(self, px, py):
        c, s = math.cos(self.rotation_rad), math.sin(self.rotation_rad)
        x, y = px - self.tx, py - self.ty
        x, y = (c * x + s * y) / self.scale, (-s * x + c * y) / self.scale
        return (-x if self.mirror else x), y


def _fit_pairs(pairs, mirror):
    """Least-squares similarity for [(game_xy, physical_xy)], same algebra as estimate_similarity."""
    n = len(pairs)
    src = [((-a[0] if mirror else a[0]), a[1]) for a, _ in pairs]
    msx, msy = sum(p[0] for p in src) / n, sum(p[1] for p in src) / n
    mlx, mly = sum(b[0] for _, b in pairs) / n, sum(b[1] for _, b in pairs) / n
    a = b = var = 0.0
    for (sx, sy), (_, (lx, ly)) in zip(src, pairs):
        x, y, u, v = sx - msx, sy - msy, lx - mlx, ly - mly
        a += x * u + y * v
        b += x * v - y * u
        var += x * x + y * y
    rotation, scale = math.atan2(b, a), math.hypot(a, b) / var
    c, s = math.cos(rotation) * scale, math.sin(rotation) * scale
    return Similarity(scale, rotation, mlx - (c * msx - s * msy), mly - (s * msx + c * msy), mirror)


@dataclass
class Calibration:
    status: str                        # 'estimated' | 'rejected'
    reason: str | None
    transform: Similarity | None
    lat0: float
    lon0: float
    rms_m: float | None = None
    p95_m: float | None = None
    max_m: float | None = None
    coverage: float | None = None
    points: int = 0
    sf_errors_m: tuple = ()
    lap_uids: tuple = ()
    source_sha256: str = ""
    method: str = "rigid similarity, trimmed ICP to the physical centreline (no warping)"

    @property
    def usable(self) -> bool:
        return self.status == "estimated" and self.transform is not None

    def to_json(self) -> dict:
        d = asdict(self)
        d["transform"] = asdict(self.transform) if self.transform else None
        return d

    @classmethod
    def from_json(cls, d: dict) -> "Calibration":
        d = dict(d)
        d["transform"] = Similarity(**d["transform"]) if d.get("transform") else None
        d["sf_errors_m"], d["lap_uids"] = tuple(d.get("sf_errors_m", ())), tuple(d.get("lap_uids", ()))
        return cls(**d)

    def game_to_physical(self, lat, lon):
        return self.transform.apply(*project(lat, lon, self.lat0, self.lon0))


def _resample(points, step):
    out, acc = [points[0]], 0.0
    for a, b in zip(points, points[1:]):
        acc += math.dist(a, b)
        if acc >= step:
            out.append(b)
            acc = 0.0
    return out


def fit(lap_paths_latlon, centerline: Centerline, *, sf_points_latlon=(), lap_uids=(), source_sha256=""):
    """lap_paths_latlon: one list of (lat, lon) per verified lap. Returns a Calibration."""
    laps = [p for p in lap_paths_latlon if len(p) >= 50]
    if not laps:
        return Calibration("rejected", "no_verified_lap", None, 0.0, 0.0)
    flat = [q for lap in laps for q in lap]
    lat0, lon0 = sum(q[0] for q in flat) / len(flat), sum(q[1] for q in flat) / len(flat)
    paths = [[project(la, lo, lat0, lon0) for la, lo in lap] for lap in laps]
    pts = [p for path in paths for p in _resample(path, SAMPLE_STEP_M)]
    lap_len = sum(math.dist(a, b) for a, b in zip(paths[0], paths[0][1:]))
    scale0 = centerline.length / max(lap_len, 1.0)
    # Coarse search: rotation in 2-degree steps, both handedness, centroids matched.
    cl = [p[:2] for p in centerline.points]
    ccx, ccy = sum(p[0] for p in cl) / len(cl), sum(p[1] for p in cl) / len(cl)
    gx, gy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    probe = pts[:: max(1, len(pts) // 250)]
    best = None
    for mirror in (False, True):
        for deg in range(0, 360, 2):
            r = math.radians(deg)
            c, s = math.cos(r) * scale0, math.sin(r) * scale0
            sx = -gx if mirror else gx
            t = Similarity(scale0, r, ccx - (c * sx - s * gy), ccy - (s * sx + c * gy), mirror)
            err = sum(centerline.nearest(*t.apply(*p), max_ring=12)[1] for p in probe) / len(probe)
            if best is None or err < best[0]:
                best = (err, t)
    t = best[1]
    for _ in range(MAX_ITERATIONS):
        matches = []
        for p in pts:
            k, d = centerline.nearest(*t.apply(*p))
            matches.append((d, p, centerline.points[k][:2]))
        matches.sort(key=lambda m: m[0])
        kept = matches[: max(10, int(len(matches) * TRIM))]
        new = _fit_pairs([(p, q) for _, p, q in kept], t.mirror)
        moved = max(math.dist(new.apply(*p), t.apply(*p)) for p in probe)
        t = new
        if moved < 0.01:
            break
    dists = sorted(centerline.nearest(*t.apply(*p))[1] for p in pts)
    rms = math.sqrt(sum(d * d for d in dists) / len(dists))
    p95, worst = dists[int(len(dists) * 0.95) - 1], dists[-1]
    covered = set()
    for p in pts:
        covered.add(centerline.nearest(*t.apply(*p))[0] // 25)
    coverage = len(covered) / (len(centerline.points) // 25 + 1)
    sf = tuple(round(math.dist(t.apply(*project(la, lo, lat0, lon0)), centerline.start_finish), 2)
               for la, lo in sf_points_latlon)
    reasons = []
    if rms > ACCEPT["rms_m"]:
        reasons.append("rms")
    if p95 > ACCEPT["p95_m"]:
        reasons.append("p95")
    if not ACCEPT["scale_min"] <= t.scale <= ACCEPT["scale_max"]:
        reasons.append("scale")
    if coverage < ACCEPT["coverage_min"]:
        reasons.append("coverage")
    if sf and max(sf) > ACCEPT["sf_error_m"]:
        reasons.append("start_finish")
    return Calibration("rejected" if reasons else "estimated", ",".join(reasons) or None, t, lat0, lon0,
                       round(rms, 3), round(p95, 3), round(worst, 3), round(coverage, 4), len(pts), sf,
                       tuple(lap_uids), source_sha256)


# -- persistence and use in a scene -------------------------------------------------------
CALIBRATION = "calibration.json"


def save(folder: Path, calibration: Calibration) -> Path:
    path = Path(folder) / CALIBRATION
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"kind": "nexo_track_calibration", "version": 1, **calibration.to_json()},
                              indent=1), encoding="utf-8")
    tmp.replace(path)
    return path


def load(folder: Path) -> Calibration | None:
    """The stored calibration of a tile set, only if it was accepted ('estimated'); else None."""
    try:
        data = json.loads((Path(folder) / CALIBRATION).read_text(encoding="utf-8"))
        if data.pop("kind", None) != "nexo_track_calibration" or data.pop("version", None) != 1:
            return None
        cal = Calibration.from_json(data)
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return cal if cal.usable else None


def scene_transform(calibration: Calibration, lat0: float, lon0: float, half_size_m: float = 8000.0):
    """Similarity from a recording's scene metres (its own lat0/lon0) to physical metres.

    Exact chain (scene -> game degrees -> calibration metres -> physical) fitted on a 21 x 21 grid:
    the two equirectangular frames differ only by tiny terms, reported as the max residual (m).
    """
    pairs = []
    for i in range(21):
        for j in range(21):
            x, y = -half_size_m + i * half_size_m / 10, -half_size_m + j * half_size_m / 10
            pairs.append(((x, y), calibration.game_to_physical(*unproject(x, y, lat0, lon0))))
    t = _fit_pairs(pairs, calibration.transform.mirror)
    return t, max(math.dist(t.apply(*a), b) for a, b in pairs)


class HeightField:
    """Physical track-surface height (m, model frame) under a scene point, from the centreline."""

    def __init__(self, centerline: Centerline, scene_to_physical: Similarity):
        self.centerline, self.transform = centerline, scene_to_physical

    def at(self, x, y) -> float:
        k, _ = self.centerline.nearest(*self.transform.apply(x, y), max_ring=8)
        return self.centerline.points[k][2] if k is not None else 0.0
