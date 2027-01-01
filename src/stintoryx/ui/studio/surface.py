"""The graphite stage behind the window and the panes of dark glass over it.

Both are pictures baked once per window size: a pane shows its own piece of the frosted copy, so nothing is blurred
while the window is in use. The other appearances paint the same widgets as flat surfaces.
"""
import os

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from . import skin
from .skin import COLORS

DEEP = QImage.Format_RGBX64          # 16 bits a channel: with 8 the soft gradient would come out in steps
SHARE = 6                             # the light is drawn this much smaller, and enlarging it back softens it
# Beams of light in shares of the window: start, control point and end of the curve, thickness, strength
BEAMS = ((-.05, .62, .42, -.12, 1.1, .12, .20, .19), (.10, 1.05, .60, .42, 1.1, .52, .16, .13),
         (.45, -.05, .75, .30, 1.1, .20, .10, .10))
RADIUS = 16
BEVEL = 7                             # pixels of the pane's edge that bend the light
SHADOW = 16                           # reach of the shadow under a floating pane


def smooth(image, width, height):
    return image.scaled(max(1, round(width)), max(1, round(height)), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def soften(image, width, height, small=9):
    """Blur by shrinking and then doubling back in steps: a single large enlargement would show its pixels."""
    image = smooth(image, width / small, height / small)
    while image.width() * 2 < width:
        image = smooth(image, image.width() * 2, image.height() * 2)
    return smooth(image, width, height)


def light(width, height):
    """The window's own light, small and already soft."""
    w, h = max(40, width // SHARE), max(30, height // SHARE)
    image = QImage(w, h, DEEP)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    ground = QLinearGradient(0, 0, w * .7, h)
    for at, color in ((0, "#1b1f24"), (.5, "#101316"), (1, "#08090b")):
        ground.setColorAt(at, QColor(color))
    p.fillRect(image.rect(), ground)
    p.setPen(Qt.NoPen)
    for x0, y0, cx, cy, x1, y1, thick, strength in BEAMS:
        glow = QLinearGradient(x0 * w, 0, x1 * w, 0)
        for at, share in ((0, 0), (.45, strength), (1, 0)):
            glow.setColorAt(at, QColor(214, 224, 236, round(255 * share)))
        beam = QPainterPath(QPointF(x0 * w, y0 * h))
        beam.quadTo(cx * w, cy * h, x1 * w, y1 * h)
        beam.lineTo(x1 * w, (y1 + thick) * h)
        beam.quadTo(cx * w, (cy + thick * .3) * h, x0 * w, (y0 + thick * .2) * h)
        p.fillPath(beam, glow)
    p.end()
    return soften(soften(image, w, h), w, h)


def grain(size=128):
    """A few levels of noise: it hides the steps an 8-bit screen shows in a dark gradient."""
    noise = QImage(bytes(value % 9 for value in os.urandom(size * size)), size, size, size, QImage.Format_Alpha8)
    tile = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    tile.fill(QColor("#c8d2de"))
    p = QPainter(tile)
    p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    p.drawImage(0, 0, noise)
    p.end()
    return QPixmap.fromImage(tile)


class Stage(QWidget):
    """The window's background. While resizing it stretches the stored picture and bakes once the size settles."""

    def __init__(self):
        super().__init__()
        self.setObjectName("RootFrame")
        self.picture = self.frost = None
        self.baked = QSize()
        self.floating = ()                                # panes that cast a shadow on it
        self.settle = QTimer(self)
        self.settle.setSingleShot(True)
        self.settle.setInterval(120)
        self.settle.timeout.connect(self.bake)

    def bake(self):
        scale = min(2, self.devicePixelRatioF())
        width, height = max(1, round(self.width() * scale)), max(1, round(self.height() * scale))
        soft = light(self.width(), self.height())
        w, h = soft.width(), soft.height()
        bright = QImage(soft.size(), DEEP)
        p = QPainter(bright)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        wide = QRectF(-w * .04, -h * .04, w * 1.08, h * 1.08)
        p.drawImage(wide, soft)
        p.setCompositionMode(QPainter.CompositionMode_Plus)
        p.setOpacity(.5)
        p.drawImage(wide, soft)
        p.end()
        self.picture = self.finish(soft, width, height, SHARE * scale)
        self.picture.setDevicePixelRatio(scale)
        self.frost = self.finish(bright, self.width(), self.height(), SHARE)
        self.baked = self.size()
        self.update()

    @staticmethod
    def finish(image, width, height, small):
        picture = QPixmap.fromImage(soften(image, width, height, small))
        p = QPainter(picture)
        p.drawTiledPixmap(picture.rect(), grain())
        p.end()
        return picture

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.picture is not None and self.size() != self.baked:
            self.settle.start()

    def paintEvent(self, event):
        p = QPainter(self)
        if skin.is_glass():
            if self.picture is None:
                self.bake()
            p.drawPixmap(self.rect(), self.picture)
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(Qt.NoBrush)
            for pane in self.floating:
                shape = QRectF(pane.geometry()).translated(0, 3)
                if not shape.adjusted(-SHADOW, -SHADOW, SHADOW, SHADOW).intersects(QRectF(event.rect())):
                    continue
                for k in range(SHADOW):
                    p.setPen(QPen(QColor(0, 0, 0, round(74 * (1 - k / SHADOW) ** 2)), 1.4))
                    p.drawRoundedRect(shape.adjusted(-k, -k, k, k), pane.radius + k, pane.radius + k)
        else:
            p.fillRect(self.rect(), QColor(COLORS["bg"]))
        p.end()


def ramp(start, end, stops):
    """A gradient of white (or, below zero, black) light."""
    wash = QLinearGradient(start, end)
    for share, alpha in stops:
        tone = 255 if alpha >= 0 else 0
        wash.setColorAt(share, QColor(tone, tone, tone, round(abs(alpha))))
    return QBrush(wash)


def optics(p, box, radius, bevel=BEVEL, strength=1.):
    """What makes it read as a thick piece of glass: the edge gathers light at two opposite corners and darkens between."""
    p.setBrush(Qt.NoBrush)
    for k in range(bevel):
        fade = strength * (1 - k / bevel) ** 2
        inner = box.adjusted(k + .5, k + .5, -k - .5, -k - .5)
        p.setPen(QPen(ramp(box.topLeft(), box.bottomRight(),
                           ((0, 46 * fade), (.3, 15 * fade), (.62, 5 * fade), (1, 30 * fade))), 1))
        p.drawRoundedRect(inner, max(1, radius - k), max(1, radius - k))
    rim = box.adjusted(.5, .5, -.5, -.5)
    p.setPen(QPen(ramp(rim.topLeft(), rim.bottomLeft(), ((0, 96 * strength), (.3, 34 * strength), (.75, 20 * strength),
                                                        (1, 52 * strength))), 1))
    p.drawRoundedRect(rim, radius, radius)
    glint = min(box.width() * .5, 460)                                # one short reflection on the upper edge
    p.setPen(QPen(ramp(QPointF(box.left() + radius, 0), QPointF(box.left() + radius + glint, 0),
                       ((0, 0), (.3, 150 * strength), (1, 0))), 1))
    p.drawLine(QPointF(box.left() + radius, box.top() + .5), QPointF(box.left() + radius + glint, box.top() + .5))


class Pane(QFrame):
    """A pane of glass. `lay` holds its content. `deep` is the darker one, for charts and data."""

    def __init__(self, *, horizontal=False, pad=18, gap=10, radius=RADIUS, deep=False):
        super().__init__()
        self.radius, self.deep = radius, deep
        self.lens = self.lens_key = None
        self.lay = QHBoxLayout(self) if horizontal else QVBoxLayout(self)
        self.lay.setContentsMargins(pad, pad - 3, pad, pad - 2)
        self.lay.setSpacing(gap)

    def optic(self):
        """Body and edges of the glass, drawn once per size."""
        scale = min(2, self.devicePixelRatioF())
        key = (self.width(), self.height(), scale)
        if key != self.lens_key:
            lens = QPixmap(max(1, round(self.width() * scale)), max(1, round(self.height() * scale)))
            lens.setDevicePixelRatio(scale)
            lens.fill(Qt.transparent)
            p = QPainter(lens)
            p.setRenderHint(QPainter.Antialiasing)
            box = QRectF(0, 0, self.width(), self.height())
            shape = QPainterPath()
            shape.addRoundedRect(box.adjusted(.5, .5, -.5, -.5), self.radius, self.radius)
            if self.deep:
                p.fillPath(shape, QColor(5, 7, 9, 196))
            else:
                p.fillPath(shape, ramp(box.topLeft(), QPointF(box.width() * .3, box.height()), ((0, 26), (.4, 9), (1, 3))))
                p.fillPath(shape, ramp(box.topLeft(), box.bottomLeft(), ((0, 0), (.3, -8), (1, -58))))
            optics(p, box, self.radius, 4 if self.deep else BEVEL, .62 if self.deep else 1.)
            p.end()
            self.lens, self.lens_key = lens, key
        return self.lens

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(.5, .5, self.width() - 1, self.height() - 1), self.radius, self.radius)
        stage = self.parentWidget()
        while stage is not None and not isinstance(stage, Stage):
            stage = stage.parentWidget()
        if not skin.is_glass() or stage is None or stage.frost is None:
            p.fillPath(shape, QColor(COLORS["bg_input" if self.deep else "bg_panel"]))
            p.setPen(QPen(QColor(COLORS["border"]), 1))
            p.drawPath(shape)
            p.end()
            return
        at = self.mapTo(stage, QPointF(0, 0))
        glass = QBrush(stage.frost)
        glass.setTransform(QTransform(stage.width() / stage.frost.width(), 0, 0, stage.height() / stage.frost.height(),
                                      -at.x(), -at.y()))
        p.fillPath(shape, glass)
        p.drawPixmap(0, 0, self.optic())
        p.end()


def lozenge(p, box, radius, strength=1.):
    """The raised piece of glass that marks the current choice."""
    shape = QPainterPath()
    shape.addRoundedRect(box, radius, radius)
    p.fillPath(shape, ramp(box.topLeft(), box.bottomLeft(), ((0, 44 * strength), (.5, 24 * strength), (1, 15 * strength))))
    optics(p, box, radius, 3, 1.1 * strength)


class Glide:
    """Moves a lozenge to the checked button of a group. The target is read when painting, so it follows any relayout."""
    animate = True

    def follow(self, group):
        self.group, self.origin = group, None
        self.motion = QVariantAnimation(self)
        self.motion.setDuration(190)
        self.motion.setStartValue(0.)
        self.motion.setEndValue(1.)
        self.motion.setEasingCurve(QEasingCurve.OutCubic)
        self.motion.valueChanged.connect(lambda _v: self.update())
        group.buttonToggled.connect(self._moved)

    def _moved(self, button, on):
        if not on:
            self.origin = QRectF(button.geometry())
        elif self.animate and self.origin is not None and self.isVisible():
            self.motion.stop()
            self.motion.start()
        self.update()

    def spot(self):
        button = self.group.checkedButton()
        if button is None or not button.isVisibleTo(self):
            return None
        end = QRectF(button.geometry())
        if self.motion.state() != QVariantAnimation.Running or self.origin is None:
            return end
        done, start = self.motion.currentValue(), self.origin
        return QRectF(start.x() + (end.x() - start.x()) * done, start.y() + (end.y() - start.y()) * done,
                      start.width() + (end.width() - start.width()) * done, start.height() + (end.height() - start.height()) * done)


class Rail(Glide, Pane):
    """The navigation, a pane floating over the stage."""

    def __init__(self):
        super().__init__(pad=0, gap=2, radius=22)
        self.setObjectName("Rail")
        self.follow(QButtonGroup(self))

    def paintEvent(self, event):
        super().paintEvent(event)
        spot = self.spot() if skin.is_glass() else None   # the other appearances mark it in their own sheet
        if spot is None:
            return
        spot.adjust(10, 0, -10, 0)                        # the side margin the sheet gives every item
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        brand = QColor(COLORS["brand"])
        lozenge(p, spot, 13)
        glow = QLinearGradient(spot.topLeft(), QPointF(spot.left() + min(110, spot.width()), spot.top()))
        for share, alpha in ((0, 92), (.35, 34), (1, 0)):
            glow.setColorAt(share, QColor(brand.red(), brand.green(), brand.blue(), alpha))
        shape = QPainterPath()
        shape.addRoundedRect(spot.adjusted(1, 1, -1, -1), 12, 12)
        p.fillPath(shape, glow)
        p.setPen(Qt.NoPen)
        p.setBrush(brand)
        p.drawRoundedRect(QRectF(spot.left() + 5, spot.center().y() - 9, 3, 18), 1.5, 1.5)
        p.end()


class Segments(Glide, QFrame):
    """A row of choices in one capsule; the current one is a raised piece of glass."""

    def __init__(self, exclusive=True):
        super().__init__()
        self.setObjectName("Segments")
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(3, 3, 3, 3)
        self.lay.setSpacing(2)
        group = QButtonGroup(self)
        group.setExclusive(exclusive)
        self.follow(group)

    def add(self, button, index=-1):
        button.setObjectName("Switch")
        button.setCheckable(True)
        self.group.addButton(button, index)
        self.lay.addWidget(button)
        return button

    def paintEvent(self, _event):
        if not skin.is_glass():                           # the other appearances underline the current one
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(box.adjusted(.5, .5, -.5, -.5), 13, 13)
        p.fillPath(shape, QColor(4, 6, 8, 150))
        p.setPen(QPen(ramp(box.topLeft(), box.bottomLeft(), ((0, -110), (.5, 14), (1, 44))), 1))
        p.drawPath(shape)
        spot = self.spot()
        if spot is not None:
            lozenge(p, spot, 10)
        p.end()
