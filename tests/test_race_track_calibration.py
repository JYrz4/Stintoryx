"""REAL-TRACK-DRIVING-01: rigid LMU -> physical calibration (synthetic, exactly known transforms)."""
from __future__ import annotations

import json
import math

import pytest

from stintoryx.tracks import race_track_calibration as cal

LAT0, LON0 = 60.0, 0.02


def oval(n=1400, straight=900.0, radius=220.0):
    """Closed, asymmetric centreline (x, y) every ~1.6 m; physical frame."""
    lap = 2 * straight + 2 * math.pi * radius
    out = []
    for k in range(n):
        u = lap * k / n
        if u < straight:            # a chicane on this straight only: no rotational symmetry
            bump = 35.0 * math.sin(math.pi * (u - 300.0) / 160.0) ** 2 if 300.0 <= u <= 460.0 else 0.0
            out.append((u, -radius + bump))
        elif u < straight + math.pi * radius:
            a = (u - straight) / radius - math.pi / 2
            out.append((straight + radius * math.cos(a), radius * math.sin(a)))
        elif u < 2 * straight + math.pi * radius:
            out.append((straight - (u - straight - math.pi * radius), radius))
        else:
            a = (u - 2 * straight - math.pi * radius) / radius + math.pi / 2
            out.append((radius * math.cos(a), radius * math.sin(a)))
    return out


def centerline(tmp_path):
    pts = oval()
    (tmp_path / cal.CENTERLINE).write_text(json.dumps({
        "kind": "nexo_track_centerline", "version": 1, "step_m": 1.6,
        "points": [[x, y, 0.01 * x] for x, y in pts], "start_finish": [0.0, -220.0]}))
    return cal.Centerline.load(tmp_path)


def lmu_lap(truth: cal.Similarity, lateral=2.0):
    """LMU degrees of a lap driven `lateral` m inside the centreline, through the INVERSE truth."""
    pts = oval()
    out = []
    for i, (x, y) in enumerate(pts):
        nx, ny = pts[(i + 1) % len(pts)][0] - x, pts[(i + 1) % len(pts)][1] - y
        d = math.hypot(nx, ny)
        px, py = x - ny / d * lateral, y + nx / d * lateral          # offset to the left: a real line
        gx, gy = truth.inverse(px, py)
        out.append(cal.unproject(gx, gy, LAT0, LON0))
    return out


@pytest.mark.parametrize("mirror", [False, True])
def test_fit_recovers_a_rigid_transform_and_never_warps(tmp_path, mirror):
    line = centerline(tmp_path)
    truth = cal.Similarity(1.002, math.radians(37.0), 410.0, -95.0, mirror)
    lap = lmu_lap(truth)
    sf = [cal.unproject(*truth.inverse(0.0, -220.0 + 2.0), LAT0, LON0)]
    result = cal.fit([lap], line, sf_points_latlon=sf, lap_uids=("L1",), source_sha256="s")
    assert result.status == "estimated" and result.transform.mirror == mirror
    assert abs(result.transform.scale - truth.scale) < 0.01            # driving 2 m inside shortens the lap
    assert result.rms_m < 3.0 and result.coverage > 0.95 and result.sf_errors_m[0] < 4.0
    assert abs(math.degrees(result.transform.rotation_rad) - 37.0) < 0.5
    # rigid: two LMU points keep their distance (times the single scale) after the transform
    a, b = cal.project(*lap[0], result.lat0, result.lon0), cal.project(*lap[400], result.lat0, result.lon0)
    assert abs(math.dist(result.transform.apply(*a), result.transform.apply(*b)) - result.transform.scale * math.dist(a, b)) < 1e-6


def test_fit_rejects_wrong_scale_and_bad_start_finish(tmp_path):
    line = centerline(tmp_path)
    shrunk = cal.fit([lmu_lap(cal.Similarity(1.2, 0.3, 0, 0))], line)
    assert shrunk.status == "rejected" and "scale" in shrunk.reason and not shrunk.usable
    far_sf = [cal.unproject(*cal.Similarity(1.0, 0.0, 0, 0).inverse(500.0, 220.0), LAT0, LON0)]
    result = cal.fit([lmu_lap(cal.Similarity(1.0, 0.0, 0, 0))], line, sf_points_latlon=far_sf)
    assert result.status == "rejected" and "start_finish" in result.reason
    assert cal.fit([], line).reason == "no_verified_lap"


def test_saved_calibration_reprojects_to_another_recording_frame(tmp_path):
    line = centerline(tmp_path)
    truth = cal.Similarity(1.0, math.radians(-20.0), 120.0, 40.0)
    result = cal.fit([lmu_lap(truth)], line)
    cal.save(tmp_path, result)
    loaded = cal.load(tmp_path)
    assert loaded is not None and loaded.transform == result.transform
    # another recording projected around a different origin: same physical positions
    lat1, lon1 = LAT0 + 0.002, LON0 - 0.003
    transform, residual = cal.scene_transform(loaded, lat1, lon1)
    assert residual < 0.5                      # equirectangular frames 200 m apart, over +-8 km
    lat, lon = lmu_lap(truth)[300]
    x, y = cal.project(lat, lon, lat1, lon1)
    assert math.dist(transform.apply(x, y), loaded.game_to_physical(lat, lon)) < 0.5
    height = cal.HeightField(line, transform)
    px, py = transform.apply(x, y)
    assert abs(height.at(x, y) - 0.01 * line.points[line.nearest(px, py)[0]][0]) < 1e-9
    rejected = cal.Calibration("rejected", "rms", None, 0, 0)
    cal.save(tmp_path, rejected)
    assert cal.load(tmp_path) is None                                  # never used when rejected
