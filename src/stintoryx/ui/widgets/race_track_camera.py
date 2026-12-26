"""RE-TRACK-3D-HOST-01: cameras of the 3D recorded-path viewer (math only, no OpenGL).

Modes: follow (chase cam behind the car), orbit (rotate/zoom around the path), top (overhead,
follows the car), broadcast (fixed trackside spots chosen by proximity with hysteresis, the lens
zooms with distance). Every view is a pure function of the camera state, the scene and the car
pose, so it is stable and testable; nothing animates on its own.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

from PySide6.QtGui import QMatrix4x4, QVector3D, QVector4D

MODES = ("follow", "orbit", "top", "broadcast")
UP_Z = QVector3D(0.0, 0.0, 1.0)


class TrackCamera:
    def __init__(self):
        self.mode = "follow"
        self.yaw = -60.0          # orbit, degrees around the vertical axis
        self.pitch = 38.0         # orbit, degrees above the ground (clamped)
        self.distance = 600.0     # orbit
        self.follow_distance = 13.0
        self.top_height = 260.0
        self.fov = 45.0
        self.center = (0.0, 0.0)
        self.extent = 1000.0
        self.pan = (0.0, 0.0)     # orbit target offset in the circuit plane (metres)
        self.ground = None        # REAL-TRACK-DRIVING-01: callable (x, y) -> surface height, or None
        self.broadcast_index: int | None = None

    # -- state -------------------------------------------------------------------
    def fit(self, scene) -> None:
        self.center, self.extent = scene.center, scene.extent
        self.distance = max(60.0, scene.extent * 0.85)
        self.top_height = 250.0        # follows the car: a few hundred metres of track in view
        self.pan = (0.0, 0.0)
        self.broadcast_index = None

    def fit_overview(self, bounds, aspect: float) -> None:
        """TRACK-3D-RECOVERY-01, physical model (no car): the whole footprint in view, north up.

        Top: the height at which both spans fit the field of view. Orbit: the footprint's
        bounding circle inside the narrower half-angle, seen from the south. 8 % margin.
        """
        (x0, y0, _), (x1, y1, _) = bounds
        self.center = ((x0 + x1) / 2, (y0 + y1) / 2)
        self.extent = max(x1 - x0, y1 - y0, 1.0)
        self.pan = (0.0, 0.0)
        self.broadcast_index = None
        half_v = math.radians(self.fov) / 2
        half_h = math.atan(math.tan(half_v) * max(aspect, 1e-3))
        self.top_height = 1.08 * max((y1 - y0) / 2 / math.tan(half_v), (x1 - x0) / 2 / math.tan(half_h))
        self.yaw, self.pitch = -90.0, 55.0
        # Orbit: the closest distance at which all 8 corners of the box stay inside 92 % of the view
        # (the bounding circle alone leaves the circuit small). Bisection, starting from a fit.
        footprint = SimpleNamespace(center=self.center, extent=self.extent, cameras=())
        corners = [QVector4D(x, y, z, 1.0) for x in (x0, x1) for y in (y0, y1) for z in (bounds[0][2], bounds[1][2])]
        mode, self.mode = self.mode, "orbit"

        def fits(d):
            self.distance = d
            view, proj, _ = self.matrices(footprint, None, aspect)
            for c in ((proj * view).map(p) for p in corners):
                if c.w() <= 0 or abs(c.x() / c.w()) > 0.92 or abs(c.y() / c.w()) > 0.92:
                    return False
            return True
        lo, hi = 10.0, 1.08 * (math.hypot(x1 - x0, y1 - y0) / 2) / math.sin(min(half_v, half_h))
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if fits(mid) else (mid, hi)
        self.distance, self.mode = hi, mode

    def pan_map_by(self, dx_px: float, dy_px: float, viewport_h: float) -> None:
        """Top map view (north up): the ground follows the mouse."""
        metres = 2.0 * self.top_height * math.tan(math.radians(self.fov) / 2) / max(viewport_h, 1.0)
        px, py = self.pan[0] - dx_px * metres, self.pan[1] + dy_px * metres
        limit = self.extent
        self.pan = (min(max(px, -limit), limit), min(max(py, -limit), limit))

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(mode)
        self.mode = mode
        self.broadcast_index = None

    def orbit_by(self, dx_px: float, dy_px: float) -> None:
        self.yaw = (self.yaw - dx_px * 0.35) % 360.0
        self.pitch = min(max(self.pitch + dy_px * 0.25, 5.0), 88.0)

    def pan_by(self, dx_px: float, dy_px: float, viewport_h: float) -> None:
        """Orbit: move target and eye together in the XY plane; the ground follows the mouse.

        Metres per pixel come from the view at the target (distance and field of view); the
        vertical drag is corrected for the pitch. The elevation never changes.
        """
        metres = 2.0 * self.distance * math.tan(math.radians(self.fov) / 2) / max(viewport_h, 1.0)
        yaw = math.radians(self.yaw)
        right = (-math.sin(yaw), math.cos(yaw))            # screen right, on the ground
        forward = (-math.cos(yaw), -math.sin(yaw))         # away from the camera, on the ground
        along = metres / max(math.sin(math.radians(self.pitch)), 0.2)
        px = self.pan[0] - right[0] * dx_px * metres + forward[0] * dy_px * along
        py = self.pan[1] - right[1] * dx_px * metres + forward[1] * dy_px * along
        limit = self.extent                                # never lose the circuit entirely
        self.pan = (min(max(px, -limit), limit), min(max(py, -limit), limit))

    def zoom_by(self, steps: float) -> None:
        """Positive steps move closer, in every mode."""
        factor = 0.88 ** steps
        if self.mode == "orbit":
            self.distance = min(max(self.distance * factor, 15.0), self.extent * 4.0)
        elif self.mode == "follow":
            self.follow_distance = min(max(self.follow_distance * factor, 6.0), 80.0)
        elif self.mode == "top":
            self.top_height = min(max(self.top_height * factor, 30.0), self.extent * 3.0)
        else:
            self.fov = min(max(self.fov * factor, 8.0), 70.0)

    # -- views -------------------------------------------------------------------
    def _pick_broadcast(self, scene, x, y):
        if not scene.cameras:
            return None
        dists = [math.hypot(cx - x, cy - y) for cx, cy, _ in scene.cameras]
        nearest = min(range(len(dists)), key=dists.__getitem__)
        current = self.broadcast_index
        # Hysteresis: keep the current shot until another spot is clearly closer.
        if current is None or current >= len(dists) or dists[nearest] * 1.35 < dists[current]:
            self.broadcast_index = nearest
        return scene.cameras[self.broadcast_index]

    def eye_target(self, scene, pose):
        """(eye, target, up, fov) for the current mode; the car pose may be None."""
        cx, cy = scene.center
        if pose is None and self.mode == "top":      # map view of the whole model: no car to follow
            tx, ty = cx + self.pan[0], cy + self.pan[1]
            return QVector3D(tx, ty, self.top_height), QVector3D(tx, ty, 0.0), QVector3D(0.0, 1.0, 0.0), self.fov
        mode = self.mode if pose is not None or self.mode == "orbit" else "orbit"
        gz = self.ground(pose.x, pose.y) if self.ground is not None and pose is not None else 0.0
        if mode == "follow":
            hx, hy = math.cos(pose.heading), math.sin(pose.heading)
            d = self.follow_distance
            eye = QVector3D(pose.x - hx * d, pose.y - hy * d, gz + 1.6 + d * 0.30)
            target = QVector3D(pose.x + hx * 8.0, pose.y + hy * 8.0, gz + 1.0)
            return eye, target, UP_Z, 55.0
        if mode == "top":
            eye = QVector3D(pose.x, pose.y, gz + self.top_height)
            return eye, QVector3D(pose.x, pose.y, gz), QVector3D(0.0, 1.0, 0.0), 45.0
        if mode == "broadcast":
            spot = self._pick_broadcast(scene, pose.x, pose.y)
            if spot is not None:
                sz = self.ground(spot[0], spot[1]) if self.ground is not None else 0.0
                eye = QVector3D(spot[0], spot[1], spot[2] + sz)
                target = QVector3D(pose.x, pose.y, gz + 0.6)
                dist = (eye - target).length()
                lens = math.degrees(2 * math.atan(16.0 / max(dist, 1.0))) * (self.fov / 45.0)
                return eye, target, UP_Z, min(max(lens, 8.0), 60.0)
            mode = "orbit"
        yaw, pitch = math.radians(self.yaw), math.radians(self.pitch)
        tx, ty = cx + self.pan[0], cy + self.pan[1]
        target = QVector3D(tx, ty, self.ground(tx, ty) if self.ground is not None else 0.0)
        offset = QVector3D(math.cos(pitch) * math.cos(yaw), math.cos(pitch) * math.sin(yaw), math.sin(pitch))
        return target + offset * self.distance, target, UP_Z, self.fov

    def matrices(self, scene, pose, aspect: float):
        eye, target, up, fov = self.eye_target(scene, pose)
        view = QMatrix4x4()
        view.lookAt(eye, target, up)
        proj = QMatrix4x4()
        # Overviews kilometres away need a farther near plane, or close layers z-fight.
        near = 0.3 if self.mode in ("follow", "broadcast") else max(1.0, (eye - target).length() * 0.002)
        proj.perspective(fov, max(aspect, 1e-3), near, max(scene.extent * 6.0, 4000.0))
        return view, proj, eye
