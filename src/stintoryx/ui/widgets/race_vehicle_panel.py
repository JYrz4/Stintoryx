"""RE-VIS-03: vehicle instrumentation for an offline LMU recording.

Shows the value of the last REAL sample at or before the shared timeline cursor (the same rule
as the timeline readout), with its age and basis. Gauge scales are the observed range of the
recording (calculated, labelled as such). Missing channels show an empty state, never a value.
No vehicle drawing is shown: there is no authentic LMU car model in the data.
"""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from stintoryx.telemetry import race_visual_context as ctx
from stintoryx.ui.i18n import tr
from stintoryx.ui.theme import COLORS


def _label(name=None, wrap=True):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    if name:
        label.setObjectName(name)
    return label


class _Gauge(QWidget):
    """Arc gauge (speed, RPM) or bar gauge (pedals, steering). Paint reads theme colours live."""

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.kind = kind  # 'arc' | 'bar' | 'center'
        self.title, self.unit, self.colour = '', '', 'accent'
        self.value = None
        self.lo, self.hi = 0.0, 1.0
        self.decimals = 0
        self.setMinimumSize(*((130, 110) if kind == 'arc' else (54, 110) if kind == 'bar' else (130, 110)))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_state(self, title, value, lo, hi, unit, colour='accent', decimals=0):
        self.title, self.value, self.unit, self.colour, self.decimals = title, value, unit, colour, decimals
        self.lo, self.hi = float(lo), float(hi) if hi > lo else float(lo) + 1.0
        self.setAccessibleName(title)
        self.setAccessibleDescription(self.text())
        self.update()

    def text(self):
        return '—' if self.value is None else f'{self.value:.{self.decimals}f}'

    def _fraction(self):
        if self.value is None:
            return None
        return min(1.0, max(0.0, (self.value - self.lo) / (self.hi - self.lo)))

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            dim, text, track = QColor(COLORS['text_dim']), QColor(COLORS['text']), QColor(COLORS['border'])
            colour = QColor(COLORS[self.colour])
            fraction = self._fraction()
            r = self.rect()
            if self.kind == 'arc':
                # the unit (below the value) must end above the title row: 8 + side*2/3 + 18 <= height - 18
                side = max(20.0, min(r.width() - 16, (r.height() - 44) * 1.33))
                arc = QRectF((r.width() - side) / 2, 8, side, side)
                p.setPen(QPen(track, 9, Qt.SolidLine, Qt.RoundCap))
                p.drawArc(arc, 210 * 16, -240 * 16)
                if fraction is not None:
                    p.setPen(QPen(colour, 9, Qt.SolidLine, Qt.RoundCap))
                    p.drawArc(arc, 210 * 16, int(-240 * 16 * fraction))
                big = QFont(self.font())
                big.setPointSizeF(max(10.0, side / 6.5))
                big.setBold(True)
                p.setFont(big)
                p.setPen(text if self.value is not None else dim)
                p.drawText(arc, Qt.AlignCenter, self.text())
                p.setFont(self.font())
                p.setPen(dim)
                p.drawText(QRectF(arc.left(), arc.center().y() + side / 6, arc.width(), 18),
                           Qt.AlignHCenter, self.unit)
                p.drawText(QRectF(0, r.height() - 18, r.width(), 18), Qt.AlignHCenter, self.title)
            elif self.kind == 'bar':
                bar = QRectF(r.width() / 2 - 9, 22, 18, r.height() - 44)
                p.fillRect(bar, track)
                if fraction is not None:
                    filled = bar.adjusted(0, bar.height() * (1 - fraction), 0, 0)
                    p.fillRect(filled, colour)
                p.setPen(text if self.value is not None else dim)
                p.drawText(QRectF(0, 0, r.width(), 18), Qt.AlignHCenter, f'{self.text()} {self.unit}'.strip())
                p.setPen(dim)
                p.drawText(QRectF(0, r.height() - 18, r.width(), 18), Qt.AlignHCenter, self.title)
            else:  # 'center': signed bar around zero (steering)
                bar = QRectF(8, r.height() / 2 - 6, r.width() - 16, 12)
                p.fillRect(bar, track)
                p.setPen(QPen(dim, 1))
                p.drawLine(int(bar.center().x()), int(bar.top() - 4), int(bar.center().x()), int(bar.bottom() + 4))
                if self.value is not None:
                    span = max(abs(self.lo), abs(self.hi), 1e-9)
                    half = bar.width() / 2 * min(1.0, abs(self.value) / span)
                    x = bar.center().x()
                    p.fillRect(QRectF(x, bar.top(), half, bar.height()) if self.value >= 0
                               else QRectF(x - half, bar.top(), half, bar.height()), colour)
                p.setPen(text if self.value is not None else dim)
                p.drawText(QRectF(0, 0, r.width(), bar.top() - 2), Qt.AlignHCenter | Qt.AlignBottom,
                           f'{self.title}: {self.text()} {self.unit}'.strip())
        finally:
            p.end()


class RaceVehiclePanel(QFrame):
    """Instrument cluster bound to an existing TimelineView (read-only use of its series/cursor)."""

    COMPACT_HEIGHT = 230

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('StatusCard')
        self.setAccessibleName(tr('race_vehicle.title'))
        self._meta = None
        self._timeline = None
        self._compact = False
        self.setStyleSheet(
            f"QLabel#RaceVehicleChip {{ color:{COLORS['text_dim']}; font-size:11px; }}"
            f"QLabel#RaceVehicleGear {{ color:{COLORS['text']}; font-size:30px; font-weight:700; }}"
            f"QLabel#RaceVehicleEmpty {{ color:{COLORS['text_dim']}; font-style:italic; padding:6px; }}")
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(6)
        head = QHBoxLayout()
        self._title = _label('CardLabel', wrap=False)
        self._car = _label('CardValue')
        self._identity = _label('RaceVehicleChip')
        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        title_box.addWidget(self._title)
        title_box.addWidget(self._car)
        head.addLayout(title_box, 1)
        head.addWidget(self._identity, 1)
        root.addLayout(head)

        self._gauges = QWidget()
        grid = QGridLayout(self._gauges)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        self._speed, self._rpm = _Gauge('arc'), _Gauge('arc')
        self._throttle, self._brake = _Gauge('bar'), _Gauge('bar')
        self._steering = _Gauge('center')
        gear_box = QVBoxLayout()
        self._gear_title = _label('RaceVehicleChip', wrap=False)
        self._gear = _label('RaceVehicleGear', wrap=False)
        self._gear.setAlignment(Qt.AlignCenter)
        gear_box.addWidget(self._gear_title, 0, Qt.AlignHCenter)
        gear_box.addWidget(self._gear, 1)
        grid.addWidget(self._speed, 0, 0)
        grid.addWidget(self._rpm, 0, 1)
        grid.addWidget(self._throttle, 0, 2)
        grid.addWidget(self._brake, 0, 3)
        grid.addLayout(gear_box, 0, 4)
        grid.addWidget(self._steering, 0, 5)
        for column, stretch in enumerate((3, 3, 1, 1, 1, 2)):
            grid.setColumnStretch(column, stretch)
        root.addWidget(self._gauges, 1)
        self._compact_line = _label('CardValue')
        root.addWidget(self._compact_line)
        self._empty = _label('RaceVehicleEmpty')
        root.addWidget(self._empty)
        self._time = _label('RaceVehicleChip')
        root.addWidget(self._time)
        self._channels = _label('RaceVehicleChip')
        root.addWidget(self._channels)
        self.refresh()

    # -- bindings -------------------------------------------------------------
    def bind_timeline(self, timeline_view):
        """Subscribe to an existing TimelineView; its series and cursor are read, never changed."""
        self._timeline = timeline_view
        timeline_view.series_changed.connect(self.refresh)
        timeline_view.model.cursor_changed.connect(self.refresh)
        self.refresh()

    def set_metadata(self, meta):
        self._meta = meta if isinstance(meta, dict) else None
        self.refresh()

    def set_compact(self, compact):
        if compact != self._compact:
            self._compact = compact
            self.refresh()

    def _series(self):
        return list(getattr(self._timeline, 'series', None) or ())

    def _unavailable(self):
        return list(getattr(self._timeline, 'unavailable', None) or ())

    def _cursor(self):
        model = getattr(self._timeline, 'model', None)
        return getattr(model, 'cursor', None)

    # -- rendering ------------------------------------------------------------
    def state(self):
        """Pure data view used by refresh() and tests."""
        series = self._series()
        cursor = self._cursor()
        return {
            'identity': ctx.identity(self._meta),
            'instruments': {i['key']: i for i in ctx.instruments(self._meta, series, self._unavailable())},
            'values': ctx.snapshot(series, cursor),
            'cursor': cursor,
            't0': getattr(getattr(self._timeline, 'model', None), 't0', None),
            'groups': ctx.channel_groups(self._meta),
            'synced': bool(series),
        }

    def refresh(self, *_):
        s = self.state()
        ident = s['identity']
        self._title.setText(tr('race_vehicle.title').upper())
        self._gear_title.setText(tr('race_vehicle.gear'))
        car = ident['car']['value']
        self._car.setText(car or tr('race_vehicle.car_unknown'))
        parts = [ident['car_class']['value'], ident['session']['value']]
        provenance = tr('race_vehicle.identity_declared') if car else tr('race_vehicle.identity_missing')
        self._identity.setText(' · '.join([p for p in parts if p] + [provenance]))

        values, inst = s['values'], s['instruments']

        def gauge(widget, key, title, colour, decimals=0):
            entry, reading = inst[key], values.get(key)
            lo, hi = entry.get('range') or (0.0, 100.0 if entry['unit'] == '%' else 1.0)
            if key in ('throttle', 'brake'):
                lo, hi = 0.0, 100.0
            widget.set_state(title, None if reading is None else reading['value'], min(0.0, lo), hi,
                             entry['unit'], colour, decimals)
            widget.setToolTip(self._instrument_tip(entry))
        gauge(self._speed, 'speed', tr('race.telemetry.speed'), 'accent')
        gauge(self._rpm, 'rpm', tr('race.timeline.ch_rpm'), 'warn')
        gauge(self._throttle, 'throttle', tr('race.telemetry.throttle'), 'ok')
        gauge(self._brake, 'brake', tr('race.telemetry.brake'), 'err')
        gauge(self._steering, 'steering', tr('race.timeline.ch_steering'), 'accent', 1)
        gear = values.get('gear')
        self._gear.setText(ctx.gear_label(gear['value']) if gear else '—')
        self._gear.setToolTip(self._instrument_tip(inst['gear']))

        has_values = bool(values)
        if self._meta is None and not s['synced']:
            empty = tr('race_vehicle.empty_no_recording')
        elif not s['synced']:
            empty = tr('race_vehicle.empty_no_timeline')
        elif not has_values:
            empty = tr('race_vehicle.empty_no_cursor')
        else:
            empty = ''
        self._empty.setText(empty)
        self._empty.setVisible(bool(empty))
        self._gauges.setVisible(not self._compact and s['synced'])
        self._compact_line.setVisible(self._compact and has_values)
        # Compact strip: one line of values; identity lives in the shell cards, details in tooltips.
        for widget in (self._car, self._identity):
            widget.setVisible(not self._compact)
        if self._compact and has_values:
            self._compact_line.setText(self._compact_text(values))
        self._time.setText(self._time_text(s))
        self._time.setVisible(bool(self._time.text()) and not self._compact)
        self.setToolTip(self._time.text() if self._compact else '')
        counts = [tr(f"race_vehicle.group_{g['key']}") + f": {len(g['channels'])}" for g in s['groups'] if g['channels']]
        self._channels.setText(tr('race_vehicle.channels_available').format(groups=' · '.join(counts)) if counts else '')
        self._channels.setToolTip('\n'.join(
            f"{c['name']} · {c['hz']} Hz · {c['unit'] or '—'}" for g in s['groups'] for c in g['channels']))
        self._channels.setVisible(bool(counts) and not self._compact)

    def _compact_text(self, values):
        def fmt(key, decimals, unit):
            v = values.get(key)
            return '—' if v is None else f"{v['value']:.{decimals}f}{unit}"
        gear = values.get('gear')
        return '  ·  '.join((f"{fmt('speed', 0, ' km/h')}", f"{fmt('rpm', 0, ' RPM')}",
                             f"{tr('race.telemetry.throttle')} {fmt('throttle', 0, '%')}",
                             f"{tr('race.telemetry.brake')} {fmt('brake', 0, '%')}",
                             f"{tr('race_vehicle.gear')} {ctx.gear_label(gear['value']) if gear else '—'}"))

    def _time_text(self, s):
        if s['cursor'] is None or not s['values']:
            return ''
        relative = s['cursor'] - (s['t0'] or 0.0)
        ages = [v['age_s'] for v in s['values'].values()]
        return tr('race_vehicle.time_line').format(t=f"{relative:.3f}", gps=f"{s['cursor']:.3f}",
                                                   age=f"{max(ages) * 1000:.0f}")

    def _instrument_tip(self, entry):
        status = tr(f"race_vehicle.status_{entry['status']}")
        rate = f" · {entry['hz']} Hz" if entry.get('hz') else ''
        reason = f" · {entry['reason']}" if entry.get('reason') else ''
        scale = ''
        if entry.get('range') and entry['unit'] != '%':
            scale = '\n' + tr('race_vehicle.scale_observed').format(lo=f"{entry['range'][0]:.0f}",
                                                                    hi=f"{entry['range'][1]:.0f}", unit=entry['unit'])
        return f"{entry['channel']}{rate}\n{status}{reason}{scale}"
