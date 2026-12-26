"""Derives every Stintoryx brand file from the ONE approved picture, assets/brand/stintoryx-approved-2026-12-02.png.
Nothing is drawn: the background is cut out, and the icons are crops of the approved character and of his Sx patch
(the simplified mark for small sizes). Qt only. Run: python scripts/make_icon.py"""
import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QTransform

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'assets' / 'brand' / 'stintoryx-approved-2026-12-02.png'
TILE = QColor('#0d2a2c')                       # the badge's own dark green
HEAD = QRect(432, 18, 438, 438)                 # goggles, horns and face
POCKET, GLINT = (480, 48), QRect(1176, 584, 28, 22)   # background between the horns; a glint across the outline
PATCH = QPointF(378, 398)                      # the Sx patch on the sleeve: an ellipse, 51 x 38, tilted
PATCH_RADII, PATCH_TILT = (47.5, 36.0), -12.0


def cutout(img: QImage) -> QImage:
    """The picture without its flat background: flood from the border, then the outline's own antialiasing."""
    img = img.convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()
    px = [[img.pixelColor(x, y).getRgb()[:3] for x in range(w)] for y in range(h)]
    back = px[0][0]
    far = lambda c: max(abs(a - b) for a, b in zip(c, back))
    outside = [bytearray(w) for _ in range(h)]
    stack = [(x, y) for x in range(w) for y in (0, h - 1)] + [(x, y) for y in range(h) for x in (0, w - 1)]
    stack.append(POCKET)
    while stack:                               # strict: the white glints that cross the outline must not let it in
        x, y = stack.pop()
        if 0 <= x < w and 0 <= y < h and not outside[y][x] and far(px[y][x]) < 12 and not GLINT.contains(x, y):
            outside[y][x] = 1
            stack += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
    for _ in range(4):                         # then a few pixels of soft edge, never the width of the outline
        ring = [(x, y) for y in range(h) for x in range(w) if not outside[y][x] and far(px[y][x]) < 60 and not GLINT.contains(x, y) and any(
            0 <= x + i < w and 0 <= y + j < h and outside[y + j][x + i] for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1)))]
        for x, y in ring:
            outside[y][x] = 1
    for y in range(h):
        for x in range(w):
            if outside[y][x]:
                img.setPixelColor(x, y, QColor(0, 0, 0, 0))
                continue
            near = any(0 <= x + i < w and 0 <= y + j < h and outside[y + j][x + i]
                       for i in (-2, -1, 0, 1, 2) for j in (-2, -1, 0, 1, 2))
            if near:                           # edge pixel = mix of background and the dark outline: undo the mix
                c = px[y][x]
                a = min(1.0, max(0.0, (sum(back) - sum(c)) / (sum(back) - 3 * 24)))
                if a < 1.0:
                    fix = [min(255, max(0, round((v - (1 - a) * b) / a))) if a > 0.02 else 0 for v, b in zip(c, back)]
                    img.setPixelColor(x, y, QColor(*fix, round(a * 255)))
    return img


def canvas(size):
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    return img, p


def head_icon(logo: QImage, size: int) -> QImage:
    img, p = canvas(512)
    path = QPainterPath()
    path.addRoundedRect(QRectF(8, 8, 496, 496), 108, 108)
    p.fillPath(path, TILE)
    p.setClipPath(path)
    p.drawImage(QRectF(8, 8, 496, 496), logo, QRectF(HEAD))
    p.end()
    return img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def patch_icon(source: QImage, size: int) -> QImage:
    """The Sx patch alone, its ellipse brought to a circle that fills the icon."""
    img, p = canvas(512)
    path = QPainterPath()
    path.addEllipse(QRectF(6, 6, 500, 500))
    p.setClipPath(path)
    t = QTransform()
    t.translate(256, 256)
    t.rotate(PATCH_TILT)
    t.scale(250 / PATCH_RADII[0], 250 / PATCH_RADII[1])
    t.rotate(-PATCH_TILT)
    t.translate(-PATCH.x(), -PATCH.y())
    p.setTransform(t)
    p.drawImage(0, 0, source)
    p.end()
    return img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def png(img: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    assert img.save(buffer, 'PNG')
    return bytes(buffer.data())


def write_ico(path: Path, images) -> None:
    """A multi-size .ico (PNG entries): Qt's own writer stores one size only."""
    blobs = [(i.width(), png(i)) for i in images]
    head, offset = struct.pack('<HHH', 0, 1, len(blobs)), 6 + 16 * len(blobs)
    for size, blob in blobs:
        head += struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    path.write_bytes(head + b''.join(b for _, b in blobs))


if __name__ == '__main__':
    app = QGuiApplication(sys.argv)
    source = QImage(str(SOURCE))
    assert not source.isNull(), SOURCE
    logo = cutout(source)
    icons = [patch_icon(source, n) for n in (16, 20, 24, 32, 48)] + [head_icon(logo, n) for n in (64, 128, 256)]
    write_ico(ROOT / 'packaging' / 'stintoryx.ico', icons)
    write_ico(ROOT / 'assets' / 'ui' / 'stintoryx.ico', icons)
    assert logo.save(str(ROOT / 'assets' / 'brand' / 'stintoryx-logo.png'))
    assert head_icon(logo, 138).save(str(ROOT / 'packaging' / 'wizard-small.png'))
    print('ok')
