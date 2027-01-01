"""Offline telemetry: independent channel plots, GPS Time timeline and braking-event analysis."""
from bisect import bisect_left
import json
from pathlib import Path
import threading
import time

from PySide6.QtCore import QPointF, QProcess, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFileDialog, QScrollArea, QApplication, QToolTip, QComboBox,
    QSplitter, QFrame,
)
from stintoryx.core.race_identity import circuit_key, plain
from stintoryx.telemetry.race_duckdb import EXPLORATION_CHANNELS
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
from stintoryx.telemetry.race_telemetry import LapTrace, Sample
from stintoryx.ui.i18n import tr, current_language
from stintoryx.ui.widgets.race_driving_panel import DrivingOverviewPanel
from stintoryx.ui.widgets.race_event_nav import BrakeEventNavigator, BrakeEventDetailCard, retheme_lab_styles
from stintoryx.ui.widgets.race_timeline import TimelineView


def _closest_envelope_sample(points, indices, count, ceiling, width, height, cursor_x, cursor_y, floor=0):
    """Nearest *retained* value in pixel space. Not a timestamp or raw-sample lookup."""
    if not points or count < 1 or ceiling <= floor or width <= 0 or height <= 0:
        return None
    approx = cursor_x * max(1, count - 1) / width
    spot = bisect_left(indices, approx)
    # The min/max envelope can include adjacent peaks at almost the same X.
    # Use nearby points and Y proximity to disambiguate the displayed value.
    nearby = points[max(0, spot - 8):min(len(points), spot + 9)]
    return min(nearby, key=lambda point: (
        (point[0] * width / max(1, count - 1) - cursor_x) ** 2
        + (height * (1 - (point[1] - floor) / (ceiling - floor)) - cursor_y) ** 2
    ))


class ChannelPlot(QWidget):
    def __init__(self, channel, parent=None):
        super().__init__(parent)
        self.channel = channel
        self._indices = tuple(item[0] for item in channel['points'])
        self._hover = None
        self.setMouseTracking(True)
        self.setMinimumHeight(160)
        self.setAccessibleName(channel['name'])

    def _chart_box(self):
        return self.rect().adjusted(65, 12, -18, -35)

    def _floor(self):
        return self.channel['minimum'] if self.channel.get('independent') else 0

    def _ceiling(self):
        if self.channel.get('independent'):
            floor, high = self._floor(), self.channel['maximum']
            return high if high > floor else floor + max(1e-6, abs(floor) * .01)
        return 100 if self.channel['unit'] == '%' else max(1, self.channel['maximum'])

    def paintEvent(self, event):
        from stintoryx.ui.theme import COLORS
        c = self.channel
        box = self._chart_box()
        floor, ceiling = self._floor(), self._ceiling()
        span = ceiling - floor
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            # Frame drawn 6 px outside the data box so the 0 % / 100 % references stay distinct
            # (data, cursor and hover geometry still use the unchanged _chart_box()).
            p.setPen(QPen(QColor(COLORS['border']), 1))
            p.drawRect(box.adjusted(0, -6, 0, 6))
            p.drawLine(box.left(), box.center().y(), box.right(), box.center().y())
            percent = c['unit'] == '%' and not c.get('independent')
            if percent:
                p.setPen(QPen(QColor(COLORS['text_dim']), 1, Qt.DashLine))
                for y in (box.bottom() - box.height(), box.bottom()):  # same mapping as the data
                    p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
            p.setPen(QColor(COLORS['text']))
            p.drawText(3, box.top() + 12, '100 %' if percent else f'{ceiling:.4g}')
            p.drawText(3, box.bottom(), '0 %' if percent else f'{floor:.4g}')
            p.drawText(box.left(), self.height() - 10, '0')
            p.drawText(box.right() - 45, self.height() - 10, str(c['count'] - 1))
            points = QPolygonF([QPointF(box.left() + i / max(1, c['count'] - 1) * box.width(),
                                       box.bottom() - (value - floor) / span * box.height()) for i, value in c['points']])
            p.setPen(QPen(QColor(COLORS['accent']), 2))
            if len(points) == 1:
                p.drawEllipse(points[0], 3, 3)
            else:
                p.drawPolyline(points)
            if self._hover is not None:
                idx, value = self._hover
                x = box.left() + idx / max(1, c['count'] - 1) * box.width()
                y = box.bottom() - (value - floor) / span * box.height()
                p.setPen(QPen(QColor(COLORS['accent']), 1, Qt.DashLine))
                p.drawLine(int(x), box.top(), int(x), box.bottom())
                p.setPen(QPen(QColor(COLORS['accent']), 2))
                p.setBrush(QColor(COLORS['accent']))
                p.drawEllipse(QPointF(x, y), 4, 4)
        finally:
            p.end()

    def mouseMoveEvent(self, event):
        box = self._chart_box()
        pos = event.position()
        if box.width() <= 0 or box.height() <= 0 or not box.contains(pos.toPoint()):
            self._hide_cursor()
            return
        closest = _closest_envelope_sample(
            self.channel['points'], self._indices, self.channel['count'],
            self._ceiling(), box.width(), box.height(),
            pos.x() - box.left(), pos.y() - box.top(), floor=self._floor())
        if closest is None:
            self._hide_cursor()
            return
        value = (closest[0], closest[1])
        if self._hover != value:
            self._hover = value
            self.update()
        english = current_language() == 'en-US'
        label = 'Sample index' if english else 'Índice de muestra'
        footnote = 'Nearest plotted sample (not time)' if english else 'Muestra dibujada más cercana (no es tiempo)'
        QToolTip.showText(event.globalPosition().toPoint(),
                          f"{self.channel['name']}: {value[1]:.3f} {self.channel['unit']}\n"
                          f"{label}: {value[0]}\n{footnote}", self)

    def _hide_cursor(self):
        QToolTip.hideText()
        if self._hover is not None:
            self._hover = None
            self.update()

    def leaveEvent(self, event):
        self._hide_cursor()
        super().leaveEvent(event)

    def hideEvent(self, event):
        # Leave is not guaranteed when a tab switch hides the plot under the mouse.
        self._hide_cursor()
        super().hideEvent(event)


LAP_COMBO_CHARS = 30      # RACE-DATA-02: the lap selector never sizes the header after its longest label


class RaceTelemetryHeader(QFrame):
    """Cyberpunk header card displaying telemetry metadata, status badges, and session chips."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("RaceTelemetryHeader")

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 8, 10, 8)
        main_layout.setSpacing(6)

        # Row 1: Executive Top Bar (Badges, Session Chips, Lap Selector, Action Controls)
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(6)

        self._badge_lmu = QLabel(tr("race.timeline.badge_lmu"), self)
        self._badge_lmu.setObjectName("RaceBadgeLMU")
        self._badge_lmu.setToolTip(tr("race.timeline.badge_lmu_tip"))

        self._badge_sync = QLabel(tr("race.timeline.badge_unsynced"), self)
        self._badge_sync.setObjectName("RaceBadgeSync")
        self._badge_sync.setProperty("synced", "false")
        self._badge_sync.setToolTip(tr("race.timeline.badge_unsynced"))

        self._badge_trace = QLabel(tr("race.timeline.badge_partial"), self)
        self._badge_trace.setObjectName("RaceBadgeTrace")
        self._badge_trace.setProperty("complete", "false")
        self._badge_trace.setToolTip(tr("race.timeline.badge_trace_tip"))
        self._badge_trace.hide()

        row1.addWidget(self._badge_lmu)
        row1.addWidget(self._badge_sync)
        row1.addWidget(self._badge_trace)

        self._chip_duration = QLabel(f"{tr('race.timeline.header_duration')}: —", self)
        self._chip_duration.setObjectName("RaceChipDuration")

        row1.addWidget(self._chip_duration)

        self._selector_container = QHBoxLayout()
        self._selector_container.setContentsMargins(0, 0, 0, 0)
        self._selector_container.setSpacing(4)
        row1.addLayout(self._selector_container)

        row1.addStretch(1)

        self._controls_layout = QHBoxLayout()
        self._controls_layout.setContentsMargins(0, 0, 0, 0)
        self._controls_layout.setSpacing(6)
        row1.addLayout(self._controls_layout)

        main_layout.addLayout(row1)
        self._row1 = row1
        # RACE-DATA-02: the lap selector moves here when row 1 would not fit the usable width (e.g. 2560 px at 125 %)
        self._selector_wrap = QHBoxLayout()
        self._selector_wrap.setContentsMargins(0, 0, 0, 0)
        self._selector_wrap.addStretch(1)          # the selector keeps its own width on its row
        main_layout.addLayout(self._selector_wrap)

        # Row 2: Status & Notice strip
        self._notice_layout = QVBoxLayout()
        self._notice_layout.setContentsMargins(0, 0, 0, 0)
        self._notice_layout.setSpacing(2)
        main_layout.addLayout(self._notice_layout)

        # Row 3: Recording metadata container
        self._meta_container = QVBoxLayout()
        self._meta_container.setContentsMargins(0, 0, 0, 0)
        self._meta_container.setSpacing(2)
        main_layout.addLayout(self._meta_container)

        self._apply_style()

    def _apply_style(self):
        from stintoryx.ui.theme import COLORS
        bg = COLORS.get("bg_panel", "#11151f")
        border = COLORS.get("border", "#1f2738")
        text = COLORS.get("text", "#e6edf3")
        text_dim = COLORS.get("text_dim", "#7d8590")

        self.setStyleSheet(f"""
            QFrame#RaceTelemetryHeader {{
                background-color: {bg};
                border: 1px solid {border};
                border-radius: 6px;
            }}
            QFrame#RaceHeaderEvidenceFrame {{
                background-color: #0b0e14;
                border: 1px solid #1a2234;
                border-left: 3px solid #38bdf8;
                border-radius: 4px;
                padding: 4px 8px;
            }}
            QLabel#RaceBadgeLMU {{
                background-color: #0c2338;
                border: 1px solid #0284c7;
                color: #38bdf8;
                border-radius: 3px;
                font-weight: 700;
                font-size: 11px;
                padding: 3px 6px;
                letter-spacing: 0.5px;
            }}
            QLabel#RaceBadgeSync[synced="true"] {{
                background-color: #062e20;
                border: 1px solid #059669;
                color: #34d399;
                border-radius: 3px;
                font-weight: 700;
                font-size: 11px;
                padding: 3px 6px;
                letter-spacing: 0.5px;
            }}
            QLabel#RaceBadgeSync[synced="false"] {{
                background-color: #2b1d0c;
                border: 1px solid #b45309;
                color: #fbbf24;
                border-radius: 3px;
                font-weight: 700;
                font-size: 11px;
                padding: 3px 6px;
                letter-spacing: 0.5px;
            }}
            QLabel#RaceBadgeTrace[complete="true"] {{
                background-color: #062e20;
                border: 1px solid #059669;
                color: #34d399;
                border-radius: 3px;
                font-weight: 700;
                font-size: 11px;
                padding: 3px 6px;
            }}
            QLabel#RaceBadgeTrace[complete="false"] {{
                background-color: #2e1a06;
                border: 1px solid #d97706;
                color: #f59e0b;
                border-radius: 3px;
                font-weight: 700;
                font-size: 11px;
                padding: 3px 6px;
            }}
            QLabel#RaceChipCircuit, QLabel#RaceChipCar, QLabel#RaceChipDuration {{
                background-color: #0e1219;
                border: 1px solid #1a2234;
                border-radius: 4px;
                color: {text};
                padding: 3px 8px;
                font-size: 11px;
            }}
            QLabel#RaceChipDuration {{
                font-family: 'Bahnschrift', 'Segoe UI';
                font-weight: 600;
                color: #38bdf8;
            }}
            QPushButton#RaceHeaderBtn {{
                background-color: #1e2638;
                border: 1px solid {border};
                color: {text};
                border-radius: 4px;
                padding: 4px 10px;
                font-weight: 600;
                font-size: 11px;
                min-height: 26px;
            }}
            QPushButton#RaceHeaderBtn:hover {{
                background-color: #2a344d;
                border-color: #3b82f6;
                color: #ffffff;
            }}
            QPushButton#RaceHeaderBtn:checked {{
                background-color: #1e3a5f;
                border-color: #38bdf8;
                color: #38bdf8;
            }}
            QPushButton#RaceHeaderBtn:disabled {{
                color: {text_dim};
                border-color: #151b26;
                background-color: #0d1118;
            }}
        """)
        retheme_lab_styles(self)

    def set_sync_state(self, synced: bool):
        self._badge_sync.setProperty("synced", "true" if synced else "false")
        self._badge_sync.setText(
            tr("race.timeline.badge_synced") if synced else tr("race.timeline.badge_unsynced")
        )
        self._badge_sync.setToolTip(
            tr("race.timeline.badge_gps_tip") if synced else tr("race.timeline.badge_unsynced")
        )
        self._badge_sync.style().unpolish(self._badge_sync)
        self._badge_sync.style().polish(self._badge_sync)

    def set_session_info(self, duration_s: float = 0.0, is_complete: bool = False):
        # Car/circuit identity is shown once, in the dashboard shell header.
        d_label = tr("race.timeline.header_duration")
        dur_txt = f"{duration_s:.2f} s" if duration_s > 0 else "—"
        self._chip_duration.setText(f"{d_label}: {dur_txt}")
        if duration_s > 0:
            self._chip_duration.setToolTip(f"{d_label}: {dur_txt}\n{tr('race.timeline.source_calculated_duration')}")
        else:
            self._chip_duration.setToolTip(f"{d_label}: {tr('common.not_available')}")
        self.update_trace_badge(is_complete)

    def update_segment_duration(self, duration_s: float, is_complete: bool = False, is_comparison: bool = False):
        d_label = tr("race.timeline.header_duration")
        if is_comparison:
            self._chip_duration.setText(f"{d_label}: MULTI")
            self.update_trace_badge(True)
        else:
            dur_txt = f"{duration_s:.2f} s" if duration_s > 0 else "—"
            self._chip_duration.setText(f"{d_label}: {dur_txt}")
            self.update_trace_badge(is_complete)

    def update_trace_badge(self, is_complete: bool):
        self._badge_trace.show()
        self._badge_trace.setProperty("complete", "true" if is_complete else "false")
        self._badge_trace.setText(
            tr("race.timeline.badge_complete") if is_complete else tr("race.timeline.badge_partial")
        )
        self._badge_trace.setToolTip(tr("race.timeline.badge_trace_tip"))
        self._badge_trace.style().unpolish(self._badge_trace)
        self._badge_trace.style().polish(self._badge_trace)

    def reset(self):
        d_label = tr("race.timeline.header_duration")
        self._badge_sync.setProperty("synced", "false")
        self._badge_sync.setText(tr("race.timeline.badge_unsynced"))
        self._badge_sync.setToolTip(tr("race.timeline.badge_unsynced"))
        self._badge_sync.style().unpolish(self._badge_sync)
        self._badge_sync.style().polish(self._badge_sync)
        self._badge_trace.hide()
        self._chip_duration.setText(f"{d_label}: —")
        self._chip_duration.setToolTip(f"{d_label}: {tr('common.not_available')}")


def _prepare_payload(output, stopped):
    """LOAD-UX-01, off the Qt thread: parse the reader's lines and build what the views would build while drawing."""
    from stintoryx.telemetry.race_duckdb import assemble
    from stintoryx.tracks.race_spatial_track import cached_track
    result = assemble(output, stopped, lambda: time.sleep(0.001))
    if 'error' in result:
        return result
    laps = (result.get('driving_analysis') or {}).get('laps')
    for lap in laps if isinstance(laps, list) else ():
        if stopped():
            raise InterruptedError('load_cancelled')
        lap['_samples'] = tuple(Sample(*pt) for pt in lap.get('samples', []))
        time.sleep(0.0005)
    cached_track((result.get('timeline') or {}).get('spatial'))
    return result


class _ExplorationReader(CatalogReader):
    MODULE = 'stintoryx.telemetry.race_duckdb'
    MAX_OUTPUT_BYTES = 512 * 1024


def _telemetry_text(es, en):
    return en if current_language() == 'en-US' else es


def _range_comparison_status(base, other):
    if base['recording_sha'] == other['recording_sha']:
        return 'duplicate'
    fields = ('name', 'unit', 'column', 'columns')
    if other['status'] != 'ok' or any(base[k] != other[k] for k in fields):
        return 'incompatible'
    a, b = base['recording_context'], other['recording_context']
    for name, normalize in (('car_id', plain), ('circuit_id', circuit_key), ('track_layout', plain)):
        if name in a and name in b and normalize(a[name]) != normalize(b[name]):
            return 'different_recording_context'
    return 'same_context' if len(a) == len(b) == 3 else 'unverified_context'


class TelemetryPreview(QWidget):
    # IDENT-01: metadata declared by the loaded recording, or None when cleared.
    identity_changed = Signal(object)

    lmu_folders = None   # FILES-01: stintoryx.core.lmu_paths.LmuFolders set by the host view
    # PERF-03: a synced 38 min stint is ~18 MB of JSON; 80 MB covers MAX_TIMELINE_SAMPLES (2 h).
    MAX_OUTPUT_BYTES = 80 * 1024 * 1024
    ASYNC_BYTES = 4 * 1024 * 1024      # LOAD-UX-01: larger outputs (about 8 min and up) load in the background

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process = None
        self._filename = ''
        self._lap_entries = []
        self.recorded_laps = ()
        self._is_synced = False
        self._fallback_mode = False
        self._pair_verified = (False, False)
        QApplication.instance().aboutToQuit.connect(self.stop)
        self._output = bytearray()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._timeout)
        self._job, self._steps = None, None
        self._job_timer = QTimer(self)
        self._job_timer.setInterval(20)
        self._job_timer.timeout.connect(self._poll_prepare)
        self._step_timer = QTimer(self)
        self._step_timer.setSingleShot(True)
        self._step_timer.timeout.connect(self._advance_draw)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        # 1. Header card (Cyberpunk HUD style)
        self._header = RaceTelemetryHeader(self)
        layout.addWidget(self._header)

        # Action controls inside header
        self._open = QPushButton(tr('race.telemetry.open'), self._header)
        self._open.setObjectName("RaceHeaderBtn")
        self._open.clicked.connect(self._choose)
        self._header._controls_layout.addWidget(self._open)

        self._cancel_load = QPushButton(tr('race.telemetry.cancel'), self._header)
        self._cancel_load.setObjectName("RaceHeaderBtn")
        self._cancel_load.clicked.connect(self.stop)
        self._cancel_load.hide()
        self._header._controls_layout.addWidget(self._cancel_load)

        self._fallback_toggle = QPushButton(tr('race.telemetry.view_fallback'), self._header)
        self._fallback_toggle.setObjectName("RaceHeaderBtn")
        self._fallback_toggle.setCheckable(True)
        self._fallback_toggle.setToolTip(tr('race.telemetry.view_mode_tip'))
        self._fallback_toggle.hide()
        self._fallback_toggle.toggled.connect(self._on_fallback_toggled)
        self._header._controls_layout.addWidget(self._fallback_toggle)

        # Notice and status labels
        self._status = QLabel(tr('race.telemetry.empty'), self._header)
        self._status.setObjectName("RaceHeaderStatus")
        self._status.setWordWrap(True)
        self._status.setTextFormat(Qt.PlainText)
        self._status.setStyleSheet("font-size: 11px; color: #94a3b8;")
        self._header._notice_layout.addWidget(self._status)

        self._notice = QLabel(tr('race.telemetry.notice'), self._header)
        self._notice.setObjectName("RaceHeaderNotice")
        self._notice.setWordWrap(True)
        self._notice.setStyleSheet("font-size: 11px; color: #7d8590;")
        self._header._notice_layout.addWidget(self._notice)

        # Session metadata label
        self._meta_label = QLabel('', self._header)
        self._meta_label.setObjectName("RaceHeaderMeta")
        self._meta_label.setWordWrap(True)
        self._meta_label.setTextFormat(Qt.PlainText)
        self._meta_label.setStyleSheet("font-size: 11px; color: #cbd5e1;")
        self._meta_label.hide()
        self._header._meta_container.addWidget(self._meta_label)

        # Segment selector row
        self._selector_row = QWidget(self._header)
        sel_layout = QHBoxLayout(self._selector_row)
        sel_layout.setContentsMargins(0, 0, 0, 0)
        sel_layout.setSpacing(6)
        self._selector_label = QLabel(tr('race_driving.view_selector'), self._selector_row)
        self._lap_combo = QComboBox(self._selector_row)
        # RACE-DATA-02: the longest lap label (e.g. «Tramo 0 · parcial no verificado (…)») set the header's minimum
        # width and pushed the window to 2721 px at 2560; the combo now has a bounded width and the list shows it all
        self._lap_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._lap_combo.setMinimumContentsLength(LAP_COMBO_CHARS)
        self._lap_combo.currentIndexChanged.connect(self._on_lap_selected)
        sel_layout.addWidget(self._selector_label)
        sel_layout.addWidget(self._lap_combo, 1)
        self._selector_row.hide()
        self._header._selector_container.addWidget(self._selector_row)

        # 2. Responsive horizontal splitter
        self._splitter = QSplitter(Qt.Horizontal, self)
        self._splitter.setObjectName("RaceTelemetrySplitter")

        # Left pane: Event navigator
        self._event_nav = BrakeEventNavigator(self._splitter)
        self._event_nav.setMinimumWidth(260)
        self._event_nav.setMaximumWidth(450)
        self._splitter.addWidget(self._event_nav)

        # Right pane: scrollable container for timeline, driving coach, fallback
        right_scroll = QScrollArea(self._splitter)
        right_scroll.setWidgetResizable(True)
        from stintoryx.ui.theme import COLORS
        right_scroll.setStyleSheet(
            f"QScrollArea {{ background: {COLORS['bg_panel']}; border: none; }}"
        )
        body = QWidget()
        body.setObjectName('RaceTelemetryChannels')
        body.setStyleSheet(
            f"QWidget#RaceTelemetryChannels {{ background: {COLORS['bg_panel']}; border: none; }}"
        )
        content = QVBoxLayout(body)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(8)
        content.setAlignment(Qt.AlignTop)

        # Synchronized plots on common GPS Time axis
        self._timeline = TimelineView(body)
        self._timeline.hide()
        content.addWidget(self._timeline)

        self._explorer = _ExplorationReader(self)
        self._explorer.finished.connect(self._show_exploration)
        self._explorer.failed.connect(self._exploration_failed)
        self._explore_toggle = QPushButton(_telemetry_text('Explorar canales', 'Explore channels'))
        self._explore_toggle.setCheckable(True)
        self._explore_toggle.hide()
        content.addWidget(self._explore_toggle)
        self._explore_panel = QWidget(body)
        self._explore_panel.hide()
        configure = QVBoxLayout(self._explore_panel)
        configure.setContentsMargins(0, 0, 0, 0)
        selectors = QHBoxLayout()
        self._explore_family = QComboBox()
        for key, es, en in (('platform', 'Plataforma', 'Platform'), ('suspension', 'Suspensión', 'Suspension'),
                            ('tyres', 'Neumáticos', 'Tyres'), ('traction', 'Tracción y frenada', 'Traction and braking'),
                            ('conditions', 'Trazada y condiciones', 'Line and conditions')):
            self._explore_family.addItem(_telemetry_text(es, en), key)
        self._explore_channel = QComboBox()
        self._explore_column = QComboBox()
        for n in range(1, 5):
            self._explore_column.addItem(_telemetry_text(f'Columna {n}', f'Column {n}'), n)
        for selector in (self._explore_family, self._explore_channel, self._explore_column):
            selectors.addWidget(selector, 1)
        configure.addLayout(selectors)
        actions = QHBoxLayout()
        self._explore_relative = QPushButton(_telemetry_text('Respecto a primera muestra', 'Relative to first sample'))
        self._explore_relative.setCheckable(True)
        self._explore_relative.toggled.connect(self._draw_exploration)
        actions.addWidget(self._explore_relative)
        self._compare_ranges = QPushButton(_telemetry_text('Comparar rangos…', 'Compare ranges…'))
        self._compare_ranges.setEnabled(False)
        self._compare_ranges.clicked.connect(self._compare_exploration)
        actions.addWidget(self._compare_ranges)
        self._explore_cancel = QPushButton(tr('race.telemetry.cancel'))
        self._explore_cancel.clicked.connect(self._cancel_exploration)
        actions.addWidget(self._explore_cancel)
        actions.addStretch()
        configure.addLayout(actions)
        self._explore_notice = QLabel()
        self._explore_notice.setTextFormat(Qt.PlainText)
        self._explore_notice.setWordWrap(True)
        configure.addWidget(self._explore_notice)
        self._explore_plot = QVBoxLayout()
        configure.addLayout(self._explore_plot)
        content.addWidget(self._explore_panel)
        self._explore_observation = None
        self._explore_comparing = False
        self._explore_toggle.toggled.connect(self._toggle_exploration)
        self._explore_family.currentIndexChanged.connect(self._list_exploration)
        self._explore_channel.currentIndexChanged.connect(self._select_exploration_channel)
        self._explore_column.currentIndexChanged.connect(self._load_exploration)
        self._list_exploration()

        # DATA-02F: Detailed braking event analysis card
        self._event_detail = BrakeEventDetailCard(body)
        self._event_detail.hide()
        content.addWidget(self._event_detail)

        # Connect navigator to detail card
        self._event_nav.event_focused.connect(self._on_event_focused)
        self._event_nav.event_reset.connect(self._on_event_reset)

        # Driving Coach overview panel
        self._driving = DrivingOverviewPanel(body)
        content.addWidget(self._driving)

        # Fallback index plots
        self._fallback = QWidget(body)
        self._plots = QVBoxLayout(self._fallback)
        self._plots.setContentsMargins(0, 0, 0, 0)
        self._plots.setAlignment(Qt.AlignTop)
        content.addWidget(self._fallback)

        right_scroll.setWidget(body)
        self._splitter.addWidget(right_scroll)

        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setSizes([320, 960])

        layout.addWidget(self._splitter, 1)
        retheme_lab_styles(self)

    def _exploration_failed(self, *_):
        self._explore_comparing = False
        self._draw_exploration()
        self._explore_cancel.setEnabled(False)
        self._explore_notice.setText(_telemetry_text('Lectura de canal interrumpida o incompatible.',
                                                      'Channel read interrupted or incompatible.'))

    def _cancel_exploration(self):
        self._explorer.cancel(silent=True)
        self._explore_comparing = False
        self._draw_exploration()
        self._explore_cancel.setEnabled(False)
        self._explore_notice.setText(_telemetry_text('Lectura cancelada.', 'Read cancelled.'))

    def _toggle_exploration(self, visible):
        self._explore_panel.setVisible(visible)
        if visible:
            self._load_exploration()
        else:
            self._explorer.cancel(silent=True)

    def _list_exploration(self):
        self._explore_channel.blockSignals(True)
        self._explore_channel.clear()
        for name in EXPLORATION_CHANNELS[self._explore_family.currentData()]:
            self._explore_channel.addItem(name)
        self._explore_channel.blockSignals(False)
        self._select_exploration_channel()

    def _select_exploration_channel(self):
        for i in range(self._explore_column.count()):
            self._explore_column.model().item(i).setEnabled(True)
        self._explore_column.blockSignals(True)
        self._explore_column.setCurrentIndex(0)
        self._explore_column.blockSignals(False)
        self._load_exploration()

    def _load_exploration(self):
        if not self._explore_toggle.isChecked() or not getattr(self, 'recording_sha', None):
            return
        self._explore_observation = None
        self._explore_comparing = False
        self._draw_exploration()
        self._explore_notice.setText(_telemetry_text('Leyendo canal…', 'Reading channel…'))
        self._explorer.start({'path': self._recording_path, 'sha': self.recording_sha,
                              'explore': self._explore_channel.currentText(), 'column': self._explore_column.currentData()})

    def _compare_exploration(self):
        base = self._explore_observation
        if not base or base['status'] != 'ok':
            return
        path, _ = QFileDialog.getOpenFileName(self, _telemetry_text('Comparar rangos', 'Compare ranges'),
                                              str(Path(self._recording_path).parent), 'LMU (*.duckdb)')
        if path:
            self._explore_comparing = True
            self._compare_ranges.setEnabled(False)
            self._explore_cancel.setEnabled(True)
            self._explore_notice.setText(_telemetry_text('Leyendo comparación…', 'Reading comparison…'))
            self._explorer.start({'path': path, 'explore': base['name'], 'column': base['column']})

    def _show_exploration(self, _rid, items):
        result = next((item.get('observation') for item in items if item.get('observation')), None)
        if not result:
            return
        if self._explore_comparing and self._explore_observation:
            base = self._explore_observation
            base['comparison'] = result
            self._explore_comparing = False
            self._explore_cancel.setEnabled(False)
            self._draw_exploration()
            return
        self._explore_observation = result
        count = len(result.get('columns') or ())
        for i in range(self._explore_column.count()):
            self._explore_column.model().item(i).setEnabled(i < count)
        self._explore_cancel.setEnabled(False)
        self._draw_exploration()

    def _draw_exploration(self):
        while self._explore_plot.count():
            item = self._explore_plot.takeAt(0)
            item.widget().hide()
            item.widget().deleteLater()
        row = self._explore_observation
        if not row:
            self._explore_cancel.setEnabled(True)
            self._compare_ranges.setEnabled(False)
            return
        self._compare_ranges.setEnabled(row['status'] == 'ok')
        status_labels = {
            'absent': ('ausente', 'absent'), 'empty': ('sin muestras', 'empty'),
            'valid': ('valores compatibles', 'compatible values'), 'unknown': ('valores desconocidos', 'unknown values'),
            'incompatible': ('incompatible', 'incompatible'), 'invalid_values': ('valores inválidos', 'invalid values'),
            'limit': ('límite de lectura', 'read limit'), 'ok': ('uso descriptivo', 'descriptive use'),
        }
        status = _telemetry_text(*status_labels.get(row['status'], ('desconocido', 'unknown')))
        if row.get('clock') == 'recorded_event':
            clock = _telemetry_text('Reloj de eventos registrado · fase respecto al GPS desconocida',
                                    'Recorded event clock · phase relative to GPS unknown')
        else:
            clock = _telemetry_text('Índice de muestra · fase respecto al GPS desconocida',
                                    'Sample index · phase relative to GPS unknown')
        coverage = row.get('coverage_s')
        seconds = f'{coverage:.3f} s' if coverage is not None else '—'
        details = _telemetry_text('Cobertura nominal' if row.get('clock') == 'sample_index' else 'Intervalo de eventos',
                                  'Nominal coverage' if row.get('clock') == 'sample_index' else 'Event span')
        title = f"{row['name']} · {status} · {row.get('samples', '—')} · {details} {seconds}"
        lines = [title, clock]
        self._explore_relative.setEnabled(row['status'] == 'ok' and row.get('unit') not in ('', 'deg'))
        if row.get('events'):
            column = self._explore_column.currentData()
            if column <= len(row['columns']):
                lines.append(_telemetry_text(f'Columna {column} · primeros eventos',
                                             f'Column {column} · first events'))
                for t, value in row['events']:
                    value = value[column-1] if isinstance(value, list) else value
                    lines.append(f"{t:.4f} s · {value if value is not None else '—'}")
        if row['status'] == 'ok':
            column = _telemetry_text(f"Columna {row['column']}", f"Column {row['column']}")
            name = f"{row['name']} · {column}"
            lines.append(f"{column} · {row['declared_hz']} Hz · {row['minimum']:.5g}…{row['maximum']:.5g} {row['unit']}")
            lines.append(_telemetry_text(f"Variación final {row['change']:+.5g}", f"End change {row['change']:+.5g}")
                         + f" {row['unit']}")
            origin = row['first'] if self._explore_relative.isEnabled() and self._explore_relative.isChecked() else 0
            channel = dict(row, name=name, count=row['samples'], independent=True, minimum=row['minimum']-origin,
                           maximum=row['maximum']-origin, points=[(i, v-origin) for i, v in row['points']])
            self._explore_plot.addWidget(ChannelPlot(channel))
            if 'comparison' in row:
                other = row['comparison']
                verdict = _range_comparison_status(row, other)
                if verdict in ('same_context', 'unverified_context'):
                    lines.append(_telemetry_text('Rango B · pasadas independientes', 'Range B · independent runs')
                                 + f" · {other['minimum']:.5g}…{other['maximum']:.5g} {row['unit']}")
                    if verdict == 'unverified_context':
                        lines.append(_telemetry_text('Contexto incompleto: cotejo de rangos sin equivalencia acreditada.',
                                                     'Incomplete context: ranges have no verified equivalence.'))
                else:
                    messages = {
                        'duplicate': ('Selecciona una grabación distinta.', 'Select a different recording.'),
                        'incompatible': ('Canal comparable ausente en B.', 'Comparable channel absent in B.'),
                        'different_recording_context': ('El coche o trazado de B difiere del de A.',
                                                        'Car or layout of B differs from A.'),
                    }
                    lines.append(_telemetry_text(*messages[verdict]))
        self._explore_notice.setText('\n'.join(lines))

    def _on_fallback_toggled(self, checked):
        self._fallback_mode = bool(checked)
        self._apply_view_mode()

    def _apply_view_mode(self):
        if not self._is_synced:
            self._timeline.hide()
            self._event_nav.hide()
            self._event_detail.hide()
            self._fallback.show()
            self._fallback_toggle.hide()
            return

        self._fallback_toggle.show()
        if self._fallback_mode:
            self._timeline.hide()
            self._event_nav.hide()
            self._event_detail.hide()
            self._fallback.show()
            self._fallback_toggle.setText(tr('race.telemetry.view_synced'))
        else:
            self._fallback.hide()
            self._timeline.show()
            self._event_nav.show()
            self._event_detail.show()
            self._fallback_toggle.setText(tr('race.telemetry.view_fallback'))

    def _on_event_focused(self, row, ev):
        gps_base = self._event_nav._gps_base
        self._event_detail.show_event(ev, gps_base, self._timeline)
        self._event_detail.show()

    def _on_event_reset(self):
        self._event_detail.clear()

    def _choose(self):
        from stintoryx.core.lmu_paths import dialog_dir, remember
        path, _ = QFileDialog.getOpenFileName(self, tr('race.telemetry.open'),
                                              dialog_dir(self.lmu_folders, 'telemetry'), 'LMU (*.duckdb)')
        if path:
            remember(self.lmu_folders, 'telemetry', path)
            self.load_file(path)

    def _clear(self):
        self.recording_sha = None
        self._explorer.cancel(silent=True)
        self._explore_toggle.setChecked(False)
        self._explore_toggle.hide()
        self._explore_observation = None
        self._draw_exploration()
        self._is_synced = False
        self._fallback_mode = False
        self._lap_entries = []
        self.recorded_laps = ()
        self._lap_combo.blockSignals(True)
        self._lap_combo.clear()
        self._lap_combo.blockSignals(False)
        self._selector_row.hide()
        self._meta_label.setText('')
        self._meta_label.hide()
        self._header.reset()
        self._driving.clear()
        self._timeline.clear()
        self._timeline.hide()
        self._event_detail.clear()
        self._event_detail.hide()
        self._event_nav.load_events([], 0.0, None)
        self._notice.setText(tr('race.telemetry.notice'))
        self._fallback_toggle.blockSignals(True)
        self._fallback_toggle.setChecked(False)
        self._fallback_toggle.setText(tr('race.telemetry.view_fallback'))
        self._fallback_toggle.blockSignals(False)
        self._fallback_toggle.hide()
        self._fallback.hide()
        self._pair_verified = (False, False)
        self.identity_changed.emit(None)
        while self._plots.count():
            widget = self._plots.takeAt(0).widget()
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()

    def _on_lap_selected(self, index):
        if not 0 <= index < len(self._lap_entries):
            return
        entry = self._lap_entries[index]
        span = entry.get('gps_span')
        if span:
            self._timeline.focus_interval(*span)
        elif entry['kind'] == 'comparison':
            self._timeline.model.reset()

        if entry['kind'] == 'comparison':
            self._event_nav.load_events([], 0.0, None)
            self._event_detail.hide()
            self._header.update_segment_duration(0.0, is_complete=True, is_comparison=True)
            boundaries, origin = self._pair_verified
            self._driving.display_comparison(
                entry['traces'],
                contract_verified=True,
                boundaries_verified=boundaries,
                distance_origin_verified=origin,
            )
        else:
            trace = entry['trace']
            events = entry.get('brake_events', [])
            gps_base = entry.get('gps_start_s', 0.0)
            self._event_nav.load_events(events, gps_base, self._timeline, segment_span=span)
            self._event_detail.clear()
            if self._timeline.isVisibleTo(self):  # AUD-02: also right while minimized or on another page
                self._event_detail.show()
            dur = entry.get('duration_s')
            if dur is None or dur <= 0.0:
                dur = trace.samples[-1].time_s - trace.samples[0].time_s if trace.samples else 0.0
            self._header.update_segment_duration(dur, is_complete=trace.complete_lap_verified)
            self._driving.display_trace(
                trace,
                contract_verified=True,
                extra_warnings=entry.get('extra_warnings', ()),
            )

    def load_file(self, path, *, expected_sha=None):
        if self._process is not None:
            return
        if self._job is not None or self._steps is not None:
            self.stop()                         # a newer request replaces the one still being prepared
        self._clear()
        self._filename = Path(path).name
        self._recording_path = str(path)
        self._expected_sha = expected_sha
        self._status.setText(tr('race.telemetry.loading'))
        self._open.setEnabled(False)
        self._cancel_load.show()
        self._output.clear()
        process = QProcess(self)
        self._process = process
        from stintoryx.core.paths import APP_DIR, worker_command
        process.setWorkingDirectory(str(APP_DIR))
        program, *args = worker_command('stintoryx.telemetry.race_duckdb')
        process.setProgram(program)
        process.setArguments(args)
        payload = json.dumps({'path': str(path), 'stream': True}).encode('utf-8') + b'\n'
        def send():
            process.write(payload)
            process.closeWriteChannel()
        process.started.connect(send)
        process.readyReadStandardOutput.connect(lambda: self._read_output() if self._process is process else None)
        process.readyReadStandardError.connect(lambda: process.readAllStandardError())
        process.finished.connect(lambda code, status: self._finished(code, status) if self._process is process else None)
        process.errorOccurred.connect(lambda error: self._error(error) if self._process is process else None)
        # LONG-READ-UI: 15 s plus 120 s per GB. Measured with Stint reading the same file at the same time:
        # 6.2 h / 377 MB in 23 s, 23.9 h / 1.4 GB over 97 s.
        try:
            size_gb = Path(path).stat().st_size / 1024 ** 3
        except OSError:
            size_gb = 0.0
        self._timer.start(15000 + int(120000 * size_gb))
        process.start()

    def _read_output(self):
        if self._process:
            self._output.extend(bytes(self._process.readAllStandardOutput()))
            if len(self._output) > self.MAX_OUTPUT_BYTES:
                self.stop()
                self._status.setText(tr('race.telemetry.too_large'))

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self._finished(-1, QProcess.CrashExit)

    def _finished(self, code, status):
        if self._process is None:
            return
        self._read_output()
        if self._process is None:
            return
        self._timer.stop()
        process, self._process = self._process, None
        process.deleteLater()
        output, self._output = self._output, bytearray()
        if code != 0 or status != QProcess.NormalExit:
            self._load_failed()
        elif len(output) >= self.ASYNC_BYTES:
            self._prepare_in_background(output)
        else:
            from stintoryx.telemetry.race_duckdb import assemble
            try:
                self._show_result(assemble(output), staged=False)
            except (ValueError, KeyError, TypeError):
                self._load_failed()

    def _end_load(self):
        self._open.setEnabled(True)
        self._cancel_load.hide()

    def _load_failed(self):
        self._job, self._steps = None, None
        self._clear()
        self._end_load()
        self._status.setText(tr('race.telemetry.read_failed'))

    def _show_result(self, result, staged):
        expected = getattr(self, '_expected_sha', None)
        if expected and result.get('file_sha256') != expected:
            return self._load_failed()
        if 'error' in result:
            key = 'missing_dependency' if result['error'] == 'missing_dependency' else 'read_failed'
            self._end_load()
            self._status.setText(tr(f'race.telemetry.{key}'))
        elif staged:
            self._status.setText(tr('race.telemetry.stage_draw'))
            self._steps = self._render_steps(result)
            self._step_timer.start(0)
        else:
            self._render(result)
            self._end_load()

    def _prepare_in_background(self, output):
        job = self._job = {'cancel': False}

        def run():
            try:
                job['result'] = _prepare_payload(output, lambda: job['cancel'])
            except Exception:                   # reported on the Qt thread, like a failed read
                job['failed'] = True
            job['done'] = True
        self._status.setText(tr('race.telemetry.stage_prepare'))
        threading.Thread(target=run, name='stintoryx-telemetry-load', daemon=True).start()
        self._job_timer.start()

    def _poll_prepare(self):
        job = self._job
        if job is None or not job.get('done'):
            return
        self._job_timer.stop()
        self._job = None
        if job.get('failed'):
            self._load_failed()
        else:
            self._show_result(job['result'], staged=True)

    def _advance_draw(self):
        """One drawing stage per turn of the event loop, so the window keeps responding between them."""
        if self._steps is None:
            return
        try:
            next(self._steps)
        except StopIteration:
            self._steps = None
            self._end_load()
        except (ValueError, KeyError, TypeError):
            self._load_failed()
        else:
            self._step_timer.start(0)

    def _render_driving_analysis(self, analysis):
        if not isinstance(analysis, dict):
            return
        schema = analysis.get('schema_summary')
        meta = analysis.get('session_metadata')
        if isinstance(schema, dict) and isinstance(meta, dict):
            self._meta_label.setText(tr('race_driving.recording_counts').format(
                tables=schema.get('table_count', 0),
                channels=schema.get('channel_count', 0),
                complete=analysis.get('complete_lap_count', 0),
                partial=analysis.get('partial_segment_count', 0),
            ))
            self._meta_label.setVisible(self.height() >= self.COMPACT_HEIGHT)
            laps_list = analysis.get('laps', [])
            self._header.set_session_info(
                duration_s=laps_list[0].get('covered_duration_s', 0.0) if laps_list else 0.0,
                is_complete=analysis.get('complete_lap_count', 0) > 0,
            )

        if analysis.get('status') != 'ready' or not analysis.get('contract_verified'):
            self._driving.display_unavailable_reason(
                analysis.get('reason_code', 'clock_or_units_unverified'),
                analysis.get('detail_code'),
            )
            return

        laps_data = analysis.get('laps', [])
        if not isinstance(laps_data, list) or not laps_data:
            self._driving.display_unavailable_reason(
                analysis.get('reason_code', 'clock_or_units_unverified'),
                analysis.get('detail_code'),
            )
            return

        car_id = (meta.get('car_id') if isinstance(meta, dict) and meta.get('car_id') else 'LMU_VEHICLE_UNSPECIFIED')
        circuit_id = (meta.get('circuit_id') if isinstance(meta, dict) and meta.get('circuit_id') else 'LMU_CIRCUIT_UNSPECIFIED')

        complete_traces = []
        recorded_laps = []
        entries = []
        combo_labels = []

        for idx, lap_item in enumerate(laps_data, 1):
            samples = lap_item.get('_samples')
            if samples is None:
                samples = tuple(Sample(*pt) for pt in lap_item.get('samples', []))
            is_complete = bool(lap_item.get('complete_lap_verified', False))
            trace = LapTrace(car_id, circuit_id, samples, is_complete)
            lap_num = lap_item.get('lap_number', idx)
            dur_val = float(lap_item.get('covered_duration_s', 0.0))
            dur_str = f"{dur_val:.2f}"
            dist_str = f"{lap_item.get('distance_span_m', 0.0):.0f}"
            extra_warn = tuple(
                w for w in lap_item.get('warning_codes', ())
                if w == 'distance_reversals_excluded'
            )
            gps_start = lap_item.get('gps_start_s')
            gps_end = lap_item.get('gps_end_s')
            gps_span = (
                (float(gps_start), float(gps_end))
                if isinstance(gps_start, (int, float)) and isinstance(gps_end, (int, float))
                else None
            )
            entries.append({
                'kind': 'trace',
                'trace': trace,
                'lap_number': lap_num,
                'extra_warnings': extra_warn,
                'gps_span': gps_span,
                'gps_start_s': float(gps_start) if isinstance(gps_start, (int, float)) else 0.0,
                'brake_events': lap_item.get('brake_events', []),
                'duration_s': dur_val,
            })
            if is_complete:
                recorded_time = lap_item.get('recorded_lap_time_s')
                if isinstance(recorded_time, (int, float)) and recorded_time > 0:
                    recorded_laps.append((lap_num, recorded_time))
                complete_traces.append(trace)
                combo_labels.append(
                    tr('race_driving.lap_option_complete').format(
                        lap=lap_num, duration=dur_str, distance=dist_str
                    )
                )
            else:
                combo_labels.append(
                    tr('race_driving.lap_option_partial').format(
                        lap=lap_num, duration=dur_str, distance=dist_str
                    )
                )

        self._pair_verified = (bool(analysis.get('boundaries_verified')),
                               bool(analysis.get('distance_origin_verified')))
        if len(complete_traces) >= 2 and all(self._pair_verified):
            entries.append({
                'kind': 'comparison',
                'traces': tuple(complete_traces),
            })
            combo_labels.append(
                tr('race_driving.lap_option_comparison').format(count=len(complete_traces))
            )

        self._lap_entries = entries
        self.recorded_laps = tuple(recorded_laps)
        self._lap_combo.blockSignals(True)
        self._lap_combo.clear()
        self._lap_combo.addItems(combo_labels)
        view = self._lap_combo.view()
        fm = view.fontMetrics()
        view.setMinimumWidth(max((fm.horizontalAdvance(t) for t in combo_labels), default=0) + 48)   # list never cut
        for i, label in enumerate(combo_labels):
            self._lap_combo.setItemData(i, label, Qt.ItemDataRole.ToolTipRole)
        # Default to first complete lap if available, else first segment
        default_idx = next(
            (i for i, e in enumerate(entries) if e['kind'] == 'trace' and e['trace'].complete_lap_verified),
            0,
        )
        self._lap_combo.setCurrentIndex(default_idx)
        self._lap_combo.blockSignals(False)
        if len(entries) > 1:
            self._selector_row.show()
        self._fit_header()                         # RACE-DATA-02: the lap list may change what row 1 needs
        self._on_lap_selected(default_idx)

    def _render(self, result):
        for _stage in self._render_steps(result):
            pass

    def _render_steps(self, result):
        self._clear()
        for key, channel in zip(('speed', 'brake', 'throttle'), result['channels'], strict=True):
            title = tr(f'race.telemetry.{key}')
            if channel['status'] != 'ok':
                label = QLabel(title + ': ' + tr(f"race.telemetry.{channel['status']}"))
                label.setWordWrap(True)
                self._plots.addWidget(label)
                continue
            text = tr('race.telemetry.channel', name=title, hz=channel['hz'], unit=channel['unit'],
                      count=channel['count'], low=f"{channel['minimum']:.2f}", high=f"{channel['maximum']:.2f}")
            label = QLabel(text)
            label.setWordWrap(True)
            self._plots.addWidget(label)
            plot = ChannelPlot(channel)
            plot.setAccessibleDescription(text + ' ' + tr('race.telemetry.axis'))
            self._plots.addWidget(plot)
            self._plots.addWidget(QLabel(tr('race.telemetry.axis')))
        yield
        # Timeline first, so segment selection can focus its interval.
        synced = self._timeline.load(result.get('timeline'))
        self._is_synced = synced
        self._fallback_mode = False
        self._header.set_sync_state(synced)
        self._notice.setText(tr('race.telemetry.notice_synced') if synced
                             else tr('race.telemetry.notice_unsynced'))
        reference = (result.get('timeline') or {}).get('reference') or {}
        quality = reference.get('quality') or {}
        self._notice.setToolTip(_telemetry_text(
            'Reloj GPS registrado · duplicados {duplicates} · regresiones {regressions} · '
            'irregulares {irregular_intervals} · posibles pérdidas {possible_gaps}',
            'Recorded GPS clock · duplicates {duplicates} · regressions {regressions} · '
            'irregular {irregular_intervals} · possible missing samples {possible_gaps}'
        ).format(**quality) if quality else '')
        thin = reference.get('decimated_by')
        if synced and thin:        # LONG-READ-UI: fewer samples drawn than recorded; the lap analysis keeps all
            self._notice.setText(self._notice.text() + ' ' + tr('race.telemetry.reduced').format(n=thin))

        # Fallback index plots stay available as mutually exclusive view mode
        self._fallback_toggle.blockSignals(True)
        self._fallback_toggle.setChecked(False)
        self._fallback_toggle.setText(tr('race.telemetry.view_fallback'))
        self._fallback_toggle.setToolTip(tr('race.telemetry.view_mode_tip'))
        self._fallback_toggle.blockSignals(False)
        self._fallback_toggle.setVisible(synced)

        self._apply_view_mode()
        yield
        self._render_driving_analysis(result.get('driving_analysis'))
        yield
        self.recording_sha = result.get('file_sha256')
        self._explore_toggle.setVisible(bool(self.recording_sha))
        self.identity_changed.emit(result.get('session_metadata'))
        self._status.setText(
            tr('race.telemetry.loaded_synced', name=self._filename)
            if synced else
            tr('race.telemetry.loaded', name=self._filename)
        )

    def _timeout(self):
        self.stop()
        self._status.setText(tr('race.telemetry.read_failed'))

    def stop(self):
        self._explorer.cancel(silent=True)
        self._timer.stop()
        self._job_timer.stop()
        self._step_timer.stop()
        preparing = self._job is not None or self._steps is not None
        if self._job is not None:
            self._job['cancel'] = True
        if self._steps is not None:
            self._steps.close()
        self._job, self._steps = None, None
        if preparing:
            self._clear()
            self._status.setText(tr('race.telemetry.cancelled'))
        process, self._process = self._process, None
        if process is not None:
            process.kill()  # Only our read-only helper; never a game process.
            process.waitForFinished(1000)
            process.deleteLater()
            self._status.setText(tr('race.telemetry.cancelled'))
        self._output.clear()
        self._end_load()

    COMPACT_HEIGHT = 520

    def _usable_width(self):
        """The width this view can really have: its own, never more than the screen minus the window's other parts
        (a window forced wider than its screen must not keep the row that forced it)."""
        screen = self.screen() or (self.window().screen() if self.window() else None)
        if screen is None:
            return self.width()
        chrome = max(0, self.window().width() - self.width()) if self.window() is not self else 0
        return min(self.width(), screen.availableGeometry().width() - chrome)

    def _fit_header(self):
        h, row = self._header, self._selector_row
        in_row1 = h._selector_container.indexOf(row) >= 0
        sel = row.minimumSizeHint().width() + h._row1.spacing()
        others = h._row1.minimumSize().width() - (sel if in_row1 else 0)
        m = h.layout().contentsMargins()
        fits = others + sel + m.left() + m.right() + 2 * h.frameWidth() <= self._usable_width()
        if fits and not in_row1:
            h._selector_wrap.removeWidget(row)
            h._selector_container.addWidget(row)
        elif not fits and in_row1:
            h._selector_container.removeWidget(row)
            h._selector_wrap.insertWidget(0, row)
        else:
            return fits
        h.layout().invalidate()                    # the minimum width changes now, not at the next layout pass
        h.layout().activate()
        return fits

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_header()
        # Short windows: keep status and controls, fold the long provenance prose into tooltips.
        compact = self.height() < self.COMPACT_HEIGHT
        for label in (self._notice, self._meta_label):
            label.setVisible(not compact and bool(label.text()))
        prose = [label.text() for label in (self._notice, self._meta_label) if label.text()]
        self._header.setToolTip(chr(10).join(prose) if compact else '')

    # AUD-02: hiding (minimize, page or tab change) no longer cancels a read; it finishes and renders.
    # Explicit stop() calls, close, application quit and the timeout still cancel it.
    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)
