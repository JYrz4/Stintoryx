"""Native visual primitives for the Studio pages."""
from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QLinearGradient, QIcon, QPainter, QPen, QRadialGradient, QPixmap, QPolygonF
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea,
                               QToolButton, QVBoxLayout)
from stintoryx.core.paths import UI_ASSETS

from .skin import COLORS, blend
from .texts import ui

ICONS = {
    "home": [((2, 8), (8, 2), (14, 8), (13, 8), (13, 14), (10, 14), (10, 10), (6, 10), (6, 14), (3, 14), (3, 8))],
    "wave": [((1, 9), (4, 9), (6, 4), (8, 12), (11, 6), (13, 9), (15, 9))],
    "engineer": [((3, 11), (1, 10), (1, 8), (3, 7), (3, 5), (5, 3), (11, 3), (13, 5), (13, 7), (15, 8), (15, 10), (13, 11), (12, 13), (8, 13))],
    "garage": [((2, 11), (2, 8), (4, 4), (12, 4), (14, 8), (14, 12), (2, 12)),
               ((2, 8), (14, 8)), ((5, 10), (6, 10)), ((10, 10), (11, 10))],
    "flag": [((3, 14), (3, 2), (7, 2), (10, 4), (14, 3), (14, 9), (10, 10), (7, 8), (3, 8))],
    "coach": [((8, 1), (13, 3), (15, 8), (13, 13), (8, 15), (3, 13), (1, 8), (3, 3), (8, 1)), ((5, 8), (7, 10), (11, 6))],
    "history": [((2, 3), (2, 7), (6, 7)), ((2, 7), (5, 3), (10, 2), (14, 5), (15, 9), (13, 13), (8, 14), (4, 12)),
                ((8, 5), (8, 8), (11, 9))],
    "radio": [((1, 8), (3, 8), (6, 5), (6, 11), (3, 8)), ((9, 5), (11, 8), (9, 11)), ((12, 3), (15, 8), (12, 13))],
    "pc": [((1, 3), (15, 3), (15, 11), (1, 11), (1, 3)), ((8, 11), (8, 14)), ((5, 14), (11, 14))],
    "settings": [((2, 4), (14, 4)), ((2, 8), (14, 8)), ((2, 12), (14, 12)), ((5, 2), (5, 6)), ((11, 6), (11, 10)), ((7, 10), (7, 14))],
    "right": [((2, 8), (14, 8)), ((9, 3), (14, 8), (9, 13))],
    "file": [((3, 2), (9, 2), (13, 6), (13, 14), (3, 14), (3, 2)), ((9, 2), (9, 6), (13, 6))],
}


def icon(key, active=False):
    pixmap = QPixmap(36, 36)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(1, 1)
    pen = QPen(QColor(COLORS["accent"] if active else COLORS["text_dim"]), 1.22)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    for line in ICONS[key]:
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in line]))
    painter.end()
    return QIcon(pixmap)


def brand():
    return mark(28)


def mark(size):
    """The Sx mark (the .ico's 48 px entry) at `size` logical px, whatever the screen scale."""
    pixmap = QIcon(str(UI_ASSETS / "stintoryx.ico")).pixmap(QSize(48, 48), 1.0)
    pixmap.setDevicePixelRatio(48 / size)
    return pixmap


def label(text="", role="", wrap=False):
    widget = QLabel(ui(text))
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(wrap)
    widget.setObjectName(role)
    return widget


def action(text, callback, kind="Quiet", glyph=None):
    button = QPushButton(ui(text))
    button.setObjectName(kind)
    if glyph:
        button.setIcon(icon(glyph))
    button.clicked.connect(callback)
    return button


def menu_button(text):
    button = QToolButton()
    button.setObjectName("Menu")
    button.setText(ui(text))
    button.setAccessibleName(ui(text))
    button.setPopupMode(QToolButton.InstantPopup)
    button.setMenu(QMenu(button))
    return button


class SessionSurface(QFrame):
    """Paint the briefing as one surface with a separate light level for the plan."""

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        w, h = self.width(), self.height()
        theme = self.window().study
        chrome, ink = COLORS["chrome"], COLORS["text"]
        wash = QLinearGradient(0, 0, w * .18, h)
        wash.setColorAt(0, blend(chrome, ink, .06))
        wash.setColorAt(1, COLORS["bg_input"])
        p.fillRect(self.rect(), wash)
        light = QRadialGradient(QPointF(w * .73, h * .38), max(w * .53, 1))
        shade = QColor(blend(chrome, COLORS["accent"], .22))
        shade.setAlpha(155 if theme == "atelier" else 112)
        light.setColorAt(0, shade)
        shade.setAlpha(0)
        light.setColorAt(1, shade)
        p.fillRect(self.rect(), light)
        p.setPen(QPen(QColor(COLORS["border"]), 1))
        p.drawLine(0, 0, w, 0)
        p.drawLine(0, h - 1, w, h - 1)
        p.setPen(QPen(QColor(COLORS["accent"]), 3))
        p.drawLine(8, 20, 8, 61 if theme == "engineering" else 86)
        p.end()


def panel(role="Paper", *, horizontal=False, pad=15, gap=9):
    surface = SessionSurface() if role == "Hero" else QFrame()
    surface.setObjectName(role)
    layout = QHBoxLayout(surface) if horizontal else QVBoxLayout(surface)
    layout.setContentsMargins(pad, pad, pad, pad)
    layout.setSpacing(gap)
    return surface, layout


def scroll(body):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setWidget(body)
    return area
