"""The overlay window: frameless, always on top, never focused and transparent to clicks unless it is being edited.

One uniform opacity through SetLayeredWindowAttributes (no per-pixel layered bitmap) and a plain Qt timer.
"""
from __future__ import annotations

import os
import time
from collections import deque

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPainter
from PySide6.QtWidgets import QMenu, QWidget

from stintoryx.overlay.config import (MAX_HEIGHT, MAX_WIDTH, MIN_HEIGHT, MIN_WIDTH, OverlayConfig,
                                      clamp_geometry_to_screens)
from stintoryx.overlay.refresh import RefreshGate
from stintoryx.overlay.samples import InputSampler
from stintoryx.ui.overlay import win32 as w32
from stintoryx.ui.overlay.renderer import EDIT_HEADER_H, OverlaySceneRenderer
from stintoryx.ui.studio.texts import ui

LMU_PROCESSES = ("le mans ultimate.exe", "lmu.exe")
LIGHT_FPS, LIGHT_STEADY, STANDARD_STEADY = 30, 15.0, 20.0


class InputOverlayWindow(QWidget):
    geometry_committed = Signal(int, int, int, int)
    edit_mode_changed = Signal(bool)
    visibility_changed = Signal(bool)
    open_panel_requested = Signal()

    def __init__(self, config: OverlayConfig, sampler: InputSampler) -> None:
        super().__init__()
        self.config = config.normalized()
        self.sampler = sampler
        self._edit_mode = False
        self._shown = False
        self._prev_foreground_hwnd = 0
        self._topmost_at = 0.0
        self._renderer = OverlaySceneRenderer()
        self._gate = RefreshGate()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._on_tick)
        self._sync_rate()

        self.setWindowTitle("Stintoryx Input Overlay")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self.setMaximumSize(MAX_WIDTH, MAX_HEIGHT)

        self._drag_mode: str | None = None
        self._drag_start_global = QPoint()
        self._drag_start_geom = self.geometry()
        self._lock_hovered = False
        self._frames: deque[tuple[float, float]] = deque(maxlen=120)     # (start, seconds painting)
        self.recover_position(persist=False)

    @property
    def edit_mode(self) -> bool:
        return self._edit_mode

    @property
    def shown(self) -> bool:
        return self._shown

    def _sync_rate(self) -> None:
        light = self.config.performance_profile == "light"
        fps = min(self.config.render_fps, LIGHT_FPS) if light else self.config.render_fps
        self._gate.configure(enabled=self.config.adaptive_refresh, active_hz=float(fps),
                             steady_hz=LIGHT_STEADY if light else STANDARD_STEADY)
        self._timer.setInterval(1000 // fps)

    def apply_config(self, config: OverlayConfig) -> None:
        """Take new preferences; position and size are applied through recover_position."""
        self.config = config.normalized()
        self._sync_rate()
        if self.testAttribute(Qt.WA_WState_Created):
            w32.set_layered_alpha(int(self.winId()), self.config.window_opacity)
        self.update()

    def set_edit_mode(self, enabled: bool) -> None:
        if enabled == self._edit_mode:
            return
        if enabled:
            foreground = w32.get_foreground_hwnd()
            self._prev_foreground_hwnd = foreground if w32.get_hwnd_pid(foreground) != os.getpid() else 0
        self._edit_mode = enabled
        self._drag_mode = None
        self._lock_hovered = False
        self.setCursor(Qt.ArrowCursor)
        self._apply_win32_styles()
        self.update()
        # Give the focus back only if editing took it: the driver may already be in another window
        if not enabled and w32.get_hwnd_pid(w32.get_foreground_hwnd()) == os.getpid():
            if not w32.restore_foreground_hwnd(self._prev_foreground_hwnd):
                w32.restore_foreground_hwnd(w32.find_window_by_process_names(LMU_PROCESSES))
        self.edit_mode_changed.emit(enabled)

    def _apply_win32_styles(self) -> None:
        hwnd = int(self.winId())
        w32.apply_overlay_styles(hwnd, click_through=not self._edit_mode)
        w32.set_layered_alpha(hwnd, self.config.window_opacity)
        w32.set_dwm_rounded_corners(hwnd)

    def show_overlay(self) -> None:
        if self._shown:
            return
        self._shown = True
        self._apply_win32_styles()               # before showing: it must never take the focus from the game
        self.show()
        self._apply_win32_styles()               # Qt sets its own styles when it shows the window
        w32.show_without_activating(int(self.winId()))
        self.sampler.start()
        self._timer.start()
        self.visibility_changed.emit(True)

    def hide_overlay(self) -> None:
        """Hidden costs nothing: no timer, no capture and LMU's memory released."""
        if not self._shown:
            return
        self._shown = False
        self.set_edit_mode(False)
        self._timer.stop()
        self.sampler.stop()
        self.hide()
        self.visibility_changed.emit(False)

    def set_overlay_visible(self, visible: bool) -> None:
        self.show_overlay() if visible else self.hide_overlay()

    def shut_down(self) -> None:
        self.hide_overlay()
        self.close()

    def recover_position(self, *, force_default: bool = False, persist: bool = True) -> None:
        """Put the window where the preferences say, or on the main screen if no monitor shows that place."""
        screens = QGuiApplication.screens()
        if not screens:
            return
        x, y = (None, None) if force_default else (self.config.x, self.config.y)
        geometry = clamp_geometry_to_screens(
            (x, y, self.config.width, self.config.height), [s.geometry().getRect() for s in screens],
            (QGuiApplication.primaryScreen() or screens[0]).geometry().getRect())
        self.setGeometry(*geometry)
        self.update()
        if persist:                              # a monitor that is only unplugged keeps its place in the preferences
            self._store_geometry()

    def _store_geometry(self) -> None:
        geometry = self.geometry().getRect()
        self.config.x, self.config.y, self.config.width, self.config.height = geometry
        self.geometry_committed.emit(*geometry)

    def diagnostics(self) -> dict:
        frames = list(self._frames)
        paint = sorted(cost for _, cost in frames)
        span = frames[-1][0] - frames[0][0] if len(frames) > 1 else 0.0
        return {"fps": round((len(frames) - 1) / span, 1) if span else 0.0,
                "paint_ms": round(paint[len(paint) // 2] * 1000, 2) if paint else 0.0,
                "paint_p95_ms": round(paint[int(len(paint) * 0.95)] * 1000, 2) if paint else 0.0,
                "source_hz": round(self.sampler.source_hz(), 1), "refresh": self._gate.regime}

    # ------------------------------------------------------------------ Win32 native events
    def nativeEvent(self, event_type, message):
        if w32.is_windows() and not self._edit_mode:
            msg_id = w32.read_msg_id(message)
            if msg_id == w32.WM_MOUSEACTIVATE:
                return True, w32.MA_NOACTIVATE
            if msg_id == w32.WM_NCHITTEST:
                return True, w32.HTTRANSPARENT
        return super().nativeEvent(event_type, message)

    # ------------------------------------------------------------------ tick & paint
    def _on_tick(self) -> None:
        now = time.perf_counter()
        if now - self._topmost_at >= 2.0:
            self._topmost_at = now
            w32.ensure_topmost_if_needed(int(self.winId()))
        if self._gate.should_render(now, self.sampler.status, edit_mode=self._edit_mode,
                                    scrolling=self._renderer.scrolling):
            self.update()

    def paintEvent(self, _event) -> None:
        start = time.perf_counter()
        painter = QPainter(self)
        try:
            self._renderer.render(painter, self.width(), self.height(), self.devicePixelRatioF(), self.config,
                                  self.sampler.status, self.sampler.history, start,
                                  edit_mode=self._edit_mode, lock_hovered=self._lock_hovered)
        finally:
            painter.end()
        self._frames.append((start, time.perf_counter() - start))

    # ------------------------------------------------------------------ edit mode interaction
    def _hit_test_edge(self, pos: QPoint) -> str | None:
        return self._renderer.hit_test_edge(pos.x(), pos.y(), self.width(), self.height(), self._edit_mode)

    def _cursor_for_edge(self, edge: str | None):
        mapping = {
            "tl": Qt.SizeFDiagCursor,
            "br": Qt.SizeFDiagCursor,
            "tr": Qt.SizeBDiagCursor,
            "bl": Qt.SizeBDiagCursor,
            "l": Qt.SizeHorCursor,
            "r": Qt.SizeHorCursor,
            "t": Qt.SizeVerCursor,
            "b": Qt.SizeVerCursor,
            "move": Qt.SizeAllCursor,
            "lock": Qt.PointingHandCursor,
        }
        return mapping.get(edge or "", Qt.ArrowCursor)

    def mousePressEvent(self, event) -> None:
        if not self._edit_mode:
            return
        if event.button() == Qt.LeftButton:
            hit = self._hit_test_edge(event.position().toPoint())
            if hit == "lock":
                self.set_edit_mode(False)
                event.accept()
                return
            self._drag_mode = hit
            self._drag_start_global = event.globalPosition().toPoint()
            self._drag_start_geom = self.geometry()
            event.accept()
        elif event.button() == Qt.RightButton:
            self._show_edit_menu(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if not self._edit_mode:
            return
        if self._drag_mode is None:
            hit = self._hit_test_edge(event.position().toPoint())
            hovered = hit == "lock"
            if hovered != self._lock_hovered:
                self._lock_hovered = hovered
                self.update()
            self.setCursor(self._cursor_for_edge(hit))
            return
        delta = event.globalPosition().toPoint() - self._drag_start_global
        g = self._drag_start_geom
        x, y, w, h = g.x(), g.y(), g.width(), g.height()
        if self._drag_mode == "move":
            self.move(x + delta.x(), y + delta.y())
        else:
            nx, ny, nw, nh = x, y, w, h
            if "r" in self._drag_mode:
                nw = max(MIN_WIDTH, min(MAX_WIDTH, w + delta.x()))
            if "b" in self._drag_mode:
                nh = max(MIN_HEIGHT, min(MAX_HEIGHT, h + delta.y()))
            if "l" in self._drag_mode:
                nw = max(MIN_WIDTH, min(MAX_WIDTH, w - delta.x()))
                nx = x + (w - nw)
            if "t" in self._drag_mode:
                nh = max(MIN_HEIGHT, min(MAX_HEIGHT, h - delta.y()))
                ny = y + (h - nh)
            self.setGeometry(nx, ny, nw, nh)
        event.accept()

    def leaveEvent(self, _event) -> None:
        if self._lock_hovered:
            self._lock_hovered = False
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if not self._edit_mode or self._drag_mode is None:
            return
        self._drag_mode = None
        self._store_geometry()
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        if self._edit_mode and event.button() == Qt.LeftButton and event.position().y() <= EDIT_HEADER_H + 6:
            self.set_edit_mode(False)
            event.accept()

    def _show_edit_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction(ui("Bloquear para conducir"), lambda: self.set_edit_mode(False))
        menu.addAction(ui("Abrir ajustes en Stintoryx"), self.open_panel_requested.emit)
        menu.addAction(ui("Llevar a la pantalla principal"), lambda: self.recover_position(force_default=True))
        menu.addSeparator()
        menu.addAction(ui("Ocultar el overlay"), self.hide_overlay)
        menu.exec(global_pos)
