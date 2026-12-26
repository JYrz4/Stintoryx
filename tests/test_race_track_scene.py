"""RE-TRACK-3D-HOST-01: scene geometry, colours, poses, ghost delta and cameras (SYNTHETIC paths)."""
from __future__ import annotations

import math
import time

import pytest

from stintoryx.tracks import race_track_scene as sc
from stintoryx.tracks.race_spatial_track import build_track


def spatial_circle(n=200, radius=150.0, hz=10.0, t0=1000.0, laps=1.0):
    """Car path on a circle in the game's degree frame, with measured ticks (SYNTHETIC)."""
    lat0, scale = 60.0, 6_371_008.8
    lats, lons, times = [], [], []
    for i in range(n):
        a = 2 * math.pi * laps * i / n
        x, y = radius * math.cos(a), radius * math.sin(a)
        lats.append(lat0 + math.degrees(y / scale))
        lons.append(math.degrees(x / (scale * math.cos(math.radians(lat0)))))
        times.append(t0 + i / hz)
    return {"status": "ready", "latitude": lats, "longitude": lons, "hz": hz, "times": times,
            "time_basis": "reference_tick_by_rate", "phase_uncertainty_s": 0.1}


@pytest.fixture
def track():
    t = build_track(spatial_circle())
    assert t["status"] == "ready" and t["timed"]
    return t


def floats(buf):
    return [buf[i:i + sc.VERTEX_FLOATS] for i in range(0, len(buf), sc.VERTEX_FLOATS)]


def test_surface_is_flat_and_has_the_requested_width(track):
    scene = sc.build_scene(track, width_m=12.0)
    verts = floats(scene.surface)
    assert verts and len(verts) % 3 == 0
    assert {round(v[2], 6) for v in verts} == {0.0}                     # no invented altitude
    radii = [math.hypot(v[0], v[1]) for v in verts]
    assert min(radii) == pytest.approx(150 - 6, abs=0.6) and max(radii) == pytest.approx(150 + 6, abs=0.6)
    assert scene.edges and scene.markers and scene.ground and scene.grid
    narrow = sc.build_scene(track, width_m=1.0)                         # clamped to the minimum
    assert narrow.width_m == sc.MIN_WIDTH_M
    with pytest.raises(ValueError):
        sc.build_scene(build_track(None))


def test_partial_path_is_never_closed():
    t = build_track(spatial_circle(laps=0.75))                          # three quarters of a circle
    scene = sc.build_scene(t)
    seg = scene.segments[0]["points"]
    gap = math.hypot(seg[0][0] - seg[-1][0], seg[0][1] - seg[-1][1])
    assert gap > 150                                                     # ends stay apart
    xs = [v[0] for v in floats(scene.surface)]
    ys = [v[1] for v in floats(scene.surface)]
    # nothing is drawn in the missing quarter (x > 0, y < 0 region near the circle)
    assert not any(x > 40 and y < -40 for x, y in zip(xs, ys))


def test_colours_use_real_samples_and_grey_for_missing(track):
    scene = sc.build_scene(track)
    times = track["times"]
    speed = sc.Channel(times[:100], [100.0 + i for i in range(100)], hz=10.0)   # second half missing
    colors, (lo, hi, unit) = sc.sample_colors(scene, "speed", {"Ground Speed": speed})
    assert (lo, hi, unit) == (100.0, 199.0, "km/h")
    # the last real sample holds for one own period (contract), then: no data -> not coloured
    assert len(colors) == 101 and 101 not in colors and 150 not in colors
    line = floats(sc.racing_line(scene, colors))
    assert any(tuple(round(c, 3) for c in v[6:9]) == sc.NO_DATA_RGB for v in line)
    brake = sc.Channel(times, [0.0] * 50 + [100.0] * 150, hz=10.0)
    colors, rng = sc.sample_colors(scene, "brake", {"Brake Pos": brake})
    assert rng == (0.0, 100.0, "%") and colors[199][0] > 0.9
    with pytest.raises(ValueError):
        sc.sample_colors(scene, "rpm", {})


def test_pose_follows_measured_ticks_and_interpolates_only_between_neighbours(track):
    scene = sc.build_scene(track)
    p0 = sc.pose_at(scene, 1000.0)
    assert (p0.index, p0.interpolated) == (0, False)
    mid = sc.pose_at(scene, 1000.05)                                     # between samples 0 and 1
    assert mid.index == 0 and mid.interpolated
    x1, y1 = track["segments"][0]["points"][1]
    assert p0.x < mid.x < x1 or p0.x > mid.x > x1 or mid.y != p0.y
    # heading along the circle's tangent (counter-clockwise -> +y at angle 0)
    assert math.cos(p0.heading) == pytest.approx(0.0, abs=0.1) and math.sin(p0.heading) > 0.9
    assert sc.pose_at(scene, 999.0) is None and sc.pose_at(scene, 2000.0) is None   # no extrapolation
    assert sc.step_time(scene, 1000.0, 1) == pytest.approx(1000.1)
    assert sc.step_time(scene, 1000.1, -1) == pytest.approx(1000.0)
    assert sc.step_time(scene, None, 1) == pytest.approx(1000.0)


def test_ghost_requires_two_verified_laps_and_delta_is_b_minus_a():
    laps = [sc.Lap("a", 1, 0.0, 9.9, True), sc.Lap("b", 2, 10.0, 21.0, True), sc.Lap("p", 3, 21.1, 25.0, False)]
    times = [round(i * 0.1, 6) for i in range(251)]
    # lap A: 100 m/s; lap B: 1000 m in 11 s (slower). Lap Dist resets at the sample opening each lap.
    dist = [(t * 100.0) if t < 10.0 else ((t - 10.0) * 1000.0 / 11.0 if t <= 21.0 else 0.0) for t in times]
    channels = {"Lap Dist": sc.Channel(times, dist, hz=10.0)}
    assert sc.ghost_ready(laps[:1], "a", "b", channels) == "ghost_need_two"
    assert sc.ghost_ready(laps, "a", "a", channels) == "ghost_pick_two"
    assert sc.ghost_ready(laps, "a", "p", channels) == "ghost_not_verified"
    assert sc.ghost_ready(laps, "a", "b", {}) == "ghost_no_distance"
    assert sc.ghost_ready(laps, "a", "b", channels) is None
    delta = sc.lap_delta(channels, laps[0], laps[1])
    assert sc.delta_at(delta, 5.0) == pytest.approx(0.5, abs=0.02)      # B is 10 % slower
    assert sc.delta_at(delta, -1.0) is None


def test_broadcast_cameras_and_car_mesh_proportions(track):
    scene = sc.build_scene(track)
    assert len(scene.cameras) == pytest.approx(150 * 2 * math.pi / sc.BROADCAST_SPACING_M, abs=1.5)
    for x, y, z in scene.cameras:
        assert z == sc.BROADCAST_HEIGHT_M and math.hypot(x, y) > 150 + 6     # outside of the bend
    car = floats(sc.car_mesh((1, 0, 0)))
    xs, ys, zs = [v[0] for v in car], [v[1] for v in car], [v[2] for v in car]
    assert max(xs) - min(xs) == pytest.approx(sc.CAR_LENGTH_M, abs=0.3)
    assert max(ys) - min(ys) == pytest.approx(sc.CAR_WIDTH_M, abs=0.1)
    assert max(zs) <= sc.CAR_HEIGHT_M + 0.05 and min(zs) >= 0.0


def test_long_recording_builds_quickly():
    t = build_track(spatial_circle(n=36000, radius=900.0, laps=6.0))        # one hour at 10 Hz
    start = time.perf_counter()
    scene = sc.build_scene(t)
    speed = sc.Channel(t["times"], [200.0] * len(t["times"]), hz=10.0)
    sc.racing_line(scene, sc.sample_colors(scene, "speed", {"Ground Speed": speed})[0])
    assert time.perf_counter() - start < 3.0


def test_cameras_are_pure_functions_of_state():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from stintoryx.ui.widgets.race_track_camera import TrackCamera
    scene = sc.build_scene(build_track(spatial_circle()))
    pose = sc.pose_at(scene, 1000.0)
    cam = TrackCamera()
    cam.fit(scene)
    for mode in ("follow", "orbit", "top", "broadcast"):
        cam.set_mode(mode)
        eye, target, _, fov = cam.eye_target(scene, pose)
        assert eye.z() > 0 and 8.0 <= fov <= 60.0
        assert cam.eye_target(scene, pose)[0] == eye                    # stable
    cam.set_mode("follow")
    eye, target, _, _ = cam.eye_target(scene, pose)
    assert (eye.toVector2D() - target.toVector2D()).length() < 30       # right behind the car
    cam.set_mode("broadcast")
    first = cam.eye_target(scene, pose)[0]
    cam.eye_target(scene, sc.pose_at(scene, 1000.3))                    # moved a little: same spot
    assert cam.eye_target(scene, sc.pose_at(scene, 1000.3))[0] == first
    cam.set_mode("orbit")
    before = cam.distance
    cam.zoom_by(2)
    assert cam.distance < before
    cam.orbit_by(0, 10_000)
    assert cam.pitch == 88.0
    with pytest.raises(ValueError):
        cam.set_mode("drone")


def test_orbit_pan_moves_target_and_eye_in_the_plane_with_zoom_scale():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from stintoryx.ui.widgets.race_track_camera import TrackCamera
    scene = sc.build_scene(build_track(spatial_circle()))
    cam = TrackCamera()
    cam.fit(scene)
    cam.set_mode("orbit")
    cam.yaw, cam.pitch = 0.0, 90.0 - 1e-9                              # looking straight down
    eye0, target0, _, _ = cam.eye_target(scene, None)
    cam.pan_by(100, 0, 1000)                                           # drag right 100 px of 1000
    eye1, target1, _, _ = cam.eye_target(scene, None)
    visible = 2 * cam.distance * math.tan(math.radians(cam.fov) / 2)
    moved = target1 - target0
    assert moved.z() == 0 and (eye1 - eye0 - moved).length() < 1e-3   # eye and target together
    assert moved.length() == pytest.approx(visible * 0.1, rel=1e-3)    # ground follows the mouse
    assert eye1.z() == pytest.approx(eye0.z())                         # elevation unchanged
    cam.pan = (0.0, 0.0)
    cam.distance /= 2                                                  # zoomed in: half the metres
    t0 = cam.eye_target(scene, None)[1]
    cam.pan_by(100, 0, 1000)
    assert (cam.eye_target(scene, None)[1] - t0).length() == pytest.approx(visible * 0.05, rel=1e-3)
    cam.pan_by(1e9, 1e9, 10)                                           # clamped near the circuit
    assert max(abs(cam.pan[0]), abs(cam.pan[1])) <= scene.extent + 1e-6
    cam.fit(scene)
    assert cam.pan == (0.0, 0.0)


def test_gl_widget_mouse_left_rotates_right_pans_wheel_zooms():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPointF, Qt, QPoint
    from PySide6.QtGui import QMouseEvent, QWheelEvent
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_track_gl import TrackGLWidget
    w = TrackGLWidget()
    w.resize(800, 600)
    w.set_scene(sc.build_scene(build_track(spatial_circle())))
    w.camera.set_mode("follow")
    modes = []
    w.camera_changed.connect(modes.append)

    def drag(button, dx, dy):
        start, end = QPointF(400, 300), QPointF(400 + dx, 300 + dy)
        w.mousePressEvent(QMouseEvent(QMouseEvent.Type.MouseButtonPress, start, start, button, button,
                                      Qt.KeyboardModifier.NoModifier))
        w.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, end, end, Qt.MouseButton.NoButton, button,
                                     Qt.KeyboardModifier.NoModifier))
        w.mouseReleaseEvent(QMouseEvent(QMouseEvent.Type.MouseButtonRelease, end, end, button,
                                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    yaw, pitch = w.camera.yaw, w.camera.pitch
    drag(Qt.MouseButton.RightButton, 40, 0)
    assert modes == ["orbit"] and w.camera.pan != (0.0, 0.0)
    assert (w.camera.yaw, w.camera.pitch) == (yaw, pitch)              # pan never rotates
    pan = w.camera.pan
    drag(Qt.MouseButton.LeftButton, 40, 0)
    assert w.camera.pan == pan and w.camera.yaw != yaw                 # rotation never pans
    distance = w.camera.distance
    w.wheelEvent(QWheelEvent(QPointF(400, 300), QPointF(400, 300), QPoint(0, 0), QPoint(0, 120),
                             Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                             Qt.ScrollPhase.NoScrollPhase, False))
    assert w.camera.distance < distance
    w.deleteLater()


# ---------------------------------------------------------------------------
# RE-TRACK-3D-V2.2: cleaner surface and more legible data ribbons
# ---------------------------------------------------------------------------
def _triangles(buf):
    v = floats(buf)
    return [v[i:i + 3] for i in range(0, len(v), 3)]


def _signed_area(tri):
    (a, b, c) = [(p[0], p[1]) for p in tri]
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def test_tight_bends_never_fold_or_leave_degenerate_triangles():
    # A 4 m radius hairpin with a 12 m surface: plain offsets would cross over themselves.
    pts = [(k * 2.0, 0.0) for k in range(60)]
    pts += [(120 + 4 * math.sin(math.pi * k / 12), 4 - 4 * math.cos(math.pi * k / 12)) for k in range(1, 12)]
    pts += [(120 - k * 2.0, 8.0) for k in range(60)]
    from tests.test_race_track_reference import spatial_from
    scene = sc.build_scene(build_track(spatial_from(pts)), width_m=12.0)
    tris = _triangles(scene.surface)
    assert tris and all(abs(_signed_area(t)) > 1e-6 for t in tris)          # no degenerate triangles
    signs = {_signed_area(t) > 0 for t in tris}
    assert len(signs) == 1                                                 # no triangle flipped over


def test_repeated_laps_draw_one_surface_not_many():
    one = sc.build_scene(build_track(spatial_circle(n=400, laps=1.0)))
    five = sc.build_scene(build_track(spatial_circle(n=2000, laps=5.0)))
    assert len(five.surface) <= 1.15 * len(one.surface)                    # not five overlapping copies
    assert len(five.edges) <= 1.15 * len(one.edges)


def test_data_ribbons_have_an_outline_and_other_laps_can_be_dimmed(track):
    scene = sc.build_scene(track)
    colors = {i: (1.0, 0.0, 0.0) for s in scene.segments for i in s["indices"]}
    plain = floats(sc.racing_line(scene, colors, outline=False))
    lined = floats(sc.racing_line(scene, colors))
    assert len(lined) > len(plain)
    dark = [v for v in lined if tuple(round(c, 3) for c in v[6:9]) == sc.OUTLINE_RGB]
    red = [v for v in lined if v[6] == 1.0]
    assert dark and red and max(v[2] for v in dark) < min(v[2] for v in red)   # outline under the data
    half = {i: (1.0 if i < 100 else 0.25) for s in scene.segments for i in s["indices"]}
    dimmed = floats(sc.racing_line(scene, colors, alpha=half, outline=False))
    assert {round(v[9], 2) for v in dimmed} == {1.0, 0.25}
    # the lap in focus is never covered by an overlapping dimmed lap (no depth fight between them)
    assert {round(v[2], 3) for v in dimmed if v[9] == 1.0} == {round(sc.FOCUS_Z_M, 3)}
    assert sum(round(v[2], 3) == 0.05 for v in dimmed) > 0.5 * sum(v[9] < 0.3 for v in dimmed)
    lined_focus = floats(sc.racing_line(scene, colors, alpha=half))
    assert any(0.05 < v[2] < sc.FOCUS_Z_M for v in lined_focus)  # its outline is above the dimmed ribbons
    ref = floats(sc.reference_line([scene.segments[0]["points"]]))
    assert any(tuple(round(c, 3) for c in v[6:9]) == sc.OUTLINE_RGB for v in ref)



# ---------------------------------------------------------------------------
# TRACK-3D-RECOVERY-01: overview framing and map view for the physical model (no car)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("aspect", [0.8, 1.58, 2.4])
@pytest.mark.parametrize("mode", ["top", "orbit"])
def test_overview_frames_the_whole_footprint(aspect, mode):
    from PySide6.QtGui import QVector4D
    from stintoryx.ui.widgets.race_track_camera import TrackCamera

    class Model:   # what the GL widget passes for the physical model (Sarthe-like footprint)
        bounds = ((-76.0, -4194.0, -10.0), (2636.0, 1362.0, 33.0))
        center, extent, cameras = (1280.0, -1416.0), 5556.0, ()
    cam = TrackCamera()
    cam.fit_overview(Model.bounds, aspect)
    cam.set_mode(mode)
    view, proj, _ = cam.matrices(Model, None, aspect)
    (x0, y0, _), (x1, y1, _) = Model.bounds
    for x in (x0, x1):
        for y in (y0, y1):
            for z in (-10.0, 33.0):
                c = (proj * view).map(QVector4D(x, y, z, 1.0))
                assert c.w() > 0 and abs(c.x() / c.w()) <= 1.0 and abs(c.y() / c.w()) <= 1.0
    if mode == "top":
        eye, target, up, _ = cam.eye_target(Model, None)
        assert eye.x() == target.x() and eye.y() == target.y() and eye.z() > target.z()   # straight down
        assert (up.x(), up.y()) == (0.0, 1.0)                                          # north up
        before = cam.pan
        cam.pan_map_by(100, 0, 800)
        assert cam.pan[0] < before[0]                    # dragging right moves the view west


def test_map_view_needs_no_car_but_the_approximate_top_still_follows_it():
    from stintoryx.ui.widgets.race_track_camera import TrackCamera
    scene = sc.build_scene(build_track(spatial_circle()))
    cam = TrackCamera()
    cam.fit(scene)
    cam.set_mode("top")
    pose = sc.pose_at(scene, scene.times[10])
    eye, target, _, _ = cam.eye_target(scene, pose)
    assert abs(target.x() - pose.x) < 1e-3 and abs(target.y() - pose.y) < 1e-3   # float32 vectors
