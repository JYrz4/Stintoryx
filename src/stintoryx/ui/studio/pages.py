"""Recomposed telemetry and setup screens."""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QBoxLayout, QCheckBox, QComboBox, QHeaderView, QHBoxLayout,
                               QSlider, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)
from stintoryx.core.race_identity import same_circuit
from stintoryx.ui.widgets.race_setup_garage import readable
from stintoryx.ui.widgets.race_timeline import channel_label

from .native import CATEGORIES
from .parts import action, label, panel
from .plots import CarSchematic, SignalPlot, TrackPortrait
from .skin import COLORS
from .texts import ui

PHASES = {"empty": "Sin grabación", "loading": "Leyendo grabación",
          "ready": "Canales sincronizados", "partial": "Datos parciales", "error": "Error de lectura"}


def mark(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def status(widget, phase, text):
    mark(widget, "state", phase)
    widget.setText(ui(text))


def table(columns, select=False):
    widget = QTableWidget(0, len(columns))
    widget.setObjectName("DataTable")
    widget.setHorizontalHeaderLabels([ui(column) for column in columns])
    widget.verticalHeader().hide()
    widget.verticalHeader().setMinimumSectionSize(21)
    widget.setAlternatingRowColors(True)
    widget.setShowGrid(False)
    widget.setSelectionBehavior(QAbstractItemView.SelectRows)
    widget.setSelectionMode(QAbstractItemView.SingleSelection if select else QAbstractItemView.NoSelection)
    widget.setEditTriggers(QAbstractItemView.NoEditTriggers)
    header = widget.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    header.setSectionResizeMode(0, QHeaderView.Stretch)
    widget.horizontalHeaderItem(0).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return widget


def fill(widget, index, strings):
    for column, string in enumerate(strings):
        item = QTableWidgetItem(str(string))
        item.setToolTip(str(string))
        if column:
            item.setTextAlignment(Qt.AlignVCenter | Qt.AlignRight)
        widget.setItem(index, column, item)


def picker(name):
    widget = QComboBox()
    widget.setObjectName("Select")
    widget.setAccessibleName(ui(name))
    widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    widget.setMinimumContentsLength(13)
    return widget


class Inspector(QWidget):
    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        card, content = panel("TelemetryWell", pad=11, gap=6)
        heading = QHBoxLayout()
        heading.addWidget(label("Inspector", "CardTitle"), 1)
        self.time = label("—", "Clock")
        self.time.setAccessibleName(ui("Tiempo del cursor compartido"))
        heading.addWidget(self.time)
        content.addLayout(heading)
        self.readings = table(("Canal", "Muestra"))
        content.addWidget(self.readings, 1)
        root.addWidget(card)

    def channels(self, names):
        self.readings.setRowCount(len(names))
        for row, name in enumerate(names):
            fill(self.readings, row, (channel_label(name), "—"))

    def update_readout(self, time, values):
        self.time.setText(time)
        for index, value in enumerate(values):
            cell = self.readings.item(index, 1)
            if cell.text() != value:
                cell.setText(value)


class TimeView(QWidget):
    """The open recording over its own clock, whole or lap by lap: the view that needs no distance."""

    def __init__(self, bridge, open_detail):
        super().__init__()
        self.bridge, self.model = bridge, bridge.model
        self.open_detail = open_detail
        self.names = {}
        self.inspectors = []
        self.density_compact = False
        self.lanes = True
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(11)
        band, band_layout = panel("FlightDeck", pad=9, gap=6)
        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.addWidget(label("Canal principal", "Small"))
        self.channels = picker("Canal principal")
        self.channels.currentIndexChanged.connect(self.bind_primary)
        controls.addWidget(self.channels)
        controls.addStretch()
        self.zoom_in = action("Zoom +", lambda: self.zoom(.8))
        self.zoom_out = action("Zoom −", lambda: self.zoom(1.25))
        self.reset = action("Vista completa", self.model.reset)
        for button in (self.zoom_in, self.zoom_out, self.reset):
            controls.addWidget(button)
        band_layout.addLayout(controls)
        cursor_row = QHBoxLayout()
        cursor_row.setSpacing(10)
        self.range_label = label("", "Small")
        self.cursor_value = label("—", "Clock")
        self.scrub = QSlider(Qt.Horizontal)
        self.scrub.setRange(0, 10_000)
        self.scrub.setSingleStep(60)
        self.scrub.setAccessibleName(ui("Cursor de la línea temporal"))
        self.scrub.valueChanged.connect(self.scrub_moved)
        cursor_row.addWidget(self.range_label)
        cursor_row.addWidget(self.scrub, 1)
        cursor_row.addWidget(self.cursor_value)
        band_layout.addLayout(cursor_row)
        root.addWidget(band)

        self.stack = QStackedWidget()
        self.split = QSplitter(Qt.Horizontal)
        self.split.setObjectName("telemetrySplit")
        self.split.setChildrenCollapsible(False)
        self.chart_column = QWidget()
        left = QVBoxLayout(self.chart_column)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(10)
        primary, main = panel("Inset", pad=7, gap=4)
        self.main_title = label("Señal principal", "CardTitle")
        main.addWidget(self.main_title)
        self.main_plot = SignalPlot(self.model)
        main.addWidget(self.main_plot, 1)
        self.provenance = label("", "Small", True)
        main.addWidget(self.provenance)
        left.addWidget(primary, 5)
        self.aux_panel = QWidget()
        self.aux_layout = QBoxLayout(QBoxLayout.TopToBottom, self.aux_panel)
        self.aux_layout.setContentsMargins(0, 0, 0, 0)
        self.aux_layout.setSpacing(3)
        self.small_charts = []
        for _ in range(3):
            card, content = panel("Inset", pad=7, gap=2)
            title = label("", "Small")
            plot = SignalPlot(self.model, mini=True)
            content.addWidget(title)
            content.addWidget(plot, 1)
            self.aux_layout.addWidget(card, 1)
            self.small_charts.append((card, title, plot))
        left.addWidget(self.aux_panel, 3)
        self.split.addWidget(self.chart_column)

        aside = QWidget()
        right = QVBoxLayout(aside)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(10)
        map_card, map_layout = panel("TelemetryWell", pad=9)
        self.map_card, self.side_layout = map_card, right
        map_layout.addWidget(label("Circuito y cursor", "CardTitle"))
        self.map = TrackPortrait(self.model)
        map_layout.addWidget(self.map, 1)
        right.addWidget(map_card, 4)
        self.inspector = self.add_inspector()
        right.addWidget(self.inspector, 4)
        self.split.addWidget(aside)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([880, 405])

        unavailable, blank = panel("Pillar", pad=27, gap=13)
        blank.addStretch()
        self.state_title = label("", "Chapter")
        self.state_note = label("", "Caption", True)
        blank.addWidget(self.state_title)
        blank.addWidget(self.state_note)
        blank.addWidget(action("Abrir detalle de grabación", open_detail), 0, Qt.AlignLeft)
        blank.addStretch()
        self.stack.addWidget(self.split)
        self.stack.addWidget(unavailable)
        root.addWidget(self.stack, 1)
        self.model.cursor_changed.connect(self.update_cursor)
        self.model.view_changed.connect(self.update_cursor)

    def add_inspector(self):
        pane = Inspector()
        self.inspectors.append(pane)
        return pane

    def density(self, compact):
        self.density_compact = compact
        for pane in self.inspectors:
            pane.readings.verticalHeader().setDefaultSectionSize(23 if compact else 28)
        self.main_plot.setMinimumHeight(156 if compact else 190)
        for _, _, plot in self.small_charts:
            plot.setMinimumHeight((63 if compact else 66) if self.lanes else 105)
        self.bind_primary()

    def set_lanes(self, value):
        self.lanes = value
        self.aux_layout.setDirection(QBoxLayout.TopToBottom if value else QBoxLayout.LeftToRight)
        self.density(self.density_compact)

    def zoom(self, factor):
        m = self.model
        anchor = m.cursor if m.cursor is not None and m.lo <= m.cursor <= m.hi else None
        m.zoom(factor, anchor)

    def refresh(self, data):
        series = {signal.name: signal for signal in self.bridge.timeline.series}
        if series != self.names:
            preferred = self.channels.currentData() or "Ground Speed"
            self.names = series
            with QSignalBlocker(self.channels):
                self.channels.clear()
                for name, signal in series.items():
                    if signal.plotted:
                        self.channels.addItem(channel_label(name), name)
                self.channels.setCurrentIndex(max(0, self.channels.findData(preferred)))
            for pane in self.inspectors:
                pane.channels(series)
            self.bind_primary()
        geometry = self.bridge.path_geometry()
        self.map.bind(geometry)
        has_path = geometry and geometry.get("status") == "ready"
        self.map_card.setMaximumHeight(16777215 if has_path else 190)
        self.side_layout.setStretch(0, 4 if has_path else 0)
        self.state_title.setText(ui(PHASES[data.phase]))
        self.state_note.setText(data.message)
        self.stack.setCurrentIndex(0 if series else 1)
        self.update_cursor()

    def bind_primary(self, *_):
        signal = self.names.get(self.channels.currentData())
        self.main_plot.bind(signal)
        self.main_title.setText(f"{channel_label(signal.name)}   ·   {signal.unit or ui('estado')}" if signal else ui("Señal principal"))
        basis = ui("Eje temporal reconstruido con GPS Time" if signal and signal.basis == "reconstructed" else "Estados registrados")
        rate = ui("{rate} Hz declarados", rate=signal.hz) if signal and signal.hz else ""
        self.provenance.setText(f"{basis} · {rate}" if rate else basis)
        order = ("Brake Pos", "Throttle Pos", "Engine RPM", "Steering Pos", "Gear", "Ground Speed")
        rest = [self.names[name] for name in order
                if name in self.names and self.names[name] is not signal and self.names[name].plotted]
        limit = 3 if self.lanes or self.density_compact else 2
        visible_count = min(limit, len(rest))
        self.main_plot.set_time_axis(not self.lanes or not visible_count)
        for index, (card, title, plot) in enumerate(self.small_charts):
            visible = index < visible_count
            plot.set_time_axis(not self.lanes or index == visible_count - 1)
            card.setVisible(visible)
            other = rest[index] if visible else None
            plot.bind(other)
            if other:
                title.setText(f"{channel_label(other.name)}   ·   {other.unit or ui('estado')}")

    def update_cursor(self):
        m = self.model
        active = m.hi > m.lo and bool(self.names)
        for widget in (self.scrub, self.zoom_in, self.zoom_out, self.reset):
            widget.setEnabled(active)
        self.range_label.setText(f"{m.lo - m.t0:.1f} – {m.hi - m.t0:.1f} s" if active else ui("Sin eje temporal"))
        text = f"{m.cursor - m.t0:.3f} s" if active and m.cursor is not None else "—"
        self.cursor_value.setText(text)
        if active and m.cursor is not None:
            with QSignalBlocker(self.scrub):
                self.scrub.setValue(round(10_000 * min(1, max(0, (m.cursor - m.lo) / (m.hi - m.lo)))))
        else:
            with QSignalBlocker(self.scrub):
                self.scrub.setValue(0)
        values = []
        for signal in self.names.values():
            sample = signal.sample_at_or_before(m.cursor) if active and m.cursor is not None else None
            if sample is None:
                values.append("—")
            else:
                reading = f"{sample[1]:.2f}".rstrip("0").rstrip(".")
                values.append(f"{reading} {signal.unit}".rstrip())
        for pane in self.inspectors:
            pane.update_readout(text, values)

    def scrub_moved(self, value):
        m = self.model
        if m.hi > m.lo:
            m.set_cursor(m.lo + (m.hi - m.lo) * value / self.scrub.maximum())


class Garage(QWidget):
    def __init__(self, bridge, open_detail, open_compare, open_vehicle):
        super().__init__()
        self.bridge, self.open_detail = bridge, open_detail
        self.state = None
        self.rows = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        ribbon = QHBoxLayout()
        ribbon.setSpacing(12)
        self.parts = {}
        for key, name in (("base", "Base A"), ("candidate", "Candidato B")):
            card, contents = panel("SignatureStrip", pad=12, gap=5)
            contents.addWidget(label(name, "Kicker"))
            filename = label("Sin reglaje", "Chapter", True)
            sub = label("", "Small", True)
            contents.addWidget(filename)
            contents.addWidget(sub)
            self.parts[key] = (filename, sub)
            ribbon.addWidget(card, 1)
        root.addLayout(ribbon)

        self.split = QSplitter(Qt.Horizontal)
        self.split.setObjectName("garageSplit")
        self.split.setChildrenCollapsible(False)
        car, diagram = panel("Pillar", pad=12)
        diagram.addWidget(label("Ficha del coche", "CardTitle"))
        self.car = CarSchematic()
        diagram.addWidget(self.car, 1)
        diagram.addWidget(label("Vista superior · esquema genérico", "Small"))
        self.selection_title = label("Selecciona un reglaje", "Chapter", True)
        self.selection_note = label("El ajuste seleccionado se localiza en el esquema.", "Caption", True)
        diagram.addWidget(self.selection_title)
        diagram.addWidget(self.selection_note)
        self.explore = action("Explorar en detalle", self.explore_selected, glyph="right")
        diagram.addWidget(self.explore, 0, Qt.AlignLeft)
        diagram.addWidget(action("Instrumentos del coche", open_vehicle), 0, Qt.AlignLeft)
        self.split.addWidget(car)

        settings, controls = panel("Inset", pad=7)
        bar = QHBoxLayout()
        bar.setSpacing(9)
        bar.addWidget(label("Reglajes", "CardTitle"))
        bar.addStretch()
        self.category = picker("Categoría de reglajes")
        self.category.setMinimumContentsLength(11)
        self.category.addItem(ui("Todos los grupos"), "all")
        for key, description in CATEGORIES.items():
            self.category.addItem(ui(description), key)
        bar.addWidget(self.category)
        self.changed = QCheckBox(ui("Solo diferencias"))
        bar.addWidget(self.changed)
        controls.addLayout(bar)
        self.table = table(("Ajuste", "Zona", "Base A", "Candidato B"), select=True)
        controls.addWidget(self.table, 1)
        foot = QHBoxLayout()
        self.count = label("", "Small", True)
        foot.addWidget(self.count, 1)
        foot.addWidget(action("Comparación detallada", open_compare))
        controls.addLayout(foot)
        self.split.addWidget(settings)
        self.split.setStretchFactor(0, 2)
        self.split.setStretchFactor(1, 4)
        self.split.setSizes([500, 880])
        root.addWidget(self.split, 1)
        self.table.itemSelectionChanged.connect(self.read_selection)
        self.category.currentIndexChanged.connect(self.rebuild)
        self.changed.toggled.connect(self.rebuild)

    def density(self, compact):
        self.table.verticalHeader().setDefaultSectionSize(28 if compact else 39)
        self.car.setMinimumHeight(175 if compact else 230)

    def refresh(self, data):
        signature = (data.base, data.candidate)
        if self.state == signature:
            return
        self.state = signature
        for key, (filename, sub) in self.parts.items():
            setup = getattr(data, key)
            filename.setText(setup.name if setup else ui("Sin reglaje"))
            sub.setText(ui("{count} parámetros declarados", count=len(setup.parameters)) if setup else ui("Archivo SVM"))
        self.car.available = data.base is not None
        self.rebuild()

    def rebuild(self, *_):
        if self.state is None:
            return
        _, candidate = self.state
        matching = {(p.section, p.key.casefold()): p for p in candidate.parameters} if candidate else {}
        category = self.category.currentData()
        groups = self.bridge.garage_rows()
        selected_groups = (category,) if category != "all" else tuple(groups)
        rows = {}
        for group in selected_groups:
            for param, _slot, delta in groups[group]:
                key = (param.section, param.key.casefold())
                if key not in rows and (not self.changed.isChecked() or delta is not None):
                    rows[key] = (param, matching.get(key), group)
        self.rows = list(rows.values())
        with QSignalBlocker(self.table):
            self.table.clearContents()
            self.table.setRowCount(len(self.rows))
            for index, (left, right, _) in enumerate(self.rows):
                fill(self.table, index, (readable(left.key), left.section, self.value(left), self.value(right)))
                if right and right.raw != left.raw:
                    self.table.item(index, 3).setForeground(QColor(COLORS["accent"]))
            if self.rows:
                # The changed row gets focus when present.
                chosen = next((i for i, (p, q, _) in enumerate(self.rows) if q and p.raw != q.raw), 0)
                self.table.selectRow(chosen)
        self.count.setText(ui("{count} ajustes visibles", count=len(self.rows)) if self.rows else ui("Sin ajustes para esta selección."))
        self.read_selection()

    @staticmethod
    def value(parameter):
        return (parameter.annotation or parameter.raw) if parameter else "—"

    def read_selection(self):
        index = self.table.currentRow()
        valid = 0 <= index < len(self.rows)
        self.explore.setEnabled(valid)
        if valid:
            left, right, _ = self.rows[index]
            self.car.zone = left.section
            self.selection_title.setText(readable(left.key))
            self.selection_note.setText(f"Base A  {self.value(left)}   ·   {ui('Candidato B')}  {self.value(right)}")
        else:
            self.car.zone = ""
            self.selection_title.setText(ui("Selecciona un reglaje"))
            self.selection_note.setText(ui("Los valores proceden de los SVM cargados."))
        self.car.update()

    def explore_selected(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.rows):
            left, _, group = self.rows[row]
            self.open_detail(group, left)
