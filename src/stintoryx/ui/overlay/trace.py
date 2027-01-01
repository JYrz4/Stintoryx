"""A graph line that grows in place: each frame adds only the new samples instead of rebuilding every point.

Points are kept in pixels from a fixed instant and the painter is shifted as time passes. Samples are grouped in
buckets of consecutive sample numbers and every bucket keeps its lowest and highest value, so short peaks are never
dropped and the kept points do not change (shimmer) while the graph scrolls.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF
from PySide6.QtGui import QPolygonF

FLAT = 0.05          # px: a run this level needs only its two ends


class Trace:
    def __init__(self):
        self.lines: list[QPolygonF] = []         # one per stretch without a loss of signal
        self._bucket = None
        self._low = self._high = self._last = None

    def add(self, bucket: int, x: float, y: float) -> None:
        """Add one sample; NaN ends the current line."""
        if y != y:
            self.cut()
            return
        point = (x, y)
        if self._last is None:
            self.lines.append(QPolygonF([QPointF(x, y)]))
        if bucket != self._bucket:
            self._keep_bucket()
            self._bucket, self._low, self._high = bucket, point, point
        elif y < self._low[1]:
            self._low = point
        elif y > self._high[1]:
            self._high = point
        self._last = point

    def _keep_bucket(self) -> None:
        if self._bucket is not None:
            for point in sorted((self._low, self._high)):
                self._keep(*point)

    def _keep(self, x, y) -> None:
        line = self.lines[-1]
        size = line.size()
        if x <= line[size - 1].x():
            return                               # the same sample was both ends, or it opened the line
        if size > 1 and abs(line[size - 1].y() - y) < FLAT and abs(line[size - 2].y() - y) < FLAT:
            line.removeLast()
        line.append(QPointF(x, y))

    def cut(self) -> None:
        if self._last is not None:
            self._keep_bucket()
            self._keep(*self._last)
            self._bucket = self._last = None

    def trim(self, left: float) -> None:
        """Forget what has scrolled out, except the point that enters the graph from the left."""
        while self.lines and (len(self.lines) > 1 or self._last is None) \
                and self.lines[0][self.lines[0].size() - 1].x() < left:
            del self.lines[0]
        if self.lines:
            line = self.lines[0]
            while line.size() > 1 and line[1].x() <= left:
                line.removeFirst()

    def last_point(self) -> tuple | None:
        """The newest point drawn: the live one, or where the signal was lost."""
        if self._last is not None:
            return self._last
        if not self.lines:
            return None
        point = self.lines[-1][self.lines[-1].size() - 1]
        return point.x(), point.y()

    def draw(self, painter, *, floor: float | None = None) -> None:
        """Draw the lines, or with `floor` the areas between them and that height."""
        open_line = self.lines[-1] if self._last is not None else None
        for line in self.lines:
            size = line.size()
            if line is open_line:                # the unfinished bucket, only for this frame
                for x, y in (*sorted((self._low, self._high)), self._last):
                    line.append(QPointF(x, y))
            if line.size() > 1:
                if floor is None:
                    painter.drawPolyline(line)
                else:
                    line.append(QPointF(line[line.size() - 1].x(), floor))
                    line.append(QPointF(line[0].x(), floor))
                    painter.drawPolygon(line)
            line.resize(size)
