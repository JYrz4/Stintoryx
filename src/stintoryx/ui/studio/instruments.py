"""Read-only views of accredited ranges, aligned manoeuvres and strategy results."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .skin import COLORS
from .texts import ui


def begin(widget, ink="text_dim"):
    p = QPainter(widget)
    p.setRenderHint(QPainter.Antialiasing)
    p.fillRect(widget.rect(), QColor(COLORS["bg_input"]))
    p.setFont(QFont("Bahnschrift", 9))
    p.setPen(QColor(COLORS[ink]))
    return p


class SetupRange(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.bounds = None
        self.setMinimumHeight(64)
        self.setAccessibleName(ui("Holgura acreditada"))
        self.hide()

    def bind(self, limits=None):
        self.bounds = limits if limits and limits.get("headroom") else None
        self.setVisible(self.bounds is not None)
        self.update()

    def paintEvent(self, _event):
        if self.bounds is None:
            return
        p = begin(self)
        lo, hi = self.bounds["min"], self.bounds["max"]
        base, target = self.bounds["current"], self.bounds["target"]
        left, right, y = 14., max(15., self.width() - 14.), 37.

        def position(value):
            return left + (value - lo) / (hi - lo) * (right - left)

        p.drawText(QRectF(left, 4, right - left, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   ui("Margen desde la base · {lower} hacia abajo · {upper} hacia arriba",
                      lower=base - lo, upper=hi - base))
        p.setPen(QPen(QColor(COLORS["border"]), 4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(left, y), QPointF(right, y))
        if target is not None and lo <= target <= hi:
            p.setPen(QPen(QColor(COLORS["accent"]), 4, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(position(base), y), QPointF(position(target), y))
        p.setBrush(QColor(COLORS["bg_input"]))
        p.setPen(QPen(QColor(COLORS["text"]), 1.6))
        p.drawEllipse(QPointF(position(base), y), 5, 5)
        p.drawText(QRectF(left, 46, right - left, 14), Qt.AlignLeft, str(lo))
        p.drawText(QRectF(left, 46, right - left, 14), Qt.AlignRight, str(hi))
        p.end()


class Maneuvers(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows = ()
        self.setAccessibleName(ui("Diferencia de velocidad mínima en maniobras emparejadas"))
        self.hide()

    def bind(self, comparison=None):
        matched = (comparison or {}).get("matched_maneuvers", ())
        self.rows = tuple((row["A"], row["B"], row["deltas"]["min_kmh"])
                          for row in matched if "min_kmh" in row["deltas"])[:8]
        self.setMinimumHeight(31 + 21 * len(self.rows))
        self.setVisible(bool(self.rows))
        self.update()

    def paintEvent(self, _event):
        if not self.rows:
            return
        p = begin(self)
        w = float(self.width())
        left, right = w * .33, w - 63.
        zero = (left + right) / 2
        radius = max(0., (right - left) / 2)
        scale = max(1., *(abs(delta) for _, _, delta in self.rows))
        p.drawText(QRectF(12, 5, w - 24, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   ui("Velocidad mínima · B − A · km/h"))
        p.setPen(QPen(QColor(COLORS["border"]), 1))
        p.drawLine(QPointF(zero, 30), QPointF(zero, self.height() - 4))
        for index, (a, b, delta) in enumerate(self.rows):
            y = 38 + index * 21
            label = p.fontMetrics().elidedText(f"{a} → {b}", Qt.ElideRight, max(0, int(left - 14)))
            p.setPen(QColor(COLORS["text_dim"]))
            p.drawText(QPointF(12, y + 4), label)
            p.setPen(QPen(QColor(COLORS["info"]), 3, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(zero, y), QPointF(zero + radius * delta / scale, y))
            p.setPen(QColor(COLORS["text"]))
            p.drawText(QRectF(w - 58, y - 8, 48, 16), Qt.AlignRight, f"{delta:+g}")
        p.end()


class Stints(QWidget):
    def __init__(self, parent, name):
        super().__init__(parent)
        self.name = name
        self.series = ()
        self.timed = False
        self.active = ""
        self.setMinimumHeight(78)
        self.setAccessibleName(ui("Distribución de stints y paradas"))

    def bind(self, result=None, simulation=None, selected=""):
        self.timed = simulation is not None
        self.active = selected
        if simulation is not None:
            rows = []
            for name, plan in simulation.plans:
                stops = {stop.stop: stop.total_s for stop in plan.stops}
                rows.append((name, tuple((s.stint, s.drive_s, stops.get(s.stint, 0.))
                                        for s in plan.stints if s.drive_s > 0)))
            self.series = tuple(rows)
        elif result is not None:
            self.series = tuple((name, tuple((s.number, s.laps, 0.) for s in stints))
                                for name, stints in result.options)
        else:
            self.series = ()
        self.setMinimumHeight(109 if self.series else 67)
        self.update()

    def paintEvent(self, _event):
        p = begin(self)
        w = float(self.width())
        if not self.series:
            p.drawText(QRectF(12, 0, w - 24, self.height()), Qt.AlignVCenter | Qt.TextWordWrap,
                       ui("Calcula un plan para situar stints y paradas."))
            p.end()
            return
        header = ui("Tiempo simulado · min") if self.timed else ui("Presupuesto · vueltas equivalentes")
        p.drawText(QPointF(12, 19), header)
        maximum = max(1, *(sum(length + pit for _, length, pit in row) for _, row in self.series))
        scale = max(1, w - 24) / maximum
        for index, (name, row) in enumerate(self.series):
            top = 33. + index * 35.
            x = 12.
            for i, (number, length, pit) in enumerate(row):
                size = length * scale
                box = QRectF(x, top + 10, max(0, size - 1), 12)
                ink = COLORS["accent"] if name == self.active else COLORS["info"]
                p.fillRect(box, QColor(COLORS["bg_hover"]))
                p.setPen(QPen(QColor(ink), 1.3))
                p.drawLine(box.topLeft(), box.topRight())
                if size >= 44:
                    p.setPen(QColor(COLORS["text_dim"]))
                    p.drawText(QPointF(x + 3., top + 7.), f"S{number}")
                x += size
                if pit > 0 or not self.timed and i < len(row) - 1:
                    p.setPen(QPen(QColor(COLORS["warn"]), 1.5))
                    p.drawLine(QPointF(x, top + 9), QPointF(x, top + 26))
                x += pit * scale
            p.setPen(QColor(COLORS["text_dim"]))
            suffix = f" · {sum(length + pit for _, length, pit in row) / 60:.1f} min" if self.timed else ""
            p.drawText(QRectF(12, top + 24, w - 24, 13), Qt.AlignRight, self.name(name) + suffix)
        p.end()
