"""RE-TRACK-REFERENCE-V2.1: references, frames, correspondence and lateral deviation (SYNTHETIC paths)."""
from __future__ import annotations

import json
import math
import time

import pytest

from stintoryx.tracks import race_track_reference as rf
from stintoryx.tracks.race_spatial_track import EARTH_RADIUS_M, build_track
from stintoryx.tracks.race_track_reference_store import ReferenceStore, ReferenceStoreError, decimate

LAT0, LON0, HZ = 60.0, 0.0, 10.0
IDENT = ("Synthetic Oval (SYNTHETIC)", "Full (SYNTHETIC)", "Car")


def latlon(x, y, lat0=LAT0, lon0=LON0):
    return lat0 + math.degrees(y / EARTH_RADIUS_M), lon0 + math.degrees(x / (EARTH_RADIUS_M * math.cos(math.radians(lat0))))


def spatial_from(points, t0=1000.0, lat0=LAT0, lon0=LON0):
    lats, lons = zip(*(latlon(x, y, lat0, lon0) for x, y in points))
    return {"status": "ready", "latitude": list(lats), "longitude": list(lons), "hz": HZ,
            "times": [t0 + i / HZ for i in range(len(points))], "time_basis": "reference_tick_by_rate",
            "phase_uncertainty_s": 0.1}


# Stadium oval: straight 400 m along +x, left bend R=80, straight back, left bend. Length ~1302.7 m.
STRAIGHT, RADIUS = 400.0, 80.0
LAP = 2 * STRAIGHT + 2 * math.pi * RADIUS


def oval_point(u, offset=0.0):
    """Centre line at arc length u (counter-clockwise), shifted `offset` metres to the LEFT."""
    u %= LAP
    arc = math.pi * RADIUS
    if u < STRAIGHT:
        x, y, tx, ty = u, 0.0, 1.0, 0.0
    elif u < STRAIGHT + arc:
        a = (u - STRAIGHT) / RADIUS
        x, y = STRAIGHT + RADIUS * math.sin(a), RADIUS - RADIUS * math.cos(a)
        tx, ty = math.cos(a), math.sin(a)
    elif u < 2 * STRAIGHT + arc:
        x, y, tx, ty = STRAIGHT - (u - STRAIGHT - arc), 2 * RADIUS, -1.0, 0.0
    else:
        a = (u - 2 * STRAIGHT - arc) / RADIUS
        x, y = -RADIUS * math.sin(a), RADIUS + RADIUS * math.cos(a)
        tx, ty = -math.cos(a), -math.sin(a)
    return x - ty * offset, y + tx * offset


def ramp(u, a, b, value, edge=30.0):
    if u <= a - edge or u >= b + edge:
        return 0.0
    if u < a:
        return value * (0.5 - 0.5 * math.cos(math.pi * (u - (a - edge)) / edge))
    if u > b:
        return value * (0.5 + 0.5 * math.cos(math.pi * (u - b) / edge))
    return value


def line_b(u):
    """Lap B: 2.0 m LEFT on the first straight, 2.5 m RIGHT through the first bend."""
    return ramp(u, 80, 320, 2.0) + ramp(u, STRAIGHT + 60, STRAIGHT + 190, -2.5)


def lap(offset=lambda u: 0.0, start=0.0, length=LAP, step=4.0, t0=1000.0):
    us = [start + k * step for k in range(int(length / step) + 1)]
    pts = [oval_point(u, offset(u)) for u in us]
    return spatial_from(pts, t0), [u % LAP for u in us]


def path(spatial, frame, lap_dist=None):
    return rf.path_from_spatial(spatial, frame, lap_dist=lap_dist)


def frame_of(spatial):
    return rf.Frame.of_track(build_track(spatial), spatial)


# -- frames ------------------------------------------------------------------------
def test_common_frame_reproduces_build_track_metres():
    spatial, _ = lap()
    track = build_track(spatial)
    p = path(spatial, frame_of(spatial))
    ours = p.segments[0]["points"]
    theirs = track["segments"][0]["points"]
    assert max(math.hypot(a[0] - b[0], a[1] - b[1]) for a, b in zip(ours, theirs)) < 1e-6
    assert p.length_m == pytest.approx(LAP, rel=0.01)


# -- 1. two laps with different lines -------------------------------------------------
def test_signed_lateral_distance_and_separation_zones():
    a_sp, a_dist = lap()
    b_sp, b_dist = lap(line_b, t0=2000.0)
    frame = frame_of(b_sp)                                   # analysed = B, reference = A
    analysed, reference = path(b_sp, frame, b_dist), path(a_sp, frame, a_dist)
    matches = rf.correspond(analysed, reference)
    ok = {i: m for i, m in matches.items() if m.status == "ok"}
    assert len(ok) / len(matches) > 0.98
    for i, u in enumerate(b_dist):
        if i in ok:
            assert ok[i].lateral_m == pytest.approx(line_b(u), abs=0.25)   # signed: + left, - right
    zones = rf.separation_zones(analysed, matches)
    assert [z.side for z in zones] == ["left", "right"]
    left, right = zones
    assert left.peak_m == pytest.approx(2.0, abs=0.2) and right.peak_m == pytest.approx(-2.5, abs=0.2)
    assert left.rejoined and right.rejoined
    assert 40 < left.start_s < 110 and 290 < left.end_s < 370               # leaves and comes back
    stats = rf.summary(matches)
    assert stats["matched"] > 0.98 and stats["p95_abs_m"] < 2.7


def test_arrival_from_outside_the_reference_claims_no_separation_point():
    a_sp, a_dist = lap()
    # Starts 30 m to the left (another road, e.g. a pit exit) and merges onto lap A over 200 m.
    merge = lambda u: 30.0 * max(0.0, 1.0 - u / 200.0)
    b_sp, b_dist = lap(merge, length=600.0, t0=2000.0)
    frame = frame_of(a_sp)
    analysed = path(b_sp, frame, b_dist)
    m = rf.correspond(analysed, path(a_sp, frame, a_dist))
    assert all(m[i].status != "ok" for i, u in enumerate(b_dist) if u < 100)   # 15-30 m away: "far"
    zones = rf.separation_zones(analysed, m)
    assert len(zones) == 1 and zones[0].side == "left" and zones[0].rejoined
    assert zones[0].separated is False                       # no separation point is claimed
    b2_sp, b2_dist = lap(line_b, t0=3000.0)
    observed = rf.separation_zones(path(b2_sp, frame, b2_dist), rf.correspond(path(b2_sp, frame, b2_dist),
                                                                              path(a_sp, frame, a_dist)))
    assert all(z.separated for z in observed)


# -- 2. partial lap ------------------------------------------------------------------
def test_partial_paths_only_compare_where_both_exist():
    a_sp, a_dist = lap()
    part_sp, part_dist = lap(line_b, start=0.0, length=600.0, t0=3000.0)
    frame = frame_of(a_sp)
    full, partial = path(a_sp, frame, a_dist), path(part_sp, frame, part_dist)
    m = rf.correspond(full, partial)                          # analysed full lap vs partial reference
    covered = [i for i, u in enumerate(a_dist) if 20 < u < 580]
    beyond = [i for i, u in enumerate(a_dist) if 700 < u < 1200]
    assert all(m[i].status == "ok" for i in covered)
    assert all(m[i].status != "ok" for i in beyond)          # never invented beyond the reference
    acc = rf.accredit(full, partial, same_recording=False, identity_a=IDENT, identity_r=IDENT)
    assert acc.ok and acc.overlap == pytest.approx(1.0, abs=0.05)


# -- 3. discontinuity ----------------------------------------------------------------
def test_discontinuities_are_never_bridged():
    a_sp, a_dist = lap()
    b_sp, b_dist = lap(line_b, t0=2000.0)
    for k in range(60, 90):                                   # 3 s of missing positions
        b_sp["latitude"][k] = float("nan")
    frame = frame_of(a_sp)
    analysed, reference = path(b_sp, frame, b_dist), path(a_sp, frame, a_dist)
    assert len(analysed.segments) == 2
    m = rf.correspond(analysed, reference)
    assert not any(k in m for k in range(60, 90))            # no value where nothing was recorded
    zones = rf.separation_zones(analysed, m)
    left = [z for z in zones if z.side == "left"]
    assert left and not left[0].rejoined                     # interrupted, not "came back"


# -- 4. hairpin and close parallel stretches -------------------------------------------------
def hairpin(offset=0.0, t0=1000.0):
    """Out along +x for 300 m, U-turn of radius 6 m (legs 12 m apart), back along -x."""
    pts, dist, u = [], [], 0.0
    for k in range(76):
        pts.append((k * 4.0, -offset)); dist.append(u); u += 4.0
    for k in range(1, 12):
        a = math.pi * k / 12
        r = 6.0 + offset
        pts.append((300.0 + r * math.sin(a), 6.0 - r * math.cos(a))); dist.append(u); u += math.pi * 6 / 12
    for k in range(76):
        pts.append((300.0 - k * 4.0, 12.0 + offset)); dist.append(u); u += 4.0
    return spatial_from(pts, t0), dist


def test_hairpin_never_matches_the_opposite_leg():
    ref_sp, ref_d = hairpin()
    ana_sp, ana_d = hairpin(offset=1.0, t0=2000.0)            # 1 m outside all the way
    frame = frame_of(ref_sp)
    m = rf.correspond(path(ana_sp, frame, ana_d), path(ref_sp, frame, ref_d))
    back = [m[i] for i in range(87, 163) if m[i].status == "ok"]
    assert len(back) > 70
    # Outside of a LEFT U-turn is the RIGHT side: -1 m, never ~ +-11 m (the other leg).
    assert all(x.lateral_m == pytest.approx(-1.0, abs=0.3) for x in back)
    assert all(x.ref_s > 300 for x in back)                   # matched on the return leg


def test_close_parallel_stretches_are_ambiguous_without_evidence():
    # Reference drives y=0 eastwards, loops north, then y=10 eastwards again (same direction).
    pts = [(x, 0.0) for x in range(0, 400, 4)] + [(400 + 5 * math.sin(math.pi * k / 10), 5 - 5 * math.cos(math.pi * k / 10)) for k in range(1, 10)]
    pts += [(400 - x, 10.0 + 60.0) for x in range(0, 400, 4)]           # far away, westwards
    pts += [(x, 10.0) for x in range(0, 400, 4)]                          # parallel to the first, eastwards
    ref = spatial_from(pts)
    ref["latitude"][208] = float("nan")                                   # keep the loop-back apart
    frame = frame_of(ref)
    probe = spatial_from([(100 + 4 * k, 5.0) for k in range(10)], t0=5000.0)   # halfway between them
    m = rf.correspond(path(probe, frame), path(ref, frame))
    assert {x.status for x in m.values()} == {"ambiguous"}               # "not available", never a guess
    # The same probe with a Lap Dist prior that names the first stretch is resolved.
    ref_d = list(range(len(pts)))
    ref_d = [float(4 * i) if i < 100 else 9999.0 for i in range(len(pts))]
    resolved = rf.correspond(path(probe, frame, [100.0 + 4 * k for k in range(10)]),
                             path(ref, frame, ref_d))
    assert all(x.status == "ok" and x.lateral_m == pytest.approx(5.0, abs=0.1) for x in resolved.values())


# -- 5. incompatible frames and identity -------------------------------------------------
def test_frames_identity_and_accreditation():
    a_sp, _ = lap()
    frame = frame_of(a_sp)
    analysed = path(a_sp, frame)
    near_sp, _ = lap(lambda u: 0.5, t0=4000.0)                  # same road, 0.5 m apart
    assert rf.accredit(analysed, path(near_sp, frame), same_recording=False,
                       identity_a=IDENT, identity_r=IDENT).reason == "frame_compatible"
    # Same declared circuit/layout but the recording's frame is shifted 400 m and rotated 30 deg.
    rot = math.radians(30)
    shifted = [oval_point(u) for u in [k * 4.0 for k in range(int(LAP / 4))]]
    shifted = [(x * math.cos(rot) - y * math.sin(rot) + 400, x * math.sin(rot) + y * math.cos(rot)) for x, y in shifted]
    bad = rf.accredit(analysed, path(spatial_from(shifted), frame), same_recording=False,
                      identity_a=IDENT, identity_r=IDENT)
    assert not bad.ok and bad.reason == "frame_incompatible" and bad.overlap < 0.3
    other = rf.accredit(analysed, path(near_sp, frame), same_recording=False,
                        identity_a=IDENT, identity_r=("Other circuit", "Full (SYNTHETIC)", "Car"))
    assert other.reason == "identity_unverified"
    missing = rf.accredit(analysed, path(near_sp, frame), same_recording=False,
                          identity_a=IDENT, identity_r=("", "", ""))
    assert missing.reason == "identity_unverified"           # absence never equals
    assert rf.accredit(analysed, analysed, same_recording=True, identity_a=("", "", ""),
                       identity_r=("", "", "")).reason == "same_frame"


# -- 6. spatial reference without D1 time accreditation ---------------------------------------
def test_reference_kinds_best_lap_and_temporal_capability():
    sp, dist = lap()
    plausible = rf.TrackReference("observed", "x · #3", IDENT, "sha", sp, dist, "sha:3", "plausible", None)
    verified = rf.TrackReference("observed", "x · #2", IDENT, "sha", sp, dist, "sha:2", "verified", 101.2)
    assert not plausible.complete and verified.complete       # only verified laps may centre the surface
    assert not rf.ab_validated("verified", plausible, IDENT)  # spatial yes, time no
    assert rf.ab_validated("verified", verified, IDENT)
    assert not rf.ab_validated("plausible", verified, IDENT)
    cands = [{"lap_uid": "a", "d1_status": "plausible", "recorded_lap_time_s": 90.0},   # faster but not verified
             {"lap_uid": "b", "d1_status": "verified", "recorded_lap_time_s": 101.2},
             {"lap_uid": "c", "d1_status": "verified", "recorded_lap_time_s": 99.8},
             {"lap_uid": "d", "d1_status": "verified", "recorded_lap_time_s": None}]
    assert rf.best_registered(cands)["lap_uid"] == "c"
    assert rf.best_registered(cands[:1]) is None
    # Correspondence works for the plausible reference (spatial comparison only).
    b_sp, b_dist = lap(line_b, t0=2000.0)
    frame = frame_of(b_sp)
    m = rf.correspond(path(b_sp, frame, b_dist), rf.path_from_spatial(plausible.spatial, frame, lap_dist=dist))
    assert rf.summary(m)["matched"] > 0.98


def test_span_selects_one_lap_of_a_recording():
    sp, dist = lap(length=2 * LAP)                            # two laps in one recording
    frame = frame_of(sp)
    half = sp["times"][len(sp["times"]) // 2]
    second = rf.path_from_spatial(sp, frame, span=(half, sp["times"][-1]), lap_dist=dist)
    assert second.length_m == pytest.approx(LAP, rel=0.02)
    assert rf.path_from_spatial(dict(sp, times=None), frame, span=(0, 1)) is None   # no clock, no span


def test_correspondence_is_fast_on_an_hour_of_samples():
    sp, dist = lap(length=36000 * 4.0, step=4.0)              # 36 000 samples (one hour at 10 Hz)
    ref_sp, ref_d = lap(line_b, t0=1.0)
    frame = frame_of(ref_sp)
    analysed, reference = path(sp, frame, dist), path(ref_sp, frame, ref_d)
    start = time.perf_counter()
    m = rf.correspond(analysed, reference)
    rf.separation_zones(analysed, m)
    assert time.perf_counter() - start < 8.0
    assert rf.summary(m)["matched"] > 0.95


# -- manual reference store ----------------------------------------------------------------------
def test_manual_reference_store_roundtrip_and_protection(tmp_path, monkeypatch):
    path_ = tmp_path / "race_track_references.json"
    store = ReferenceStore(path_)
    assert store.references() == [] and not path_.exists()
    sp, dist = lap()
    prov = {"file_name": "x.duckdb", "file_sha256": "a" * 64, "gps_start_s": 1000.0, "gps_end_s": 1130.0,
            "lap_uid": "a" * 64 + ":complete_lap:1:1000000-1130000", "d1_status": "plausible",
            "recorded_lap_time_s": None}
    ident = {"circuit": IDENT[0], "layout": IDENT[1], "car": IDENT[2]}
    ref = store.add("Mi trazada", identity=ident, provenance=prov, hz=HZ, latitude=sp["latitude"],
                    longitude=sp["longitude"], times=[t - 1000.0 for t in sp["times"]], lap_dist=dist)
    again = ReferenceStore(path_).for_place(IDENT[0].upper(), IDENT[1])
    assert [r.id for r in again] == [ref.id] and again[0].provenance["d1_status"] == "plausible"
    assert ReferenceStore(path_).for_place("", IDENT[1]) == []              # missing never matches
    assert build_track(again[0].spatial())["status"] == "ready"
    for bad in (dict(prov, d1_status="ideal"), dict(prov, gps_start_s=float("nan"))):
        with pytest.raises(ReferenceStoreError):
            store.add("x", identity=ident, provenance=bad, hz=HZ, latitude=sp["latitude"],
                      longitude=sp["longitude"], times=sp["times"], lap_dist=dist)
    before = path_.read_bytes()

    def fail(*_):
        raise OSError("disk full")
    monkeypatch.setattr("stintoryx.core.json_store.os.replace", fail)
    with pytest.raises(ReferenceStoreError) as exc:
        store.add("y", identity=ident, provenance=prov, hz=HZ, latitude=sp["latitude"],
                  longitude=sp["longitude"], times=sp["times"], lap_dist=dist)
    assert exc.value.code == "write_failed" and path_.read_bytes() == before
    monkeypatch.undo()
    path_.write_text("{broken", encoding="utf-8")
    with pytest.raises(ReferenceStoreError) as exc:
        store.add("z", identity=ident, provenance=prov, hz=HZ, latitude=sp["latitude"],
                  longitude=sp["longitude"], times=sp["times"], lap_dist=dist)
    assert exc.value.code == "corrupt" and path_.read_text(encoding="utf-8") == "{broken"


def test_decimate_keeps_ends_and_spacing():
    pts = [(0.1 * k, 0.0) for k in range(101)]
    kept = decimate(list(range(101)), pts, min_step_m=1.0)
    assert kept[0] == 0 and kept[-1] == 100 and len(kept) == 11
    assert len(decimate(list(range(101)), pts, min_step_m=0.0, limit=10)) == 10


# -- reader process ---------------------------------------------------------------------------
def test_reader_returns_spatial_lap_dist_and_laps_read_only(tmp_path):
    pytest.importorskip("duckdb")
    from tests.test_race_duckdb import _add_gps, _build_lmu_multirate_recording
    from stintoryx.tracks.race_track_reference_reader import read_reference
    gps = _add_gps(_build_lmu_multirate_recording(tmp_path / "gps_SYNTHETIC.duckdb"))
    before = gps.read_bytes()
    result = read_reference(gps)
    assert result["spatial"]["status"] == "ready" and len(result["lap_dist"]) == len(result["spatial"]["latitude"])
    assert any(v is not None for v in result["lap_dist"])
    verified = [l for l in result["laps"] if l["verification_status"] == "verified"]
    assert len(verified) == 2 and all(l["lap_uid"].startswith(result["file_sha256"] + ":") for l in verified)
    assert all(l["recorded_lap_time_s"] for l in verified)
    assert "PRIVATE_PILOT_NAME" not in json.dumps(result)
    assert gps.read_bytes() == before
    nogps = _build_lmu_multirate_recording(tmp_path / "nogps_SYNTHETIC.duckdb")
    assert read_reference(nogps) == {"error": "no_spatial"}
