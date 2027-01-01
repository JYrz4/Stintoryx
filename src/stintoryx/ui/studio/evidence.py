"""How the engineer's station shows what each statement is worth: a mark, a word and a colour for every kind.

The marks differ in shape, so a hypothesis is never told from a measurement by its colour alone.
"""
from functools import lru_cache
import re

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .parts import action, label
from .skin import COLORS

KINDS = {"measured": ("Medido", "text"), "calculated": ("Calculado", "info"), "said": ("Sensación", "text_dim"),
         "rule": ("Regla general", "text"), "hypothesis": ("Hipótesis", "warn"), "expected": ("Efecto esperado", "warn"),
         "validated": ("Resultado validado", "ok"), "na": ("No disponible", "text_dim"), "model": ("Modelo local", "text_dim")}
# The labels the engine writes in front of its lines, in both languages.
WRITTEN = {"MEDIDO": "measured", "MEASURED": "measured", "CALCULADO": "calculated", "CALCULATED": "calculated",
           "DIAGNÓSTICO": "calculated", "DIAGNOSIS": "calculated", "ESTIMADO": "calculated", "ESTIMATED": "calculated",
           "SUBJETIVO": "said", "SUBJECTIVE": "said", "SENSACIÓN / ANOTADO": "said", "REPORTED / NOTED": "said",
           "DECLARADO": "said", "DECLARED": "said", "HIPÓTESIS": "hypothesis", "HYPOTHESIS": "hypothesis",
           "PRUEBA PROPUESTA (HIPÓTESIS)": "hypothesis", "PROPOSED TEST (HYPOTHESIS)": "hypothesis",
           "SUPUESTO": "hypothesis", "ASSUMPTION": "hypothesis", "REGLA RESPALDADA": "rule", "BACKED RULE": "rule",
           "NO DISPONIBLE": "na", "NOT AVAILABLE": "na"}
LABEL = re.compile(r"^(?:[-•]\s*)?(" + "|".join(re.escape(w) for w in sorted(WRITTEN, key=len, reverse=True))
                   + r")(?: · |: | (?=[A-ZÁÉÍÓÚÑ]))")
RULE = re.compile(r"^(?:REGLA|RULE) \(([^)]+)\): (.*)$", re.S)


def read(line):
    """(kind, text) of a line of the engine; kind None where it only guides."""
    line = line.strip()
    general = RULE.match(line)
    if general:
        return "rule", f"{general.group(1).capitalize()}: {general.group(2)}"
    found = LABEL.match(line)
    return (WRITTEN[found.group(1)], line[found.end():]) if found else (None, line)


def read_all(lines):
    """A list under a calculated heading is calculated too; the engine only writes it once."""
    rows = []
    for line in lines:
        kind, words = read(line)
        if kind is None and re.search(r"\((?:CALCULADO|CALCULATED)\b", words) or words.startswith("· ") and rows and rows[-1][0]:
            kind = "calculated"
        rows.append((kind, words.removeprefix("· ")))
    return rows


def quiet(words):
    """A label the engine writes in capitals, as an ordinary beginning of a sentence."""
    return re.sub(r"^[^a-zà-ÿ:]{4,}(?=:|$)", lambda m: m.group().capitalize(), words)


@lru_cache(maxsize=64)
def sign(kind, color):
    pixmap = QPixmap(24, 24)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.Antialiasing)
    ink, box = QColor(color), QRectF(1.5, 1.5, 9, 9)
    p.setPen(QPen(ink, 1.5, Qt.DashLine if kind == "na" else Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if kind in ("measured", "calculated", "said"):
        p.setBrush(ink)
    if kind == "measured":
        p.drawRect(box.adjusted(.5, .5, -.5, -.5))
    elif kind == "calculated":
        p.drawPolygon(QPolygonF([QPointF(6, 1), QPointF(11, 6), QPointF(6, 11), QPointF(1, 6)]))
    elif kind in ("said", "hypothesis"):
        p.drawEllipse(box)
    elif kind == "expected":
        p.drawPolygon(QPolygonF([QPointF(6, 1.5), QPointF(10.8, 10), QPointF(1.2, 10)]))
    elif kind == "validated":
        p.drawPolyline(QPolygonF([QPointF(1.5, 6.5), QPointF(4.8, 9.8), QPointF(10.5, 2.5)]))
    elif kind == "rule":
        p.drawLine(QPointF(1.5, 4), QPointF(10.5, 4))
        p.drawLine(QPointF(1.5, 8), QPointF(10.5, 8))
    elif kind == "na":
        p.drawLine(QPointF(1, 6), QPointF(11, 6))
    else:
        p.drawRect(box)
    p.end()
    return pixmap


class Tag(QWidget):
    def __init__(self, kind):
        super().__init__()
        word, role = KINDS[kind]
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 4, 0, 0)
        row.setSpacing(7)
        mark = label()
        mark.setPixmap(sign(kind, COLORS[role]))
        name = label(word, "Kind")
        name.setStyleSheet(f"color:{COLORS[role]};")
        row.addWidget(mark)
        row.addWidget(name)
        row.addStretch()


class Lines(QWidget):
    """Statements one under another; those of the same kind share one mark. A row is (kind, text, *(button, callback))."""

    def __init__(self):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(3)
        self.rows = None
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

    def fill(self, rows, force=False):
        rows = [row for row in rows if row[1].strip()]
        if rows == self.rows and not force:
            return
        self.rows = rows
        clear(self.lay)
        last, seen = None, False
        for kind, words, *links in rows:
            if kind and kind != last:
                self.lay.addWidget(Tag(kind))
            seen = seen or kind is not None
            aside = seen and kind is None         # what follows a mark without one is a remark, not more of it
            if aside:
                self.lay.addSpacing(6)
            last = kind
            body = label("", "Caption" if aside else "Body", True)
            words = words.strip()
            body.setText(words[0].upper() + words[1:])
            body.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.lay.addWidget(body)
            for name, callback in links:
                self.lay.addWidget(action(name, callback), 0, Qt.AlignLeft)
        self.setVisible(bool(rows))

    def text(self):
        return "\n".join(row[1] for row in self.rows or ())


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear(item.layout())


def bound(source, mirror):
    """`mirror` shows and changes the same choice as a combo of the engineer's own panel."""
    mirror.setModel(source.model())
    mirror.setAccessibleName(source.accessibleName())

    def chosen(index):
        source.setCurrentIndex(index)
        source.activated.emit(index)
    mirror.activated.connect(chosen)
    mirror.follow = lambda: (mirror.setCurrentIndex(source.currentIndex()), mirror.setEnabled(source.count() > 0))
    return mirror
