"""RE-TRACK-3D-HOST-01: 3D panel behaviour offscreen (2D fallback; SYNTHETIC timeline)."""
from __future__ import annotations

import math
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from stintoryx.tracks import race_track_scene as sc  # noqa: E402
from tests.test_race_track_scene import spatial_circle  # noqa: E402

N, HZ, T0 = 400, 10.0, 1000.0


def _app():
    return QApplication.instance() or QApplication([])


class FakeTimeline(QObject):
    """Minimal TimelineView surface: real TimelineModel and TimelineSeries, synthetic values."""
    series_changed = Signal()

    def __init__(self, laps=2):
        super().__init__()
        from stintoryx.ui.widgets.race_timeline import TimelineModel, TimelineSeries
        self.model = TimelineModel(self)
        times = [T0 + i / HZ for i in range(N)]
        self.spatial = spatial_circle(n=N, radius=250.0, hz=HZ, t0=T0, laps=laps)
        lap_n = N // laps
        dist = [((i % lap_n) / lap_n) * 2 * math.pi * 250.0 for i in range(N)]
        self.series = [
            TimelineSeries("Ground Speed", "km/h", times, [150 + 50 * math.sin(i / 20) for i in range(N)],
                           kind="continuous", basis="reconstructed", hz=HZ),
            TimelineSeries("Throttle Pos", "%", times, [80.0] * N, kind="continuous", basis="reconstructed", hz=HZ),
            TimelineSeries("Brake Pos", "%", times, [0.0] * N, kind="continuous", basis="reconstructed", hz=HZ),
            TimelineSeries("Lap Dist", "m", times, dist, kind="continuous", basis="reconstructed", hz=HZ,
                           plotted=False),
            TimelineSeries("Gear", "", times, [4] * N, kind="step", basis="measured"),
        ]
        self.model.configure(times[0], times[-1])


def wait(app, predicate, seconds=10.0):
    end = time.time() + seconds
    while time.time() < end and not predicate():
        app.processEvents()
        time.sleep(0.01)
    return predicate()


@pytest.fixture
def panel():
    from stintoryx.ui.widgets.race_track_3d_panel import RaceTrack3DPanel
    app = _app()
    p = RaceTrack3DPanel(use_gl=False)
    timeline = FakeTimeline()
    p.bind_timeline(timeline)
    assert wait(app, lambda: p.scene is not None)                      # built off the GUI thread
    yield p, timeline, app
    p.close()
    p.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_fallback_2d_is_shown_without_opengl(panel):
    p, _, _ = panel
    assert not p.using_gl and "OpenGL" in p._fallback_note.text()
    assert p.view2d.ready and p.minimap in p.view2d._canvases          # 2D map shares the track


def test_playback_moves_the_shared_cursor_and_stops(panel):
    p, timeline, app = panel
    p.show()
    model = timeline.model
    assert model.cursor is None
    p.play()
    assert p._timer.isActive()
    assert wait(app, lambda: model.cursor is not None and model.cursor > T0 + 0.2, 5)
    p.stop()
    assert not p._timer.isActive()                                    # paused: no timer running
    t = model.cursor
    p.step(1)
    assert model.cursor > t and abs((model.cursor - T0) * HZ - round((model.cursor - T0) * HZ)) < 1e-6
    p.step(-1)
    p.step(-1)
    assert model.cursor < t
    model.set_cursor(T0 + (N - 2) / HZ)
    p._speed.setCurrentIndex(p._speed.findData(4.0))
    p.play()
    assert wait(app, lambda: not p._playing, 5)                       # reaches the end and stops
    assert model.cursor == pytest.approx(T0 + (N - 1) / HZ)
    p.play()
    p.hide()
    assert not p._playing                                             # hidden viewer never animates


def test_hud_reads_last_real_samples(panel):
    p, timeline, _ = panel
    timeline.model.set_cursor(T0 + 1.0)
    hud = p.hud_values(T0 + 1.0)
    assert hud["gear"] == 4 and hud["throttle"] == 80.0 and hud["brake"] == 0.0
    assert hud["speed"] == pytest.approx(150 + 50 * math.sin(10 / 20))
    assert p.hud_values(T0 - 10)["speed"] is None


def test_ghost_needs_two_verified_laps_and_runs_on_the_same_clock(panel):
    p, timeline, _ = panel
    half = N // 2 / HZ
    assert not p._ghost.isEnabled() and "dos vueltas" in p._ghost_note.text() or "two" in p._ghost_note.text()
    p._laps_state = "ready"
    p.laps = [sc.Lap("x:1", 1, T0, T0 + half - 0.1, True), sc.Lap("x:2", 2, T0 + half, T0 + 2 * half - 0.1, False)]
    p._fill_laps()
    p._ghost_changed()
    assert not p._ghost.isEnabled()                                   # one verified lap only
    p.laps[1].verified = True
    p._fill_laps()
    p._ghost_changed()
    assert p._ghost.isEnabled()
    p._ghost.setChecked(True)
    assert p.ghost_pair() is not None and p.delta is not None
    assert p._color.model().item(p._color.findData("delta")).isEnabled()
    timeline.model.set_cursor(T0 + 5.0)
    ghost, delta, gap = p.ghost_state(T0 + 5.0)
    main = sc.pose_at(p.scene, T0 + 5.0)
    assert ghost is not None and delta == pytest.approx(0.0, abs=0.15)  # identical synthetic laps
    assert math.hypot(ghost.x - main.x, ghost.y - main.y) < 5.0
    assert gap == pytest.approx(0.0, abs=5.0)
    p._color.setCurrentIndex(p._color.findData("delta"))
    assert p.legend[2] == "s"
    assert p.ghost_state(T0 + half + 1.0) is None                     # outside lap A: no ghost
    p._ghost.setChecked(False)
    assert p.delta is None and p._color.currentData() != "delta"


def test_track_view_opens_the_3d_window_on_the_same_timeline(tmp_path):
    from stintoryx.ui.widgets.race_track_view import RaceTrackView
    app = _app()
    view = RaceTrackView()
    timeline = FakeTimeline()
    view.bind_timeline(timeline)
    try:
        assert view._open3d.isVisibleTo(view) or not view.isVisible()
        view.set_recording(tmp_path / "missing.duckdb")
        window = view.open_3d()
        assert window._timeline is timeline and window._path == str(tmp_path / "missing.duckdb")
        # V1.1 flicker fix: no QWidget parent, so its QOpenGLWidget is never under the main window
        # (which made Qt recreate the main window's native surface); it never keeps NEXO alive.
        from PySide6.QtCore import Qt
        assert window.isWindow() and window.parent() is None
        assert not window.testAttribute(Qt.WA_QuitOnClose)
        assert window.gl is None or window.gl.window() is window
        assert wait(app, lambda: window.scene is not None)
        assert view.open_3d() is window                                # created once
        embedded = window.view2d
        assert not embedded._open3d.isVisibleTo(embedded)              # no 3D button inside 3D
        assert wait(app, lambda: window._laps_state != "loading", 30)   # unreadable file: explained
        assert not window._ghost.isEnabled() and window.laps == []
    finally:
        from shiboken6 import isValid
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        assert not isValid(window)                                     # destroyed with its owner


# ---------------------------------------------------------------------------
# RE-TRACK-REFERENCE-V2.1: references in the 3D panel (SYNTHETIC two-lap recording)
# ---------------------------------------------------------------------------
class OvalTimeline(QObject):
    """One recording, two laps of the synthetic oval: lap 1 on the centre, lap 2 on another line."""
    series_changed = Signal()

    def __init__(self):
        super().__init__()
        from tests.test_race_track_reference import LAP, line_b, oval_point, spatial_from
        from stintoryx.ui.widgets.race_timeline import TimelineModel, TimelineSeries
        self.model = TimelineModel(self)
        us = [k * 4.0 for k in range(int(2 * LAP / 4.0))]
        points = [oval_point(u, line_b(u - LAP) if u >= LAP else 0.0) for u in us]
        self.spatial = spatial_from(points, t0=T0)
        times = self.spatial["times"]
        self.lap_split = next(i for i, u in enumerate(us) if u >= LAP)
        self.series = [
            TimelineSeries("Ground Speed", "km/h", times, [144.0] * len(times), kind="continuous",
                           basis="reconstructed", hz=HZ),
            TimelineSeries("Lap Dist", "m", times, [u % LAP for u in us], kind="continuous",
                           basis="reconstructed", hz=HZ, plotted=False),
        ]
        self.model.configure(times[0], times[-1])


def oval_session(timeline, lap2_tier="plausible", sha="a" * 64):
    from stintoryx.sessions.race_catalog import RealLapInfo, RealSessionInfo
    from tests.test_race_track_reference import IDENT
    t = timeline.spatial["times"]
    k = timeline.lap_split
    laps = [RealLapInfo(1, True, t[k - 1] - t[0], 1300.0, 0.0, 1300.0, t[0], t[k - 1], "verified", "",
                        lap_uid=sha + ":L1", recorded_lap_time_s=t[k - 1] - t[0]),
            RealLapInfo(2, lap2_tier == "verified", t[-1] - t[k], 1300.0, 0.0, 1300.0, t[k], t[-1], lap2_tier, "",
                        lap_uid=sha + ":L2", recorded_lap_time_s=(t[-1] - t[k]) if lap2_tier == "verified" else None)]
    return RealSessionInfo("s", "oval.duckdb", "oval_SYNTHETIC.duckdb", 1, sha, IDENT[0], IDENT[1], IDENT[2],
                           "GT3", "P", "d", t[-1] - t[0], 1, 1, laps)


@pytest.fixture
def ref_panel(tmp_path):
    from stintoryx.tracks.race_track_reference_store import ReferenceStore
    from stintoryx.ui.widgets.race_track_3d_panel import RaceTrack3DPanel, _identity
    app = _app()
    p = RaceTrack3DPanel(use_gl=False, reference_store=ReferenceStore(tmp_path / "refs.json"))
    timeline = OvalTimeline()
    p.bind_timeline(timeline)
    assert wait(app, lambda: p.analyzed is not None)
    p.session = oval_session(timeline)
    p.identity = _identity(p.session.circuit_id, p.session.track_layout, p.session.car_name)
    p._refresh_reference_entries()
    yield p, timeline, app
    p.close()
    p.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def pick(p, predicate):
    for i in range(1, p._ref_combo.count()):
        if predicate(p._ref_combo.itemData(i)):
            p._ref_combo.setCurrentIndex(i)
            return p._ref_combo.itemData(i)
    raise AssertionError("reference entry not listed")


def test_same_recording_reference_kinds_zones_and_hud(ref_panel):
    p, timeline, app = ref_panel
    entries = p.reference_entries()
    assert [(e["number"], e["kind"]) for e in entries] == [(1, "best_registered"), (2, "observed")]
    pick(p, lambda e: e["number"] == 1)                         # reference = lap 1 (centre line)
    assert wait(app, lambda: bool(p.zones))
    assert p.accreditation.reason == "same_frame"
    assert [z.side for z in p.zones if z.start_index >= timeline.lap_split] == ["left", "right"]
    k = timeline.lap_split + 50                                 # lap 2, u = 200 m: 2 m left of lap 1
    timeline.model.set_cursor(timeline.spatial["times"][k])
    match = p.reference_at(timeline.model.cursor)
    assert match.status == "ok" and match.lateral_m == pytest.approx(2.0, abs=0.3)
    text = p._ref_status.text()
    assert "Mejor vuelta registrada" in text and "no es una trazada ideal" in text
    assert "Solo comparación espacial" in text                  # cursor lap is only plausible
    timeline.model.set_cursor(timeline.spatial["times"][10])   # cursor on lap 1 (verified) vs lap 1
    p._reference_texts()
    assert "Comparación temporal A/B validada" in p._ref_status.text()
    lateral = p._color.findData("lateral")
    assert p._color.model().item(lateral).isEnabled()
    p._color.setCurrentIndex(lateral)
    assert p.legend[2] == "m"
    p._ref_combo.setCurrentIndex(0)                            # cleared without restarting the viewer
    assert p.reference is None and p.matches == {} and p.scene is not None
    assert not p._color.model().item(lateral).isEnabled() and p._color.currentData() != "lateral"


def test_surface_centres_only_on_a_complete_verified_reference(ref_panel):
    p, timeline, app = ref_panel
    pick(p, lambda e: e["number"] == 2)                         # plausible lap
    assert wait(app, lambda: bool(p.matches))
    assert not p._ref_centre.isEnabled()
    pick(p, lambda e: e["number"] == 1)                         # verified lap
    assert wait(app, lambda: bool(p.matches))
    assert p._ref_centre.isEnabled()
    p._ref_centre.setChecked(True)
    assert wait(app, lambda: p.scene.surface_centre == "reference")
    assert p.analyzed is not None and p.reference is not None  # rebuild keeps the comparison


def test_manual_reference_is_saved_and_reused(ref_panel, tmp_path):
    p, timeline, app = ref_panel
    timeline.model.set_cursor(timeline.spatial["times"][timeline.lap_split + 20])   # on lap 2
    p._ask_reference_name = lambda initial: "Mi trazada B"
    assert p.save_manual_reference()
    stored = p.ref_store.references()
    assert len(stored) == 1 and stored[0].provenance["d1_status"] == "plausible"
    assert stored[0].provenance["lap_uid"] == "a" * 64 + ":L2" and stored[0].provenance["recorded_lap_time_s"] is None
    entry = pick(p, lambda e: e["source"] == "manual")
    assert entry["kind"] == "manual"
    assert wait(app, lambda: bool(p.matches))
    assert p.accreditation.reason == "same_frame"              # saved from this very recording
    k = timeline.lap_split + 50
    assert p.matches[k].lateral_m == pytest.approx(0.0, abs=0.3)   # lap 2 against itself


def payload_from(spatial, lap_dist, identity, sha, laps=()):
    return {"type": "reference", "file_sha256": sha, "file_name": f"{sha[:6]}_SYNTHETIC.duckdb",
            "identity": dict(zip(("circuit", "layout", "car"), identity)), "spatial": spatial,
            "lap_dist": lap_dist, "laps": list(laps)}


def test_other_recordings_are_compared_only_when_the_frame_is_accredited(ref_panel):
    from tests.test_race_track_reference import IDENT, LAP, lap, oval_point, spatial_from
    p, timeline, app = ref_panel
    requests = []
    p._ref_reader.start = lambda payload, item_count=1: requests.append(payload) or len(requests)
    # 1. A compatible recording of the same circuit: its own lap 0.5 m to the left everywhere.
    sp, dist = lap(lambda u: 0.5, t0=50.0)
    p._ask_reference_file = lambda: "other.duckdb"
    p._choose_reference_file()
    p._on_reference_read(len(requests), [payload_from(sp, dist, IDENT, "b" * 64)])
    assert wait(app, lambda: bool(p.matches))
    assert p.accreditation.reason == "frame_compatible" and p.reference.kind == "observed"
    assert p.matches[30].lateral_m == pytest.approx(-0.5, abs=0.3)  # lap 1 is 0.5 m right of it
    # 2. Same declared circuit but a shifted/rotated frame: rejected, no lateral values.
    rot = math.radians(25)
    shifted = [oval_point(u) for u in [k * 4.0 for k in range(int(LAP / 4))]]
    shifted = [(x * math.cos(rot) - y * math.sin(rot) + 350, x * math.sin(rot) + y * math.cos(rot)) for x, y in shifted]
    p._choose_reference_file()
    p._on_reference_read(len(requests), [payload_from(spatial_from(shifted), None, IDENT, "c" * 64)])
    app.processEvents()
    assert p.accreditation.reason == "frame_incompatible" and p.matches == {}
    assert "incompatibles" in p._ref_status.text()
    # 3. Another circuit: never compared.
    p._choose_reference_file()
    p._on_reference_read(len(requests), [payload_from(sp, dist, ("Other", "GP", "Car"), "d" * 64)])
    app.processEvents()
    assert p.accreditation.reason == "identity_unverified" and p.matches == {}


def test_damaged_manual_reference_file_is_reported_and_kept(ref_panel):
    p, timeline, _ = ref_panel
    p.ref_store.path.write_text("{broken", encoding="utf-8")
    p._refresh_reference_entries()
    assert "no se ha modificado" in p._ref_status.text()
    timeline.model.set_cursor(timeline.spatial["times"][20])
    p._ask_reference_name = lambda initial: "x"
    assert not p.save_manual_reference()
    assert p.ref_store.path.read_text(encoding="utf-8") == "{broken"


# ---------------------------------------------------------------------------
# RE-TRACK-3D-V2.2: vehicle choice and lap focus in the panel
# ---------------------------------------------------------------------------
def test_vehicle_follows_the_declared_class_with_manual_override_and_fallback(ref_panel):
    p, timeline, _ = ref_panel
    p.session.car_class = "GT3"                                  # declared by the recording
    p._apply_vehicle()
    assert p.vehicle_choice() == ("lmgt3", "declared", "GT3")
    assert "LMGT3" in p._vehicle_note.text() and "no reproduce" in p._vehicle_note.text()
    p._vehicle.setCurrentIndex(p._vehicle.findData("hypercar"))
    assert p.vehicle_choice()[:2] == ("hypercar", "manual")
    p._vehicle.setCurrentIndex(p._vehicle.findData("auto"))
    p.session.car_class = "Unknown class"
    p._apply_vehicle()
    assert p.vehicle_choice()[:2] == ("generic", "fallback")
    p.session = None
    p._apply_vehicle()
    assert p.vehicle_choice() == ("generic", "fallback", None) and "sin clase" in p._vehicle_note.text()


def test_lap_under_the_cursor_is_in_focus(ref_panel):
    p, timeline, _ = ref_panel
    t = timeline.spatial["times"]
    timeline.model.set_cursor(t[10])                             # lap 1
    key1, alpha = p._focus_alpha()
    assert key1 == "a" * 64 + ":L1" and alpha[10] == 1.0 and alpha[timeline.lap_split + 10] == 0.25
    timeline.model.set_cursor(t[timeline.lap_split + 10])        # lap 2
    assert p._focus_key == "a" * 64 + ":L2"                     # recoloured on the lap change only
    p._dim_others.setChecked(False)
    assert p._focus_alpha() == (None, None)


def test_gl_vehicle_change_is_uploaded_once_per_category():
    from stintoryx.ui.widgets.race_track_gl import TrackGLWidget
    _app()
    w = TrackGLWidget()
    assert w.vehicle == "generic"
    w.set_vehicle("lmp2")
    assert w._pending_vehicle == "lmp2"
    w._pending_vehicle = None
    w.set_vehicle("lmp2")                                        # same category: nothing to upload
    assert w._pending_vehicle is None
    w.deleteLater()



# ---------------------------------------------------------------------------
# TRACK-3D-INTEGRATION-01: physical circuit model in the viewer (never aligned with the car)
# ---------------------------------------------------------------------------
def test_physical_circuit_is_offered_loaded_and_released(ref_panel, tmp_path, monkeypatch):
    from tests.test_race_track_physical import make_set
    from stintoryx.ui.widgets import race_track_3d_panel as panel_module
    p, timeline, app = ref_panel
    p._refresh_circuit_choice()
    assert not p._circuit.model().item(1).isEnabled() and "Sin modelo físico" in p._physical_note.text()
    root = tmp_path / "tracks"
    make_set(root / "set", count=2, circuit=p.identity[0])
    monkeypatch.setattr(panel_module, "find_tileset",
                        lambda circuit: panel_module_find(circuit, root))
    p._refresh_circuit_choice()
    assert p._circuit.model().item(1).isEnabled() and "Disponible" in p._physical_note.text()
    p._circuit.setCurrentIndex(p._circuit.findData("physical"))
    assert wait(app, lambda: p._physical_state == "shown")
    assert p.physical_model.triangles == 16
    assert "NO ALINEADO CON LMU" in p._physical_note.text() and "own" in p._physical_note.text()
    p._circuit.setCurrentIndex(p._circuit.findData("approx"))
    assert p.physical_model is None and p._physical_state == "none"
    p._circuit.setCurrentIndex(p._circuit.findData("physical"))          # stale load is dropped
    p._circuit.setCurrentIndex(p._circuit.findData("approx"))
    app.processEvents()
    time.sleep(0.2)
    app.processEvents()
    assert p.physical_model is None
    p._circuit.setCurrentIndex(p._circuit.findData("physical"))
    assert wait(app, lambda: p._physical_state == "shown")
    p.set_recording(None)                                                 # another recording
    assert p.physical_model is None and p._circuit.currentData() == "approx"
    assert not p._circuit.model().item(1).isEnabled()


def panel_module_find(circuit, root):
    from stintoryx.tracks.race_track_physical import find_tileset
    return find_tileset(circuit, root)


def test_failed_physical_load_keeps_the_approximate_circuit(ref_panel, tmp_path, monkeypatch):
    from tests.test_race_track_physical import make_set
    from stintoryx.ui.widgets import race_track_3d_panel as panel_module
    p, timeline, app = ref_panel
    root = tmp_path / "tracks"
    folder = make_set(root / "set", circuit=p.identity[0])
    monkeypatch.setattr(panel_module, "find_tileset", lambda circuit: panel_module_find(circuit, root))
    p._refresh_circuit_choice()
    (folder / "tile_000.glb").write_bytes(b"glTF broken")
    p._circuit.setCurrentIndex(p._circuit.findData("physical"))
    assert wait(app, lambda: p._physical_state == "failed")
    assert p._circuit.currentData() == "approx" and p.physical_model is None
    assert "No se pudo cargar" in p._physical_note.text()


def test_gl_physical_mode_hides_lmu_positions_and_frees_its_buffer():
    from array import array
    from stintoryx.tracks.race_spatial_track import build_track
    from stintoryx.tracks.race_track_physical import PhysicalModel
    from stintoryx.ui.widgets.race_track_gl import TrackGLWidget
    _app()
    w = TrackGLWidget()
    scene = sc.build_scene(build_track(spatial_circle()))
    w.set_scene(scene)
    w.set_cars([(sc.pose_at(scene, scene.times[5]), "main", 1.0)])
    assert w.current_pose() is not None and w.project(0.0, 0.0) is not None
    model = PhysicalModel(None, array("f", [0.0] * 30), 1, ((0, 0, 0), (100, 50, 5)), (50.0, 25.0), 100.0)
    w.set_physical(model)
    assert w.current_pose() is None and w.project(0.0, 0.0) is None     # never drawn on this frame
    assert w.camera.extent == 100.0 and w._pending_physical is model.vertices
    w.clear_physical()
    assert w.physical is None and w._drop_physical and w._pending_physical is None
    assert w.camera.extent == scene.extent and w.current_pose() is not None
    w.deleteLater()


def test_physical_model_disables_car_cameras_and_restores_them(ref_panel, tmp_path, monkeypatch):
    from tests.test_race_track_physical import make_set
    from stintoryx.ui.widgets import race_track_3d_panel as panel_module
    p, timeline, app = ref_panel
    root = tmp_path / "tracks"
    make_set(root / "set", circuit=p.identity[0])
    monkeypatch.setattr(panel_module, "find_tileset", lambda circuit: panel_module_find(circuit, root))
    p._refresh_circuit_choice()
    p._camera.setCurrentIndex(p._camera.findData("follow"))
    p._circuit.setCurrentIndex(p._circuit.findData("physical"))
    assert wait(app, lambda: p._physical_state == "shown")
    items = p._camera.model()
    assert p._camera.currentData() == "top"
    assert not items.item(p._camera.findData("follow")).isEnabled()
    assert not items.item(p._camera.findData("broadcast")).isEnabled()
    assert items.item(p._camera.findData("orbit")).isEnabled() and "Seguimiento" in p._physical_note.text()
    p._circuit.setCurrentIndex(p._circuit.findData("approx"))
    assert all(items.item(i).isEnabled() for i in range(p._camera.count()))


# ---------------------------------------------------------------------------
# REAL-TRACK-DRIVING-01: aligned physical model (car, lines and cameras on the physical surface)
# ---------------------------------------------------------------------------
def test_gl_aligned_physical_draws_cars_at_the_surface_height():
    from array import array
    from PySide6.QtGui import QMatrix4x4
    from stintoryx.tracks.race_spatial_track import build_track
    from stintoryx.tracks.race_track_physical import PhysicalModel
    from stintoryx.ui.widgets.race_track_gl import TrackGLWidget
    _app()
    w = TrackGLWidget()
    scene = sc.build_scene(build_track(spatial_circle()))
    w.set_scene(scene)
    pose = sc.pose_at(scene, scene.times[5])
    w.set_cars([(pose, "main", 1.0)])
    model = PhysicalModel(None, array("f", [0.0] * 30), 1, ((0, 0, 0), (100, 50, 5)), (50.0, 25.0), 100.0)
    w.set_physical(model, (QMatrix4x4(), lambda x, y: 7.5))
    assert w.current_pose() is pose and w.camera.ground(0, 0) == 7.5       # car and cameras stay
    assert w.camera.extent == scene.extent                                  # scene framing, not the overview
    w.camera.set_mode("follow")
    eye, target, _, _ = w.camera.eye_target(scene, pose)
    assert target.z() == pytest.approx(8.5) and eye.z() > 8.5               # above the physical surface
    assert w.project(pose.x, pose.y) is not None
    w.clear_physical()
    assert w.camera.ground is None and w.alignment is None
    w.deleteLater()


def test_alignment_needs_an_accepted_calibration_and_a_scene(tmp_path):
    from tests.test_race_track_physical import make_set
    from stintoryx.tracks.race_track_physical import read_tileset
    from stintoryx.ui.widgets.race_track_3d_panel import _alignment
    tileset = read_tileset(make_set(tmp_path / "set"))
    assert _alignment(tileset, None, None) == (None, "no_calibration")
    (tmp_path / "set" / "calibration.json").write_text('{"kind": "nexo_track_calibration", "version": 1, '
                                                      '"status": "rejected", "reason": "rms", "transform": null, '
                                                      '"lat0": 0, "lon0": 0}')
    assert _alignment(tileset, None, None) == (None, "no_calibration")      # a rejected fit is never used
