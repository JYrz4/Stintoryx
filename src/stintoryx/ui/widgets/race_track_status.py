"""RE-VIS-03: circuit card built only from declared metadata. It never draws a track.

A layout outline needs authenticated geometry (see docs/RE_VIS03_GEOMETRY_SOURCES.md). The card
states which spatial evidence the recording declares and why no outline is shown.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QVBoxLayout

from stintoryx.telemetry import race_visual_context as ctx
from stintoryx.ui.i18n import tr
from stintoryx.ui.theme import COLORS


class RaceTrackStatus(QFrame):
    ROWS = ('circuit', 'layout', 'origin', 'spatial')

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('StatusCard')
        self._meta = None
        self._svm_track = None
        self.setStyleSheet(
            f"QLabel#RaceTrackKey {{ color:{COLORS['text_dim']}; font-size:11px; }}"
            f"QLabel#RaceTrackNote {{ color:{COLORS['text_dim']}; font-size:11px; font-style:italic; }}")
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(4)
        self._title = QLabel()
        self._title.setObjectName('CardLabel')
        self._name = QLabel()
        self._name.setObjectName('CardValue')
        self._name.setWordWrap(True)
        root.addWidget(self._title)
        root.addWidget(self._name)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(2)
        self._keys, self._values = {}, {}
        for row, key in enumerate(self.ROWS):
            k, v = QLabel(), QLabel()
            k.setObjectName('RaceTrackKey')
            for label in (k, v):
                label.setTextFormat(Qt.PlainText)
                label.setWordWrap(True)
            grid.addWidget(k, row, 0, Qt.AlignTop)
            grid.addWidget(v, row, 1)
            self._keys[key], self._values[key] = k, v
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)
        self._note = QLabel()
        self._note.setObjectName('RaceTrackNote')
        self._note.setWordWrap(True)
        self._note.setTextFormat(Qt.PlainText)
        root.addWidget(self._note)
        root.addStretch(1)
        self.refresh()

    def set_metadata(self, meta):
        self._meta = meta if isinstance(meta, dict) else None
        self.refresh()

    def set_svm_track(self, track):
        """Circuit read from a loaded SVM (file content, not a verified session)."""
        self._svm_track = track or None
        self.refresh()

    def state(self):
        return ctx.track(self._meta, self._svm_track)

    def refresh(self, *_):
        s = self.state()
        self._title.setText(tr('race_track.title').upper())
        circuit = s['circuit']['value'] or s['svm_track']
        self._name.setText(circuit or tr('race_track.unknown_circuit'))
        values = {
            'circuit': tr('race_track.declared') if s['circuit']['value'] else (
                tr('race_track.svm_only') if s['svm_track'] else tr('race_track.not_available')),
            'layout': s['layout']['value'] or tr('race_track.layout_unknown'),
            'origin': tr(f"race_track.origin_{s['origin']}"),
            'spatial': tr(f"race_track.spatial_{s['spatial']['status']}"),
        }
        for key in self.ROWS:
            self._keys[key].setText(tr(f'race_track.row_{key}'))
            self._values[key].setText(values[key])
        channels = ', '.join(f"{c['name']} ({c['hz']} Hz, {c['unit'] or '—'})" for c in s['spatial']['channels'])
        self._values['spatial'].setToolTip(channels)
        self._note.setText(tr('race_track.no_outline'))
        self.setAccessibleName(tr('race_track.title'))
        self.setAccessibleDescription(' · '.join([self._name.text(), *values.values()]))
