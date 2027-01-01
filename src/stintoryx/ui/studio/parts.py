"""Native visual primitives for the Studio pages."""
from functools import lru_cache

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QBoxLayout, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea,
                               QToolButton, QVBoxLayout, QWidget)
from stintoryx.core.paths import UI_ASSETS

from .surface import Pane
from .skin import COLORS, face
from .texts import ui

# Outlines on a 24 px grid
ICONS = {
    "home": "M4 11 12 4l8 7v9h-5v-6H9v6H4z", "wave": "M3 13h4l3-8 4 14 3-6h4",
    "engineer": "M4 6h16v10h-9l-4 4v-4H4zM8 10h8M8 13h5",
    "garage": "M5 4v5M5 13v7M12 4v9M12 17v3M19 4v3M19 11v9M3 11h4M10 15h4M17 9h4", "flag": "M6 21V4h11l-2 4 2 4H6",
    "coach": "M12 3l8 4v5c0 5-4 8-8 9-4-1-8-4-8-9V7zM8.5 12l2.5 2.5 4.5-5",
    "history": "M4 12a8 8 0 1 0 3-6M4 4v4h4M12 8v5l3 2", "radio": "M4 9v6h4l5 4V5L8 9zM16.5 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12",
    "pc": "M3 5h18v11H3zM12 16v4M8 20h8", "overlay": "M3 5h18v14H3zM7 15l3-3 3 2 4-5",
    "settings": "M4 7h10M18 7h2M4 17h2M10 17h10M14 5v4M8 15v4", "right": "M9 6l6 6-6 6",
    "lock": "M6 11h12v9H6zM9 11V8a3 3 0 0 1 6 0v3", "file": "M4 6h6l2 2h8v10H4z",
    "swap": "M4 8h15M15 4l4 4-4 4M20 16H5M9 12l-4 4 4 4", "left": "M15 6l-6 6 6 6",
    "rail": "M4 5h16v14H4zM9.5 5v14", "test": "M9 3h6M10 3v6L5 19c-.5 1 .2 2 1.5 2h11c1.3 0 2-1 1.500-2L14 9V3M7.500 15h9",
    "target": "M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16zM12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6z", "warn": "M12 4 21 20H3zM12 10v5M12 17.5v.5",
}
ORYX = ("M20.6 30C15 21 12.6 10 14.6 0c1.6 10 4.4 19 8.6 28.6zM27.4 30C33 21 35.4 10 33.4 0c-1.6 10-4.4 19-8.600 28.600z"
        "M15 33 3 28c1.4 5 5 9 11.5 9zM33 33l12-5c-1.400 5-5 9-11.500 9z",
        "M24 28.5 32.5 32c.8 6-1 12-2.7 18L28 61l-4 4-4-4-1.8-11c-1.7-6-3.5-12-2.7-18zM24 33l-3 6 3 13 3-13z"
        "M18.3 37.5l1.700 8 .4-7zM29.7 37.5l-1.700 8-.4-7z")


@lru_cache(maxsize=128)
def outline(box, body, width, height):
    """An SVG drawing at twice its size, so it stays sharp on a scaled screen."""
    pixmap = QPixmap()
    pixmap.loadFromData(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}" width="{width * 2}" height="{height * 2}">'
                        f'{body}</svg>'.encode(), "SVG")
    pixmap.setDevicePixelRatio(2)
    return pixmap


def glyph(key, color, size=20):
    return outline("0 0 24 24", f'<path d="{ICONS[key]}" fill="none" stroke="{color}" stroke-width="1.6" '
                   'stroke-linecap="round" stroke-linejoin="round"/>', size, size)


def icon(key, active=False):
    return QIcon(glyph(key, COLORS["text"] if active else COLORS["text_dim"]))


def brand(height=36):
    """The oryx, in the ink of the current appearance."""
    horns, head = ORYX
    return outline("0 0 48 66", f'<g fill="{COLORS["text"]}"><path d="{horns}"/><path fill-rule="evenodd" d="{head}"/></g>',
                   round(height * 48 / 66), height)


def mark(size):
    """The Sx mark (the .ico's 48 px entry) at `size` logical px, whatever the screen scale."""
    pixmap = QIcon(str(UI_ASSETS / "stintoryx.ico")).pixmap(QSize(48, 48), 1.0)
    pixmap.setDevicePixelRatio(48 / size)
    return pixmap


# Width of the family per role: figures stand tall and narrow, the name runs wide.
WIDTHS = {"Brand": 118, "Title": 106, "NowWord": 112, "BestLap": 78, "Delta": 92, "Headline": 104, "Reading": 82,
          "StateTitle": 104, "Number": 88, "Figure": 92}


def label(text="", role="", wrap=False):
    widget = QLabel(ui(text))
    if role in WIDTHS:
        widget.setFont(face(14, width=WIDTHS[role]))          # the sheet sets size and weight; the width axis only exists here
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(wrap)
    widget.setObjectName(role)
    return widget


def action(text, callback, kind="Quiet", glyph=None):
    button = QPushButton(ui(text))
    button.setObjectName(kind)
    if glyph:
        button.setIcon(icon(glyph))
        button.setIconSize(QSize(18, 18))
    button.clicked.connect(callback)
    return button


def glass_menu(menu):
    """Rounded corners need a window without its own frame or square shadow."""
    menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
    menu.setAttribute(Qt.WA_TranslucentBackground)
    return menu


def menu_button(text):
    button = QToolButton()
    button.setObjectName("Menu")
    button.setText(ui(text))
    button.setAccessibleName(ui(text))
    button.setPopupMode(QToolButton.InstantPopup)
    button.setMenu(glass_menu(QMenu(button)))
    return button


def panel(role="Paper", *, horizontal=False, pad=15, gap=9):
    surface = QFrame()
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


class NextStep(Pane):
    """The one thing to do next: an instruction, its reason and at most two actions."""

    def __init__(self, primary, quiet):
        super().__init__(pad=18, gap=6)
        self.box = QBoxLayout(QBoxLayout.TopToBottom)
        self.box.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(6)
        words.addWidget(label("Siguiente paso", "Caption"))
        self.text = label("", "NowText", True)
        self.reason = label("", "Caption", True)
        words.addWidget(self.text)
        words.addWidget(self.reason)
        self.box.addLayout(words, 1)
        self.box.addWidget(primary)
        self.box.addWidget(quiet)
        self.lay.addLayout(self.box)

    def spread(self, wide):
        """Across the page on a small window; a column otherwise."""
        self.box.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)

    def say(self, text, reason=""):
        self.text.setText(text)
        self.reason.setText(reason)
        self.reason.setVisible(bool(reason))


class Horizon(QWidget):
    """A state told by the shape of the horizon line, so it never depends on colour alone."""
    STATES = ("empty", "loading", "partial", "error", "no_signal", "stale", "locked")
    HILLS = ((0, 0), (.10, .62), (.21, .92), (.31, .62), (.41, .04), (.50, .60), (.62, .96), (.72, .66), (.82, .08),
             (.91, .52), (1, .74))

    def __init__(self, state="empty"):
        super().__init__()
        self.state = state
        self.setFixedHeight(76)
        self.setMinimumWidth(180)

    def set_state(self, state):
        if state != self.state:
            self.state = state
            self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, base, state = self.width() - 2, self.height() - 20, self.state

        def hills(start, end, color):
            points = [(x, y) for x, y in self.HILLS if start < x < end]
            for edge in (start, end):
                a, b = next((a, b) for a, b in zip(self.HILLS, self.HILLS[1:]) if a[0] <= edge <= b[0])
                points.append((edge, a[1] + (b[1] - a[1]) * (edge - a[0]) / (b[0] - a[0])))
            points.sort()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COLORS[color]))
            p.drawPolygon(QPolygonF([QPointF(1 + start * w, base), *(QPointF(1 + x * w, base - y * (base - 6)) for x, y in points),
                                     QPointF(1 + end * w, base)]))

        def line(start, end, color, width=2., dots=False):
            pen = QPen(QColor(COLORS[color]), width)
            if dots:
                pen.setDashPattern((1.5, 3.5))
            p.setPen(pen)
            p.drawLine(QPointF(1 + start * w, base), QPointF(1 + end * w, base))

        if state == "empty":
            line(0, 1, "control")
        elif state == "loading":                     # no percentage: the reader does not report one
            line(0, 1, "border", 4)
            line(0, .34, "text", 4)
        elif state == "partial":
            hills(0, .36, "terrain")
            hills(.66, 1, "terrain")
            line(0, .36, "text")
            line(.66, 1, "text")
            line(.36, .66, "accent", 2.4, dots=True)
        elif state == "error":
            hills(0, .45, "border")
            line(0, .45, "text")
            p.setPen(QPen(QColor(COLORS["err"]), 3))
            p.drawLine(QPointF(1 + .45 * w, base), QPointF(1 + .45 * w + 14, base + 16))
            line(.56, 1, "err", 3)
        elif state == "no_signal":
            line(0, 1, "text_dim", 2.4, dots=True)
        elif state == "stale":
            hills(0, .76, "border")
            line(0, .76, "text_dim")
            line(.76, 1, "text_dim", 2, dots=True)
        elif state == "locked":
            line(0, .43, "control")
            line(.57, 1, "control")
            p.setPen(QPen(QColor(COLORS["text"]), 2))
            p.setBrush(Qt.NoBrush)
            x = 1 + w / 2
            p.drawRoundedRect(QPointF(x, 0).x() - 12, base - 12, 24, 20, 4, 4)
            p.drawArc(round(x - 8), round(base - 27), 16, 28, 0, 180 * 16)
        p.end()
