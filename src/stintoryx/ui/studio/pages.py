"""Recomposed session, telemetry and setup screens."""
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
from .plots import CarSchematic, SignalPlot, TrackPortrait, sarthe_reference
from .skin import COLORS
from .texts import ui

PHASES = {"empty": "Sin grabación", "loading": "Leyendo grabación",
          "ready": "Canales sincronizados", "partial": "Datos parciales", "error": "Error de lectura"}


def lap_time(seconds):
    whole = round(seconds * 1000)
    minutes, remainder = divmod(whole, 60_000)
    return f"{minutes}:{remainder // 1000:02}.{remainder % 1000:03}"


def status(widget, phase, text):
    if widget.property("state") != phase:
        widget.setProperty("state", phase)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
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


class Overview(QWidget):
    def __init__(self, bridge, navigate, choose_file):
        super().__init__()
        self.bridge = bridge
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(0, 0, 0, 0)
        self.layout_box.setSpacing(15)
        hero, hero_row = panel("Hero", horizontal=True, pad=26, gap=28)
        self.hero_row = hero_row
        left = QVBoxLayout()
        left.setSpacing(5)
        left.addStretch(1)
        self.source = label("", "Kicker")
        self.title = label("Centro de sesión", "HeroTitle", True)
        self.context = label("", "Caption", True)
        self.overline = label("MEJOR VUELTA REGISTRADA", "Small")
        self.best = label("—", "HeroNumber")
        self.delta_caption = label("DELTA A LA SEGUNDA", "Small")
        self.delta = label("", "Number")
        left.addWidget(self.source)
        left.addSpacing(8)
        left.addWidget(self.title)
        left.addWidget(self.context)
        left.addSpacing(11)
        timing = QHBoxLayout()
        timing.setSpacing(28)
        for title, reading in ((self.overline, self.best), (self.delta_caption, self.delta)):
            result = QVBoxLayout()
            result.setSpacing(3)
            result.addWidget(title)
            result.addWidget(reading)
            timing.addLayout(result)
        timing.addStretch()
        left.addLayout(timing)
        left.addSpacing(14)
        actions = QHBoxLayout()
        self.analyze = action("Analizar vueltas", lambda: navigate("telemetry"), "Primary")
        self.open_file = action("Abrir grabación…", choose_file, glyph="file")
        actions.addWidget(self.analyze)
        actions.addWidget(self.open_file)
        actions.addStretch()
        left.addLayout(actions)
        left.addStretch()
        hero_row.addLayout(left, 10)
        frame, right = panel("Inset", pad=10)
        self.map_title = label("Plano de circuito", "CardTitle")
        right.addWidget(self.map_title)
        self.track = TrackPortrait(bridge.model, portrait=True)
        right.addWidget(self.track, 1)
        self.map_source = label("", "Small", True)
        right.addWidget(self.map_source)
        hero_row.addWidget(frame, 7)
        self.hero = hero
        self.layout_box.addWidget(hero, 2)

        self.metrics = {}
        rail, strip = panel("SignatureStrip", horizontal=True, pad=1, gap=1)
        for key, title in (("laps", "VUELTAS CON TIEMPO LMU"), ("channels", "SEÑALES SINCRONIZADAS"),
                           ("setup", "REGLAJE BASE")):
            card, content = panel("Inset", pad=13, gap=5)
            content.addWidget(label(title, "Small"))
            value = label("—", "Number" if key != "setup" else "Chapter", True)
            content.addWidget(value)
            self.metrics[key] = value
            strip.addWidget(card, 1)
        self.layout_box.addWidget(rail)

        lower = QHBoxLayout()
        lower.setSpacing(13)
        lap_card, lap_layout = panel("Inset", pad=12)
        lap_layout.addWidget(label("Balance de vueltas", "CardTitle"))
        self.laps = table(("Vuelta", "Tiempo LMU", "Δ mejor"))
        lap_layout.addWidget(self.laps)
        lap_layout.addStretch()
        self.lap_note = label("", "Small", True)
        lap_layout.addWidget(self.lap_note)
        lower.addWidget(lap_card, 5)
        next_card, choices = panel("Pillar", pad=16)
        choices.addWidget(label("Continuar la sesión", "Chapter", True))
        choices.addSpacing(4)
        for title, route in (("Comparar A/B", "compare"), ("Preparar un ensayo", "engineer")):
            choices.addWidget(action(title, lambda _=False, key=route: navigate(key), glyph="right"),
                              0, Qt.AlignLeft)
        choices.addStretch()
        lower.addWidget(next_card, 3)
        self.layout_box.addLayout(lower)
        self.layout_box.addStretch(1)

    def density(self, compact):
        self.hero.setMinimumHeight(300 if compact else 365)
        self.hero.update()
        self.layout_box.setSpacing(9 if compact else 14)
        self.laps.verticalHeader().setDefaultSectionSize(31 if compact else 40)
        self.size_lap_table()

    def size_lap_table(self):
        row_height = self.laps.verticalHeader().defaultSectionSize()
        header_height = self.laps.horizontalHeader().sizeHint().height()
        self.laps.setFixedHeight(header_height + min(max(self.laps.rowCount(), 1), 8) * row_height + 2)

    def refresh(self, data):
        provenance = "  ·  ".join(ui(part).upper() for part in (data.source, PHASES[data.phase]))
        status(self.source, data.phase, provenance)
        self.title.setText(data.circuit or ui("Centro de sesión"))
        context = "  ·  ".join(value for value in (data.car, data.session_type) if value)
        self.context.setText(context or ui("Abre una grabación local para empezar."))
        timed = sorted(duration for _, duration in data.laps)
        best = timed[0] if timed else None
        self.best.setText(lap_time(best) if best is not None else "—")
        comparable = len(timed) > 1
        self.delta_caption.setVisible(comparable)
        self.delta.setVisible(comparable)
        self.delta.setText(f"+{timed[1] - best:.3f} s" if comparable else "")
        self.metrics["laps"].setText(str(len(data.laps)) if data.phase != "empty" else "—")
        self.metrics["channels"].setText(str(data.channels) if data.phase != "empty" else "—")
        self.metrics["setup"].setText(data.base.name if data.base else ui("Sin base"))
        track = self.bridge.path_geometry()
        recorded = track is not None and track["status"] == "ready"
        reference = not recorded and (data.phase == "empty" or same_circuit(data.circuit, "Le Mans") is True)
        reference = sarthe_reference() if reference else None
        self.track.bind(track, reference=reference)
        if reference is not None:
            self.map_title.setText(ui("Referencia · Circuit de la Sarthe"))
            self.map_source.setText(ui("Geometría de referencia · sin cursor de sesión"))
        else:
            self.map_title.setText(ui("Recorrido de la grabación" if recorded else "Plano de circuito"))
            self.map_source.setText(ui("Posición registrada · plano local") if recorded else "")
        self.laps.setRowCount(len(data.laps))
        self.size_lap_table()
        for row, (number, duration) in enumerate(data.laps):
            fill(self.laps, row, (ui("Vuelta {number}", number=number), lap_time(duration),
                                  ui("Referencia") if duration == best else f"+{duration - best:.3f} s"))
        self.lap_note.setText(ui("Tiempos de vueltas completas verificados por el lector." if data.laps else
                                 "El balance necesita tiempos LMU verificados en la grabación."))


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


class Analysis(QWidget):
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
        controls.addWidget(label("Vuelta visible", "Small"))
        self.laps = picker("Vuelta visible")
        self.laps.setMaximumWidth(315)
        self.laps.setPlaceholderText(ui("Grabación completa"))
        self.laps.currentIndexChanged.connect(self.select_lap)
        controls.addWidget(self.laps, 1)
        controls.addSpacing(14)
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

    def select_lap(self, index):
        if self.bridge.select_lap(index):
            self.open_detail()

    def sync_lap_picker(self):
        options, selected = self.bridge.lap_options()
        with QSignalBlocker(self.laps):
            if options != tuple(self.laps.itemData(i, Qt.ToolTipRole) for i in range(self.laps.count())):
                self.laps.clear()
                for index, option in enumerate(options):
                    duration, separator, _ = option.partition(" s · ")
                    self.laps.addItem(duration + " s)" if separator else option)
                    self.laps.setItemData(index, option, Qt.ToolTipRole)
            self.laps.setCurrentIndex(selected)
        self.laps.setToolTip(options[selected] if 0 <= selected < len(options) else "")
        self.laps.setEnabled(bool(options))

    def refresh(self, data):
        self.sync_lap_picker()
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
                number = f"{sample[1]:.2f}".rstrip("0").rstrip(".")
                values.append(f"{number} {signal.unit}".rstrip())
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
        for key, name in (("base", "BASE A"), ("candidate", "CANDIDATO B")):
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
