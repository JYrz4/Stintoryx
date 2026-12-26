"""RE-UX-02 B/C: A/B comparison screen for two verified complete laps.

Selections come from the History catalog (verified complete laps only). The laps are re-read
in the read-only reader process (CatalogReader, mode 'laps'); stintoryx.driving.race_lap_compare checks
integrity and builds the result. Any selection change cancels the read and marks old results
obsolete, so a late answer can never be shown for the wrong pair.
"""
from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QComboBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from stintoryx.driving.race_lap_compare import CompareError, build_comparison, complete_lap_choices, eligibility
from stintoryx.ui.i18n import tr, current_language
from stintoryx.ui.theme import COLORS
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader


def _label(text='', name=None, wrap=True):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    if name:
        label.setObjectName(name)
    return label


def _fmt(value, decimals):
    return '—' if value is None else f'{value:.{decimals}f}'


def _series_colour(index):
    """Theme accent for A; for B the first theme colour that differs from the accent."""
    accent = COLORS['accent'].lower()
    if index == 0:
        return QColor(accent)
    return QColor(next(COLORS[k] for k in ('ok', 'err', 'warn', 'text') if COLORS[k].lower() != accent))


class LapCompareChart(QWidget):
    """Two real series on one axis. Lines join real samples; nothing is resampled here."""

    def __init__(self, title, x_label, y_label, parent=None):
        super().__init__(parent)
        self._title, self._x_label, self._y_label = title, x_label, y_label
        self._series = []  # (label, colour key, [(x, y)])
        self._zero_line = False
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName(title)

    def set_series(self, series, zero_line=False, x_range=None, marks=()):
        """`x_range` (optional): a fixed X domain shared with other charts; `marks`: X values drawn as dashed lines."""
        self._series = [s for s in series if len(s[2]) >= 2]
        self._zero_line = zero_line
        self._x_range, self._marks = x_range, tuple(marks)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            box = self.rect().adjusted(56, 26, -14, -30)
            p.fillRect(box, QColor(COLORS['bg_input']))
            p.setPen(QPen(QColor(COLORS['border']), 1))
            p.drawRect(box)
            p.setPen(QColor(COLORS['text']))
            p.drawText(box.left(), 16, self._title)
            p.setPen(QColor(COLORS['text_dim']))
            p.drawText(box.left(), self.height() - 8, self._x_label)
            p.drawText(4, box.top() - 6, self._y_label)
            if not self._series or box.width() < 20 or box.height() < 20:
                return
            xs = [x for _, _, pts in self._series for x, _ in pts]
            ys = [y for _, _, pts in self._series for _, y in pts] + ([0.0] if self._zero_line else [])
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            if getattr(self, '_x_range', None):
                x0, x1 = self._x_range
            if x1 <= x0:
                return
            if y1 <= y0:
                y0, y1 = y0 - 1, y1 + 1

            def pt(x, y):
                return QPointF(box.left() + (x - x0) / (x1 - x0) * box.width(),
                               box.bottom() - (y - y0) / (y1 - y0) * box.height())
            p.drawText(4, box.top() + 10, f'{y1:.1f}')
            p.drawText(4, box.bottom(), f'{y0:.1f}')
            p.drawText(box.right() - 60, self.height() - 8, f'{x1:.0f}')
            for m in getattr(self, '_marks', ()):
                if x0 <= m <= x1:
                    p.setPen(QPen(QColor(COLORS['text_dim']), 1, Qt.DotLine))
                    p.drawLine(pt(m, y0), pt(m, y1))
            if self._zero_line and y0 < 0 < y1:
                p.setPen(QPen(QColor(COLORS['text_dim']), 1, Qt.DashLine))
                p.drawLine(pt(x0, 0), pt(x1, 0))
            legend_x = box.left() + 8
            for index, (label, colour, pts) in enumerate(self._series):
                colour = _series_colour(index)
                # Second series dashed as well: A/B stay distinguishable without colour.
                pen = QPen(colour, 1.8, Qt.SolidLine if index == 0 else Qt.DashLine)
                p.setPen(pen)
                p.drawPolyline(QPolygonF([pt(x, y) for x, y in pts]))
                p.setPen(pen)
                p.drawLine(legend_x, box.top() + 9, legend_x + 12, box.top() + 9)
                p.setPen(QColor(COLORS['text']))
                p.drawText(legend_x + 16, box.top() + 13, label)
                legend_x += 24 + p.fontMetrics().horizontalAdvance(label)
        finally:
            p.end()


class RaceComparePanel(QWidget):
    comparison_ready = Signal(object)  # result dict, for tests/integration

    ROWS_DECIMALS = {'lap_time_lmu': 3, 'gps_duration': 3, 'distance': 1, 'min_speed': 1,
                     'max_speed': 1, 'mean_speed': 1, 'braking_share': 1, 'brake_events': 0, 'samples': 0}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('RaceComparePanel')
        self._sessions = []
        self._choices = []
        self._request = 0
        self._pending = None
        self.result = None
        self._reader = CatalogReader(self)
        self._reader.finished.connect(self._on_read)
        self._reader.failed.connect(self._on_failed)
        self._reader.cancelled.connect(lambda rid: self._set_status('cancelled') if rid == self._request else None)
        self.setStyleSheet(
            f"QLabel#RaceCompareBanner {{ border:1px solid {COLORS['border']}; border-radius:8px; padding:8px 10px;"
            f" background:{COLORS['bg_input']}; color:{COLORS['text']}; }}"
            f"QLabel#RaceCompareBanner[state=\"blocked\"] {{ border-left:4px solid {COLORS['warn']}; }}"
            f"QLabel#RaceCompareBanner[state=\"eligible\"] {{ border-left:4px solid {COLORS['ok']}; }}"
            f"QLabel#RaceCompareBanner[state=\"error\"] {{ border-left:4px solid {COLORS['err']}; }}"
            f"QLabel#RaceCompareSide {{ color:{COLORS['text_dim']}; font-size:11px; }}"
            f"QLabel#RaceCompareSource {{ color:{COLORS['text_dim']}; font-size:11px; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        content.setObjectName('StintoryxScrollContent')
        scroll.viewport().setObjectName('StintoryxScrollViewport')
        scroll.setWidget(content)
        content.setAutoFillBackground(False)
        root.addWidget(scroll)
        area = QVBoxLayout(content)
        area.setContentsMargins(16, 12, 16, 16)
        area.setSpacing(10)

        title = _label(tr('race_compare.title'), 'SectionHeading')
        area.addWidget(title)
        area.addWidget(_label(tr('race_compare.description'), 'SectionDescription'))

        # Selection: one card per side, identity read from the catalog (never typed in).
        pick = QGridLayout()
        pick.setSpacing(10)
        self._combo, self._side = {}, {}
        for column, side in enumerate(('a', 'b')):
            card = QFrame()
            card.setObjectName('StatusCard')
            box = QVBoxLayout(card)
            box.setContentsMargins(14, 10, 14, 10)
            heading = _label(tr(f'race_compare.lap_{side}').upper(), 'CardLabel')
            combo = QComboBox()
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(14)
            combo.setAccessibleName(tr(f'race_compare.lap_{side}'))
            combo.currentIndexChanged.connect(self._selection_changed)
            info = _label('', 'RaceCompareSide')
            for widget in (heading, combo, info):
                box.addWidget(widget)
            pick.addWidget(card, 0, column)
            pick.setColumnStretch(column, 1)
            self._combo[side], self._side[side] = combo, info
        area.addLayout(pick)

        self._banner = _label('', 'RaceCompareBanner')
        area.addWidget(self._banner)
        actions = QHBoxLayout()
        self._run = QPushButton(tr('race_compare.run'))
        self._run.setObjectName('AccentButton')
        self._run.clicked.connect(self.run)
        self._cancel = QPushButton(tr('race_catalog.load_cancel'))
        self._cancel.clicked.connect(self._reader.cancel)
        self._cancel.hide()
        self._status = _label('', 'RaceCompareSource')
        actions.addWidget(self._run)
        actions.addWidget(self._cancel)
        actions.addWidget(self._status, 1)
        area.addLayout(actions)

        # Results
        self._results = QWidget()
        results = QVBoxLayout(self._results)
        results.setContentsMargins(0, 0, 0, 0)
        results.setSpacing(10)
        kpis = QGridLayout()
        kpis.setSpacing(10)
        self._kpi = {}
        for column, key in enumerate(('delta', 'lap_time', 'braking')):
            card = QFrame()
            card.setObjectName('StatusCard')
            box = QVBoxLayout(card)
            box.setContentsMargins(14, 8, 14, 8)
            box.addWidget(_label(tr(f'race_compare.kpi_{key}').upper(), 'CardLabel'))
            value = _label('—', 'CardValue')
            source = _label('', 'RaceCompareSource')
            box.addWidget(value)
            box.addWidget(source)
            kpis.addWidget(card, 0, column)
            kpis.setColumnStretch(column, 1)
            self._kpi[key] = (value, source)
        results.addLayout(kpis)
        charts = QGridLayout()
        charts.setSpacing(10)
        self._speed_chart = LapCompareChart(tr('race_compare.chart_speed'), tr('race_compare.axis_distance'), 'km/h')
        self._delta_chart = LapCompareChart(tr('race_compare.chart_delta'), tr('race_compare.axis_progress'), 's')
        self._charts_grid = charts
        results.addLayout(charts)
        self._table = QTableWidget(0, 6)
        self._table.setHorizontalHeaderLabels([tr(f'race_compare.col_{k}') for k in
                                               ('metric', 'a', 'b', 'delta', 'unit', 'source')])
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setMinimumHeight(200)
        results.addWidget(self._table)
        self._footnote = _label(tr('race_compare.footnote'), 'RaceCompareSource')
        results.addWidget(self._footnote)
        area.addWidget(self._results)
        area.addStretch(1)
        self._layout_charts(wide=True)
        self.set_sessions([])

    # -- layout ---------------------------------------------------------------
    def _layout_charts(self, wide):
        for chart in (self._speed_chart, self._delta_chart):
            self._charts_grid.removeWidget(chart)
        if wide:
            self._charts_grid.addWidget(self._speed_chart, 0, 0)
            self._charts_grid.addWidget(self._delta_chart, 0, 1)
        else:
            self._charts_grid.addWidget(self._speed_chart, 0, 0)
            self._charts_grid.addWidget(self._delta_chart, 1, 0)
        self._wide = wide

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wide = self.width() >= 1100
        if wide != getattr(self, '_wide', None):
            self._layout_charts(wide)

    # -- data ----------------------------------------------------------------
    def set_sessions(self, sessions):
        """Catalog update from History. Keeps the current pair when it still exists."""
        keep = (self.selected('a'), self.selected('b'))
        self._sessions = list(sessions or [])
        self._choices = complete_lap_choices(self._sessions)
        self._reference_uids = self._saved_reference_uids()
        for side, combo in self._combo.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(tr('race_compare.pick'), None)
            for index, choice in enumerate(self._choices):
                combo.addItem(self._choice_label(choice), index)
            combo.blockSignals(False)
        for side, previous in zip(('a', 'b'), keep):
            if previous is not None:
                self.select(side, previous.lap_uid)
        self._selection_changed()

    def _choice_label(self, choice):
        # D1: the GPS start tells apart laps sharing a number; the time names its source.
        lap = choice.lap
        if lap is None:
            return choice.session.file_name
        if lap.recorded_lap_time_s is not None:
            duration = f' · {lap.recorded_lap_time_s:.3f} s ' + tr('race_compare.src_lmu_lap_time')
        elif lap.duration_s > 0:
            duration = f' · {lap.duration_s:.3f} s ' + tr('race_compare.src_gps_time')
        else:
            duration = ''
        gps = f' · GPS {lap.gps_start_s:.1f} s' if lap.gps_start_s is not None else ''
        star = '★ ' if choice.lap_uid in getattr(self, '_reference_uids', {}).values() else ''   # saved reference
        return f'{star}{choice.session.file_name} · #{lap.lap_number}{gps}{duration}'

    reference_path = None          # PRACTICE-COACH-01: stintoryx.telemetry.race_reference_laps file (None = its default)

    def _saved_reference_uids(self):
        """{reference key: catalog lap_uid} of the driver's saved reference laps (read only here)."""
        from stintoryx.telemetry import race_reference_laps as refs
        try:
            saved = refs.load(self.reference_path or refs.REFERENCE_PATH)
        except (OSError, ValueError):
            return {}
        return {k: r.get('catalog_lap_uid') for k, r in saved.items() if r.get('catalog_lap_uid')}

    def _reference_for(self, choice):
        """The saved reference lap of the same car / circuit / layout as `choice`, if it is in the catalog."""
        from stintoryx.telemetry import race_reference_laps as refs
        s = choice.session
        k = refs.key(s.car_name, s.circuit_id, s.track_layout)
        uid = getattr(self, '_reference_uids', {}).get(k) if k else None
        return uid if uid and uid != choice.lap_uid and any(c.lap_uid == uid for c in self._choices) else None

    def select(self, side, lap_uid):
        """Select by lap_uid (file SHA-256 + measured segment), never by lap number."""
        for index, choice in enumerate(self._choices):
            if choice.lap_uid == lap_uid:
                self._combo[side].setCurrentIndex(index + 1)
                return True
        return False

    def preselect_session(self, session):
        """History shortcut: first two verified laps of one recording, if it has them."""
        laps = [c for c in self._choices if c.session.file_path == session.file_path]
        if len(laps) >= 2:
            self.select('a', laps[0].lap_uid)
            self.select('b', laps[1].lap_uid)

    def selected(self, side):
        if side not in getattr(self, '_combo', {}):
            return None
        index = self._combo[side].currentData()
        return self._choices[index] if isinstance(index, int) and index < len(self._choices) else None

    def _describe(self, choice):
        if choice is None:
            return ''
        s, lap = choice.session, choice.lap
        parts = [s.circuit_id, s.track_layout, s.car_name, s.session_type]
        gps = f'GPS {lap.gps_start_s:.2f}–{lap.gps_end_s:.2f} s' if lap and lap.gps_start_s is not None else ''
        return ' · '.join(p for p in parts if p) + ('\n' + gps if gps else '')

    def _selection_changed(self, *_):
        # A changed pair invalidates any read in flight and any result on screen.
        self._reader.cancel(silent=True)
        self._request += 1
        had_result = self.result is not None
        self.result = None
        self._results.hide()
        a, b = self.selected('a'), self.selected('b')
        if a is None and b is not None:          # PRACTICE-COACH-01: A defaults to the saved reference of B's car
            uid = self._reference_for(b)
            if uid and self.select('a', uid):
                return                               # select() re-entered this handler with the full pair
        for side, choice in (('a', a), ('b', b)):
            self._side[side].setText(self._describe(choice))
        verdict = eligibility(a, b, self._sessions)
        self._verdict = verdict
        state = 'eligible' if verdict.eligible else 'blocked'
        self._banner.setText(verdict.message)
        self._set_banner_state(state)
        self._run.setEnabled(verdict.eligible)
        self._cancel.hide()
        self._status.setText(tr('race_compare.outdated') if had_result else '')
        for combo in self._combo.values():
            combo.setEnabled(bool(self._choices))

    def _set_banner_state(self, state):
        self._banner.setProperty('state', state)
        self._banner.style().unpolish(self._banner)
        self._banner.style().polish(self._banner)

    def _set_status(self, state):
        self._cancel.setVisible(state == 'loading')
        self._run.setEnabled(state != 'loading' and getattr(self, '_verdict', None) is not None
                             and self._verdict.eligible)
        self._status.setText(tr(f'race_compare.status_{state}'))

    def run(self):
        a, b = self.selected('a'), self.selected('b')
        if not eligibility(a, b, self._sessions).eligible:
            return
        self._pending = (a, b)
        self._request = self._reader.start({
            'mode': 'laps', 'language': current_language(),
            'requests': [{'path': c.session.file_path, 'lap_uid': c.local_uid,
                          'sha256': c.session.file_sha256} for c in (a, b)],
        }, item_count=2)
        self._set_status('loading')

    def _on_failed(self, request_id, reason):
        if request_id != self._request:
            return
        self._show_error(reason)

    def _show_error(self, code):
        self._set_status('error')
        key = f'race_compare.error_{code}'
        text = tr(key)
        self._banner.setText(text if text != key else tr('race_compare.error_read_failed'))
        self._set_banner_state('error')

    def _on_read(self, request_id, items):
        if request_id != self._request or self._pending is None:
            return  # answer for a pair that is no longer selected
        a, b = self._pending
        payloads = {item.get('index'): item for item in items if item.get('type') == 'lap'}
        try:
            result = build_comparison(a, b, payloads.get(0), payloads.get(1))
        except CompareError as error:
            self._show_error(error.code)
            return
        self.result = result
        self._render(result)
        self._set_status('ready')
        self.comparison_ready.emit(result)

    def _render(self, result):
        rows = {row['key']: row for row in result['rows']}
        delta_value, delta_source = self._kpi['delta']
        delta_value.setText(f"{result['b_minus_a_s']:+.3f} s")
        delta_source.setText(tr('race_compare.src_gps_time'))
        lap_value, lap_source = self._kpi['lap_time']
        lmu = rows['lap_time_lmu']
        lap_value.setText('—' if lmu['delta'] is None else f"{lmu['delta']:+.3f} s")
        lap_source.setText(tr('race_compare.src_lmu_lap_time') if lmu['delta'] is not None
                           else tr('race_compare.lap_time_missing'))
        brake_value, brake_source = self._kpi['braking']
        braking = result.get('braking')
        if braking:
            spread = braking['greatest_start_spread_m']
            brake_value.setText(f"{braking['comparable_zones']}"
                                + (f" · {spread:.1f} m" if spread is not None else ''))
            brake_source.setText(tr('race_compare.braking_source'))
        else:
            brake_value.setText('—')
            brake_source.setText(tr('race_compare.braking_unavailable'))
        self._table.setRowCount(len(result['rows']))
        for r, row in enumerate(result['rows']):
            decimals = self.ROWS_DECIMALS.get(row['key'], 2)
            values = (tr(f"race_compare.row_{row['key']}"),
                      _fmt(row['a'], decimals), _fmt(row['b'], decimals),
                      '—' if row['delta'] is None else f"{row['delta']:+.{decimals}f}",
                      row['unit'], tr(f"race_compare.src_{row['provenance']}"))
            for c, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if c in (1, 2, 3):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self._table.setItem(r, c, item)
        label_a = f"A · #{result['a']['lap']}"
        label_b = f"B · #{result['b']['lap']}"
        self._speed_chart.set_series([(label_a, 'accent', result['speed_a']), (label_b, 'warn', result['speed_b'])])
        self._delta_chart.set_series([(tr('race_compare.delta_legend'), 'accent',
                                       [(p, d) for p, d, _ in result['delta_points']])], zero_line=True)
        self._results.show()

    def closeEvent(self, event):
        self._reader.cancel(silent=True)
        super().closeEvent(event)
