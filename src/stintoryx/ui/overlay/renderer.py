"""Scene renderer of the input overlay: one layout and one meaning of the inputs, three finishes (styles.py).

Everything that does not move (bevels, grid, labels, the drawn wheel) is baked into cached pixmaps, so a frame only
draws the bars, the two lines and the rotated wheel.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
                           QRadialGradient)

from stintoryx.overlay.config import OverlayConfig
from stintoryx.overlay.history import InputHistory
from stintoryx.overlay.samples import InputOrigin, InputSample, SamplerStatus, SourceState
from stintoryx.ui.overlay.styles import ERROR, VISUAL_STYLES, WARNING
from stintoryx.ui.overlay.trace import Trace
from stintoryx.ui.studio.texts import ui

STATE_LABELS = {
    SourceState.WAITING: "ESPERANDO FUENTE",
    SourceState.PAUSED: "PAUSA",
    SourceState.STALE: "SEÑAL OBSOLETA",
    SourceState.DISCONNECTED: "SIN SEÑAL",
    SourceState.INCOMPATIBLE: "INCOMPATIBLE",
    SourceState.BLOCKED: "BLOQUEADO",
}
EDIT_HEADER_H = 26
EDIT_FOOTER_H = 16
GRIP_MARGIN = 11
BAR_GAP, BAR_GAP_NARROW = 6.0, 5.0
LOW_GRAPH = 84.0


def hex_alpha(hex_color: str, alpha_0_255: int) -> QColor:
    c = QColor(hex_color)
    c.setAlpha(max(0, min(255, int(alpha_0_255))))
    return c


def _mix_hex(a: str, b: str, t: float) -> QColor:
    ca, cb = QColor(a), QColor(b)
    k = max(0.0, min(1.0, float(t)))
    return QColor(
        round(ca.red() + (cb.red() - ca.red()) * k),
        round(ca.green() + (cb.green() - ca.green()) * k),
        round(ca.blue() + (cb.blue() - ca.blue()) * k),
    )


def _style_tokens(style_id: str) -> dict[str, object]:
    return VISUAL_STYLES[style_id]


class OverlaySceneRenderer:
    """Reusable QPainter scene renderer (zero window-system dependencies)."""

    def __init__(self) -> None:
        self._bg_pixmap: QPixmap | None = None
        self._bg_key: tuple | None = None
        self._wheel_pixmap: QPixmap | None = None
        self._wheel_key: tuple | None = None
        self._active_style_id: str | None = None
        self.layout_rects: dict[str, QRectF] = {}
        self.lock_btn_rect: QRectF = QRectF()

        # Lines of the graph, in pixels from the instant of the first sample seen
        self._traces = {name: Trace() for name in ("throttle", "brake", "overlap")}
        self._trace_key: tuple | None = None
        self._next_sample = 0
        self._zero_s: float | None = None

        # Rebuilt only when the finish or the size changes
        self._bar_grad_key: tuple | None = None
        self._bar_grads: dict[str, QLinearGradient] = {}

        self._apply_style_resources("motorsport_premium")

    def _apply_style_resources(self, style_id: str) -> None:
        if style_id == self._active_style_id:
            return
        self._active_style_id = style_id
        tk = _style_tokens(style_id)

        fn_num = str(tk["font_num"])
        fn_lbl = str(tk["font_lbl"])
        fn_ax = str(tk["font_axis"])

        def font(family, pixels, weight=QFont.DemiBold):
            result = QFont(family)
            result.setPixelSize(pixels)
            result.setWeight(weight)
            result.setHintingPreference(QFont.PreferFullHinting)
            return result

        self._font_num = font(fn_num, 12 if style_id != "pro_telemetry" else 10)
        self._font_lbl = font(fn_lbl, 11, QFont.Bold)
        self._font_axis = font(fn_ax, 10)
        self._font_tag = font("Bahnschrift", 10, QFont.Bold)
        self._font_pill = font("Bahnschrift", 12)
        self._font_pill.setLetterSpacing(QFont.AbsoluteSpacing, 0.5)
        self._font_edit = font("Bahnschrift", 12)

        th_line = QColor(str(tk["throttle_line"]))
        br_line = QColor(str(tk["brake_line"]))
        self._col_th_hi = th_line
        self._col_br_hi = br_line
        self._col_ink = QColor(str(tk["ink"]))
        self._col_muted = QColor(str(tk["muted"]))
        self._col_muted_off = hex_alpha(str(tk["muted"]), 110)
        self._col_muted_dim = hex_alpha(str(tk["muted"]), 175)
        self._col_well = QColor(str(tk["well"]))

        self._brush_th_fill = QBrush(hex_alpha(str(tk["throttle_top"]), 30))
        self._brush_br_fill = QBrush(hex_alpha(str(tk["brake_top"]), 36))
        ov_alpha = 115 if style_id == "pro_telemetry" else 96
        self._brush_ov_fill = QBrush(hex_alpha(str(tk["overlap"]), ov_alpha))

        self._pen_th_line = QPen(th_line, float(tk["trace_w_th"]), Qt.SolidLine, Qt.RoundCap, Qt.BevelJoin)
        # Bevelled joins look the same on a dense curve and cost half as much to draw as round ones
        self._pen_br_line = QPen(br_line, float(tk["trace_w_br"]), Qt.SolidLine, Qt.RoundCap, Qt.BevelJoin)
        self._pen_bar_dash = QPen(hex_alpha(str(tk["border"]), 140), 0.9, Qt.DashLine)

        self._bar_colors = {
            "E": (QColor(str(tk["clutch_bot"])), QColor(str(tk["clutch_top"])), QColor(str(tk["clutch_line"]))),
            "F": (QColor(str(tk["brake_bot"])), QColor(str(tk["brake_top"])), QColor(str(tk["brake_line"]))),
            "A": (QColor(str(tk["throttle_bot"])), QColor(str(tk["throttle_top"])), QColor(str(tk["throttle_line"]))),
        }
        self._cap = QColor(255, 255, 255, 165 if style_id != "minimal_pro" else 130)
        self._bar_grad_key = None

    def compute_layout(self, w: float, h: float, cfg: OverlayConfig, edit_mode: bool) -> dict[str, QRectF]:
        top_pad = EDIT_HEADER_H + 6.0 if edit_mode else 8.0
        pad_x = 11.0
        bottom_pad = EDIT_FOOTER_H + 4.0 if edit_mode else 8.0
        gap = 14.0 if w >= 420 else 10.0
        content_y = top_pad
        content_h = max(24.0, h - top_pad - bottom_pad)
        cursor_x = pad_x
        right_edge = w - pad_x
        rects: dict[str, QRectF] = {}

        has_any = cfg.show_graph or cfg.show_bars or cfg.show_wheel
        show_graph = cfg.show_graph or not has_any

        if cfg.show_wheel:
            wheel_sz = min(content_h, max(44.0, min(104.0, content_h)))
            wy = content_y + (content_h - wheel_sz) * 0.5
            rects["wheel"] = QRectF(cursor_x, wy, wheel_sz, wheel_sz)
            cursor_x += wheel_sz + gap

        if cfg.show_bars:
            bar_count = 3 if cfg.show_clutch else 2
            per_bar = 22.0 if w >= 440 else (18.0 if w >= 380 else 15.0)
            bar_gap = BAR_GAP if w >= 420 else BAR_GAP_NARROW
            bars_w = bar_count * per_bar + (bar_count - 1) * bar_gap
            rects["bars"] = QRectF(cursor_x, content_y, bars_w, content_h)
            cursor_x += bars_w + 4.0         # the scale of the graph separates them

        if show_graph:
            gw = max(48.0, right_edge - cursor_x)
            rects["graph"] = QRectF(cursor_x, content_y, gw, content_h)

        if not show_graph and ("wheel" in rects or "bars" in rects):
            used = (
                rects.get("wheel", QRectF()).width()
                + (gap if "wheel" in rects and "bars" in rects else 0.0)
                + rects.get("bars", QRectF()).width()
            )
            offset = max(0.0, (w - 2.0 * pad_x - used) * 0.5)
            for key in ("wheel", "bars"):
                if key in rects:
                    rects[key].translate(offset, 0.0)

        return rects

    def hit_test_edge(self, pos_x: float, pos_y: float, w: int, h: int, edit_mode: bool) -> str | None:
        if not edit_mode:
            return None
        if not self.lock_btn_rect.isEmpty() and self.lock_btn_rect.contains(QPointF(pos_x, pos_y)):
            return "lock"
        m = GRIP_MARGIN
        left = pos_x <= m
        right = pos_x >= w - m
        top = pos_y <= m
        bottom = pos_y >= h - m
        edge = ""
        if top:
            edge += "t"
        elif bottom:
            edge += "b"
        if left:
            edge += "l"
        elif right:
            edge += "r"
        return edge or "move"

    @staticmethod
    def _scale_insets(rect: QRectF, cfg: OverlayConfig) -> tuple[float, float]:
        """Room above 100 and below 0. Bars and graph share it, so a height means the same in both."""
        return (18.0 if cfg.show_percentages else 7.0), 17.0

    def _pedal_track_rects(self, bars_rect: QRectF, cfg: OverlayConfig) -> list[tuple[str, QRectF]]:
        labels = ["E", "F", "A"] if cfg.show_clutch else ["F", "A"]
        n = len(labels)
        gap = BAR_GAP if bars_rect.width() >= n * 20.0 else BAR_GAP_NARROW
        bw = max(9.0, (bars_rect.width() - gap * (n - 1)) / n)
        top_space, bottom_space = self._scale_insets(bars_rect, cfg)
        track_h = max(14.0, bars_rect.height() - top_space - bottom_space)
        out: list[tuple[str, QRectF]] = []
        for idx, lbl in enumerate(labels):
            x = bars_rect.left() + idx * (bw + gap)
            out.append((lbl, QRectF(x, bars_rect.top() + top_space, bw, track_h)))
        return out

    def _graph_plot_rect(self, gr: QRectF, cfg: OverlayConfig) -> QRectF:
        top, bottom = self._scale_insets(gr, cfg)
        if gr.height() < LOW_GRAPH or not cfg.show_bars:       # too low to give up height, or nothing to line up with
            top, bottom = 7.0, (7.0 if gr.height() < LOW_GRAPH else bottom)
        # The left gutter keeps 100 / 50 / 0 clear of the curves
        return gr.adjusted(25.0, top, -9.0, -bottom)

    def _ensure_bar_grads(self, bars_rect: QRectF, cfg: OverlayConfig, style_id: str) -> None:
        key = (round(bars_rect.top(), 1), round(bars_rect.height(), 1), cfg.show_percentages, style_id)
        if key == self._bar_grad_key and self._bar_grads:
            return
        tracks = self._pedal_track_rects(bars_rect, cfg)
        if not tracks:
            return
        tr = tracks[0][1]
        grads: dict[str, QLinearGradient] = {}
        for lbl, (c_bot, c_top, _hi) in self._bar_colors.items():
            g = QLinearGradient(0.0, tr.bottom(), 0.0, tr.top())
            g.setColorAt(0.0, c_bot)
            g.setColorAt(1.0, c_top)
            grads[lbl] = g
        self._bar_grads = grads
        self._bar_grad_key = key

    def _draw_brushed_metal(self, p: QPainter, rect: QRectF) -> None:
        """Hairlines of a brushed plate, baked once into _bg_pixmap."""
        p.setPen(QPen(QColor(255, 255, 255, 3), 1.0))
        y = rect.top() + 2.5
        while y < rect.bottom():
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            y += 3.0

    def _draw_stationary_wheel_chrome(
        self,
        p: QPainter,
        wheel_rect: QRectF,
        style_id: str,
        tk: dict[str, object],
    ) -> None:
        cx, cy = wheel_rect.center().x(), wheel_rect.center().y()
        sz = min(wheel_rect.width(), wheel_rect.height())
        accent = QColor(str(tk["accent"]))
        muted = QColor(str(tk["muted"]))

        if style_id == "pro_telemetry":
            # Calibrated stationary compass ring around the wheel (ticks every 30°, major at 0/±90/180)
            r_in = sz * 0.485
            r_maj = sz * 0.525
            r_min = sz * 0.508
            for deg in range(-180, 180, 15):
                is_cardinal = deg % 90 == 0
                is_major = deg % 30 == 0
                rad = math.radians(deg - 90.0)
                ca, sa = math.cos(rad), math.sin(rad)
                r0 = r_in - (2.0 if is_cardinal else 0.0)
                r1 = r_maj if is_major else r_min
                if deg == 0:
                    col = hex_alpha(str(tk["accent"]), 235)
                    pen_w = 1.6
                elif is_cardinal:
                    col = hex_alpha(str(tk["ink"]), 155)
                    pen_w = 1.2
                elif is_major:
                    col = hex_alpha(str(tk["muted"]), 105)
                    pen_w = 0.9
                else:
                    col = hex_alpha(str(tk["muted"]), 55)
                    pen_w = 0.7
                p.setPen(QPen(col, pen_w, Qt.SolidLine, Qt.FlatCap))
                p.drawLine(QPointF(cx + ca * r0, cy + sa * r0), QPointF(cx + ca * r1, cy + sa * r1))

            # Crisp Apex Lime TDC reference triangle at 12 o'clock
            tip_y = cy - sz * 0.478
            tri = QPolygonF([
                QPointF(cx, tip_y + 1.4),
                QPointF(cx - 3.8, tip_y - 4.8),
                QPointF(cx + 3.8, tip_y - 4.8),
            ])
            p.setPen(QPen(QColor("#070a0d"), 0.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(hex_alpha("#d9ff8c", 245))
            p.drawPolygon(tri)

        elif style_id == "motorsport_premium":
            # Fixed reference: straight ahead, and a tick every 30 degrees up to 90 on each side
            r0, r1 = sz * 0.472, sz * 0.497
            for deg in (-90, -60, -30, 30, 60, 90):
                rad = math.radians(deg - 90.0)
                ca, sa = math.cos(rad), math.sin(rad)
                p.setPen(QPen(hex_alpha(muted.name(), 190 if abs(deg) == 90 else 110), 1.0))
                p.drawLine(QPointF(cx + ca * r0, cy + sa * r0), QPointF(cx + ca * r1, cy + sa * r1))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(str(tk["ink"])))
            p.drawPolygon(QPolygonF([QPointF(cx, cy - sz * 0.462), QPointF(cx - 3.2, cy - sz * 0.5 - 1.0),
                                     QPointF(cx + 3.2, cy - sz * 0.5 - 1.0)]))

        else:
            # Minimal Pro: single crisp high-contrast stationary TDC pip above 12 o'clock
            p.setPen(QPen(QColor("#070a0d"), 0.8))
            p.setBrush(hex_alpha("#d9ff8c", 240))
            p.drawRoundedRect(QRectF(cx - 1.6, cy - sz * 0.495, 3.2, 5.2), 1.5, 1.5)

    def _ensure_bg_cache(
        self,
        w: int,
        h: int,
        dpr: float,
        cfg: OverlayConfig,
        edit_mode: bool,
        lock_hovered: bool,
    ) -> None:
        style_id = cfg.visual_style
        self._apply_style_resources(style_id)
        tk = _style_tokens(style_id)

        key = (
            w,
            h,
            round(dpr, 2),
            style_id,
            edit_mode,
            lock_hovered if edit_mode else False,
            cfg.bg_alpha,
            cfg.history_seconds,
            cfg.show_clutch,
            cfg.show_wheel,
            cfg.show_bars,
            cfg.show_graph,
            cfg.show_percentages,
            cfg.show_bg_texture,
        )
        if key == self._bg_key and self._bg_pixmap is not None:
            return

        self.layout_rects = self.compute_layout(float(w), float(h), cfg, edit_mode)
        pm = QPixmap(max(1, round(w * dpr)), max(1, round(h * dpr)))
        pm.setDevicePixelRatio(dpr)

        bg_top_hex = str(tk["bg_top"])
        bg_bot_hex = str(tk["bg_bot"])
        bg_alpha_f = max(0.0, min(1.0, float(cfg.bg_alpha)))

        # Opaque backing: Windows rounds the corners and applies the overall opacity (SetLayeredWindowAttributes)
        pm.fill(_mix_hex("#1e242b", bg_bot_hex, bg_alpha_f))

        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            outer = QRectF(0.0, 0.0, float(w), float(h))
            frame_rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)

            # 1. Chassis gradient
            grad = QLinearGradient(outer.topLeft(), outer.bottomLeft())
            grad.setColorAt(0.0, _mix_hex("#272e36", bg_top_hex, bg_alpha_f))
            grad.setColorAt(1.0, _mix_hex("#1b2128", bg_bot_hex, bg_alpha_f))
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawRect(outer)
            if style_id == "motorsport_premium" and cfg.show_bg_texture:
                self._draw_brushed_metal(p, outer)

            # 2. Inner metallic top bevel & perimeter frame
            sheen_alpha = 20 if style_id == "motorsport_premium" else (16 if style_id == "pro_telemetry" else 11)
            if not edit_mode:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(str(tk["border"])), 1.0))
                p.drawRect(frame_rect)

                p.setPen(QPen(hex_alpha(str(tk["inner_sheen"]), sheen_alpha), 1.0))
                p.drawLine(QPointF(2.0, 1.5), QPointF(w - 2.0, 1.5))

                # Signature Stintoryx Apex Lime accent geometry per finish
                accent = QColor(str(tk["accent"]))
                if style_id == "pro_telemetry":
                    # Crisp vertical telemetry stripe on left edge + corner tick marks
                    p.setPen(Qt.NoPen)
                    p.setBrush(accent)
                    p.drawRect(QRectF(0.0, 0.0, 3.0, float(h)))
                    p.setPen(QPen(hex_alpha(str(tk["accent"]), 165), 1.0))
                    p.drawLine(QPointF(w - 8.0, 1.5), QPointF(w - 1.5, 1.5))
                    p.drawLine(QPointF(w - 1.5, 1.5), QPointF(w - 1.5, 8.0))
                    p.drawLine(QPointF(w - 8.0, h - 1.5), QPointF(w - 1.5, h - 1.5))
                    p.drawLine(QPointF(w - 1.5, h - 1.5), QPointF(w - 1.5, h - 8.0))
                elif style_id == "minimal_pro":
                    # Minimal Pro: restrained 34 px Apex Lime index mark at top-left
                    p.setPen(Qt.NoPen)
                    p.setBrush(hex_alpha(str(tk["accent"]), 220))
                    p.drawRoundedRect(QRectF(14.0, 0.5, 32.0, 2.0), 1.0, 1.0)
            else:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(hex_alpha(str(tk["accent"]), 150), 1.0))
                p.drawRect(frame_rect)

            # 3. One recessed display for bars and graph
            display = self.layout_rects.get("bars", QRectF()).united(self.layout_rects.get("graph", QRectF()))
            if not display.isEmpty() and style_id != "minimal_pro":
                p.setBrush(QColor(str(tk["well"])))
                p.setPen(QPen(QColor(str(tk["well_border"])), 1.0))
                left = display.left() - (8.0 if "bars" in self.layout_rects else 0.0)
                p.drawRoundedRect(QRectF(left + 0.5, display.top() - 1.5, min(display.right() + 3.0, w - 7.0) - left,
                                         display.height() + 3.0), float(tk["well_radius"]), float(tk["well_radius"]))

            # 4. Edit-mode drag bar, Lock button, handles & hint
            self.lock_btn_rect = QRectF()
            if edit_mode:
                self._draw_edit_chrome(p, w, h, tk, lock_hovered)

            # 5. Stationary wheel chrome (TDC pointer / compass ring)
            if "wheel" in self.layout_rects:
                self._draw_stationary_wheel_chrome(p, self.layout_rects["wheel"], style_id, tk)

            # 6. Graph well, left scale gutter, grid & protected window-length badge
            if "graph" in self.layout_rects:
                self._draw_graph_chrome(p, self.layout_rects["graph"], cfg, style_id, tk)

            # 7. Pedal track wells, calibration ticks & static bottom labels
            if "bars" in self.layout_rects:
                self._draw_bars_chrome(p, self.layout_rects["bars"], cfg, style_id, tk)
        finally:
            p.end()

        self._bg_pixmap = pm
        self._bg_key = key

    def _draw_edit_chrome(
        self,
        p: QPainter,
        w: int,
        h: int,
        tk: dict[str, object],
        lock_hovered: bool,
    ) -> None:
        accent = QColor(str(tk["accent"]))
        ink = QColor(str(tk["ink"]))
        bar = QRectF(1.0, 1.0, w - 2.0, EDIT_HEADER_H)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 14))
        p.drawRect(bar)

        btn_w, btn_h = (76.0 if w >= 280 else 40.0), 18.0
        button = QRectF(bar.right() - btn_w - 8.0, bar.center().y() - btn_h * 0.5, btn_w, btn_h)
        self.lock_btn_rect = button
        p.setBrush(QColor("#ddfc9f") if lock_hovered else accent)
        p.drawRoundedRect(button, 3.0, 3.0)
        p.setFont(self._font_edit)
        p.setPen(QColor("#101214"))
        p.drawText(button, Qt.AlignCenter, ui("Bloquear" if w >= 280 else "OK"))
        p.setPen(ink)
        p.drawText(QRectF(14.0, bar.top(), max(20.0, button.left() - 20.0), bar.height()), Qt.AlignVCenter | Qt.AlignLeft,
                   ui("Arrastra para mover" if w >= 330 else "Mover"))

        p.setPen(hex_alpha(str(tk["ink"]), 185))
        p.setFont(self._font_axis)
        p.drawText(QRectF(14.0, h - EDIT_FOOTER_H - 3.0, w - 28.0, EDIT_FOOTER_H), Qt.AlignCenter,
                   ui("Bordes y esquinas cambian el tamaño" if w >= 330 else "Bordes: tamaño"))

        # Handles: the corners, and the middle of each side
        p.setPen(QPen(accent, 2.0, Qt.SolidLine, Qt.FlatCap))
        for x, y, sx, sy in ((1.0, 1.0, 1, 1), (w - 1.0, 1.0, -1, 1), (1.0, h - 1.0, 1, -1), (w - 1.0, h - 1.0, -1, -1)):
            p.drawLine(QPointF(x - sx, y), QPointF(x + sx * 11.0, y))
            p.drawLine(QPointF(x, y - sy), QPointF(x, y + sy * 11.0))
        p.drawLine(QPointF(w * 0.5 - 11.0, h - 1.0), QPointF(w * 0.5 + 11.0, h - 1.0))
        for x in (1.0, w - 1.0):
            p.drawLine(QPointF(x, h * 0.5 - 11.0), QPointF(x, h * 0.5 + 11.0))

    def _draw_graph_chrome(
        self,
        p: QPainter,
        gr: QRectF,
        cfg: OverlayConfig,
        style_id: str,
        tk: dict[str, object],
    ) -> None:
        plot = self._graph_plot_rect(gr, cfg)

        # Horizontal scale lines
        if style_id == "minimal_pro":
            p.setPen(QPen(hex_alpha(str(tk["grid_major"]), 130), 0.8))
            p.drawLine(QPointF(plot.left(), plot.top()), QPointF(plot.right(), plot.top()))
            p.drawLine(QPointF(plot.left(), plot.bottom()), QPointF(plot.right(), plot.bottom()))
            p.setPen(QPen(hex_alpha(str(tk["grid_major"]), 90), 0.75, Qt.DashLine))
            p.drawLine(QPointF(plot.left(), plot.center().y()), QPointF(plot.right(), plot.center().y()))
        else:
            for pct in (0.0, 0.25, 0.5, 0.75, 1.0):
                y = plot.bottom() - pct * plot.height()
                if pct in (0.0, 1.0):
                    p.setPen(QPen(hex_alpha(str(tk["grid_major"]), 210), 0.85))
                elif pct == 0.5:
                    pen_style = Qt.SolidLine if style_id == "pro_telemetry" else Qt.DashLine
                    p.setPen(QPen(hex_alpha(str(tk["grid_major"]), 165), 0.8, pen_style))
                else:
                    p.setPen(QPen(hex_alpha(str(tk["grid_minor"]), 165), 0.7))
                p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))

        # Vertical time markers
        win_s = cfg.history_seconds
        step_s = 1 if win_s <= 5 else (2 if win_s <= 10 else 3)
        if style_id == "pro_telemetry":
            p.setPen(QPen(hex_alpha(str(tk["grid_minor"]), 190), 0.75))
        elif style_id == "motorsport_premium":
            p.setPen(QPen(hex_alpha(str(tk["grid_minor"]), 140), 0.75, Qt.DotLine))
        else:
            p.setPen(QPen(hex_alpha(str(tk["grid_minor"]), 85), 0.7))
        sec = step_s
        while sec < win_s:
            x = plot.right() - (sec / win_s) * plot.width()
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            sec += step_s

        # Left-gutter axis labels (always clear of curve area!)
        p.setFont(self._font_axis)
        p.setPen(self._col_muted)
        gutter_w = plot.left() - gr.left() - 5.0
        gx = gr.left() + 1.0
        p.drawText(QRectF(gx, plot.top() - 6.0, gutter_w, 12.0), Qt.AlignRight | Qt.AlignVCenter, "100")
        p.drawText(QRectF(gx, plot.center().y() - 6.0, gutter_w, 12.0), Qt.AlignRight | Qt.AlignVCenter, "50")
        p.drawText(QRectF(gx, plot.bottom() - 6.0, gutter_w, 12.0), Qt.AlignRight | Qt.AlignVCenter, "0")

        if gr.height() >= LOW_GRAPH:                 # how far back the left edge is, under the curves
            p.drawText(QRectF(plot.left(), plot.bottom() + 3.0, 60.0, 13.0), Qt.AlignLeft | Qt.AlignVCenter,
                       f"−{cfg.history_seconds} s")
        if style_id == "pro_telemetry":
            p.setPen(QPen(hex_alpha(str(tk["grid_major"]), 210), 0.9))
            p.drawLine(QPointF(plot.left(), plot.top()), QPointF(plot.left(), plot.bottom()))

    def _draw_bars_chrome(
        self,
        p: QPainter,
        bars_rect: QRectF,
        cfg: OverlayConfig,
        style_id: str,
        tk: dict[str, object],
    ) -> None:
        br_rad = float(tk["bar_radius"])
        for _lbl, track in self._pedal_track_rects(bars_rect, cfg):
            if style_id == "minimal_pro":
                p.setBrush(QColor(255, 255, 255, 16))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(track, br_rad, br_rad)
            else:
                p.setBrush(QColor(str(tk["track"])))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(track, br_rad, br_rad)

                # Calibrated graduation ticks
                if style_id == "pro_telemetry":
                    for step in range(1, 10):
                        y = track.bottom() - (step / 10.0) * track.height()
                        is_mid = step == 5
                        tlen = 4.5 if is_mid else 2.6
                        col = hex_alpha(str(tk["grid_major"]), 210 if is_mid else 140)
                        p.setPen(QPen(col, 0.7))
                        p.drawLine(QPointF(track.left() + 1.0, y), QPointF(track.left() + 1.0 + tlen, y))
                        p.drawLine(QPointF(track.right() - 1.0 - tlen, y), QPointF(track.right() - 1.0, y))
                else:
                    # Motorsport Premium: the 50 % line of the graph goes on through the bars
                    p.setPen(QPen(QColor(str(tk["grid_major"])), 1.0))
                    p.drawLine(QPointF(track.left(), track.center().y()), QPointF(track.right(), track.center().y()))

    def _ensure_wheel_cache(self, diameter: float, dpr: float, style_id: str) -> None:
        sz = max(32, int(round(diameter)))
        key = (sz, round(dpr, 2), style_id)
        if key == self._wheel_key and self._wheel_pixmap is not None:
            return
        tk = _style_tokens(style_id)
        pm = QPixmap(max(1, round(sz * dpr)), max(1, round(sz * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)

        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            cx, cy = sz * 0.5, sz * 0.5
            p.translate(cx, cy)
            accent = QColor(str(tk["accent"]))

            if style_id == "motorsport_premium":
                # GT wheel: flat bottom, two grips and a centre plate. Only the 12 o'clock band has colour
                r, rim_w = sz * 0.395, sz * 0.105
                rect_r = QRectF(-r, -r, 2.0 * r, 2.0 * r)
                rim = QPainterPath()
                rim.arcMoveTo(rect_r, -58.0)
                rim.arcTo(rect_r, -58.0, 296.0)
                rim.closeSubpath()

                def stroke(color, width, path=rim, cap=Qt.FlatCap):
                    p.setBrush(Qt.NoBrush)
                    p.setPen(QPen(color, width, Qt.SolidLine, cap, Qt.RoundJoin))
                    p.drawPath(path)

                plate = QPainterPath()
                plate.moveTo(-r * 0.96, -sz * 0.055)
                plate.lineTo(-sz * 0.15, -sz * 0.10)
                plate.lineTo(sz * 0.15, -sz * 0.10)
                plate.lineTo(r * 0.96, -sz * 0.055)
                plate.lineTo(r * 0.96, sz * 0.045)
                plate.lineTo(sz * 0.15, sz * 0.13)
                plate.lineTo(-sz * 0.15, sz * 0.13)
                plate.lineTo(-r * 0.96, sz * 0.045)
                plate.closeSubpath()
                metal = QLinearGradient(0.0, -sz * 0.10, 0.0, sz * 0.13)
                metal.setColorAt(0.0, QColor("#59646f"))
                metal.setColorAt(1.0, QColor("#343c45"))
                p.setPen(QPen(QColor("#0a0d10"), 1.0))
                p.setBrush(metal)
                p.drawPath(plate)

                stroke(QColor("#07090b"), rim_w + 2.2)
                cover = QLinearGradient(0.0, -r, 0.0, r)
                cover.setColorAt(0.0, QColor("#5c6772"))
                cover.setColorAt(1.0, QColor("#343c46"))
                stroke(QBrush(cover), rim_w)
                for start in (-26.0, 154.0):         # grips
                    grip = QPainterPath()
                    grip.arcMoveTo(rect_r, start)
                    grip.arcTo(rect_r, start, 52.0)
                    stroke(QColor("#1f252c"), rim_w * 0.82, grip)
                band = QPainterPath()
                band.arcMoveTo(rect_r, 83.0)
                band.arcTo(rect_r, 83.0, 14.0)
                stroke(QColor("#07090b"), rim_w + 0.5, band)
                band = QPainterPath()
                band.arcMoveTo(rect_r, 85.0)
                band.arcTo(rect_r, 85.0, 10.0)
                stroke(accent, rim_w, band)

                screen = QRectF(-sz * 0.095, -sz * 0.055, sz * 0.19, sz * 0.105)
                p.setPen(QPen(QColor("#0a0d10"), 1.0))
                p.setBrush(QColor("#12171c"))
                p.drawRoundedRect(screen, 1.5, 1.5)
                p.setPen(Qt.NoPen)
                for x, color in ((-0.20, "#aab4be"), (0.20, "#aab4be")):
                    p.setBrush(QColor(color))
                    p.drawEllipse(QPointF(sz * x, 0.0), sz * 0.016, sz * 0.016)

            elif style_id == "pro_telemetry":
                # Engineering precision wheel (slimmer machined profile inside stationary compass ring)
                r = sz * 0.370
                rim_w = max(3.8, sz * 0.095)
                rect_r = QRectF(-r, -r, 2.0 * r, 2.0 * r)

                # Straight precision machined spokes
                p.setPen(QPen(QColor("#33404f"), max(3.2, sz * 0.082), Qt.SolidLine, Qt.FlatCap))
                p.drawLine(QPointF(-r * 0.94, 0.0), QPointF(r * 0.94, 0.0))
                p.drawLine(QPointF(0.0, 0.0), QPointF(0.0, r * 0.94))

                p.setPen(QPen(QColor("#5b6e82"), 0.8))
                p.drawLine(QPointF(-r * 0.82, -sz * 0.028), QPointF(-sz * 0.16, -sz * 0.028))
                p.drawLine(QPointF(sz * 0.16, -sz * 0.028), QPointF(r * 0.82, -sz * 0.028))

                # Matte technical rim
                p.setPen(QPen(QColor("#1e2731"), rim_w, Qt.SolidLine))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(0.0, 0.0), r, r)
                p.setPen(QPen(QColor("#4e6073"), 0.9))
                p.drawEllipse(QPointF(0.0, 0.0), r + rim_w * 0.48, r + rim_w * 0.48)
                p.setPen(QPen(QColor("#33404f"), 0.7))
                p.drawEllipse(QPointF(0.0, 0.0), r - rim_w * 0.48, r - rim_w * 0.48)

                # Surgical TDC line + subtle 90° reference pips on rim
                p.setPen(QPen(QColor("#92a4b8"), rim_w * 0.55, Qt.SolidLine, Qt.FlatCap))
                p.drawArc(rect_r, -3 * 16, 6 * 16)
                p.drawArc(rect_r, 177 * 16, 6 * 16)
                p.setPen(QPen(QColor("#06080b"), rim_w + 2.0, Qt.SolidLine, Qt.FlatCap))
                p.drawArc(rect_r, 84 * 16, 12 * 16)
                p.setPen(QPen(QColor("#d9ff8c"), rim_w + 1.0, Qt.SolidLine, Qt.FlatCap))
                p.drawArc(rect_r, 86 * 16, 8 * 16)

                # Squared telemetry hub collar
                hub_r = max(7.0, sz * 0.155)
                p.setBrush(QColor("#0f141b"))
                p.setPen(QPen(QColor("#526478"), 1.0))
                p.drawEllipse(QPointF(0.0, 0.0), hub_r, hub_r)
                p.setPen(QPen(accent, max(1.3, sz * 0.022), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                m = hub_r * 0.42
                p.drawPolyline(QPolygonF([QPointF(-m, m * 0.35), QPointF(0.0, -m * 0.52), QPointF(m, m * 0.35)]))

            else:
                # Minimal Pro: ultra-clean architectural wheel
                r = sz * 0.385
                rim_w = max(3.6, sz * 0.092)
                rect_r = QRectF(-r, -r, 2.0 * r, 2.0 * r)

                # Slim clean spokes
                p.setPen(QPen(QColor("#2c343d"), max(2.6, sz * 0.072), Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(-r * 0.90, 0.0), QPointF(r * 0.90, 0.0))
                p.drawLine(QPointF(0.0, 0.0), QPointF(0.0, r * 0.90))

                # Uniform dark graphite rim with crisp outer edge
                p.setPen(QPen(QColor("#2c343e"), rim_w, Qt.SolidLine))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(0.0, 0.0), r, r)
                p.setPen(QPen(QColor(220, 232, 245, 58), 0.9))
                p.drawEllipse(QPointF(0.0, 0.0), r + rim_w * 0.46, r + rim_w * 0.46)

                # Clean high-contrast TDC band
                p.setPen(QPen(QColor("#06080b"), rim_w + 1.6, Qt.SolidLine, Qt.FlatCap))
                p.drawArc(rect_r, 80 * 16, 20 * 16)
                p.setPen(QPen(QColor("#d9ff8c"), rim_w + 0.6, Qt.SolidLine, Qt.FlatCap))
                p.drawArc(rect_r, 82 * 16, 16 * 16)

                hub_r = max(6.0, sz * 0.145)
                p.setBrush(QColor("#14181e"))
                p.setPen(QPen(QColor("#3d4752"), 0.9))
                p.drawEllipse(QPointF(0.0, 0.0), hub_r, hub_r)
                p.setPen(QPen(accent, max(1.3, sz * 0.022), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                m = hub_r * 0.42
                p.drawPolyline(QPolygonF([QPointF(-m, m * 0.35), QPointF(0.0, -m * 0.52), QPointF(m, m * 0.35)]))
        finally:
            p.end()

        self._wheel_pixmap = pm
        self._wheel_key = key

    @property
    def scrolling(self) -> bool:
        """The graph still shows past inputs."""
        return any(trace.lines for trace in self._traces.values())

    def render(
        self,
        painter: QPainter,
        width: int,
        height: int,
        dpr: float,
        cfg: OverlayConfig,
        status: SamplerStatus,
        history: InputHistory,
        now_s: float,
        *,
        edit_mode: bool = False,
        lock_hovered: bool = False,
    ) -> None:
        style_id = cfg.visual_style
        self._ensure_bg_cache(width, height, dpr, cfg, edit_mode, lock_hovered)
        tk = _style_tokens(style_id)
        sample = status.sample if status.state == SourceState.CONNECTED else None

        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.drawPixmap(0, 0, self._bg_pixmap)
        if "graph" in self.layout_rects:
            self._paint_graph(painter, self.layout_rects["graph"], now_s, status.state, cfg, history, style_id, tk)
        if "bars" in self.layout_rects:
            self._paint_bars(painter, self.layout_rects["bars"], sample, cfg, style_id, tk)
        if "wheel" in self.layout_rects:
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            self._paint_wheel(painter, self.layout_rects["wheel"], sample, dpr, cfg, style_id)
        if sample is not None and sample.origin == InputOrigin.DEMO:
            self._paint_demo_mark(painter, width, height, cfg, edit_mode)

    def _paint_demo_mark(self, p: QPainter, width: int, height: int, cfg: OverlayConfig, edit_mode: bool) -> None:
        """Invented inputs must never pass for the driver's own."""
        if "graph" in self.layout_rects:
            plot = self._graph_plot_rect(self.layout_rects["graph"], cfg)
            box = QRectF(plot.right() - 38.0, plot.bottom() + 2.5 if self.layout_rects["graph"].height() >= LOW_GRAPH else plot.top() + 2.0, 38.0, 13.0)
        else:
            box = QRectF(width - 42.0, height - (32.0 if edit_mode else 15.0), 38.0, 13.0)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(WARNING))
        p.drawRoundedRect(box, 2.5, 2.5)
        p.setPen(QColor("#101214"))
        p.setFont(self._font_tag)
        p.drawText(box, Qt.AlignCenter, "DEMO")

    def _update_traces(self, plot: QRectF, now_s: float, cfg: OverlayConfig, history: InputHistory) -> float:
        """Add the samples captured since the last frame; returns how far the lines must be shifted."""
        speed = plot.width() / cfg.history_seconds
        key = (plot.getRect(), cfg.history_seconds, cfg.show_overlap, cfg.capture_hz, cfg.performance_profile)
        first, oldest, times, throttle, brake = history.read_since(self._next_sample if key == self._trace_key else 0)
        if key != self._trace_key or self._next_sample <= oldest:
            for trace in self._traces.values():      # new geometry, cleared history or a very long pause
                trace.__init__()
            self._trace_key, self._zero_s = key, None
        if times and self._zero_s is None:
            self._zero_s = times[0]
        self._next_sample = first + len(times)
        if self._zero_s is None:
            return 0.0
        # A bucket covers about 2 px (Light) or 1 px (Standard) and gives at most two points
        pixels = 2.2 if cfg.performance_profile == "light" else 1.2
        per_bucket = max(1, round(pixels * cfg.capture_hz / speed))
        bottom, tall = plot.bottom(), plot.height()
        lines = self._traces
        for number, (ts, th, br) in enumerate(zip(times, throttle, brake), first):
            x, bucket = (ts - self._zero_s) * speed, number // per_bucket
            lines["throttle"].add(bucket, x, bottom - th * tall)
            lines["brake"].add(bucket, x, bottom - br * tall)
            if cfg.show_overlap:
                both = min(th, br) if th > 0.02 and br > 0.02 else math.nan
                lines["overlap"].add(bucket, x, bottom - both * tall)
        shift = plot.right() - (now_s - self._zero_s) * speed
        for trace in lines.values():
            trace.trim(plot.left() - shift)
        return shift

    def _paint_graph(self, p: QPainter, gr: QRectF, now_s: float, state: SourceState, cfg: OverlayConfig,
                     history: InputHistory, style_id: str, tk: dict[str, object]) -> None:
        plot = self._graph_plot_rect(gr, cfg)
        if plot.width() <= 4.0 or plot.height() <= 4.0:
            return
        shift = self._update_traces(plot, now_s, cfg, history)
        is_connected = state == SourceState.CONNECTED
        throttle, brake, overlap = self._traces.values()
        ends = [trace.last_point() for trace in (throttle, brake)]
        last_hist_x = max((point[0] + shift for point in ends if point is not None), default=None)
        has_history = last_hist_x is not None

        if has_history:
            p.save()
            p.setClipRect(plot.adjusted(-1.5, -2.5, 4.5, 2.5))
            p.translate(shift, 0.0)
            if not is_connected:
                p.setOpacity(0.38)               # past inputs, clearly not the current ones
            p.setRenderHint(QPainter.Antialiasing, False)
            p.setPen(Qt.NoPen)
            if cfg.performance_profile != "light" and style_id != "pro_telemetry":
                p.setBrush(self._brush_th_fill)
                throttle.draw(p, floor=plot.bottom())
                p.setBrush(self._brush_br_fill)
                brake.draw(p, floor=plot.bottom())
            p.setBrush(self._brush_ov_fill)
            overlap.draw(p, floor=plot.bottom())
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setBrush(Qt.NoBrush)
            p.setPen(self._pen_th_line)
            throttle.draw(p)
            p.setPen(self._pen_br_line)
            brake.draw(p)

            # Live edge indicators (ONLY while connected to live source)
            if is_connected:
                for end, col in zip(ends, (self._col_th_hi, self._col_br_hi)):
                    if end is None:
                        continue
                    pt = QPointF(*end)
                    if style_id == "pro_telemetry":
                        # Crisp triangular oscilloscope cursor marker on right axis
                        p.setPen(Qt.NoPen)
                        p.setBrush(col)
                        tri = QPolygonF([
                            QPointF(pt.x(), pt.y()),
                            QPointF(pt.x() + 4.5, pt.y() - 3.0),
                            QPointF(pt.x() + 4.5, pt.y() + 3.0),
                        ])
                        p.drawPolygon(tri)
                    else:
                        # Solid dot with dark hairline contrast ring
                        p.setPen(QPen(self._col_well, 1.2))
                        p.setBrush(col)
                        p.drawEllipse(pt, 3.3, 3.3)

            p.restore()

        if not is_connected:
            label = ui(STATE_LABELS[state])
            pill_color = (
                ERROR
                if state in (SourceState.DISCONNECTED, SourceState.INCOMPATIBLE, SourceState.BLOCKED)
                else WARNING
            )
            if has_history and plot.left() + 4.0 < last_hist_x < plot.right() - 4.0:
                p.setPen(QPen(hex_alpha(pill_color, 130), 1.0, Qt.DashLine))
                p.drawLine(QPointF(last_hist_x, plot.top()), QPointF(last_hist_x, plot.bottom()))

            show_sub = has_history and plot.height() >= 62.0 and plot.width() >= 110.0
            sub_txt = ui("Historial congelado · sin datos actuales" if plot.width() >= 270.0 else "Historial congelado")
            p.setFont(self._font_pill)
            tw_main = p.fontMetrics().horizontalAdvance(label)
            tw_sub = 0
            if show_sub:
                p.setFont(self._font_axis)
                tw_sub = p.fontMetrics().horizontalAdvance(sub_txt)
            pill_w = max(tw_main, tw_sub) + (26.0 if plot.width() >= 110.0 else 10.0)
            pill_h = 34.0 if show_sub else 24.0
            # On a very narrow graph it spreads over the bars rather than lose letters
            pill = QRectF(min(plot.center().x() - pill_w * 0.5, gr.right() - pill_w), plot.center().y() - pill_h * 0.5, pill_w, pill_h)
            p.setBrush(hex_alpha("#0b0e12", 242))
            p.setPen(QPen(QColor(str(tk["border"])), 1.0))
            p.drawRoundedRect(pill, 4.0 if style_id != "pro_telemetry" else 2.0, 4.0 if style_id != "pro_telemetry" else 2.0)
            if show_sub:
                p.setFont(self._font_pill)
                p.setPen(QColor(pill_color))
                p.drawText(QRectF(pill.left(), pill.top() + 2.5, pill.width(), 16.0), Qt.AlignCenter, label)
                p.setFont(self._font_axis)
                p.setPen(hex_alpha(str(tk["ink"]), 205))
                p.drawText(QRectF(pill.left(), pill.top() + 18.0, pill.width(), 13.0), Qt.AlignCenter, sub_txt)
            else:
                p.setFont(self._font_pill)
                p.setPen(QColor(pill_color))
                p.drawText(pill, Qt.AlignCenter, label)

    def _paint_bars(
        self,
        p: QPainter,
        bars_rect: QRectF,
        sample: InputSample | None,
        cfg: OverlayConfig,
        style_id: str,
        tk: dict[str, object],
    ) -> None:
        self._ensure_bar_grads(bars_rect, cfg, style_id)
        br_rad = float(tk["bar_radius"])
        vals = {
            "E": sample.clutch if sample else None,
            "F": sample.brake if sample else None,
            "A": sample.throttle if sample else None,
        }
        tracks = self._pedal_track_rects(bars_rect, cfg)
        if not tracks:
            return
        slot_w = (
            (tracks[1][1].left() - tracks[0][1].left() - 2.0)
            if len(tracks) >= 2
            else (tracks[0][1].width() + 10.0)
        )
        for lbl, track in tracks:
            val = vals[lbl]
            _c_bot, _c_top, hi = self._bar_colors[lbl]
            grad = self._bar_grads.get(lbl)

            if val is None:
                p.setBrush(Qt.NoBrush)
                p.setPen(self._pen_bar_dash)
                p.drawRoundedRect(track.adjusted(0.5, 0.5, -0.5, -0.5), br_rad, br_rad)
                if cfg.show_percentages:
                    p.setFont(self._font_num)
                    p.setPen(self._col_muted_off)
                    p.drawText(
                        QRectF(track.center().x() - slot_w * 0.5, bars_rect.top(), slot_w, 14),
                        Qt.AlignCenter,
                        "—",
                    )
            else:
                v = max(0.0, min(1.0, float(val)))
                if v > 0.004:
                    fh = v * track.height()
                    fill = QRectF(track.left(), track.bottom() - fh, track.width(), fh)
                    p.setPen(Qt.NoPen)
                    p.setBrush(grad if grad is not None else hi)
                    p.drawRoundedRect(fill, br_rad, br_rad)
                    # Crisp specular top meniscus cap
                    if fh >= 2.5:
                        p.setBrush(self._cap)
                        p.drawRect(QRectF(fill.left(), fill.top(), fill.width(), 1.5))

                if cfg.show_percentages:
                    p.setFont(self._font_num)
                    num_rect = QRectF(track.center().x() - slot_w * 0.5, bars_rect.top(), slot_w, 14)
                    p.setPen(self._col_ink if v > 0.01 else self._col_muted_dim)
                    pct_int = round(v * 100)
                    p.drawText(num_rect, Qt.AlignCenter, str(pct_int))

            # Bottom channel tag
            tag_rect = QRectF(track.left() - 1.0, track.bottom() + 3.0, track.width() + 2.0, 13.0)
            p.setFont(self._font_lbl)
            p.setPen(hi if val is not None else self._col_muted_off)
            p.drawText(tag_rect, Qt.AlignCenter, lbl)

    def _paint_wheel(
        self,
        p: QPainter,
        wheel_rect: QRectF,
        sample: InputSample | None,
        dpr: float,
        cfg: OverlayConfig,
        style_id: str,
    ) -> None:
        sz = min(wheel_rect.width(), wheel_rect.height())
        self._ensure_wheel_cache(sz, dpr, style_id)
        if self._wheel_pixmap is None:
            return

        steer_norm = sample.steering if sample is not None else None
        angle_deg = 0.0
        if steer_norm is not None:
            sign = -1.0 if cfg.invert_steering else 1.0
            angle_deg = steer_norm * cfg.steering_visual_max_deg * sign

        p.save()
        p.translate(wheel_rect.center())
        if steer_norm is None:
            p.setOpacity(0.42)
        p.rotate(angle_deg)
        half = sz * 0.5
        p.drawPixmap(QRectF(-half, -half, sz, sz), self._wheel_pixmap, QRectF(self._wheel_pixmap.rect()))
        p.restore()
