"""RE-TRACK-3D-HOST-01: 3D viewer of the recorded path, ghost lap and HUD (Race Engineer · Analyze).

Time: there is ONE clock, the shared TimelineModel cursor of the loaded recording. Play,
pause and step only move that cursor (plots, instruments and the 2D map follow it); while
playing, a frame timer advances it in real time and stops at the end. Nothing runs when paused.
Laps: verified laps come from the D1 catalog of the loaded file (read-only reader process);
the ghost lap is offered only for two verified laps of that recording.
Fallback: without a usable OpenGL context the 2D QPainter view is shown instead.
"""
from __future__ import annotations

import math
import threading
from array import array
from time import perf_counter

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QPushButton, QSplitter,
                               QStackedWidget, QVBoxLayout, QWidget)
from shiboken6 import isValid

from stintoryx.tracks import race_track_reference as rf
from stintoryx.tracks import race_track_scene as sc
from stintoryx.driving.race_lap_compare import declared as _declared
from stintoryx.tracks.race_spatial_track import cached_track
from stintoryx.tracks.race_spatial_track import build_track
from stintoryx.tracks import race_track_calibration as calibration
from stintoryx.tracks.race_vehicle_assets import list_assets, load_vertices
from stintoryx.tracks.race_track_physical import TileSetError, find_tileset, load_model
from stintoryx.tracks.race_track_reference_store import ReferenceStore, ReferenceStoreError, decimate
from stintoryx.ui.i18n import current_language, tr
from stintoryx.ui.theme import COLORS
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
from stintoryx.ui.widgets.race_track_camera import MODES
from stintoryx.ui.widgets.race_track_view import RaceTrackView

SPEEDS = (0.25, 0.5, 1.0, 2.0, 4.0)
FRAME_MS = 16
MAIN_RGB, GHOST_RGB = (0.96, 0.78, 0.10), (0.35, 0.80, 1.00)
REFERENCE_TIERS = ("verified", "plausible")      # laps offered as spatial references


class _Bridge(QObject):
    """Delivers worker-thread results to the GUI thread (queued signal)."""
    built = Signal(int, object, str)
    matched = Signal(int, object)
    physical = Signal(int, object, str)      # TRACK-3D-INTEGRATION-01: request id, model, error code
    lines = Signal(int, object)              # PERF-03: (key, lap of each index, dimmed per-lap pieces)


class ReferenceReader(CatalogReader):
    """Same isolated reader process contract, reading one recording's spatial reference (V2.1)."""
    MODULE = "stintoryx.tracks.race_track_reference_reader"


def _identity(circuit, layout, car):
    """Declared identity only: catalog 'N/A' placeholders are absence, never a value."""
    return tuple(v.strip() if _declared(v) else "" for v in (circuit, layout, car))


def _rgb(c, alpha=255):
    return QColor(int(c[0] * 255), int(c[1] * 255), int(c[2] * 255), alpha)


FRAME_CHECK_MEDIAN_M = 8.0   # this recording's path vs the centreline after the transform


def _alignment(tileset, frame, scene):
    """(alignment dict, '') from the tile set's accepted calibration for THIS recording, or (None, reason).

    The stored calibration was fitted on verified laps of some recording in the game frame; it is
    re-projected to this recording's frame and checked against this recording's own path
    (median distance to the physical centreline) before anything is placed on the model.
    """
    cal = calibration.load(tileset.folder)
    if cal is None:
        return None, "no_calibration"
    if frame is None or scene is None:
        return None, "no_scene"
    transform, residual = calibration.scene_transform(cal, frame.lat0, frame.lon0)
    line = calibration.Centerline.load(tileset.folder)
    points = [p for seg in scene.segments for p in seg["points"]]
    probe = points[:: max(1, len(points) // 400)]
    dists = sorted(line.nearest(*transform.apply(*p), max_ring=12)[1] for p in probe)
    median = dists[len(dists) // 2] if dists else float("inf")
    if median > FRAME_CHECK_MEDIAN_M:
        return None, f"frame_check_{median:.0f}m"
    height = calibration.HeightField(line, transform)
    heights = {i: height.at(*pt) for seg in scene.segments for i, pt in zip(seg["indices"], seg["points"])}
    return {"calibration": cal, "transform": transform, "residual": residual, "height": height,
            "heights": heights, "median": median}, ""


def _physical_to_scene(t):
    """QMatrix4x4 of the inverse similarity (physical -> scene); heights are kept as they are."""
    from PySide6.QtGui import QMatrix4x4
    m = QMatrix4x4()
    if t.mirror:
        m.scale(-1.0, 1.0, 1.0)
    m.scale(1.0 / t.scale, 1.0 / t.scale, 1.0)
    m.rotate(-math.degrees(t.rotation_rad), 0.0, 0.0, 1.0)
    m.translate(-t.tx, -t.ty, 0.0)
    return m


class RaceTrack3DPanel(QWidget):
    def __init__(self, parent=None, *, use_gl: bool = True, reference_store=None):
        super().__init__(parent)
        self.setObjectName("RaceTrack3DPanel")
        # V2.1 reference state (selection never restarts the viewer).
        self.ref_store = reference_store or ReferenceStore()
        self.catalog_sessions = []
        self.session = None                      # RealSessionInfo of the loaded recording (D1 scan)
        self.identity = ("", "", "")
        self.frame = None                        # common metric frame of the analysed recording
        self.analyzed = None                     # rf.Path of the analysed recording
        self.reference = None
        self.ref_path = None
        self.accreditation = None
        self.matches = {}
        self.zones = []
        self._ref_cache = {}                     # sha256 -> reader payload
        self._chosen = {}                        # sha256 -> (path, payload) picked with the file dialog
        self._pending_entry = None
        self._match_generation = 0
        self._ref_reader = ReferenceReader(self)
        self._ref_reader.finished.connect(self._on_reference_read)
        self._ref_reader.failed.connect(self._on_reference_failed)
        self._ref_request = None
        self._timeline = None
        self.track = build_track(None)
        self.scene = None
        self.channels = {}
        self.laps: list[sc.Lap] = []
        self.legend = None
        self.delta = None
        self.ghost_reason = "ghost_need_two"
        self._laps_state = "none"        # none | loading | ready | failed
        self._generation = 0
        self._path = None
        self._playing = False
        self._play_origin = None
        self._bridge = _Bridge(self)
        self._bridge.built.connect(self._on_built)
        self._bridge.matched.connect(self._on_matched)
        self._bridge.lines.connect(self._on_lines)
        self._pieces = None                      # PERF-03: per-lap ribbon pieces of the current scene
        self._bridge.physical.connect(self._on_physical)
        self._tileset = None                 # physical tile set declared for this circuit, if any
        self._physical_request = 0
        self._physical_state = "none"        # none | loading | shown | failed
        self.physical_model = None
        self.alignment = None                # REAL-TRACK-DRIVING-01: accepted calibration in use, if any
        self._alignment_reason = ""
        self._reader = CatalogReader(self)
        self._reader.finished.connect(self._on_laps)
        self._reader.failed.connect(self._on_laps_failed)
        self._lap_request = None
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)
        self._title = QLabel()
        self._title.setObjectName("SectionHeading")
        root.addWidget(self._title)
        self._provenance = QLabel()
        self._provenance.setWordWrap(True)
        self._provenance.setStyleSheet(f"color:{COLORS['text_dim']}; font-size:11px;")
        root.addWidget(self._provenance)

        controls = QHBoxLayout()
        self._camera = QComboBox()
        for mode in MODES:
            self._camera.addItem("", mode)
        self._camera.currentIndexChanged.connect(self._camera_changed)
        self._color = QComboBox()
        for mode in sc.COLOR_MODES:
            self._color.addItem("", mode)
        self._color.currentIndexChanged.connect(self._recolor)
        self._width = QDoubleSpinBox()
        self._width.setRange(sc.MIN_WIDTH_M, sc.MAX_WIDTH_M)
        self._width.setSingleStep(1.0)
        self._width.setDecimals(1)
        self._width.setValue(sc.DEFAULT_WIDTH_M)
        self._width.editingFinished.connect(self._rebuild)
        self._camera_label, self._color_label, self._width_label = QLabel(), QLabel(), QLabel()
        # V2.2: illustrative vehicle silhouette by DECLARED class, manual override, generic fallback.
        self._vehicle_label, self._vehicle = QLabel(), QComboBox()
        self._vehicle.setObjectName("RaceTrack3D_vehicle")
        for value in ("auto",) + sc.VEHICLE_CATEGORIES + ("generic",):
            self._vehicle.addItem("", value)
        # REAL-TRACK-DRIVING-01: converted test models, manual choice only (identity not accredited).
        self._assets = {a.key: a for a in list_assets()}
        for key in self._assets:
            self._vehicle.addItem("", key)
        self._vehicle.currentIndexChanged.connect(self._apply_vehicle)
        self._dim_others = QCheckBox()
        self._dim_others.setChecked(True)
        self._dim_others.toggled.connect(self._recolor)
        self._focus_key = None
        for label, widget in ((self._camera_label, self._camera), (self._color_label, self._color),
                              (self._width_label, self._width), (self._vehicle_label, self._vehicle)):
            controls.addWidget(label)
            controls.addWidget(widget)
        controls.addWidget(self._dim_others)
        controls.addStretch(1)
        root.addLayout(controls)
        self._vehicle_note = QLabel()
        self._vehicle_note.setWordWrap(True)
        self._vehicle_note.setStyleSheet(f"color:{COLORS['text_dim']}; font-size:11px;")
        root.addWidget(self._vehicle_note)
        # TRACK-3D-INTEGRATION-01: physical circuit model (own frame; never aligned with the car).
        circuit_row = QHBoxLayout()
        self._circuit_label, self._circuit = QLabel(), QComboBox()
        self._circuit.setObjectName("RaceTrack3D_circuit")
        for value in ("approx", "physical"):
            self._circuit.addItem("", value)
        self._circuit.currentIndexChanged.connect(self._circuit_changed)
        circuit_row.addWidget(self._circuit_label)
        circuit_row.addWidget(self._circuit)
        circuit_row.addStretch(1)
        root.addLayout(circuit_row)
        self._physical_note = QLabel()
        self._physical_note.setObjectName("RaceTrack3D_physical_note")
        self._physical_note.setWordWrap(True)
        self._physical_note.setStyleSheet(f"color:{COLORS['text_dim']}; font-size:11px;")
        root.addWidget(self._physical_note)

        ghost = QHBoxLayout()
        self._ghost = QCheckBox()
        self._ghost.toggled.connect(self._ghost_changed)
        self._lap_a, self._lap_b = QComboBox(), QComboBox()
        for combo in (self._lap_a, self._lap_b):
            combo.currentIndexChanged.connect(self._ghost_changed)
            combo.setMinimumContentsLength(10)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._ghost_note = QLabel()
        self._ghost_note.setWordWrap(True)
        self._ghost_note.setStyleSheet(f"color:{COLORS['text_dim']}; font-size:11px;")
        ghost.addWidget(self._ghost)
        ghost.addWidget(QLabel("A"))
        ghost.addWidget(self._lap_a)
        ghost.addWidget(QLabel("B"))
        ghost.addWidget(self._lap_b)
        ghost.addWidget(self._ghost_note, 1)
        root.addLayout(ghost)

        # V2.1: trajectory reference (independent of the lap being played).
        ref_row = QHBoxLayout()
        self._ref_label = QLabel()
        self._ref_combo = QComboBox()
        self._ref_combo.setObjectName("RaceTrack3D_reference")
        self._ref_combo.setMinimumContentsLength(18)
        self._ref_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._ref_combo.currentIndexChanged.connect(self._reference_selected)
        self._ref_file, self._ref_save = QPushButton(), QPushButton()
        self._ref_file.clicked.connect(self._choose_reference_file)
        self._ref_save.clicked.connect(self.save_manual_reference)
        self._ref_show, self._ref_centre = QCheckBox(), QCheckBox()
        self._ref_show.setChecked(True)
        self._ref_show.toggled.connect(self._reference_visibility)
        self._ref_centre.toggled.connect(self._rebuild)
        for widget in (self._ref_label, self._ref_combo, self._ref_file, self._ref_save,
                       self._ref_show, self._ref_centre):
            ref_row.addWidget(widget)
        ref_row.addStretch(1)
        root.addLayout(ref_row)
        self._ref_status = QLabel()
        self._ref_status.setWordWrap(True)
        self._ref_status.setStyleSheet(f"color:{COLORS['text_dim']}; font-size:11px;")
        self._ref_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self._ref_status)

        split = QSplitter(Qt.Orientation.Horizontal)
        self._stack = QStackedWidget()
        self.gl = None
        if use_gl:
            from stintoryx.ui.widgets.race_track_gl import TrackGLWidget
            self.gl = TrackGLWidget()
            self.gl.overlay = self._paint_overlay
            self.gl.failed.connect(self._gl_failed)
            self.gl.camera_changed.connect(self._camera_from_mouse)
            self._stack.addWidget(self.gl)
        self._fallback = QWidget()
        fallback = QVBoxLayout(self._fallback)
        self._fallback_note = QLabel()
        self._fallback_note.setWordWrap(True)
        fallback.addWidget(self._fallback_note)
        self.view2d = RaceTrackView(allow_3d=False)     # 2D QPainter view: fallback and minimap source
        fallback.addWidget(self.view2d, 1)
        self._stack.addWidget(self._fallback)
        split.addWidget(self._stack)
        self.minimap = self.view2d.add_canvas()
        self.minimap.setMinimumWidth(220)
        split.addWidget(self.minimap)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)
        if self.gl is None:
            self._gl_failed("disabled")

        transport = QHBoxLayout()
        self._back, self._play, self._forward = QPushButton(), QPushButton(), QPushButton()
        self._back.clicked.connect(lambda: self.step(-1))
        self._forward.clicked.connect(lambda: self.step(1))
        self._play.clicked.connect(self.toggle_play)
        self._speed = QComboBox()
        for speed in SPEEDS:
            self._speed.addItem(f"{speed:g}×", speed)
        self._speed.setCurrentIndex(SPEEDS.index(1.0))
        self._speed.currentIndexChanged.connect(self._restart_clock)
        self._time = QLabel()
        for widget in (self._back, self._play, self._forward, self._speed):
            transport.addWidget(widget)
        transport.addWidget(self._time, 1)
        root.addLayout(transport)
        self._status = QLabel()
        self._status.setWordWrap(True)
        self._status.setStyleSheet(f"color:{COLORS['text_dim']}; font-size:11px;")
        root.addWidget(self._status)
        self.retranslate()

    # -- texts ---------------------------------------------------------------------
    def retranslate(self):
        self._title.setText(tr("race_track_3d.title"))
        self._provenance.setText(tr("race_track_3d.provenance"))
        self._camera_label.setText(tr("race_track_3d.camera"))
        self._color_label.setText(tr("race_track_3d.color"))
        self._width_label.setText(tr("race_track_3d.width"))
        self._width.setSuffix(tr("race_track_3d.width_suffix"))
        names = {"follow": tr("race_track_3d.cam_follow"), "orbit": tr("race_track_3d.cam_orbit"),
                 "top": tr("race_track_3d.cam_top"), "broadcast": tr("race_track_3d.cam_broadcast")}
        for i, mode in enumerate(MODES):
            self._camera.setItemText(i, names[mode])
        colours = {"speed": tr("race_track_3d.col_speed"), "throttle": tr("race_track_3d.col_throttle"),
                   "brake": tr("race_track_3d.col_brake"), "delta": tr("race_track_3d.col_delta"),
                   "lateral": tr("race_track_3d.col_lateral")}
        for i, mode in enumerate(sc.COLOR_MODES):
            self._color.setItemText(i, colours[mode])
        self._ghost.setText(tr("race_track_3d.ghost"))
        self._ref_label.setText(tr("race_track_3d.ref_label"))
        self._ref_file.setText(tr("race_track_3d.ref_choose_file"))
        self._ref_save.setText(tr("race_track_3d.ref_save"))
        self._ref_show.setText(tr("race_track_3d.ref_show"))
        self._ref_centre.setText(tr("race_track_3d.ref_centre"))
        self._ref_centre.setToolTip(tr("race_track_3d.centre_rule"))
        self._vehicle_label.setText(tr("race_track_3d.vehicle_label"))
        self._circuit_label.setText(tr("race_track_3d.circuit_label"))
        self._circuit.setItemText(0, tr("race_track_3d.circuit_approx"))
        self._circuit.setItemText(1, tr("race_track_3d.circuit_physical"))
        self._refresh_physical_note()
        vehicles = {"auto": tr("race_track_3d.veh_auto"), "hypercar": tr("race_track_3d.veh_hypercar"),
                    "lmp2": tr("race_track_3d.veh_lmp2"), "lmgt3": tr("race_track_3d.veh_lmgt3"),
                    "generic": tr("race_track_3d.veh_generic")}
        for key, asset in self._assets.items():
            vehicles[key] = tr("race_track_3d.veh_asset").format(title=asset.title, license=asset.license.split(" ")[0])
        for i in range(self._vehicle.count()):
            self._vehicle.setItemText(i, vehicles[self._vehicle.itemData(i)])
        self._dim_others.setText(tr("race_track_3d.dim_others"))
        self._apply_vehicle()
        self._back.setText(tr("race_track_3d.step_back"))
        self._forward.setText(tr("race_track_3d.step_forward"))
        self._speed.setToolTip(tr("race_track_3d.speed"))
        self._update_play_text()
        self._refresh_texts()

    def _update_play_text(self):
        self._play.setText(tr("race_track_3d.pause") if self._playing else tr("race_track_3d.play"))

    # -- data ----------------------------------------------------------------------
    def bind_timeline(self, timeline_view):
        self._timeline = timeline_view
        # The 2D view reloads first (connection order): its empty/reason text is current here.
        self.view2d.bind_timeline(timeline_view)
        timeline_view.series_changed.connect(self.reload)
        timeline_view.model.cursor_changed.connect(self._cursor_moved)
        self.reload()

    def set_recording(self, path):
        """Path of the recording loaded in Analyze: its verified laps feed the ghost lap."""
        self._path = str(path) if path else None
        self.laps = []
        self.session, self.identity = None, ("", "", "")
        self._fill_laps()
        self._apply_vehicle()
        self._show_approximate()                       # another recording: back to its own frame
        self._refresh_circuit_choice()
        if self._path is None:
            self._reader.cancel(silent=True)
            self._laps_state = "none"
        else:
            self._laps_state = "loading"
            self._lap_request = self._reader.start({"mode": "scan", "files": [self._path], "directory": None,
                                                    "default_dir": False, "language": current_language()})
        self._ghost_changed()

    def _on_laps(self, request_id, items):
        if request_id != self._lap_request:
            return
        from stintoryx.sessions.race_catalog import RealSessionInfo
        sessions = [i["session"] for i in items if i.get("type") == "session"]
        laps = []
        if sessions:
            try:
                session = RealSessionInfo.from_dict(sessions[0])
            except (KeyError, TypeError, ValueError):
                session = None
            if session is not None and session.data_status == "VERIFIED_READY":
                laps = [sc.Lap(lap.lap_uid, lap.lap_number, lap.gps_start_s, lap.gps_end_s, lap.comparable)
                        for lap in session.laps if lap.gps_start_s is not None and lap.gps_end_s is not None]
                self.session = session
                self.identity = _identity(session.circuit_id, session.track_layout, session.car_name)
        self.laps = laps
        self._laps_state = "ready"
        self._fill_laps()
        self._apply_vehicle()
        self._refresh_circuit_choice()
        self._ghost_changed()
        self._refresh_reference_entries()

    def _on_laps_failed(self, request_id, reason):
        if request_id == self._lap_request:
            self.laps = []
            self._laps_state = "failed"
            self._fill_laps()
            self._ghost_changed()

    def _fill_laps(self):
        verified = [lap for lap in self.laps if lap.verified]
        for combo, default in ((self._lap_a, 0), (self._lap_b, 1)):
            combo.blockSignals(True)
            combo.clear()
            for lap in verified:
                combo.addItem(f"#{lap.number} · {lap.end - lap.start:.3f} s", lap.uid)
            combo.setCurrentIndex(min(default, combo.count() - 1))
            combo.blockSignals(False)

    def reload(self, *_):
        self.stop()
        spatial = getattr(self._timeline, "spatial", None)
        self.track = cached_track(spatial)
        self.channels = {s.name: sc.Channel(s.times, s.values, s.hz, s.kind == "step")
                         for s in getattr(self._timeline, "series", None) or ()}
        self.scene = None
        self._pieces = None                          # pieces belong to the old scene
        self.frame = self.analyzed = None
        self._clear_reference()                      # another recording: another frame
        self._ref_centre.blockSignals(True)
        self._ref_centre.setChecked(False)
        self._ref_centre.blockSignals(False)
        self._generation += 1
        if self.track.get("status") == "ready":
            self._status.setText(tr("race_track_3d.preparing"))
            self._start_build(full=True)
        else:
            self._status.setText(self.view2d.empty_text())
        self._refresh_texts()
        self._update_cars()

    def _rebuild(self, *_):
        if self.track.get("status") == "ready":
            self._generation += 1
            self._start_build(full=False)

    def _surface_centre(self):
        """Reference polylines to centre the surface on, only for a complete accredited reference."""
        if (self._ref_centre.isChecked() and self.reference is not None and self.reference.complete
                and self.accreditation is not None and self.accreditation.ok and self.ref_path is not None):
            return [seg["points"] for seg in self.ref_path.segments]
        return None

    def _start_build(self, full=True):
        generation, track, width = self._generation, self.track, self._width.value()
        spatial = getattr(self._timeline, "spatial", None)
        lap_channel = self.channels.get("Lap Dist")
        centre = self._surface_centre()
        bridge = self._bridge

        def work():
            try:
                scene = sc.build_scene(track, width, centre)
                extra = None
                if full:   # the common frame and the analysed path, once per recording
                    frame = rf.Frame.of_track(track, spatial)
                    times = track.get("times")
                    dist = ([lap_channel.at(t) if t is not None else None for t in times]
                            if lap_channel is not None and times else None)
                    extra = (frame, rf.path_from_spatial(spatial, frame, lap_dist=dist))
                result, error = (scene, extra), ""
            except (ValueError, ArithmeticError, KeyError, ZeroDivisionError) as exc:
                result, error = None, str(exc)
            try:
                if isValid(bridge):
                    bridge.built.emit(generation, result, error)
            except RuntimeError:
                pass            # the panel was destroyed while building: nothing to deliver
        threading.Thread(target=work, name="stintoryx-track-scene", daemon=True).start()

    def _on_built(self, generation, result, error):
        if generation != self._generation:
            return                                  # an older build finished late
        if result is None:
            self.scene = None
            self._status.setText(tr("race_track_3d.build_failed"))
            return
        scene, extra = result
        first = self.scene is None
        self.scene = scene
        if extra is not None:
            self.frame, self.analyzed = extra
        if self.gl is not None:
            self.gl.set_scene(scene, keep_camera=not first)
            if first:
                self.gl.camera.set_mode(self._camera.currentData())
        self._status.setText(tr("race_track_3d.interp_note"))
        self._ghost_changed()                        # recolours and places the cars
        if extra is not None:
            self._refresh_reference_entries()

    # -- ghost and colours ------------------------------------------------------------
    def _lap(self, uid):
        return next((lap for lap in self.laps if lap.uid == uid), None)

    def ghost_pair(self):
        """(lap A, lap B) when the ghost is enabled and valid, else None."""
        if not self._ghost.isChecked() or self.ghost_reason is not None:
            return None
        return self._lap(self._lap_a.currentData()), self._lap(self._lap_b.currentData())

    def _ghost_changed(self, *_):
        if self._laps_state == "loading":
            self.ghost_reason = "ghost_loading"
        elif self._laps_state == "failed":
            self.ghost_reason = "ghost_failed"
        else:
            self.ghost_reason = sc.ghost_ready(self.laps, self._lap_a.currentData(), self._lap_b.currentData(),
                                               self.channels)
        possible = self.ghost_reason is None
        for widget in (self._lap_a, self._lap_b):
            widget.setEnabled(bool(self.laps) and len([l for l in self.laps if l.verified]) >= 2)
        self._ghost.setEnabled(possible)
        if not possible and self._ghost.isChecked():
            self._ghost.blockSignals(True)
            self._ghost.setChecked(False)
            self._ghost.blockSignals(False)
        pair = self.ghost_pair()
        self.delta = sc.lap_delta(self.channels, *pair) if pair else None
        delta_index = self._color.findData("delta")
        item = self._color.model().item(delta_index)
        if item is not None:
            item.setEnabled(self.delta is not None)
        if self._color.currentData() == "delta" and self.delta is None:
            self._color.setCurrentIndex(0)
        self._refresh_texts()
        self._recolor()

    def _recolor(self, *_):
        if self.scene is None:
            self._update_cars()
            return
        mode = self._color.currentData()
        heights = self.alignment["heights"] if self.alignment else None
        key = (id(self.scene), mode, id(self.delta), id(self.matches), id(heights), id(self.session))
        pieces = self._pieces if self._pieces is not None and self._pieces["key"] == key else None
        if pieces is not None:                            # same colours as when the pieces were built
            colors, self.legend = pieces["colors"], pieces["legend"]
        else:
            delta_by_index = None
            if mode == "delta" and self.delta:
                delta_by_index = sc.delta_colors_by_index(self.scene, self.ghost_pair()[0], self.delta)
            elif mode == "lateral":
                delta_by_index = {i: m.lateral_m for i, m in self.matches.items() if m.status == "ok"}
            colors, self.legend = sc.sample_colors(self.scene, mode, self.channels, delta_by_index)
        self._focus_key, alpha = self._focus_alpha()
        if self.using_gl:                                 # GPU meshes only when they are drawn
            widths = (sc.LINE_WIDTH_M, sc.overview_line_width(self.scene))
            if pieces is not None and pieces["dim"] is not None and self._focus_key is not None:
                self.gl.set_line(*(self._joined(pieces, w, heights) for w in widths))
            else:
                self.gl.set_line(*(sc.racing_line(self.scene, colors, w, alpha=alpha, heights=heights)
                                   for w in widths))
                if pieces is None and alpha is not None:
                    self._build_pieces(key, colors, self.legend, widths, heights)
        self._update_cars()

    # -- PERF-03: lap focus without rebuilding the whole stint ------------------------------
    def _build_pieces(self, key, colors, legend, widths, heights):
        """Dimmed per-lap pieces of both ribbons, built once per scene/colours off the GUI thread."""
        scene, laps, bridge = self.scene, [l for l in self.session.laps if l.gps_start_s is not None], self._bridge
        self._pieces = {"key": key, "colors": colors, "legend": legend, "dim": None, "focus": {}, "group_of": None}

        def work():
            times = scene.times or ()
            group_of = {}
            for seg in scene.segments:
                for i in seg["indices"]:
                    if i < len(times) and times[i] is not None:   # same lap rule as _focus_alpha()
                        lap = next((l for l in laps if l.gps_start_s <= times[i] <= l.gps_end_s), None)
                        if lap is not None:
                            group_of[i] = lap.lap_uid
            try:
                dim = {w: sc.lap_pieces(scene, colors, group_of, w, False, heights) for w in widths}
            except (ValueError, ArithmeticError, KeyError):
                dim = None
            try:
                if isValid(bridge):
                    bridge.lines.emit(0, (key, group_of, dim))
            except RuntimeError:
                pass            # the panel was destroyed meanwhile: nothing to deliver
        threading.Thread(target=work, name="stintoryx-track-lines", daemon=True).start()

    def _on_lines(self, _request, result):
        key, group_of, dim = result
        if self._pieces is not None and self._pieces["key"] == key and dim is not None:
            self._pieces.update(group_of=group_of, dim=dim)

    def _joined(self, pieces, width, heights):
        """Focused lap (built once per lap, ~1/23 of a stint) + every other lap's dimmed piece."""
        focus = self._focus_key
        part = pieces["focus"].get((width, focus))
        if part is None:
            part = sc.lap_pieces(self.scene, pieces["colors"], pieces["group_of"], width, True, heights,
                                 only=focus).get(focus, array("f"))
            pieces["focus"][(width, focus)] = part
        buf = array("f", part)
        for group, dimmed in pieces["dim"][width].items():
            if group != focus:
                buf += dimmed
        return buf

    # -- V2.2 vehicle and lap focus ------------------------------------------------------
    def vehicle_choice(self):
        """(category drawn, how it was chosen, declared class) — the class is never guessed."""
        declared_class = self.session.car_class if self.session is not None else None
        choice = self._vehicle.currentData()
        if choice != "auto":
            return choice, "manual", declared_class
        category = sc.vehicle_category(declared_class)
        return (category, "declared", declared_class) if category else ("generic", "fallback", declared_class)

    def _apply_vehicle(self, *_):
        if not hasattr(self, "_vehicle_note"):
            return
        category, how, declared_class = self.vehicle_choice()
        asset = self._assets.get(category)
        if asset is not None:
            try:
                vertices = load_vertices(asset)
            except (OSError, ValueError):
                vertices = None
            if vertices is not None:
                self._vehicle_note.setText(tr("race_track_3d.veh_note_asset").format(
                    title=asset.title, author=asset.author, license=asset.license, url=asset.source_url,
                    tris=f"{asset.triangles:,}"))
                if self.gl is not None:
                    self.gl.set_vehicle(category, vertices, asset.category)
                return
            category, how = "generic", "fallback"
        names = {"hypercar": tr("race_track_3d.veh_hypercar"), "lmp2": tr("race_track_3d.veh_lmp2"),
                 "lmgt3": tr("race_track_3d.veh_lmgt3"), "generic": tr("race_track_3d.veh_generic")}
        shown = declared_class if _declared(declared_class) else tr("race_track_3d.class_absent")
        key = {"declared": "race_track_3d.veh_note_declared", "manual": "race_track_3d.veh_note_manual",
               "fallback": "race_track_3d.veh_note_fallback"}[how]
        self._vehicle_note.setText(tr(key).format(category=names[category], cls=shown))
        if self.gl is not None:
            self.gl.set_vehicle(category)

    def _focus_alpha(self):
        """Dim every lap except the one under the cursor (legibility only; nothing is hidden)."""
        t = self._cursor()
        if not self._dim_others.isChecked() or self.session is None or t is None or self.scene is None:
            return None, None
        lap = next((l for l in self.session.laps if l.gps_start_s is not None
                    and l.gps_start_s <= t <= l.gps_end_s), None)
        if lap is None or self.scene.times is None:
            return None, None
        times = self.scene.times
        alpha = {i: (1.0 if i < len(times) and lap.gps_start_s <= times[i] <= lap.gps_end_s else 0.25)
                 for seg in self.scene.segments for i in seg["indices"]}
        return lap.lap_uid, alpha

    # -- V2.1 references --------------------------------------------------------------------
    def set_catalog(self, sessions):
        """Catalog of the History page (other recordings that may serve as references)."""
        self.catalog_sessions = list(sessions or [])
        self._refresh_reference_entries()

    def _manual_references(self):
        if not (self.identity[0] and self.identity[1]):
            return [], None
        try:
            return self.ref_store.for_place(self.identity[0], self.identity[1]), None
        except ReferenceStoreError as exc:
            return [], exc.code

    def reference_entries(self):
        """Candidate references for the loaded recording; the analysed lap never becomes 'ideal'."""
        entries = []
        own_sha = self.session.file_sha256 if self.session is not None else None
        if self.session is not None:
            for lap in self.session.laps:
                if lap.verification_status in REFERENCE_TIERS and lap.gps_start_s is not None:
                    entries.append({"source": "same", "key": "same:" + lap.lap_uid, "sha": own_sha,
                                    "lap_uid": lap.lap_uid, "number": lap.lap_number,
                                    "span": (lap.gps_start_s, lap.gps_end_s), "d1": lap.verification_status,
                                    "time": lap.recorded_lap_time_s, "file": tr("race_track_3d.ref_same"),
                                    "identity": self.identity})
        for session in self.catalog_sessions:
            if session.file_sha256 == own_sha or session.data_status != "VERIFIED_READY":
                continue
            ident = _identity(session.circuit_id, session.track_layout, session.car_name)
            if not rf.same_place(self.identity, ident):
                continue
            for lap in session.laps:
                if lap.verification_status in REFERENCE_TIERS and lap.gps_start_s is not None:
                    entries.append({"source": "file", "key": "file:" + lap.lap_uid, "sha": session.file_sha256,
                                    "path": session.file_path, "lap_uid": lap.lap_uid, "number": lap.lap_number,
                                    "span": (lap.gps_start_s, lap.gps_end_s), "d1": lap.verification_status,
                                    "time": lap.recorded_lap_time_s, "file": session.file_name, "identity": ident})
        for sha, (path, payload) in self._chosen.items():
            if sha == own_sha:
                continue
            ident = _identity(*(payload["identity"].get(k, "") for k in ("circuit", "layout", "car")))
            laps = [l for l in payload["laps"] if l["verification_status"] in REFERENCE_TIERS]
            for lap in laps:
                key = "file:" + lap["lap_uid"]
                if any(e["key"] == key for e in entries):
                    continue
                entries.append({"source": "file", "key": key, "sha": sha, "path": path, "lap_uid": lap["lap_uid"],
                                "number": lap["lap_number"], "span": (lap["gps_start_s"], lap["gps_end_s"]),
                                "d1": lap["verification_status"], "time": lap["recorded_lap_time_s"],
                                "file": payload["file_name"], "identity": ident})
            if not laps:      # no lap boundaries: the whole recorded path is still an observed reference
                entries.append({"source": "file", "key": "file:" + sha, "sha": sha, "path": path, "lap_uid": None,
                                "number": None, "span": None, "d1": "none", "time": None,
                                "file": payload["file_name"], "identity": ident})
        manual, _ = self._manual_references()
        for ref in manual:
            entries.append({"source": "manual", "key": "manual:" + ref.id, "manual": ref, "sha": ref.provenance["file_sha256"],
                            "lap_uid": ref.provenance["lap_uid"], "span": None, "d1": ref.provenance["d1_status"],
                            "time": ref.provenance["recorded_lap_time_s"], "file": ref.name,
                            "identity": _identity(*(ref.identity[k] for k in ("circuit", "layout", "car")))})
        best = rf.best_registered([{"lap_uid": e["key"], "d1_status": e["d1"], "recorded_lap_time_s": e["time"]}
                                   for e in entries if e["source"] != "manual"])
        for e in entries:
            e["kind"] = ("manual" if e["source"] == "manual" else
                         "best_registered" if best is not None and e["key"] == best["lap_uid"] else "observed")
        return entries

    def _entry_text(self, e):
        tier = {"verified": tr("race_catalog.d1_verified"), "plausible": tr("race_track_3d.ref_plausible"),
                "none": tr("race_track_3d.ref_no_laps")}.get(e["d1"], e["d1"])
        parts = [tr("race_track_3d.ref_manual") + ": " + e["file"]] if e["source"] == "manual" else [e["file"]]
        if e.get("number") is not None:
            parts.append(f"#{e['number']}")
        parts.append(tier)
        if e.get("time"):
            parts.append(f"{e['time']:.3f} s LMU")
        text = " · ".join(parts)
        return (tr("race_track_3d.ref_best") + " " + text) if e["kind"] == "best_registered" else text

    def _refresh_reference_entries(self):
        keep = self._ref_combo.currentData()
        keep_key = keep["key"] if isinstance(keep, dict) else None
        entries = self.reference_entries() if self.analyzed is not None else []
        self._ref_combo.blockSignals(True)
        self._ref_combo.clear()
        self._ref_combo.addItem(tr("race_track_3d.ref_none"), None)
        for e in entries:
            self._ref_combo.addItem(self._entry_text(e), e)
        index = next((i for i in range(1, self._ref_combo.count())
                      if self._ref_combo.itemData(i)["key"] == keep_key), 0)
        self._ref_combo.setCurrentIndex(index)
        self._ref_combo.blockSignals(False)
        ready = self.analyzed is not None
        self._ref_combo.setEnabled(ready)
        self._ref_file.setEnabled(ready)
        self._ref_save.setEnabled(ready and self.session is not None)
        if index == 0 and self.reference is not None:
            self._clear_reference()
        self._reference_texts()

    def _clear_reference(self):
        self.reference = self.ref_path = self.accreditation = None
        self.matches, self.zones = {}, []
        self._pending_entry = None
        self._match_generation += 1
        if self.gl is not None:
            self.gl.set_reference(None)
        self._lateral_available()
        if hasattr(self, "_ref_status"):
            self._reference_texts()

    def _reference_selected(self, *_):
        entry = self._ref_combo.currentData()
        was_centred = self._surface_centre() is not None
        self._clear_reference()
        if was_centred:
            self._rebuild()
        if not entry or self.analyzed is None:
            return
        if entry["source"] == "same":
            spatial = getattr(self._timeline, "spatial", None)
            lap_dist = None
            if self.analyzed.lap_dist and spatial:
                lap_dist = [self.analyzed.lap_dist.get(i) for i in range(len(spatial["latitude"]))]
            self._apply_reference(entry, spatial, lap_dist, same=True)
        elif entry["source"] == "manual":
            ref = entry["manual"]
            same = self.session is not None and ref.provenance["file_sha256"] == self.session.file_sha256
            self._apply_reference(entry, ref.spatial(), list(ref.lap_dist), same=same)
        else:
            payload = self._ref_cache.get(entry["sha"])
            if payload is not None:
                self._apply_reference(entry, payload["spatial"], payload["lap_dist"], same=False)
            else:
                self._pending_entry = entry
                self._ref_request = self._ref_reader.start({"path": entry["path"], "language": current_language()})
                self._ref_status.setText(tr("race_track_3d.ref_loading"))

    def _choose_reference_file(self, *_):
        path = self._ask_reference_file()
        if path:
            self._pending_entry = {"source": "chosen", "path": str(path)}
            self._ref_request = self._ref_reader.start({"path": str(path), "language": current_language()})
            self._ref_status.setText(tr("race_track_3d.ref_loading"))

    def _ask_reference_file(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("race_track_3d.ref_choose_file"), "",
                                              "DuckDB Telemetry (*.duckdb)")
        return path or None

    def _on_reference_read(self, request_id, items):
        if request_id != self._ref_request or self._pending_entry is None:
            return
        entry, self._pending_entry = self._pending_entry, None
        payload = next((i for i in items if i.get("type") == "reference"), None)
        if payload is None:
            self._ref_status.setText(tr("race_track_3d.ref_read_failed").format(reason="read_failed"))
            return
        sha = payload["file_sha256"]
        self._ref_cache[sha] = payload
        if entry["source"] == "chosen":
            self._chosen[sha] = (entry["path"], payload)
            self._refresh_reference_entries()
            candidates = [i for i in range(1, self._ref_combo.count()) if self._ref_combo.itemData(i)["sha"] == sha]
            if candidates:
                best = next((i for i in candidates if self._ref_combo.itemData(i)["kind"] == "best_registered"),
                            candidates[0])
                self._ref_combo.setCurrentIndex(best)        # triggers the comparison
            else:
                self._ref_status.setText(tr("race_track_3d.acc_identity_unverified")
                                         if sha != (self.session.file_sha256 if self.session else None)
                                         else tr("race_track_3d.ref_same_file"))
            return
        if sha != entry["sha"]:
            self._ref_status.setText(tr("race_track_3d.ref_read_failed").format(reason="file_changed"))
            return
        if self._ref_combo.currentData() is entry or (isinstance(self._ref_combo.currentData(), dict)
                                                      and self._ref_combo.currentData()["key"] == entry["key"]):
            self._apply_reference(entry, payload["spatial"], payload["lap_dist"], same=False)

    def _on_reference_failed(self, request_id, reason):
        if request_id == self._ref_request:
            self._pending_entry = None
            self._ref_status.setText(tr("race_track_3d.ref_read_failed").format(reason=reason))

    def _apply_reference(self, entry, spatial, lap_dist, *, same):
        ref = rf.TrackReference(entry["kind"], self._entry_text(entry), entry["identity"], entry.get("sha") or "",
                                spatial, lap_dist, entry.get("lap_uid"), entry["d1"], entry.get("time"),
                                entry.get("span"), same)
        ref_path = rf.path_from_spatial(spatial, self.frame, span=ref.span, lap_dist=lap_dist)
        acc = rf.accredit(self.analyzed, ref_path, same_recording=same, identity_a=self.identity,
                          identity_r=ref.identity)
        self.reference, self.ref_path, self.accreditation = ref, ref_path, acc
        if not acc.ok:
            self._reference_texts()
            return
        if self.gl is not None:                      # the reference is shown at once; zones follow
            self.gl.set_reference(sc.reference_line([s["points"] for s in ref_path.segments], height_at=self._height_at()),
                                  sc.reference_line([s["points"] for s in ref_path.segments],
                                                    sc.overview_line_width(self.scene) * 0.7 if self.scene else 3.0,
                                                    height_at=self._height_at()))
        self._match_generation += 1
        generation, analyzed, bridge = self._match_generation, self.analyzed, self._bridge
        self._ref_status.setText(tr("race_track_3d.ref_matching"))

        def work():
            try:
                matches = rf.correspond(analyzed, ref_path)
                result = (matches, rf.separation_zones(analyzed, matches))
            except (ValueError, ArithmeticError, KeyError):
                result = None
            try:
                if isValid(bridge):
                    bridge.matched.emit(generation, result)
            except RuntimeError:
                pass
        threading.Thread(target=work, name="stintoryx-track-reference", daemon=True).start()

    def _on_matched(self, generation, result):
        if generation != self._match_generation or self.ref_path is None:
            return
        self.matches, self.zones = result if result else ({}, [])
        if self.gl is not None and self.scene is not None:
            starts, ends = [], []
            for zone in self.zones:
                for index, bucket, use in ((zone.start_index, starts, zone.separated),
                                           (zone.end_index, ends, zone.rejoined)):
                    where = self.scene.where.get(index)
                    if use and where is not None:
                        bucket.append(self.scene.segments[where[0]]["points"][where[1]])
            line = [s["points"] for s in self.ref_path.segments]
            self.gl.set_reference(sc.reference_line(line, height_at=self._height_at()),
                                  sc.reference_line(line, sc.overview_line_width(self.scene) * 0.7,
                                                    height_at=self._height_at()),
                                  sc.zone_markers(starts, ends))
        self._lateral_available()
        if self._surface_centre() is not None:
            self._rebuild()
        self._reference_texts()
        self._recolor()

    def _lateral_available(self):
        item = self._color.model().item(self._color.findData("lateral"))
        available = any(m.status == "ok" for m in self.matches.values())
        if item is not None:
            item.setEnabled(available)
        if self._color.currentData() == "lateral" and not available:
            self._color.setCurrentIndex(0)
        if hasattr(self, "_ref_centre"):
            can_centre = (self.reference is not None and self.reference.complete
                          and self.accreditation is not None and self.accreditation.ok)
            self._ref_centre.setEnabled(can_centre)
            if not can_centre and self._ref_centre.isChecked():
                self._ref_centre.blockSignals(True)
                self._ref_centre.setChecked(False)
                self._ref_centre.blockSignals(False)

    def _reference_visibility(self, visible):
        if self.gl is not None:
            self.gl.set_reference_visible(visible)

    def reference_at(self, t):
        """The car against the reference at cursor t: Match, or None without a reference."""
        if not self.matches or self.scene is None:
            return None
        pose = sc.pose_at(self.scene, t)
        return None if pose is None else self.matches.get(pose.index)

    def _reference_texts(self):
        lines = []
        ref, acc = self.reference, self.accreditation
        if ref is None:
            _, store_error = self._manual_references()
            if store_error:
                lines.append(tr("race_track_3d.store_unavailable").format(reason=store_error))
            self._ref_status.setText("\n".join(lines) or tr("race_track_3d.ref_hint"))
            return
        kind = {"observed": tr("race_track_3d.kind_observed"), "manual": tr("race_track_3d.kind_manual"),
                "best_registered": tr("race_track_3d.kind_best_registered")}[ref.kind]
        lines.append(kind)
        temporal = rf.ab_validated(self._analyzed_tier(), ref, self.identity)
        lines.append(tr("race_track_3d.time_ab") if temporal else tr("race_track_3d.time_spatial_only"))
        if acc is not None:
            if acc.reason == "same_frame":
                lines.append(tr("race_track_3d.acc_same_frame"))
            elif acc.reason == "frame_compatible":
                lines.append(tr("race_track_3d.acc_frame_compatible").format(
                    overlap=f"{acc.overlap * 100:.0f}", median=f"{acc.median_m:.1f}"))
            elif acc.reason == "frame_incompatible":
                lines.append(tr("race_track_3d.acc_frame_incompatible").format(
                    overlap=f"{(acc.overlap or 0) * 100:.0f}"))
            elif acc.reason == "identity_unverified":
                lines.append(tr("race_track_3d.acc_identity_unverified"))
            else:
                lines.append(tr("race_track_3d.acc_no_path"))
        if self.matches:
            s = rf.summary(self.matches)
            lines.append(tr("race_track_3d.ref_matched").format(
                pct=f"{s['matched'] * 100:.0f}", amb=s["ambiguous"],
                mean="—" if s["mean_abs_m"] is None else f"{s['mean_abs_m']:.2f}",
                p95="—" if s["p95_abs_m"] is None else f"{s['p95_abs_m']:.2f}"))
            thr = f"{rf.ZONE_THRESHOLD_M:.1f}"
            if self.zones:
                items = [tr("race_track_3d.zone_item").format(
                    side=tr("race_track_3d.side_left" if z.side == "left" else "race_track_3d.side_right"),
                    peak=f"{abs(z.peak_m):.1f}", start=f"{z.start_s:.0f}", end=f"{z.end_s:.0f}",
                    open=("" if z.separated else tr("race_track_3d.zone_outside"))
                    + ("" if z.rejoined else tr("race_track_3d.zone_open"))) for z in self.zones[:5]]
                more = f" (+{len(self.zones) - 5})" if len(self.zones) > 5 else ""
                lines.append(tr("race_track_3d.zones").format(thr=thr, count=len(self.zones),
                                                              items="; ".join(items) + more))
            else:
                lines.append(tr("race_track_3d.zones_none").format(thr=thr))
        self._ref_status.setText("\n".join(lines))

    def _analyzed_tier(self):
        """D1 tier of the analysed lap under the cursor (none outside any lap)."""
        t = self._cursor()
        if self.session is None or t is None:
            return "none"
        lap = next((l for l in self.session.laps if l.gps_start_s is not None
                    and l.gps_start_s <= t <= l.gps_end_s), None)
        return lap.verification_status if lap is not None else "none"

    def _ask_reference_name(self, initial):
        text, ok = QInputDialog.getText(self, tr("race_track_3d.ref_name_title"), tr("race_track_3d.ref_name_label"),
                                        QLineEdit.EchoMode.Normal, initial)
        return text if ok else None

    def save_manual_reference(self, *_):
        """Save the lap (or recorded segment) under the cursor as a manual spatial reference."""
        spatial = getattr(self._timeline, "spatial", None)
        t = self._cursor()
        if self.analyzed is None or self.session is None or not spatial:
            return False
        if not (self.identity[0] and self.identity[1]):
            self._ref_status.setText(tr("race_track_3d.save_need_identity"))
            return False
        if t is None or self.scene is None:
            self._ref_status.setText(tr("race_track_3d.save_need_cursor"))
            return False
        lap = next((l for l in self.session.laps if l.gps_start_s is not None
                    and l.gps_start_s <= t <= l.gps_end_s), None)
        times = spatial.get("times") or []
        if lap is not None:
            span, lap_uid, tier = (lap.gps_start_s, lap.gps_end_s), lap.lap_uid, lap.verification_status
        else:
            pose = sc.pose_at(self.scene, t)
            if pose is None:
                self._ref_status.setText(tr("race_track_3d.save_need_cursor"))
                return False
            seg = self.scene.segments[self.scene.where[pose.index][0]]["indices"]
            span, lap_uid, tier = (times[seg[0]], times[seg[-1]]), None, "none"
        indices, points = [], []
        for seg in self.analyzed.segments:
            for i, p in zip(seg["indices"], seg["points"]):
                if i < len(times) and span[0] - 1e-9 <= times[i] <= span[1] + 1e-9:
                    indices.append(i)
                    points.append(p)
        kept = decimate(indices, points)
        if len(kept) < 2:
            self._ref_status.setText(tr("race_track_3d.save_need_cursor"))
            return False
        default = f"{self.identity[0]} · {self.session.file_name}" + (f" #{lap.lap_number}" if lap else "")
        name = self._ask_reference_name(default[:80])
        if name is None:
            return False
        rec_time = lap.recorded_lap_time_s if lap is not None and lap.comparable else None
        try:
            saved = self.ref_store.add(
                name, identity={"circuit": self.identity[0], "layout": self.identity[1], "car": self.identity[2]},
                provenance={"file_name": self.session.file_name, "file_sha256": self.session.file_sha256,
                            "gps_start_s": span[0], "gps_end_s": span[1], "lap_uid": lap_uid, "d1_status": tier,
                            "recorded_lap_time_s": rec_time},
                hz=spatial["hz"], latitude=[spatial["latitude"][i] for i in kept],
                longitude=[spatial["longitude"][i] for i in kept], times=[times[i] - span[0] for i in kept],
                lap_dist=[self.analyzed.lap_dist.get(i) for i in kept])
        except ReferenceStoreError as exc:
            self._ref_status.setText(tr("race_track_3d.save_failed").format(reason=exc.code))
            return False
        self._refresh_reference_entries()
        self._ref_status.setText(tr("race_track_3d.save_done").format(name=saved.name))
        return True

    # -- time ------------------------------------------------------------------------
    def _cursor(self):
        model = getattr(self._timeline, "model", None)
        return getattr(model, "cursor", None)

    def _cursor_moved(self, *_):
        if self._dim_others.isChecked() and self.session is not None:
            t = self._cursor()
            lap = None if t is None else next((l for l in self.session.laps if l.gps_start_s is not None
                                              and l.gps_start_s <= t <= l.gps_end_s), None)
            if (lap.lap_uid if lap else None) != self._focus_key:
                self._recolor()                     # only when the lap under the cursor changes
                return
        self._update_cars()

    def ghost_state(self, t):
        """(ghost pose, delta s, gap m) at cursor t, or None outside lap A."""
        pair = self.ghost_pair()
        if not pair or t is None or self.scene is None:
            return None
        lap_a, lap_b = pair
        if not (lap_a.start <= t <= lap_a.end):
            return None
        tau = t - lap_a.start
        pose = sc.pose_at(self.scene, lap_b.start + tau)
        dist = self.channels.get("Lap Dist")
        da = dist.at(t) if dist else None
        db = dist.at(lap_b.start + tau) if dist else None
        gap = None if da is None or db is None else db - da
        return pose, sc.delta_at(self.delta, tau), gap

    def _update_cars(self):
        t = self._cursor()
        pose = sc.pose_at(self.scene, t) if self.scene is not None else None
        cars = [(pose, "main", 1.0)] if pose is not None else []
        ghost = self.ghost_state(t)
        if ghost and ghost[0] is not None:
            cars.append((ghost[0], "ghost", 0.55))
        if self.gl is not None:
            self.gl.set_cars(cars)
        self._time.setText(tr("race_track_3d.time").format(t=f"{t:.2f}") if t is not None
                           else tr("race_track_3d.no_time"))
        if self._playing and t is not None and self.scene is not None and self.scene.timed_times:
            if t >= self.scene.timed_times[-1] - 1e-9:
                self.stop()

    def step(self, direction):
        if self.scene is None or self._timeline is None:
            return
        self.stop()
        t = sc.step_time(self.scene, self._cursor(), direction)
        if t is not None:
            self._timeline.model.set_cursor(t)

    def toggle_play(self):
        if self._playing:
            self.stop()
        else:
            self.play()

    def play(self):
        if self.scene is None or not self.scene.timed_times or self._timeline is None:
            return
        t = self._cursor()
        pair = self.ghost_pair()
        if t is None or t >= self.scene.timed_times[-1] - 1e-9:
            t = pair[0].start if pair else self.scene.timed_times[0]
            self._timeline.model.set_cursor(t)
        self._playing = True
        self._play_origin = (perf_counter(), t)
        self._timer.start()
        self._update_play_text()

    def stop(self):
        if self._playing:
            self._playing = False
            self._timer.stop()
            self._update_play_text()

    def _restart_clock(self, *_):
        if self._playing:
            self._play_origin = (perf_counter(), self._cursor())

    def _tick(self):
        """Real-time advance of the SHARED cursor (the measured clock); no clock of its own."""
        if not self._playing or self._play_origin is None or self._cursor() is None:
            self.stop()
            return
        wall0, t0 = self._play_origin
        t = t0 + (perf_counter() - wall0) * float(self._speed.currentData())
        end = self.scene.timed_times[-1]
        self._timeline.model.set_cursor(min(t, end))
        if t >= end:
            self.stop()

    def hideEvent(self, event):
        self.stop()                                      # no timer runs for a hidden viewer
        super().hideEvent(event)

    def closeEvent(self, event):
        self.stop()
        self._reader.cancel(silent=True)
        self._show_approximate()                          # frees the physical buffers (CPU and GPU)
        super().closeEvent(event)

    # -- TRACK-3D-INTEGRATION-01: physical circuit ---------------------------------------
    def _refresh_circuit_choice(self):
        """Offer the physical model only when a valid tile set is declared for this circuit."""
        self._tileset = find_tileset(self.identity[0]) if self.identity[0] else None
        if self._tileset is None and self._circuit.currentData() == "physical":
            self._circuit.setCurrentIndex(0)
        model = self._circuit.model()
        model.item(1).setEnabled(self._tileset is not None)
        self._refresh_physical_note()

    def _circuit_changed(self, *_):
        if self._circuit.currentData() != "physical":
            self._show_approximate()
            return
        if self._tileset is None:
            self._circuit.setCurrentIndex(0)
            return
        self._physical_request += 1
        request, tileset, bridge = self._physical_request, self._tileset, self._bridge
        self._physical_state = "loading"
        self._refresh_physical_note()

        frame, scene = self.frame, self.scene

        def work():
            try:
                model, error = load_model(tileset, cancelled=lambda: request != self._physical_request), ""
                model = (model, _alignment(tileset, frame, scene))
            except TileSetError as exc:
                model, error = None, str(exc)
            except MemoryError:
                model, error = None, "memory"
            bridge.physical.emit(request, model, error)

        threading.Thread(target=work, name="stintoryx-track-physical", daemon=True).start()

    def _on_physical(self, request, model, error):
        if request != self._physical_request or self._circuit.currentData() != "physical":
            return                                   # superseded or switched back: drop it
        if model is None:
            self._physical_state = "failed"
            self._physical_error = error
            self._circuit.blockSignals(True)
            self._circuit.setCurrentIndex(0)
            self._circuit.blockSignals(False)
        else:
            model, (self.alignment, self._alignment_reason) = model
            self._physical_state = "shown"
            self.physical_model = model
            self._set_car_cameras(self.alignment is not None)
            if self.gl is not None:
                self.gl.set_physical(model, None if self.alignment is None else
                                     (_physical_to_scene(self.alignment["transform"]), self.alignment["height"].at))
            self._redraw_data_layers()
        self._refresh_physical_note()

    def _height_at(self):
        return self.alignment["height"].at if self.alignment else None

    def _redraw_data_layers(self):
        """Lines and references are rebuilt on (or off) the physical surface after a switch."""
        self._recolor()
        if self.ref_path is not None and self.gl is not None and self.matches is not None:
            self._on_matched(self._match_generation, (self.matches, self.zones))

    def _set_car_cameras(self, enabled: bool):
        """Follow and broadcast need the car; without LMU alignment they are disabled, not faked."""
        items = self._camera.model()
        for mode in ("follow", "broadcast"):
            item = items.item(self._camera.findData(mode))
            item.setEnabled(enabled)
            item.setToolTip("" if enabled else tr("race_track_3d.physical_cameras"))
        if not enabled and self._camera.currentData() in ("follow", "broadcast"):
            self._camera.setCurrentIndex(self._camera.findData("top"))   # whole circuit, north up

    def _show_approximate(self):
        self._physical_request += 1                  # any load in flight is discarded
        self.physical_model = None
        was_aligned, self.alignment = self.alignment is not None, None
        self._set_car_cameras(True)
        if was_aligned:
            self._redraw_data_layers()
        if self.gl is not None:
            self.gl.clear_physical()
        if self._physical_state in ("loading", "shown"):
            self._physical_state = "none"
        if self._circuit.currentData() != "approx":
            self._circuit.blockSignals(True)
            self._circuit.setCurrentIndex(0)
            self._circuit.blockSignals(False)
        self._refresh_physical_note()

    def _refresh_physical_note(self):
        if not hasattr(self, "_physical_note"):
            return
        tileset = self._tileset
        if self._physical_state == "loading":
            text = tr("race_track_3d.physical_loading")
        elif self._physical_state == "shown" and tileset is not None and self.alignment is not None:
            cal = self.alignment["calibration"]
            text = tr("race_track_3d.physical_aligned").format(
                name=tileset.name, rms=f"{cal.rms_m:.1f}", p95=f"{cal.p95_m:.1f}",
                sf=" / ".join(f"{e:.1f}" for e in cal.sf_errors_m) or "—", scale=f"{cal.transform.scale:.4f}",
                own=f"{self.alignment['median']:.1f}", provenance=tileset.provenance,
                attribution=" · ".join(tileset.attribution))
        elif self._physical_state == "shown" and tileset is not None:
            text = tr("race_track_3d.physical_shown").format(
                name=tileset.name, version=tileset.model_version, tris=f"{tileset.triangles:,}",
                provenance=tileset.provenance, attribution=" · ".join(tileset.attribution))
            if self._alignment_reason:
                text += " " + tr("race_track_3d.physical_not_aligned").format(reason=self._alignment_reason)
            text += " " + tr("race_track_3d.physical_cameras")
        elif self._physical_state == "failed":
            text = tr("race_track_3d.physical_failed").format(reason=getattr(self, "_physical_error", ""))
        elif tileset is not None:
            text = tr("race_track_3d.physical_available").format(name=tileset.name)
        else:
            text = tr("race_track_3d.physical_none")
        self._physical_note.setText(text)

    # -- presentation ------------------------------------------------------------------
    def _camera_changed(self, *_):
        if self.gl is not None:
            self.gl.camera.set_mode(self._camera.currentData())
            self.gl.update()

    def _camera_from_mouse(self, mode):
        self._camera.blockSignals(True)
        self._camera.setCurrentIndex(self._camera.findData(mode))
        self._camera.blockSignals(False)

    def _gl_failed(self, reason):
        self._fallback_note.setText(tr("race_track_3d.fallback").format(reason=reason))
        self._stack.setCurrentWidget(self._fallback)
        self.minimap.hide()

    @property
    def using_gl(self):
        return self.gl is not None and self._stack.currentWidget() is self.gl

    def _refresh_texts(self):
        pair = self.ghost_pair()
        if pair:
            text = tr("race_track_3d.ghost_ready").format(a=pair[0].number, b=pair[1].number)
        else:
            reason = self.ghost_reason or "ghost_off"
            text = {
                "ghost_loading": tr("race_track_3d.ghost_loading"),
                "ghost_failed": tr("race_track_3d.ghost_failed"),
                "ghost_need_two": tr("race_track_3d.ghost_need_two"),
                "ghost_pick_two": tr("race_track_3d.ghost_pick_two"),
                "ghost_not_verified": tr("race_track_3d.ghost_not_verified"),
                "ghost_no_distance": tr("race_track_3d.ghost_no_distance"),
            }.get(reason, tr("race_track_3d.ghost_off"))
        self._ghost_note.setText(text)

    def hud_values(self, t):
        """Measured last-sample values for the HUD (None when absent)."""
        def value(name):
            channel = self.channels.get(name)
            return channel.at(t) if channel is not None and t is not None else None
        return {"speed": value("Ground Speed"), "gear": value("Gear"), "throttle": value("Throttle Pos"),
                "brake": value("Brake Pos")}

    def _paint_overlay(self, p, widget):
        p.setRenderHint(p.RenderHint.Antialiasing, True)
        font = QFont(p.font())
        font.setPointSizeF(9.5)
        p.setFont(font)
        if self.scene is None:
            p.setPen(QColor(200, 205, 215))
            p.drawText(widget.rect(), Qt.AlignmentFlag.AlignCenter, self._status.text())
            return
        t = self._cursor()
        hud = self.hud_values(t)
        ghost = self.ghost_state(t)
        lines = [tr("race_track_3d.time").format(t=f"{t:.2f}") if t is not None else tr("race_track_3d.no_time")]
        lines.append(tr("race_track_3d.hud_speed").format(v="—" if hud["speed"] is None else f"{hud['speed']:.0f}"))
        lines.append(tr("race_track_3d.hud_gear").format(v="—" if hud["gear"] is None else f"{hud['gear']:.0f}"))
        if ghost:
            _, delta, gap = ghost
            lines.append(tr("race_track_3d.hud_delta").format(v="—" if delta is None else f"{delta:+.3f}"))
            lines.append(tr("race_track_3d.hud_gap").format(v="—" if gap is None else f"{gap:+.1f}"))
        if self.matches:
            match = self.reference_at(t)
            if match is not None and match.status == "ok":
                side = tr("race_track_3d.side_left" if match.lateral_m > 0 else "race_track_3d.side_right")
                lines.append(tr("race_track_3d.hud_ref").format(v=f"{abs(match.lateral_m):.1f}", side=side))
            else:
                status = match.status if match is not None else ""
                reason = {"ambiguous": tr("race_track_3d.st_ambiguous"),
                          "far": tr("race_track_3d.st_far")}.get(status, tr("race_track_3d.st_no_match"))
                lines.append(tr("race_track_3d.hud_ref_unavailable").format(reason=reason))
        box = QRectF(12, 12, 250 if self.matches else 210, 22 + 17 * len(lines) + 34)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(8, 12, 18, 185))
        p.drawRoundedRect(box, 8, 8)
        p.setPen(QColor(230, 233, 240))
        for i, line in enumerate(lines):
            p.drawText(QPointF(box.left() + 12, box.top() + 22 + 17 * i), line)
        y = box.top() + 22 + 17 * len(lines) - 4
        for k, (label, rgb) in enumerate(((tr("race_track_3d.hud_throttle"), (0.20, 0.95, 0.45)),
                                         (tr("race_track_3d.hud_brake"), (1.00, 0.20, 0.25)))):
            value = hud["throttle" if k == 0 else "brake"]
            bar = QRectF(box.left() + 80, y + 4 + 15 * k, 112, 9)
            p.setPen(QColor(230, 233, 240))
            p.drawText(QPointF(box.left() + 12, bar.bottom()), label)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(60, 64, 72))
            p.drawRect(bar)
            if value is not None:
                p.setBrush(_rgb(rgb))
                p.drawRect(QRectF(bar.left(), bar.top(), bar.width() * min(max(value / 100.0, 0.0), 1.0), bar.height()))
        p.setPen(QColor(170, 178, 190))
        if self.physical_model is not None and self.alignment is None:
            # Physical model: no racing-line legend or approximate-surface note; the lap data stays
            # in the HUD only, because nothing from the LMU frame is placed on this geometry.
            note = tr("race_track_3d.overlay_physical")
        elif self.physical_model is not None:
            self._paint_car_markers(p, widget)
            self._paint_legend(p, widget)
            p.setPen(QColor(170, 178, 190))
            note = tr("race_track_3d.overlay_aligned").format(rms=f"{self.alignment['calibration'].rms_m:.1f}")
        else:
            self._paint_car_markers(p, widget)
            self._paint_legend(p, widget)
            p.setPen(QColor(170, 178, 190))
            note = tr("race_track_3d.overlay_note_ref" if self.scene.surface_centre == "reference"
                      else "race_track_3d.overlay_note").format(width=f"{self.scene.width_m:.1f}")
        p.drawText(QRectF(0, widget.height() - 24, widget.width() - 12, 20),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, note)
        p.drawText(QRectF(0, 10, widget.width() - 12, 20), Qt.AlignmentFlag.AlignRight,
                   self._camera.currentText())

    def _paint_car_markers(self, p, widget):
        """From afar a 5 m car is a few pixels: ring markers at the projected car positions."""
        gl = self.gl
        if gl is None or not gl.cars:
            return
        eye, target, _, _ = gl.camera.eye_target(self.scene, gl.current_pose())
        if (eye - target).length() < 120.0:
            return
        for pose, kind, _ in gl.cars:
            point = gl.project(pose.x, pose.y, 1.0) if pose is not None else None
            if point is None or not widget.rect().contains(point.toPoint()):
                continue
            colour = _rgb(MAIN_RGB if kind == "main" else GHOST_RGB)
            p.setPen(QPen(colour, 2.5))
            p.setBrush(QColor(colour.red(), colour.green(), colour.blue(), 70))
            p.drawEllipse(point, 9, 9)
            p.setPen(QColor(235, 238, 245))
            p.drawText(QPointF(point.x() + 12, point.y() - 8), "A" if kind == "main" else "B")

    def _paint_legend(self, p, widget):
        if not self.legend:
            return
        lo, hi, unit = self.legend
        mode = self._color.currentData()
        left, top, width = 14, widget.height() - 62, 190
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(8, 12, 18, 185))
        p.drawRoundedRect(QRectF(left - 4, top - 18, width + 8, 54), 6, 6)
        gradient = QLinearGradient(left, 0, left + width, 0)
        if mode == "speed":
            for u, c in sc.SPEED_STOPS:
                gradient.setColorAt(u, _rgb(c))
        elif mode == "delta":
            gradient.setColorAt(0.0, _rgb((0.15, 0.90, 0.45)))
            gradient.setColorAt(0.5, _rgb((0.92, 0.93, 0.95)))
            gradient.setColorAt(1.0, _rgb((1.00, 0.25, 0.25)))
        elif mode == "lateral":
            gradient.setColorAt(0.0, _rgb(sc.LATERAL_LEFT_RGB))
            gradient.setColorAt(0.5, _rgb((0.92, 0.93, 0.95)))
            gradient.setColorAt(1.0, _rgb(sc.LATERAL_RIGHT_RGB))
        else:
            gradient.setColorAt(0.0, _rgb((0.22, 0.24, 0.27)))
            gradient.setColorAt(1.0, _rgb((0.20, 0.95, 0.45) if mode == "throttle" else (1.00, 0.20, 0.25)))
        p.setBrush(gradient)
        p.drawRect(QRectF(left, top, width, 10))
        p.setPen(QPen(QColor(230, 233, 240)))
        suffix = {"delta": " " + tr("race_track_3d.legend_delta"),
                  "lateral": " " + tr("race_track_3d.legend_lateral")}.get(mode, "")
        p.drawText(QPointF(left, top - 5), self._color.currentText() + suffix)
        signed = mode in ("delta", "lateral")
        p.drawText(QPointF(left, top + 24), f"{lo:+.2f} {unit}" if signed else f"{lo:.1f} {unit}")
        p.drawText(QRectF(left, top + 12, width, 16), Qt.AlignmentFlag.AlignRight,
                   f"{hi:+.2f} {unit}" if signed else f"{hi:.1f} {unit}")
        p.setBrush(_rgb(sc.NO_DATA_RGB))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRect(QRectF(left + width - 64, top + 28, 9, 9))
        p.setPen(QColor(200, 205, 215))
        p.drawText(QPointF(left + width - 52, top + 37), tr("race_track_3d.legend_no_data"))
