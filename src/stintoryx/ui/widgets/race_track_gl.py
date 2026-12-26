"""RE-TRACK-3D-HOST-01: OpenGL view of the recorded path (QOpenGLWidget, OpenGL 3.3 core).

Geometry comes from stintoryx.tracks.race_track_scene and is uploaded to the GPU once per scene (and the
racing line once per colour mode); a frame only updates uniforms and draws. There is no timer
here: the widget repaints on demand (cursor, camera, resize). GL resources are released when
the context is destroyed. If no usable context or shader exists, ``failed`` is emitted and the
panel falls back to the 2D QPainter view.
"""
from __future__ import annotations

import math
from array import array
from time import perf_counter

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QMatrix4x4, QPainter, QSurfaceFormat, QVector3D, QVector4D
from PySide6.QtOpenGL import (QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram,
                              QOpenGLVertexArrayObject)
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from stintoryx.tracks.race_track_scene import VERTEX_FLOATS, vehicle_mesh, vehicle_shadow
from stintoryx.ui.widgets.race_track_camera import TrackCamera

GL_FLOAT = 0x1406
GL_TRIANGLES, GL_LINES = 0x0004, 0x0001
GL_COLOR_BUFFER_BIT, GL_DEPTH_BUFFER_BIT = 0x4000, 0x0100
GL_DEPTH_TEST, GL_BLEND, GL_CULL_FACE, GL_MULTISAMPLE = 0x0B71, 0x0BE2, 0x0B44, 0x809D
GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_LEQUAL = 0x0302, 0x0303, 0x0203
STRIDE = VERTEX_FLOATS * 4
SKY = (0.035, 0.045, 0.06)
MAIN_PAINT, GHOST_PAINT = (0.98, 0.76, 0.06), (0.30, 0.78, 1.00)   # analysed car, ghost car

VERTEX_SHADER = """
#version 330 core
layout(location = 0) in vec3 a_pos;
layout(location = 1) in vec3 a_nrm;
layout(location = 2) in vec4 a_col;
uniform mat4 u_mvp;
uniform mat4 u_model;
uniform float u_alpha;
out vec3 v_nrm;
out vec4 v_col;
out vec3 v_world;
void main() {
    vec4 world = u_model * vec4(a_pos, 1.0);
    v_world = world.xyz;
    v_nrm = mat3(u_model) * a_nrm;
    v_col = vec4(a_col.rgb, a_col.a * u_alpha);
    gl_Position = u_mvp * vec4(a_pos, 1.0);
}
"""
FRAGMENT_SHADER = """
#version 330 core
in vec3 v_nrm;
in vec4 v_col;
in vec3 v_world;
uniform vec3 u_light;
uniform vec3 u_eye;
uniform vec3 u_fog;
uniform float u_fog_near;
uniform float u_fog_far;
uniform float u_material;   // 0 flat colour, 1 asphalt grain (decorative shading only), 2 car paint
out vec4 frag;
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
               mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y);
}
void main() {
    vec3 n = normalize(v_nrm);
    vec3 l = normalize(u_light);
    float lambert = max(dot(n, l), 0.0);
    float hemi = 0.5 + 0.5 * n.z;                     // sky light from above, darker from below
    vec3 base = v_col.rgb;
    if (u_material > 0.5 && u_material < 1.5) {       // asphalt: fine grain and broad patches
        float grain = noise(v_world.xy * 1.9) * 0.55 + noise(v_world.xy * 0.09) * 0.45;
        base *= 0.86 + 0.24 * grain;
    }
    vec3 colour = base * (0.30 + 0.24 * hemi + 0.58 * lambert);
    if (u_material > 1.5) {                           // paint: highlight and a soft rim
        vec3 v = normalize(u_eye - v_world);
        vec3 h = normalize(l + v);
        colour += vec3(0.45) * pow(max(dot(n, h), 0.0), 40.0);
        colour += base * 0.25 * pow(1.0 - max(dot(n, v), 0.0), 3.0);
    }
    float fog = clamp((length(v_world - u_eye) - u_fog_near) / max(u_fog_far - u_fog_near, 1.0), 0.0, 1.0);
    frag = vec4(mix(colour, u_fog, fog * 0.85), v_col.a);
}
"""


class _Mesh:
    def __init__(self, mode):
        self.mode = mode
        self.vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self.vao = QOpenGLVertexArrayObject()
        self.count = 0

    def upload(self, program, data: array):
        if not self.vao.isCreated():
            self.vao.create()
        self.vao.bind()
        if not self.vbo.isCreated():
            self.vbo.create()
        self.vbo.bind()
        self.vbo.setUsagePattern(QOpenGLBuffer.UsagePattern.StaticDraw)
        raw = data.tobytes()
        self.vbo.allocate(raw, len(raw))
        for location, offset, size in ((0, 0, 3), (1, 12, 3), (2, 24, 4)):
            program.enableAttributeArray(location)
            program.setAttributeBuffer(location, GL_FLOAT, offset, size, STRIDE)
        self.vao.release()
        self.vbo.release()
        self.count = len(data) // VERTEX_FLOATS

    def draw(self, f):
        if self.count:
            self.vao.bind()
            f.glDrawArrays(self.mode, 0, self.count)
            self.vao.release()

    def destroy(self):
        if self.vbo.isCreated():
            self.vbo.destroy()
        if self.vao.isCreated():
            self.vao.destroy()
        self.count = 0


def surface_format():
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    fmt.setSamples(4)
    return fmt


class TrackGLWidget(QOpenGLWidget):
    failed = Signal(str)            # reason code: no_context | shader
    camera_changed = Signal(str)    # mode, when a mouse gesture changed it

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFormat(surface_format())
        self.setMinimumSize(320, 220)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.camera = TrackCamera()
        self.scene = None
        self.cars = []              # [(Pose, 'main' | 'ghost', alpha)]
        self.overlay = None         # callable(painter, widget) drawing the HUD and legend
        self.gl_error = None
        self.frame_ms = None        # last paint duration (diagnostics)
        self._program = None
        self._meshes = {}
        self._pending_static = False
        self._pending_line = None
        self._pending_reference = None
        self.show_reference = True
        self.vehicle = "generic"
        self._asset = None               # (vertices, category) of a manually chosen test model
        self._pending_vehicle = None
        self._drag = None
        # TRACK-3D-INTEGRATION-01: physical circuit (own frame, never aligned with LMU positions).
        self.physical = None             # PhysicalModel being shown instead of the approximate scene
        self._pending_physical = None    # vertices waiting for upload (released after it)
        self._drop_physical = False
        self._approx_view = None         # orbit angles to restore when leaving the physical model
        self.alignment = None            # (physical->scene matrix, height_at) once calibrated

    # -- data --------------------------------------------------------------------
    def set_scene(self, scene, keep_camera=False):
        self.scene = scene
        if not keep_camera:
            self.camera.fit(scene)
        self._pending_static = True
        self.update()

    def set_reference(self, near: array | None, far: array | None = None, markers: array | None = None):
        """V2.1: reference path layer (None clears it). Uploaded once per reference."""
        empty = array("f")
        self._pending_reference = (near or empty, far if far is not None else (near or empty), markers or empty)
        self.update()

    def set_vehicle(self, category, vertices=None, asset_category=None):
        """V2.2: illustrative category silhouette (hypercar, lmp2, lmgt3) or 'generic'; once per change.

        REAL-TRACK-DRIVING-01: 'asset:<id>' with its converted `vertices` draws a test model for the
        main car; the ghost keeps the illustrative silhouette of `asset_category` (always tellable apart).
        """
        if category != self.vehicle:
            self.vehicle = category
            self._asset = (vertices, asset_category) if category.startswith("asset:") else None
            self._pending_vehicle = category
            self.update()

    def set_reference_visible(self, visible: bool):
        self.show_reference = bool(visible)        # hide/show without touching any buffer
        self.update()

    def set_line(self, near: array, far: array | None = None):
        """Racing line for close cameras and (optionally) a wider one for overview cameras."""
        self._pending_line = (near, far if far is not None else near)
        self.update()

    def set_physical(self, model, alignment=None):
        """Show the physical circuit instead of the approximate one.

        Without `alignment` the model is shown in its own frame and nothing from the LMU frame is
        drawn on it. With `alignment` = (physical->scene QMatrix4x4, height_at(x, y)) from an
        accepted calibration, the model is placed in the scene frame and the car, lines and
        references are drawn on its surface (positions ESTIMATED by that calibration).
        """
        self.physical = model
        self.alignment = alignment
        self._pending_physical = model.vertices
        if alignment is not None:
            self.camera.ground = alignment[1]
            if self.scene is not None:
                self.camera.fit(self.scene)
        else:
            if self._approx_view is None:
                self._approx_view = (self.camera.yaw, self.camera.pitch)
            self.camera.fit_overview(model.bounds, self.width() / max(self.height(), 1))
        self.update()

    def clear_physical(self):
        """Back to the approximate viewer; the GPU buffer is freed on the next paint."""
        if self.physical is None:
            return
        self.physical = None
        self.alignment = None
        self.camera.ground = None
        self._pending_physical = None
        self._drop_physical = True
        if self._approx_view is not None:
            self.camera.yaw, self.camera.pitch = self._approx_view
            self._approx_view = None
        if self.scene is not None:
            self.camera.fit(self.scene)
        self.update()

    def set_cars(self, cars):
        self.cars = list(cars)
        self.update()

    def _unaligned(self):
        return self.physical is not None and self.alignment is None

    def current_pose(self):
        if self._unaligned():              # positions are in the LMU frame: not on this geometry
            return None
        return self.cars[0][0] if self.cars else None

    def _view_scene(self):
        return self.physical if self._unaligned() else self.scene

    # -- GL lifecycle --------------------------------------------------------------
    def initializeGL(self):
        context = self.context()
        if context is None or not context.isValid():
            self._fail("no_context")
            return
        program = QOpenGLShaderProgram(self)
        ok = (program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX_SHADER)
              and program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, FRAGMENT_SHADER)
              and program.link())
        if not ok:
            self._fail("shader")
            return
        self._program = program
        self._loc = {name: program.uniformLocation(name) for name in
                     ("u_mvp", "u_model", "u_alpha", "u_light", "u_eye", "u_fog", "u_fog_near", "u_fog_far",
                      "u_material")}
        for name, mode in (("ground", GL_TRIANGLES), ("grid", GL_LINES), ("surface", GL_TRIANGLES),
                           ("edges", GL_TRIANGLES), ("markers", GL_TRIANGLES), ("line", GL_TRIANGLES),
                           ("line_far", GL_TRIANGLES), ("reference", GL_TRIANGLES),
                           ("reference_far", GL_TRIANGLES), ("ref_markers", GL_TRIANGLES),
                           ("car_main", GL_TRIANGLES), ("car_ghost", GL_TRIANGLES), ("car_shadow", GL_TRIANGLES),
                           ("physical", GL_TRIANGLES)):
            self._meshes[name] = _Mesh(mode)
        self._pending_vehicle = self.vehicle            # V2.2: category silhouette uploaded on first paint
        context.aboutToBeDestroyed.connect(self._cleanup)
        context.aboutToBeDestroyed.connect(self._cleanup)
        if self.scene is not None:
            self._pending_static = True
        if self.physical is not None:
            self._pending_physical = self.physical.vertices

    def _fail(self, reason):
        self.gl_error = reason
        self.failed.emit(reason)

    def _cleanup(self):
        """Release every GPU object while the context is still current."""
        if self._program is None:
            return
        self.makeCurrent()
        for mesh in self._meshes.values():
            mesh.destroy()
        self._meshes.clear()
        self._program = None
        self.doneCurrent()

    def _upload_pending(self):
        program = self._program
        if self._pending_static and self.scene is not None:
            for name in ("ground", "grid", "surface", "edges", "markers"):
                self._meshes[name].upload(program, getattr(self.scene, name))
            self._pending_static = False
        if self._pending_line is not None:
            self._meshes["line"].upload(program, self._pending_line[0])
            self._meshes["line_far"].upload(program, self._pending_line[1])
            self._pending_line = None
        if self._pending_reference is not None:
            for name, data in zip(("reference", "reference_far", "ref_markers"), self._pending_reference):
                self._meshes[name].upload(program, data)
            self._pending_reference = None
        if self._pending_vehicle is not None:
            category = self._pending_vehicle
            if self._asset is not None:
                vertices, category = self._asset
                self._meshes["car_main"].upload(program, vertices)
            else:
                self._meshes["car_main"].upload(program, vehicle_mesh(category, MAIN_PAINT))
            self._meshes["car_ghost"].upload(program, vehicle_mesh(category, GHOST_PAINT))
            self._meshes["car_shadow"].upload(program, vehicle_shadow(category))
            self._pending_vehicle = None
        if self._drop_physical:
            self._meshes["physical"].destroy()
            self._drop_physical = False
        if self._pending_physical is not None:
            self._meshes["physical"].upload(program, self._pending_physical)
            self._pending_physical = None

    # -- drawing -------------------------------------------------------------------
    def paintGL(self):
        start = perf_counter()
        painter = QPainter(self)
        if self._program is not None and self._view_scene() is not None:
            painter.beginNativePainting()
            try:
                self._draw_gl()
            finally:
                painter.endNativePainting()
        else:
            painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if self.overlay is not None:
            self.overlay(painter, self)
        painter.end()
        self.frame_ms = (perf_counter() - start) * 1000.0

    def _draw_gl(self):
        f = self.context().functions()
        ratio = self.devicePixelRatioF()
        f.glViewport(0, 0, int(self.width() * ratio), int(self.height() * ratio))
        f.glClearColor(*SKY, 1.0)
        f.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        f.glEnable(GL_DEPTH_TEST)
        f.glDepthFunc(GL_LEQUAL)
        f.glEnable(GL_MULTISAMPLE)
        f.glDisable(GL_CULL_FACE)
        f.glEnable(GL_BLEND)
        f.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        program = self._program
        program.bind()
        self._upload_pending()
        scene = self._view_scene()
        view, proj, eye = self.camera.matrices(scene, self.current_pose(),
                                               self.width() / max(self.height(), 1))
        extent = scene.extent
        loc = self._loc
        program.setUniformValue(loc["u_light"], QVector3D(0.35, -0.45, 0.82))
        program.setUniformValue(loc["u_eye"], eye)
        program.setUniformValue(loc["u_fog"], QVector3D(*SKY))
        program.setUniformValue1f(loc["u_fog_near"], float(max(150.0, extent * 0.6)))
        program.setUniformValue1f(loc["u_fog_far"], float(max(900.0, extent * 3.0)))
        program.setUniformValue(loc["u_model"], QMatrix4x4())
        program.setUniformValue(loc["u_mvp"], proj * view)
        program.setUniformValue1f(loc["u_alpha"], 1.0)
        eye_to_target = (eye - self.camera.eye_target(scene, self.current_pose())[1]).length()
        far = eye_to_target > 600.0                               # wide ribbons only for overviews
        layers = ["ground", "grid", "surface", "edges", "line_far" if far else "line", "markers"]
        if self.show_reference:
            layers += ["reference_far" if far else "reference", "ref_markers"]
        if self._unaligned():
            layers = ["physical"]          # nothing from the LMU frame is drawn on the physical model
        elif self.physical is not None:    # aligned: the physical surface replaces the approximate one
            layers = [n for n in layers if n not in ("ground", "grid", "surface", "edges", "markers")]
            program.setUniformValue1f(loc["u_material"], 0.0)
            program.setUniformValue(loc["u_model"], self.alignment[0])
            program.setUniformValue(loc["u_mvp"], proj * view * self.alignment[0])
            self._meshes["physical"].draw(f)
            program.setUniformValue(loc["u_model"], QMatrix4x4())
            program.setUniformValue(loc["u_mvp"], proj * view)
        material = loc["u_material"]
        for name in layers:
            program.setUniformValue1f(material, 1.0 if name == "surface" else 0.0)
            self._meshes[name].draw(f)
        cars = [(pose, kind, alpha) for pose, kind, alpha in self.cars
                if pose is not None and not self._unaligned()]
        height = self.alignment[1] if self.alignment is not None and self.physical is not None else None
        models = []
        for pose, kind, alpha in cars:
            model = QMatrix4x4()
            model.translate(pose.x, pose.y, height(pose.x, pose.y) if height is not None else 0.0)
            model.rotate(math.degrees(pose.heading), 0.0, 0.0, 1.0)
            models.append((model, kind, alpha))
        # Contact shadows first (decoration of the car model), never writing depth.
        program.setUniformValue1f(material, 0.0)
        f.glDepthMask(False)
        for model, kind, alpha in models:
            program.setUniformValue(loc["u_model"], model)
            program.setUniformValue(loc["u_mvp"], proj * view * model)
            program.setUniformValue1f(loc["u_alpha"], 1.0 if kind == "main" else 0.6)
            self._meshes["car_shadow"].draw(f)
        f.glDepthMask(True)
        program.setUniformValue1f(material, 2.0)
        # Opaque car first. The ghost: a depth-only pass, then colour where it is the front-most
        # surface, so its own inner parts never show through (no transparency "x-ray" clutter).
        for model, kind, alpha in sorted(models, key=lambda m: m[2] < 1.0):
            program.setUniformValue(loc["u_model"], model)
            program.setUniformValue(loc["u_mvp"], proj * view * model)
            program.setUniformValue1f(loc["u_alpha"], float(alpha))
            mesh = self._meshes["car_main" if kind == "main" else "car_ghost"]
            if alpha < 1.0:
                f.glColorMask(False, False, False, False)
                mesh.draw(f)
                f.glColorMask(True, True, True, True)
                f.glDepthMask(False)
            mesh.draw(f)
            f.glDepthMask(True)
        program.setUniformValue1f(material, 0.0)
        program.release()
        f.glDisable(GL_DEPTH_TEST)
        f.glDisable(GL_BLEND)

    def project(self, x, y, z=0.0):
        """Screen point of a world position (for HUD labels), None if behind the camera."""
        if self.scene is None or self._unaligned():   # LMU positions: not on an unaligned physical model
            return None
        if self.alignment is not None and self.physical is not None:
            z += self.alignment[1](x, y)
        view, proj, _ = self.camera.matrices(self.scene, self.current_pose(), self.width() / max(self.height(), 1))
        clip = (proj * view).map(QVector4D(x, y, z, 1.0))
        if clip.w() <= 1e-6:
            return None
        nx, ny = clip.x() / clip.w(), clip.y() / clip.w()
        return QPointF((nx + 1) / 2 * self.width(), (1 - ny) / 2 * self.height())

    # -- interaction ---------------------------------------------------------------
    def mousePressEvent(self, event):
        # Left drag: orbit rotation; right drag: pan in the circuit plane (both use the orbit camera).
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self._drag = (event.button(), event.position())

    def mouseMoveEvent(self, event):
        if self._drag is None or self._view_scene() is None:
            return
        button, last = self._drag
        delta = event.position() - last
        self._drag = (button, event.position())
        if self.camera.mode == "top" and self._unaligned():
            self.camera.pan_map_by(delta.x(), delta.y(), self.height())   # map view: drag pans
            self.update()
            return
        if self.camera.mode != "orbit":
            self.camera.set_mode("orbit")
            self.camera_changed.emit("orbit")
        if button == Qt.MouseButton.RightButton:
            self.camera.pan_by(delta.x(), delta.y(), self.height())
        else:
            self.camera.orbit_by(delta.x(), delta.y())
        self.update()

    def mouseReleaseEvent(self, event):
        self._drag = None

    def wheelEvent(self, event):
        if self._view_scene() is None:
            return
        self.camera.zoom_by(event.angleDelta().y() / 120.0)
        self.update()
        event.accept()
