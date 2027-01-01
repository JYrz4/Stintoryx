"""Telemetry: one lap against another on the same metres of track, as lanes and as a map of the circuit.

Everything on the page shares one cursor, one zone and one part of the lap (`LapView`), which also follow the recording's
own clock, so the view by time and the recording's detail stay at the same point.
"""
from pathlib import Path

from PySide6.QtCore import QRectF, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QBoxLayout, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QScrollArea, QSizePolicy, QSplitter, QStackedWidget,
                               QVBoxLayout, QWidget)
from stintoryx.driving.race_lap_compare import CompareError
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader

from .circuit import COLOURS, LAYERS, TrackMap, on_axis
from .lanes import LapRows, Lanes, LapView, Readout, Strip, ZoneRows, lane_name, neighbour, zones_of
from .laps import CHANNELS, DELTA, Lap, Pair, figures
from .many import Many
from .others import OtherLaps, lap_from, request_for, why_not
from .pages import TimeView, picker
from .parts import Horizon, action, label, menu_button
from .relief import lap_posts, lap_time, number
from .skin import COLORS, face
from .surface import Pane, Segments
from .texts import ui

VIEWS = ("lanes", "map", "time", "many")
SHOWN = (DELTA, *CHANNELS[:5])                            # revolutions wait to be asked for
BESIDE_MAP = (DELTA, "Ground Speed")                      # under the circuit there is room for two
POSTS = 1500                                              # enough to come close to one corner
PARTS = (("map", "Mapa"), ("zones", "Zonas y lectura"), ("laps", "Vueltas"))


class Legend(QWidget):
    """Which lap is which, and what the compared one leaves in total."""

    def __init__(self):
        super().__init__()
        self.reference = self.pair = None
        self.setFixedHeight(28)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def bind(self, reference, pair):
        self.reference, self.pair = reference, pair
        self.setAccessibleName(". ".join(self.words(lap) for lap in ((reference, pair.other) if pair else (reference,)) if lap))
        self.setToolTip(ui("Diferencia entre los dos tiempos de vuelta.") if pair else "")
        self.update()

    @staticmethod
    def words(lap):
        name = ui("Vuelta {number}", number=lap.number) + (f", {lap.source}" if lap.source else "")
        return f"{name}   {lap_time(lap.seconds)}" if lap.seconds else name

    def paintEvent(self, _event):
        if not self.reference:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        left = 2.
        p.setFont(face(15, 600, 92))
        pair = (self.reference, self.pair.other) if self.pair else (self.reference,)
        room = sum(p.fontMetrics().horizontalAdvance(self.words(lap)) + 42 for lap in pair) + 90 <= self.width()
        for lap, ink in ((self.reference, "text"), (self.pair.other if self.pair else None, "versus")):
            if lap is None:
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COLORS[ink]))
            p.drawEllipse(QRectF(left, 10, 9, 9))
            p.setFont(face(15, 600, 92))
            p.setPen(QColor(COLORS[ink]))
            words = self.words(lap) if room else ui("Vuelta {number}", number=lap.number)
            p.drawText(QRectF(left + 16, 0, self.width() - left, 28), Qt.AlignLeft | Qt.AlignVCenter, words)
            left += p.fontMetrics().horizontalAdvance(words) + 42
        if self.pair:
            total = self.pair.gap
            p.setFont(face(20, 600, 84))
            p.setPen(QColor(COLORS["text_dim" if abs(total) < .0005 else "loss_text" if total > 0 else "gain"]))
            p.drawText(QRectF(left, 0, self.width() - left - 2, 28), Qt.AlignLeft | Qt.AlignVCenter, number(total, 3, True) + " s")
        p.end()


class ChannelRow(QWidget):
    """One box per channel over the graphs, in as many rows as the width asks for."""

    def __init__(self, names, change):
        super().__init__()
        self.grid, self.columns = QGridLayout(self), 0
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(16)
        self.grid.setVerticalSpacing(2)
        self.boxes = {}
        for name in names:
            box = self.boxes[name] = QCheckBox(lane_name(name))
            box.toggled.connect(lambda on, name=name: change(name, on))
        self.title = label("Canales", "Small")
        self.grid.setColumnStretch(len(names) + 1, 1)
        self.fold()

    def fold(self):
        widths = [part.sizeHint().width() + self.grid.horizontalSpacing() for part in (self.title, *self.boxes.values())]
        columns = len(self.boxes)
        while columns > 2 and widths[0] + sum(max(widths[1 + c::columns]) for c in range(columns)) > self.width():
            columns -= 1
        if columns != self.columns:
            self.columns = columns
            self.grid.addWidget(self.title, 0, 0)
            for i, box in enumerate(self.boxes.values()):
                self.grid.addWidget(box, i // columns, 1 + i % columns)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fold()

    def minimumSizeHint(self):
        return QSize(0, self.grid.minimumSize().height())

    def show_state(self, chosen, have, why):
        for name, box in self.boxes.items():
            with QSignalBlocker(box):
                box.setChecked(name in chosen)
            box.setEnabled(name in have)
            box.setToolTip("" if name in have else why(name))


class Analysis(QWidget):
    def __init__(self, bridge, settings, open_detail, choose_file, show_view):
        super().__init__()
        self.bridge, self.settings = bridge, settings
        self.open_detail, self.show_view = open_detail, show_view
        self.data = self.entries = self.fit = None
        self.view_name, self.tied, self.seen = "lanes", False, None
        self.laps_here, self.laps_other = {}, []          # by position in the reader's own list; from other recordings
        self.reference = self.compared = self.pair = None
        self.lap_keys = ()
        self.view = LapView(self)
        self.time = TimeView(bridge, open_detail)
        self.chosen = [n for n in (settings.value("telemetry/channels") or SHOWN) if n in SHOWN or n in CHANNELS]
        self.chosen_map = [n for n in (settings.value("telemetry/channels-map") or BESIDE_MAP) if n in SHOWN or n in CHANNELS]
        self.hidden = set(settings.value("telemetry/hidden") or ())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        root.addWidget(self._toolbar())
        self.stack = QStackedWidget()
        self.stack.addWidget(self._work())
        self.stack.addWidget(self.time)
        self.stack.addWidget(self._blank(choose_file))
        self.many = Many(bridge)
        self.many.compare.connect(self.open_pair)
        self.stack.addWidget(self.many)
        self.spot = None                                  # a stretch to study once its recording is here
        self.wanted, self.notice = None, ""               # two laps chosen among several recordings, until both are here
        self.reader = CatalogReader(self)
        self.reader.finished.connect(self._brought)
        self.reader.failed.connect(lambda _id, code: self._not_brought(code))
        root.addWidget(self.stack, 1)
        self.view.cursor_changed.connect(self._to_clock)
        self.view.view_changed.connect(self._view_to_clock)
        self.view.zone_changed.connect(self.show_zone)
        bridge.model.cursor_changed.connect(self._from_clock)
        bridge.model.view_changed.connect(self._view_from_clock)

    # Construction -----------------------------------------------------------------------------
    def _toolbar(self):
        bar = self.bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.laps, self.versus = picker("Vuelta de referencia"), picker("Vuelta comparada")
        self.laps.setPlaceholderText(ui("Grabación completa"))
        self.titles = []
        for name, choice in (("Referencia", self.laps), ("Comparada", self.versus)):
            choice.setMinimumContentsLength(12)
            choice.setMaximumWidth(330)
            self.titles.append(label(name, "Small"))
            row.addWidget(self.titles[-1])
            row.addWidget(choice, 1)
            if choice is self.laps:
                self.swap = action("", self.swap_laps, glyph="swap")
                self.swap.setToolTip(ui("Intercambiar referencia y comparada"))
                self.swap.setAccessibleName(self.swap.toolTip())
                row.addWidget(self.swap)
        self.laps.activated.connect(self.pick_reference)
        self.laps.currentIndexChanged.connect(self._reference_changed)
        self.versus.activated.connect(self.pick_compared)
        row.addStretch()
        self.part_menu = menu_button("Paneles")
        for key, name in PARTS:
            self._check(self.part_menu.menu(), ui(name), key not in self.hidden, lambda on, key=key: self.show_part(key, on)).setData(key)
        row.addWidget(self.part_menu)
        return bar

    @staticmethod
    def _check(menu, text, on, change):
        choice = menu.addAction(text)
        choice.setCheckable(True)
        choice.setChecked(on)
        choice.toggled.connect(change)
        return choice

    def _work(self):
        self.split = QSplitter(Qt.Horizontal)             # the work and, beside it, what guides it
        self.work = QSplitter(Qt.Vertical)                # map and lanes
        for split in (self.split, self.work):
            split.setChildrenCollapsible(False)
            split.setHandleWidth(12)

        self.map_pane = Pane(pad=14, gap=8)
        self.layers = QWidget()
        self.layer_box = QBoxLayout(QBoxLayout.LeftToRight, self.layers)
        self.layer_box.setContentsMargins(0, 0, 0, 0)
        self.layer_box.setSpacing(10)
        self.map = TrackMap(self.view)
        self.colours = Segments()
        for index, (key, name) in enumerate(COLOURS):
            self.colours.add(action(name, lambda _=False, key=key: self.map.paint_with(colour=key)), index)
        self.colours.group.button(2).setChecked(True)
        self.layer_box.addWidget(self.colours, 0, Qt.AlignLeft)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.layer_boxes = {}
        for key, name in LAYERS:
            box = self.layer_boxes[key] = QCheckBox(ui(name))
            box.setChecked(key in self.map.layers)
            box.toggled.connect(lambda *_: self.map.paint_with(layers=[k for k, b in self.layer_boxes.items() if b.isChecked()]))
            row.addWidget(box)
        row.addStretch()
        self.nearer = action("Acercar la zona", lambda: self.map.approach(self.view.zone))
        row.addWidget(self.nearer)
        self.layer_box.addLayout(row, 1)
        self.map_pane.lay.addWidget(self.layers)
        self.map_pane.lay.addWidget(self.map, 1)
        self.map_note = label("", "Small", True)
        self.map_pane.lay.addWidget(self.map_note)

        self.chart_pane = Pane(pad=14, gap=8, deep=True)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.legend = Legend()
        head.addWidget(self.legend, 1)
        self.before, self.after = action("", lambda: self.step_zone(-1), glyph="left"), action("", lambda: self.step_zone(1), glyph="right")
        for button, words in ((self.before, "Zona anterior"), (self.after, "Zona siguiente")):
            button.setToolTip(ui(words))
            button.setAccessibleName(ui(words))
            head.addWidget(button)
        self.full = action("Vuelta entera", self.view.whole)
        head.addWidget(self.full)
        self.chart_pane.lay.addLayout(head)
        self.channel_row = ChannelRow((DELTA, *CHANNELS), self.show_channel)
        self.chart_pane.lay.addWidget(self.channel_row)
        self.note = label("", "Small", True)
        self.chart_pane.lay.addWidget(self.note)
        self.strip, self.traces = Strip(self.view), Lanes(self.view)
        weights = self.settings.value("telemetry/heights")
        if isinstance(weights, dict):
            self.traces.weights.update({k: float(v) for k, v in weights.items() if k in self.traces.weights or k in CHANNELS})
        self.traces.resized.connect(lambda heights: self.settings.setValue("telemetry/heights", dict(heights)))
        self.chart_pane.lay.addWidget(self.strip)
        self.chart_pane.lay.addWidget(self.traces, 1)
        self.work.addWidget(self.chart_pane)
        self.split.addWidget(self.work)

        self.zone_pane = Pane(pad=14, gap=6)
        self.zone_title = label("Dónde se gana o se pierde", "CardTitle")
        self.zone_list = ZoneRows("Zonas de la vuelta")
        self.zone_list.picked.connect(self.pick_zone)
        self.zone_note = label("", "Small", True)
        self.read_title = label("", "CardTitle")
        self.readout = Readout()
        self.zone_scroll = self._scroll(self.zone_list)
        for part in (self.zone_title, self.zone_note, self.zone_scroll):
            self.zone_pane.lay.addWidget(part)
        self.zone_pane.lay.addSpacing(8)
        self.zone_pane.lay.addWidget(self.read_title)
        self.zone_pane.lay.addWidget(self.readout)
        self.zone_pane.lay.addStretch()

        self.lap_pane = Pane(pad=14, gap=6)
        self.lap_pane.lay.addWidget(label("Vueltas", "CardTitle"))
        self.lap_note = label("", "Small", True)
        self.lap_pane.lay.addWidget(self.lap_note)
        self.lap_rows = LapRows("Vueltas")
        self.lap_rows.picked.connect(self.pick_row)
        self.lap_scroll = self._scroll(self.lap_rows)
        self.lap_scroll.setMinimumHeight(4 * LapRows.STEP)
        self.lap_pane.lay.addWidget(self.lap_scroll, 1)
        self.other = action("Otra grabación…", self.choose_other, glyph="file")
        self.lap_pane.lay.addWidget(self.other, 0, Qt.AlignLeft)

        side = QWidget()
        self.side_top = QVBoxLayout(side)                 # with room to spare, the map over both columns
        self.side_box = QHBoxLayout()
        for box in (self.side_top, self.side_box):
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(12)
        self.side_top.addLayout(self.side_box, 1)
        self.columns = []
        for _ in range(2):
            holder = QWidget()
            column = QVBoxLayout(holder)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(12)
            self.side_box.addWidget(holder, 1)
            self.columns.append((holder, column))
        self.side = self._scroll(side)
        self.split.addWidget(self.side)
        self.split.splitterMoved.connect(lambda *_: self.settings.setValue(self._key_of("side"), self.split.sizes()[1]))
        self.work.splitterMoved.connect(lambda *_: self.settings.setValue(self._key_of("map"), self.work.sizes()[0] / max(1, sum(self.work.sizes()))))
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        return self.split

    @staticmethod
    def _scroll(body):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(body)
        for part in (area.viewport(), body):              # the glass behind stays in sight
            part.setAutoFillBackground(False)
        area.setStyleSheet("QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget { background:transparent; }")
        return area

    def _blank(self, choose_file):
        pane = Pane(pad=34, gap=10)
        self.horizon = Horizon()
        self.blank_title, self.blank_note = label("", "StateTitle", True), label("", "Caption", True)
        self.horizon.setMaximumWidth(620)
        self.blank_note.setMaximumWidth(620)
        self.blank_open = action("Abrir grabación…", choose_file, "Primary")
        self.blank_time = action("Ver por tiempo", lambda: self.show_view("time"))
        self.blank_detail = action("Abrir detalle de grabación", self.open_detail)
        buttons = QHBoxLayout()
        for button in (self.blank_open, self.blank_time, self.blank_detail):
            buttons.addWidget(button)
        buttons.addStretch()
        pane.lay.addStretch()
        for part in (self.horizon, self.blank_title, self.blank_note):
            pane.lay.addWidget(part)
        pane.lay.addSpacing(8)
        pane.lay.addLayout(buttons)
        pane.lay.addStretch()
        return pane

    # Composition ------------------------------------------------------------------------------
    def minimumSizeHint(self):
        """Every arrangement fits the smallest window; the one on screen must not stop the page from changing to it."""
        return QSize(720, super().minimumSizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        fit = "s" if self.width() < 1060 else "w" if self.width() >= 2200 else "m"
        if fit != self.fit or (self.width() >= 1500) != (event.oldSize().width() >= 1500):
            self.fit = fit
            self.arrange()
        elif self.view_name == "map":
            self.fold_layers()

    def show(self, *args):
        """`show(name)` picks one of VIEWS; without a name it is the widget's own."""
        if not args:
            return super().show()
        self.view_name = args[0]
        self.arrange()
        self.show_state()

    def arrange(self):
        """Who goes where: beside the work on a normal window, under it on a small one, around a large map when there is room."""
        fit, circuit = self.fit or "m", self.view_name == "map"
        small, zones, laps = fit == "s", self.zone_pane, self.lap_pane
        shown = {self.map_pane: circuit or "map" not in self.hidden, zones: "zones" not in self.hidden, laps: "laps" not in self.hidden}
        groups = [[zones], [laps]] if small or fit == "w" and not circuit else [[zones, laps], []]
        if circuit:
            self.work.insertWidget(0, self.map_pane)
        elif fit == "w":
            self.side_top.insertWidget(0, self.map_pane, 2)
        else:
            groups[1 if small else 0].insert(0, self.map_pane)
        for (holder, column), panes in zip(self.columns, groups):
            for pane in panes:
                column.addWidget(pane, 0 if pane is zones else 1)
            holder.setVisible(any(shown[pane] for pane in panes))
        for pane, on in shown.items():
            pane.setVisible(on)
        beside = any(on for pane, on in shown.items() if not (circuit and pane is self.map_pane))
        self.side.setVisible(beside)
        self.split.setOrientation(Qt.Vertical if small else Qt.Horizontal)
        # A circuit taller than wide goes beside its lanes, one wider than tall over them.
        self.across = circuit and not small and (fit == "w" or self.tall and self.width() >= 1500)
        self.work.setOrientation(Qt.Horizontal if self.across else Qt.Vertical)
        self.layers.setVisible(circuit)
        self.fold_layers()
        paired = self.view_name != "time"                 # the view by time shows one lap
        for title, on in zip(self.titles, (True, paired)):
            title.setVisible(on and not small)
        for part in (self.swap, self.versus):
            part.setVisible(paired)
        self.map.small = not circuit
        self.map.setMinimumSize(*((320, 300) if circuit else (200, 190)))
        self.chart_pane.setMinimumHeight(400 if small else 0)
        self.side.setMinimumWidth(0 if small else 300)
        self.side.setMinimumHeight(self.side.widget().sizeHint().height() if small and beside else 0)
        self.show_lanes()
        self.map.whole()
        QTimer.singleShot(0, self, self.settle)                 # once the new arrangement has its real size

    def fold_layers(self):
        """One row of layers where it fits whole, two where it does not."""
        two = self.width() < (980 if self.fit == "s" else 1300) or self.across and self.fit != "w"
        self.layer_box.setDirection(QBoxLayout.TopToBottom if two else QBoxLayout.LeftToRight)
        self.map_note.setMinimumHeight(self.map_note.fontMetrics().lineSpacing() * 2 + 2 if self.fit == "s" else 0)

    def _key_of(self, part):
        return f"telemetry/{part}-{self.view_name}-{self.fit}-{'beside' if self.across else 'over'}"

    def settle(self):
        """Widths the reader chose for this arrangement, or its own."""
        if self.fit != "s":
            side = self.settings.value(self._key_of("side"), 740 if self.fit == "w" and self.view_name != "map" else 370, type=int)
            self.split.setSizes([max(200, self.split.width() - side - 12), side])
        share = self.settings.value(self._key_of("map"), .44 if self.across else .58, type=float)
        self.work.setSizes([round(1000 * share), round(1000 * (1 - share))])

    across, tall = False, False

    def show_lanes(self):
        """Every channel chosen that exists. Under the map, where there is less room, the choice is another."""
        have = self.available()
        self.traces.show_only([n for n in self.channels() if n == DELTA or n in have])
        self.channel_row.show_state(self.channels(), have | ({DELTA} if self.pair else set()), lambda name: ui(
            "La diferencia necesita dos vueltas." if name == DELTA else "Esta grabación no trae este canal."))
        self.strip.setVisible(not self.brief())
        self.say_notes()

    def brief(self):
        return self.view_name == "map" and not self.across

    def channels(self):
        return self.chosen_map if self.brief() else self.chosen

    def show_channel(self, name, on):
        chosen = [n for n in (DELTA, *CHANNELS) if (on if n == name else n in self.channels())]
        if self.brief():
            self.chosen_map = chosen
        else:
            self.chosen = chosen
        self.settings.setValue("telemetry/channels-map" if self.brief() else "telemetry/channels", chosen)
        self.show_lanes()

    def show_part(self, key, on):
        (self.hidden.discard if on else self.hidden.add)(key)
        self.settings.setValue("telemetry/hidden", sorted(self.hidden))
        self.arrange()

    def restore_defaults(self):
        self.settings.remove("telemetry")
        self.chosen, self.chosen_map, self.hidden = list(SHOWN), list(BESIDE_MAP), set()
        self.traces.weights.update(Lanes(LapView(self), ()).weights)
        for choice in self.part_menu.menu().actions():
            with QSignalBlocker(choice):
                choice.setChecked(True)
        self.arrange()

    def density(self, compact):
        self.time.density(compact)
        pad = 10 if compact else 14
        for pane in (*self.many.panes, self.map_pane, self.chart_pane, self.zone_pane, self.lap_pane):
            pane.lay.setContentsMargins(pad, pad - 2, pad, pad - 2)

    def repaint_all(self):
        for part in (self.map, self.traces, self.strip, self.legend, self.zone_list, self.lap_rows, self.readout,
                     self.time.map, self.time.main_plot, *(row[2] for row in self.time.small_charts)):
            part.update()
        self.many.mark_pair()

    # Laps -------------------------------------------------------------------------------------
    def refresh(self, data):
        self.data = data
        entries, series = self.bridge.lap_entries(), self.bridge.timeline.series
        stamp = (id(entries), len(entries), id(series), len(series))
        if stamp != self.entries:
            self.entries = stamp
            self._recording(entries, series, dict(data.laps))
        if self.wanted and data.phase != "loading":
            self._place_wanted()
        if self.spot and data.phase != "loading":
            self._place_spot()
        self.time.refresh(data)
        self.show_state()

    def _recording(self, entries, series, times):
        """A new recording: its laps, and the best one against the next, as Home does."""
        self.reader.cancel(silent=True)
        self.laps_here, self.laps_other, self.lap_keys, self.notice = {}, [], (), ""
        for index, entry in enumerate(entries):
            if entry["kind"] != "trace" or len(entry["trace"].samples) < 2:
                continue
            lap = Lap(entry["lap_number"], entry["trace"], entry["gps_span"], series,
                      times.get(entry["lap_number"]) if entry["trace"].complete_lap_verified else None)
            if lap.length > 0:
                self.laps_here[index] = lap
        timed = sorted((lap for lap in self.laps_here.values() if lap.seconds), key=lambda lap: lap.seconds)
        whole = timed or [lap for lap in self.laps_here.values() if lap.complete]
        self.reference = whole[0] if whole else next(iter(self.laps_here.values()), None)
        self.compared = whole[1] if len(whole) > 1 else None
        self._select_native()
        self.bind(fresh=True)

    def _index_of(self, lap):
        return next((i for i, own in self.laps_here.items() if own is lap), None)

    def home_lap(self):
        """The lap of the open recording in the pair: the one with a path and a place on the recording's clock."""
        return next((lap for lap in (self.reference, self.compared) if lap and self._index_of(lap) is not None), None)

    def _select_native(self):
        index = self._index_of(self.home_lap())
        if index is not None:
            self.tied = True
            try:
                self.bridge.select_lap(index)
            finally:
                self.tied = False
            self.seen = index

    def sync_lap_picker(self):
        """A lap picked in the recording's detail becomes the reference here too."""
        index = self.bridge.lap_options()[1]
        if index != self.seen:
            self.seen = index
            lap = self.laps_here.get(index)
            if lap is not None and lap is not self.home_lap():
                self._put(lap, None if self.compared is lap else self.compared)

    def _put(self, reference, compared):
        self.reference, self.compared, self.notice = reference, compared, ""
        self._select_native()
        self.bind()

    def choices(self):
        """Keys of both pickers, in order: laps of this recording and then those brought from others."""
        return [*self.laps_here, *(("other", i) for i in range(len(self.laps_other)))]

    def lap_of(self, key):
        return self.laps_other[key[1]] if isinstance(key, tuple) else self.laps_here.get(key)

    def _name(self, lap):
        words = ui("Vuelta {number}", number=lap.number) + (f", {lap.source}" if lap.source else "")
        return f"{words}   {lap_time(lap.seconds)}" if lap.seconds else words + ("" if lap.complete else ", " + ui("incompleta"))

    def fill_pickers(self):
        table = next((i for i, entry in enumerate(self.bridge.lap_entries()) if entry["kind"] == "comparison"), None)
        with QSignalBlocker(self.laps), QSignalBlocker(self.versus):
            self.laps.clear()
            self.versus.clear()
            self.versus.addItem(ui("Ninguna"), None)
            for key in self.choices():
                lap = self.lap_of(key)
                self.laps.addItem(self._name(lap), key)
                if lap is not self.reference and lap.complete:
                    self.versus.addItem(self._name(lap), key)
            if table is not None:
                self.laps.addItem(ui("Tabla de todas las vueltas…"), "table")
            self.versus.addItem(ui("Otra grabación…"), "file")
            for choice, lap in ((self.laps, self.reference), (self.versus, self.compared)):
                choice.setCurrentIndex(next((i for i in range(choice.count()) if lap is not None and choice.itemData(i) != "table"
                                             and choice.itemData(i) != "file" and choice.itemData(i) is not None
                                             and self.lap_of(self._key(choice.itemData(i))) is lap), 0 if choice is self.versus else -1))
                choice.view().setMinimumWidth(choice.view().sizeHintForColumn(0) + 40)
        self.laps.setEnabled(bool(self.laps_here))
        self.versus.setEnabled(bool(self.reference and self.reference.complete))
        self.swap.setEnabled(self.pair is not None)
        self.other.setEnabled(self.can_bring())

    @staticmethod
    def _key(data):
        return tuple(data) if isinstance(data, (list, tuple)) else data

    def can_bring(self):
        home = self.home_lap()
        return bool(home and home.complete and self.data and self.data.path and self.bridge.laps_share_origin())

    def _reference_changed(self, index):
        if self.laps.itemData(index) == "table":
            self.fill_pickers()
            self.bridge.select_lap(next(i for i, e in enumerate(self.bridge.lap_entries()) if e["kind"] == "comparison"))
            self.seen = self.bridge.lap_options()[1]
            self.open_detail()

    def pick_reference(self, index):
        lap = self.lap_of(self._key(self.laps.itemData(index))) if self.laps.itemData(index) != "table" else None
        if lap is None or lap is self.reference:
            return
        other = self.reference if self.compared is lap else self.compared
        if self._index_of(lap) is None and self._index_of(other) is None:
            other = self.home_lap()                       # one of the two is always of the open recording
        self._put(lap, other if other and other.complete else None)

    def pick_compared(self, index):
        key = self.versus.itemData(index)
        if key == "file":
            self.fill_pickers()
            return self.choose_other()
        lap = None if key is None else self.lap_of(self._key(key))
        reference = self.reference
        if self._index_of(reference) is None and self._index_of(lap) is None:
            reference = self.home_lap()
        self._put(reference, lap)

    def pick_row(self, index):
        lap = self.lap_keys[index]
        if lap is self.reference:
            return
        self.pick_compared(self.versus.findText(self._name(lap)))

    def swap_laps(self):
        if self.pair:
            self._put(self.compared, self.reference)

    def choose_other(self):
        home = self.home_lap()
        if not self.can_bring():
            return
        dialog = OtherLaps(self.bridge, self.data.path, home, self)
        if dialog.exec() and dialog.lap:
            self.bring(dialog.lap)
        dialog.deleteLater()

    def bring(self, lap, home=None):
        """A lap read from another recording joins the list and is compared with the open one."""
        self.laps_other = [other for other in self.laps_other if other.uid != lap.uid] + [lap]
        self._put(home or self.home_lap(), lap)

    def open_pair(self, reference, compared):
        """Two laps of the catalogue: one recording is opened (none if either already is) and of the other only its lap is read."""
        here = Path(self.data.path) if self.data and self.data.path and self.laps_here else None
        home, other = reference, compared
        if here == Path(compared.session.file_path) != Path(reference.session.file_path):
            home, other = compared, reference
        self.wanted = home, other, home is not reference
        if here == Path(home.session.file_path):
            self._place_wanted()
        else:
            self.bridge.open_session({"path": home.session.file_path, "sha": home.session.file_sha256})
        self.show_view("lanes")

    def _own(self, choice):
        """That lap of the catalogue among those of the open recording: same number and same start."""
        start = choice.lap.gps_start_s
        return next((lap for lap in self.laps_here.values() if lap.number == choice.lap_number and lap.span and start is not None
                     and abs(lap.span[0] - start) < .01), None)

    def _place_wanted(self):
        (home, other, turned), self.wanted = self.wanted, None
        if Path(self.data.path or ".") != Path(home.session.file_path):
            return                                        # another recording was opened meanwhile
        own, second = self._own(home), self._own(other) if other.session.file_sha256 == home.session.file_sha256 else None
        if own and second:
            return self._put(own, second)
        if own is None or second is None and other.session.file_sha256 == home.session.file_sha256:
            self.notice = ui("La vuelta elegida no aparece en la grabación. Vuelve a leer tus grabaciones en Historial.")
            return self.say_notes()
        self._put(own, None)
        self.bringing = own, other, turned
        self.reader.start(request_for(other))
        self.notice = ui("Leyendo la vuelta elegida")
        self.say_notes()

    def _brought(self, _id, items):
        own, other, turned = self.bringing
        if self._index_of(own) is None:
            return
        try:
            lap = lap_from(other, items, own.trace)
        except CompareError as error:
            return self._not_brought(error.code)
        self.bring(lap, own)
        if turned:
            self.swap_laps()

    def _not_brought(self, code):
        self.notice = why_not(code)
        self.say_notes()

    def reach(self, row, start_m, end_m):
        """A stretch of one recording, opening it first when it is not the one on screen. Without metres, only the recording."""
        self.spot = (Path(row["path"]), start_m, end_m) if start_m is not None else None
        if self.data and self.data.path and self.laps_here and Path(self.data.path) == Path(row["path"]):
            if self.spot:
                self._place_spot()
        else:
            self.bridge.open_session(row)

    def _place_spot(self):
        (path, start_m, end_m), self.spot = self.spot, None
        if self.reference and Path(self.data.path or ".") == path:
            self.view.study(self.traces.stretch(start_m, end_m))

    def focus(self, reference, compared, stretch=None):
        """From Home: those two laps of this recording, at the stretch it recommends."""
        found = {lap.number: lap for lap in self.laps_here.values() if lap.complete}
        if reference in found and compared in found:
            self._put(found[reference], found[compared])
            if stretch and self.pair:
                self.view.study(next((z for z in self.traces.zones() if z == stretch), None)
                                or self.traces.stretch(stretch.start_m, stretch.end_m))

    # The pair on screen -----------------------------------------------------------------------
    def bind(self, fresh=False):
        reference, other, self.pair, self.why = self.reference, self.compared, None, ""
        if reference and not reference.complete:
            self.why = "Este tramo no es una vuelta completa: se muestra solo, desde donde empieza."
        elif reference and len(self.laps_here) + len(self.laps_other) > 1 and not self.bridge.laps_share_origin():
            self.why = "Esta grabación no acredita dónde empieza la distancia de cada vuelta, así que no se pueden alinear dos."
        elif reference and other:
            try:
                self.pair = Pair(reference, other)
            except ValueError:
                self.why = "Las dos vueltas no miden lo mismo o no empiezan en el mismo punto: no se pueden alinear."
        zone, lo, hi, total = self.view.zone, self.view.lo, self.view.hi, self.view.total
        whole = hi - lo >= total - 1
        self.tied = True
        try:
            self.view.zone = None
            self.view.configure(0., reference.length if reference else 0.)
            self.fill_pickers()
            self.legend.bind(reference, self.pair)
            self.strip.bind(reference, self.pair)
            self.traces.bind(reference, self.pair, {})
            self._bind_map()
            self.show_lanes()
            if not fresh and reference and not whole:     # the same metres of track with the new lap
                self.view.set_view(lo, hi)
        finally:
            self.tied = False
        if zone and reference and not fresh:
            same = next((z for z in self.traces.zones() if z == zone), None)
            self.view.study(same or self.traces.stretch(zone.start_m, min(zone.end_m, reference.length)), move=False)
        else:
            self.show_zone()
        self.show_laps()
        self._view_to_clock()

    def _bind_map(self):
        home = self.home_lap()
        index = self._index_of(home)
        entry = self.bridge.lap_entries()[index] if index is not None else None
        posts = lap_posts(self.bridge.path_geometry(), entry, POSTS) if entry else ()
        scale = self.pair.scale if self.pair and home is self.pair.other else 1
        why = "" if posts else ui("La grabación no incluye posición sincronizada con la vuelta: no hay recorrido que dibujar.")
        self.map.show_laps(on_axis(posts, scale), self.reference, self.pair, why)
        self.colours.group.button(2).setEnabled(self.pair is not None)
        if posts:
            tall = max(q.y for q in posts) - min(q.y for q in posts) > 1.15 * (max(q.x for q in posts) - min(q.x for q in posts))
            if tall != self.tall:
                self.tall = tall
                QTimer.singleShot(0, self, self.arrange)
        have = self.reference.channels if self.reference else {}
        for key in ("Brake Pos", "Throttle Pos"):
            self.layer_boxes[key].setEnabled(key in have)

    def available(self):
        return {name for lap in (self.reference, self.pair.other if self.pair else None) if lap for name in lap.channels}

    def say_notes(self):
        """What is missing or only partly there. Nothing when all is well."""
        words = [part for part in (self.notice, ui(getattr(self, "why", ""))) if part]
        if self.reference:
            have = self.available()
            gone = [lane_name(n).lower() for n in CHANNELS if n in self.channels() and n not in have]
            if gone:
                words.append(ui("Esta grabación no trae: {list}.", list=", ".join(gone)))
        if self.pair and abs(self.pair.gap - self.pair.total) >= .05:
            words.append(ui("La curva termina en {end} s y no en {gap} s: LMU registra la distancia cada décima y el margen queda en la línea de meta.",
                            end=number(self.pair.total, 2, True), gap=number(self.pair.gap, 3, True)))
        self.note.setText(" ".join(words))
        self.note.setVisible(bool(words))
        drawn = bool(self.map.posts)
        self.map_note.setVisible(drawn and self.view_name == "map")
        if drawn:
            whose = ui("Recorrido, pedales y velocidad de la vuelta {number}. El ancho de la pista es un dibujo: la grabación no mide sus límites.",
                       number=self.reference.number)
            self.map_note.setText(whose + (" " + ui("El punto azul es la vuelta comparada en el mismo instante, calculado.") if self.pair else ""))

    def zones(self):
        """Rows of the list: the largest differences first, or the braking zones in order."""
        if not self.reference:
            return []
        if self.pair:
            found = list(self.pair.zones.stretches[:6])
            rest = self.pair.gap - sum(z.seconds for z in found)
            return [(z, number(z.seconds, 2, True)) for z in found] + ([(None, number(rest, 2, True))] if found else [])
        return [(z, f"{number(speed)} km/h") for z, (_, _, speed) in zip(zones_of(self.reference, None), self.reference.braking)]

    def show_zone(self):
        reference, pair, zone = self.reference, self.pair, self.view.zone
        rows = self.zones()
        self.zone_title.setText(ui("Dónde se gana o se pierde") if pair else ui("Frenadas"))
        self.zone_note.setText(ui("Ningún tramo se separa más de cinco centésimas.") if pair and not rows else
                               "" if pair else ui("Velocidad mínima durante cada frenada de la referencia.") if rows else "")
        self.zone_note.setVisible(bool(self.zone_note.text()))
        chosen = next((i for i, (z, _) in enumerate(rows) if z and z == zone), None)
        self.zone_list.fill(rows, chosen)
        self.zone_scroll.setFixedHeight(min(7 if self.height() >= 1000 else 5, max(1, len(rows))) * ZoneRows.STEP if rows else 1)
        if chosen is not None:
            self.zone_scroll.ensureVisible(0, round((chosen + .5) * ZoneRows.STEP), 0, ZoneRows.STEP)
        self.read_title.setText(ui("Del km {start} al {end}", start=number(zone.start_m / 1000, 2), end=number(zone.end_m / 1000, 2))
                                if zone else ui("Vuelta entera"))
        found = figures(reference, pair, zone) if reference else ()
        self.readout.fill(found if zone else found[1:])   # the legend already gives the whole lap's time
        for button in (self.before, self.after):
            button.setEnabled(bool(rows))
        self.nearer.setEnabled(zone is not None and bool(self.map.posts))

    def show_laps(self):
        laps = [lap for lap in (*self.laps_here.values(), *self.laps_other) if lap.complete]
        best = min((lap.seconds for lap in laps if lap.seconds), default=None)
        self.lap_keys = laps
        self.lap_note.setText(ui("Pulsa una para compararla con la referencia." if len(laps) > 1 else
                                 "Esta grabación solo tiene una vuelta completa." if laps else "Esta grabación no tiene vueltas completas."))
        rows = [(ui("Vuelta {number}", number=lap.number) + (f", {lap.source}" if lap.source else ""),
                 lap_time(lap.seconds) if lap.seconds else "—",
                 "" if not lap.seconds or lap.seconds == best else number(lap.seconds - best, 3, True),
                 "ref" if lap is self.reference else "cmp" if self.pair and lap is self.compared else "") for lap in laps]
        self.lap_rows.fill(rows, laps.index(self.compared) if self.pair else None)

    def pick_zone(self, index):
        zone = self.zone_list.rows[index][0]
        if zone is None or zone == self.view.zone:
            self.view.whole()
        else:
            self.view.study(zone)

    def step_zone(self, step):
        zones = self.traces.zones()
        if zones:
            self.view.study(neighbour(zones, self.view.zone, step))

    def show_state(self):
        """The work, the view by time or what is missing for either."""
        data = self.data
        self.bar.setVisible(bool(self.laps_here) and self.view_name != "many")
        if data is None:
            return
        if self.view_name == "many":                      # needs the catalogue, not an open recording
            self.many.refresh(data)
            return self.stack.setCurrentWidget(self.many)
        by_time = self.view_name == "time"
        self.part_menu.setVisible(not by_time)
        if by_time and self.time.names:
            return self.stack.setCurrentIndex(1)
        if not by_time and self.laps_here:
            return self.stack.setCurrentIndex(0)
        state, title, note = "empty", "Abre una grabación", "Verás dos vueltas sobre los mismos metros de pista: dónde se separan, cuánto y qué hizo cada una."
        if data.phase == "loading":
            state, title, note = "loading", "Leyendo la grabación", "Las vueltas aparecerán al terminar."
        elif data.phase == "error":
            state, title, note = "error", "No se pudo leer la grabación", data.message
        elif data.phase != "empty":
            state, title = "no_signal", "Sin vueltas que poner sobre la pista"
            note = "La grabación no tiene distancia y tiempo sincronizados por vuelta." if self.time.names \
                else "La grabación no tiene canales sincronizados."
        self.horizon.set_state(state)
        self.blank_title.setText(ui(title))
        self.blank_note.setText(ui(note))
        self.blank_open.setVisible(data.phase in ("empty", "error"))
        self.blank_time.setVisible(bool(self.time.names) and not by_time)
        self.blank_detail.setVisible(data.phase in ("ready", "partial"))
        self.stack.setCurrentIndex(2)

    # The recording's own clock ----------------------------------------------------------------
    def clock_at(self, metres):
        """Instant of the open recording at that point of the axis."""
        home = self.home_lap()
        if home is None or not home.span:
            return None
        return home.span[0] + home.time_at(metres / (self.pair.scale if self.pair and home is self.pair.other else 1))

    def metres_of(self, instant):
        home = self.home_lap()
        if home is None or not home.span or instant is None or not home.span[0] - 1e-6 <= instant <= home.span[1] + 1e-6:
            return None
        return home.metres_at(instant - home.span[0]) * (self.pair.scale if self.pair and home is self.pair.other else 1)

    def _tie(self, change):
        if not self.tied:
            self.tied = True
            try:
                change()
            finally:
                self.tied = False

    def _to_clock(self):
        m = self.view.cursor
        self._tie(lambda: self.bridge.model.set_cursor(None if m is None else self.clock_at(m)))

    def _from_clock(self):
        self._tie(lambda: self.view.set_cursor(self.metres_of(self.bridge.model.cursor)))

    def _view_to_clock(self):
        v = self.view
        a, b = (self.clock_at(v.lo), self.clock_at(v.hi)) if v.total else (None, None)
        if a is not None:
            self._tie(lambda: self.bridge.model.set_view(a, b))

    def _view_from_clock(self):
        m = self.bridge.model
        a, b = self.metres_of(max(m.lo, self._span()[0])), self.metres_of(min(m.hi, self._span()[1]))
        if None not in (a, b) and b > a:
            self._tie(lambda: self.view.set_view(a, b))

    def _span(self):
        home = self.home_lap()
        return home.span if home and home.span else (float("-inf"), float("inf"))
