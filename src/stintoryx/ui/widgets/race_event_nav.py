"""DATA-02F: Event-based navigation and detailed braking analysis with Cyberpunk V2 UX.

Displays detected BrakeEvents with quantitative movement classification (Dynamic vs Standstill),
interactive filtering (All, Dynamic, Standstill), interval zooming, and a dedicated detail card
presenting real telemetry metrics (GPS Time, initial/min speed, peak brake, pedal overlap,
throttle reapplication delay, and telemetry snapshot at brake initiation).
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from stintoryx.ui.i18n import tr

# HOST adaptation: LAB styles hardcode a dark palette next to theme text colours,
# which made Soft Light text illegible. Map those literals to the active theme
# tokens; AppearanceController then recolours them on later theme changes.
_LAB_THEME_MAP = (
    ('bg_input', ('#0e1219', '#0b0e14', '#0d1118', '#121722', '#064e3b', '#451a03',
                  '#0c2338', '#062e20', '#2b1d0c', '#2e1a06', '#0c4a6e', '#0f172a',
                  '#022c22', '#1c1917', '#450a0a', '#11151f')),
    ('bg_hover', ('#161c28', '#1e2638', '#1e293b')),
    ('bg_active', ('#2a344d', '#1e3a5f')),
    ('border', ('#1a2234', '#151b26', '#2e384d', '#334155', '#1f2738')),
    ('text', ('#ffffff', '#f8fafc', '#cbd5e1', '#e2e8f0', '#c084fc')),
    ('text_dim', ('#94a3b8', '#7d8590', '#64748b')),
    ('accent', ('#38bdf8', '#3b82f6', '#0284c7', '#0369a1')),
    ('ok', ('#34d399', '#059669', '#22c55e', '#065f46')),
    ('warn', ('#fbbf24', '#d97706', '#b45309', '#f59e0b', '#78350f')),
    ('err', ('#ef4444', '#f87171', '#991b1b', '#f43f5e')),
)


def retheme_lab_styles(root):
    """Replace LAB palette literals in root's and its children's stylesheets."""
    import re
    from stintoryx.ui.theme import COLORS
    lookup = {literal: COLORS[key] for key, literals in _LAB_THEME_MAP for literal in literals}
    pattern = re.compile('|'.join(map(re.escape, lookup)), re.IGNORECASE)
    for widget in (root, *root.findChildren(QWidget)):
        sheet = widget.styleSheet()
        if not sheet:
            continue
        # Single pass: a theme value equal to another LAB literal is never re-mapped.
        themed = pattern.sub(lambda m: lookup[m.group(0).lower()], sheet)
        if themed != sheet:
            widget.setStyleSheet(themed)


class BrakeEventNavigator(QFrame):
    """Event navigator for verified braking zones with Cyberpunk HUD styling and filtering."""

    event_focused = Signal(int, dict)
    event_reset = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("RaceBrakeEventNav")
        self._raw_events = []
        self._visible_events = []
        self._filter_mode = 'all'  # 'all' | 'dynamic' | 'standstill'
        self._gps_base = 0.0
        self._timeline_view = None
        self._segment_span = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        # 1. Header with title and count badge
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        self._title_label = QLabel(tr("race.timeline.nav_title").format(count=0))
        self._title_label.setObjectName("RaceEventNavTitle")
        self._title_label.setStyleSheet("font-weight: 700; letter-spacing: 0.5px; font-size: 13px; color: #f8fafc;")
        self._title_label.setToolTip(tr("race.source.calculated_lmu"))
        header_row.addWidget(self._title_label, 1)
        layout.addLayout(header_row)

        # 2. Dedicated navigation controls row (Prev, Next, Reset) - ample width, no truncation
        controls_row = QHBoxLayout()
        controls_row.setContentsMargins(0, 2, 0, 2)
        controls_row.setSpacing(4)

        self._btn_prev = QPushButton(tr("race.timeline.nav_prev"))
        self._btn_prev.setObjectName("RaceEventNavPrev")
        self._btn_prev.setToolTip(tr("race.timeline.nav_prev"))
        self._btn_prev.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._btn_prev.setMinimumHeight(28)
        self._btn_prev.clicked.connect(self._on_prev)

        self._btn_next = QPushButton(tr("race.timeline.nav_next"))
        self._btn_next.setObjectName("RaceEventNavNext")
        self._btn_next.setToolTip(tr("race.timeline.nav_next"))
        self._btn_next.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._btn_next.setMinimumHeight(28)
        self._btn_next.clicked.connect(self._on_next)

        self._btn_reset = QPushButton(tr("race.timeline.nav_reset"))
        self._btn_reset.setObjectName("RaceEventNavReset")
        self._btn_reset.setToolTip(tr("race.timeline.nav_reset"))
        self._btn_reset.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._btn_reset.setMinimumHeight(28)
        self._btn_reset.clicked.connect(self._on_reset)

        for btn in (self._btn_prev, self._btn_next, self._btn_reset):
            btn.setEnabled(False)
            controls_row.addWidget(btn)

        layout.addLayout(controls_row)

        # 3. Filter bar: Todas / En movimiento / En parado
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 2, 0, 2)
        filter_row.setSpacing(4)

        self._btn_filter_all = QPushButton(tr("race.timeline.filter_all").format(count=0))
        self._btn_filter_all.setObjectName("RaceFilterAll")
        self._btn_filter_all.setCheckable(True)
        self._btn_filter_all.setChecked(True)
        self._btn_filter_all.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._btn_filter_all.setMinimumHeight(26)
        self._btn_filter_all.setToolTip(tr("race.timeline.filter_tooltip"))
        self._btn_filter_all.clicked.connect(lambda: self._set_filter('all'))

        self._btn_filter_dyn = QPushButton(tr("race.timeline.filter_dynamic").format(count=0))
        self._btn_filter_dyn.setObjectName("RaceFilterDyn")
        self._btn_filter_dyn.setCheckable(True)
        self._btn_filter_dyn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._btn_filter_dyn.setMinimumHeight(26)
        self._btn_filter_dyn.setToolTip(tr("race.timeline.filter_tooltip"))
        self._btn_filter_dyn.clicked.connect(lambda: self._set_filter('dynamic'))

        self._btn_filter_std = QPushButton(tr("race.timeline.filter_standstill").format(count=0))
        self._btn_filter_std.setObjectName("RaceFilterStd")
        self._btn_filter_std.setCheckable(True)
        self._btn_filter_std.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._btn_filter_std.setMinimumHeight(26)
        self._btn_filter_std.setToolTip(tr("race.timeline.filter_tooltip"))
        self._btn_filter_std.clicked.connect(lambda: self._set_filter('standstill'))

        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        self._filter_group.addButton(self._btn_filter_all)
        self._filter_group.addButton(self._btn_filter_dyn)
        self._filter_group.addButton(self._btn_filter_std)

        for fb in (self._btn_filter_all, self._btn_filter_dyn, self._btn_filter_std):
            filter_row.addWidget(fb)

        layout.addLayout(filter_row)

        # 4. List of brake events
        self._list = QListWidget(self)
        self._list.setObjectName("RaceEventList")
        self._list.setSelectionMode(QListWidget.SingleSelection)
        self._list.currentRowChanged.connect(self._on_row_changed)
        layout.addWidget(self._list, 1)

        # 5. Empty-state label when no events match
        self._empty_label = QLabel(tr("race.timeline.nav_no_events"))
        self._empty_label.setObjectName("RaceEventEmpty")
        self._empty_label.setWordWrap(True)
        self._empty_label.setAlignment(Qt.AlignCenter)
        self._empty_label.setStyleSheet("color: #7d8590; padding: 16px;")
        self._empty_label.hide()
        layout.addWidget(self._empty_label)

        self._apply_theme()

    def _apply_theme(self):
        """Cyberpunk HUD style with contrasting surfaces and accent borders."""
        from stintoryx.ui.theme import COLORS
        bg = COLORS.get("bg_panel", "#11151f")
        border = COLORS.get("border", "#1f2738")
        accent = COLORS.get("accent", "#38bdf8")
        text = COLORS.get("text", "#e6edf3")
        text_dim = COLORS.get("text_dim", "#7d8590")

        self.setStyleSheet(f"""
            QFrame#RaceBrakeEventNav {{
                background-color: {bg};
                border: 1px solid {border};
                border-radius: 6px;
            }}
            QListWidget#RaceEventList {{
                background-color: #0e1219;
                border: 1px solid {border};
                border-radius: 4px;
                color: {text};
                outline: none;
                padding: 4px;
            }}
            QListWidget#RaceEventList::item {{
                border-bottom: 1px solid #1a2234;
                padding: 6px 8px;
                border-radius: 3px;
                margin-bottom: 3px;
            }}
            QListWidget#RaceEventList::item:hover {{
                background-color: #161c28;
            }}
            QListWidget#RaceEventList::item:selected {{
                background-color: #1e2638;
                border-left: 3px solid {accent};
                color: #ffffff;
            }}
            QPushButton#RaceEventNavPrev, QPushButton#RaceEventNavNext, QPushButton#RaceEventNavReset {{
                background-color: #1e2638;
                color: {text};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 4px 8px;
                font-weight: 600;
                font-size: 11px;
            }}
            QPushButton#RaceEventNavPrev:hover, QPushButton#RaceEventNavNext:hover, QPushButton#RaceEventNavReset:hover {{
                border-color: {accent};
                color: #ffffff;
            }}
            QPushButton#RaceEventNavPrev:disabled, QPushButton#RaceEventNavNext:disabled, QPushButton#RaceEventNavReset:disabled {{
                color: {text_dim};
                border-color: #151b26;
                background-color: #0d1118;
            }}
            QPushButton#RaceFilterAll, QPushButton#RaceFilterDyn, QPushButton#RaceFilterStd {{
                background-color: #121722;
                color: {text_dim};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 3px 6px;
                font-size: 10px;
                font-weight: 600;
            }}
            QPushButton#RaceFilterAll:hover, QPushButton#RaceFilterDyn:hover, QPushButton#RaceFilterStd:hover {{
                color: {text};
                border-color: #2e384d;
            }}
            QPushButton#RaceFilterAll:checked, QPushButton#RaceFilterDyn:checked, QPushButton#RaceFilterStd:checked {{
                background-color: #1e293b;
                color: #38bdf8;
                border-color: #38bdf8;
            }}
        """)
        retheme_lab_styles(self)

    def load_events(self, events, gps_base, timeline_view, segment_span=None):
        """Populate the navigator with detected events from the selected segment."""
        # Annotate each event with its permanent 1-based index
        self._raw_events = []
        for idx, ev in enumerate(events or [], 1):
            e = dict(ev)
            e['index'] = idx
            self._raw_events.append(e)

        self._gps_base = float(gps_base or 0.0)
        self._timeline_view = timeline_view
        self._segment_span = segment_span

        total = len(self._raw_events)
        dyn_count = sum(1 for e in self._raw_events if e.get('event_class') == 'dynamic')
        std_count = sum(1 for e in self._raw_events if e.get('event_class') == 'standstill')

        self._title_label.setText(tr("race.timeline.nav_title").format(count=total))
        self._btn_filter_all.setText(tr("race.timeline.filter_all").format(count=total))
        self._btn_filter_dyn.setText(tr("race.timeline.filter_dynamic").format(count=dyn_count))
        self._btn_filter_std.setText(tr("race.timeline.filter_standstill").format(count=std_count))

        self._repopulate_list()

    def _set_filter(self, mode):
        if self._filter_mode != mode:
            self._filter_mode = mode
            self._repopulate_list()

    def _repopulate_list(self):
        self._list.blockSignals(True)
        self._list.clear()

        if self._filter_mode == 'dynamic':
            self._visible_events = [e for e in self._raw_events if e.get('event_class') == 'dynamic']
        elif self._filter_mode == 'standstill':
            self._visible_events = [e for e in self._raw_events if e.get('event_class') == 'standstill']
        else:
            self._visible_events = list(self._raw_events)

        count = len(self._visible_events)
        if count == 0:
            self._list.hide()
            self._empty_label.show()
            self._btn_prev.setEnabled(False)
            self._btn_next.setEnabled(False)
            self._btn_reset.setEnabled(len(self._raw_events) > 0)
            self._list.blockSignals(False)
            return

        self._empty_label.hide()
        self._list.show()
        self._btn_reset.setEnabled(True)

        # The items are created by Qt (addItems), not in Python: deleting a Python-created
        # QListWidgetItem in clear() went through Shiboken's wrapper release, which crashed
        # intermittently (null read in BindingManager::releaseWrapper, RE-UX-UNIFY-01).
        texts, tips = [], []
        for ev in self._visible_events:
            idx = ev.get('index', 0)
            dur = ev.get("end_s", 0.0) - ev.get("start_s", 0.0)
            dist = ev.get("end_m", 0.0) - ev.get("start_m", 0.0)
            peak_pct = ev.get("peak_brake", ev.get("peak_brake_0_1", 0.0)) * 100.0
            vmin_kmh = ev.get("minimum_speed_mps", 0.0) * 3.6
            rel_txt = f"{ev.get('release_after_peak_s', 0.0):.2f}" if ev.get("release_after_peak_s") is not None else "—"

            ev_class = ev.get('event_class', 'undetermined')
            if ev_class == 'dynamic':
                tag_str = tr('race.timeline.tag_dynamic')
            elif ev_class == 'standstill':
                tag_str = tr('race.timeline.tag_standstill')
            else:
                tag_str = tr('race.timeline.tag_undetermined')

            line1 = f"#{idx} · [{tag_str}] · {dur:.2f} s · {dist:.0f} m"
            line2 = tr("race.timeline.event_sub").format(
                peak=f"{peak_pct:.0f}", vmin=f"{vmin_kmh:.1f}", release=rel_txt
            )

            texts.append(f"{line1}\n{line2}")

            # Detailed tooltip with explicit provenance
            t_rel = ev.get("start_s", 0.0)
            t_abs = self._gps_base + t_rel
            overlap = ev.get("pedal_overlap_s", 0.0)
            delay = f"{ev.get('throttle_reapplication_delay_s', 0.0):.2f} s" if ev.get("throttle_reapplication_delay_s") is not None else "—"
            start_m = f"{ev.get('start_m', 0.0):.0f}"
            end_m = f"{ev.get('end_m', 0.0):.0f}"

            tips.append(
                tr('race.timeline.event_tip').format(
                    index=idx,
                    t_rel=f"{t_rel:.2f}",
                    t_abs=f"{t_abs:.3f}",
                    dur=f"{dur:.2f}",
                    dist=f"{dist:.0f}",
                    start_m=start_m,
                    end_m=end_m,
                    peak=f"{peak_pct:.1f}",
                    vmin=f"{vmin_kmh:.1f}",
                    release=rel_txt,
                    overlap=f"{overlap:.2f}",
                    delay=delay,
                )
            )
        self._list.addItems(texts)
        for row, tip in enumerate(tips):
            self._list.item(row).setToolTip(tip)

        self._list.blockSignals(False)
        self._update_button_states(-1)

    def _update_button_states(self, current_row):
        count = len(self._visible_events)
        if count == 0:
            self._btn_prev.setEnabled(False)
            self._btn_next.setEnabled(False)
        else:
            self._btn_prev.setEnabled(current_row > 0)
            self._btn_next.setEnabled(current_row < count - 1 and current_row >= 0 or (current_row == -1 and count > 0))

    def _on_row_changed(self, row):
        if not 0 <= row < len(self._visible_events):
            self._update_button_states(-1)
            return

        self._update_button_states(row)
        ev = self._visible_events[row]

        # Calculate absolute GPS Time interval
        gps_start = self._gps_base + ev.get("start_s", 0.0)
        gps_end = self._gps_base + ev.get("end_s", 0.0)
        dur = max(0.2, gps_end - gps_start)

        # Padding: 1.0s or 40% of duration before/after to observe approach and reapplication
        padding = max(1.0, dur * 0.4)
        view_lo = gps_start - padding
        view_hi = gps_end + padding

        if self._timeline_view and hasattr(self._timeline_view, "model"):
            model = self._timeline_view.model
            model.set_view(view_lo, view_hi)
            # Position shared cursor exactly at the start of braking
            model.set_cursor(gps_start)

        self.event_focused.emit(ev.get('index', row + 1) - 1, ev)

    def _on_prev(self):
        cur = self._list.currentRow()
        if cur > 0:
            self._list.setCurrentRow(cur - 1)

    def _on_next(self):
        cur = self._list.currentRow()
        if cur < len(self._visible_events) - 1:
            self._list.setCurrentRow(cur + 1 if cur >= 0 else 0)

    def _on_reset(self):
        self._list.blockSignals(True)
        self._list.clearSelection()
        self._list.setCurrentRow(-1)
        self._list.blockSignals(False)
        self._update_button_states(-1)

        if self._timeline_view and hasattr(self._timeline_view, "model"):
            if self._segment_span:
                self._timeline_view.model.set_view(*self._segment_span)
            else:
                self._timeline_view.model.reset()

        self.event_reset.emit()


class BrakeEventDetailCard(QFrame):
    """Detailed telemetry breakdown of a selected braking event with Cyberpunk HUD aesthetic."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("RaceBrakeEventDetail")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        # 1. Placeholder when idle
        self._placeholder = QLabel(tr("race.timeline.detail_placeholder"))
        self._placeholder.setObjectName("RaceDetailPlaceholder")
        self._placeholder.setAlignment(Qt.AlignCenter)
        self._placeholder.setStyleSheet("color: #7d8590; font-style: italic; padding: 12px;")
        root.addWidget(self._placeholder)

        # 2. Main content container
        self._content = QWidget(self)
        self._content.hide()
        content_layout = QVBoxLayout(self._content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(6)

        # Header: Title + Badges
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)

        self._title = QLabel("")
        self._title.setObjectName("RaceDetailTitle")
        self._title.setStyleSheet("font-size: 13px; font-weight: 700; color: #38bdf8; letter-spacing: 0.5px;")
        header_row.addWidget(self._title)

        self._badge_class = QLabel("")
        self._badge_class.setObjectName("RaceDetailClassBadge")
        header_row.addWidget(self._badge_class)

        self._badge_source = QLabel("")
        self._badge_source.setObjectName("RaceDetailSourceBadge")
        self._badge_source.setStyleSheet(
            "font-size: 10px; color: #94a3b8; background: #161c28; border: 1px solid #1f2738; "
            "padding: 2px 6px; border-radius: 3px;"
        )
        header_row.addWidget(self._badge_source)

        header_row.addStretch(1)
        content_layout.addLayout(header_row)

        # 4 Metric Cards Grid
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)

        # Card 1: Time Interval
        self._card_time = self._create_card(
            tr("race.timeline.detail_sec_time"),
            "[MEDIDO · GPS Time]",
            "#38bdf8"
        )
        self._lbl_t_rel = QLabel("—")
        self._lbl_dur = QLabel("—")
        self._lbl_t_gps = QLabel("—")
        self._populate_card(self._card_time, [
            (tr("race.timeline.detail_t_rel"), self._lbl_t_rel),
            (tr("race.timeline.detail_dur"), self._lbl_dur),
            (tr("race.timeline.detail_t_gps"), self._lbl_t_gps),
        ])
        grid.addWidget(self._card_time, 0, 0)

        # Card 2: Speed & Braking
        self._card_speed = self._create_card(
            tr("race.timeline.detail_sec_speed"),
            "[MUESTRA REAL LMU]",
            "#f43f5e"
        )
        self._lbl_v_start = QLabel("—")
        self._lbl_v_min = QLabel("—")
        self._lbl_peak_brake = QLabel("—")
        self._lbl_release = QLabel("—")
        self._populate_card(self._card_speed, [
            (tr("race.timeline.detail_v_start"), self._lbl_v_start),
            (tr("race.timeline.detail_v_min"), self._lbl_v_min),
            (tr("race.timeline.detail_peak_brake"), self._lbl_peak_brake),
            (tr("race.timeline.detail_release"), self._lbl_release),
        ])
        grid.addWidget(self._card_speed, 0, 1)

        # Card 3: Dynamics & Control
        self._card_dyn = self._create_card(
            tr("race.timeline.detail_sec_control"),
            "[CALCULADO · Lap Dist]",
            "#34d399"
        )
        self._lbl_dist = QLabel("—")
        self._lbl_overlap = QLabel("—")
        self._lbl_delay = QLabel("—")
        self._populate_card(self._card_dyn, [
            (tr("race.timeline.detail_dist"), self._lbl_dist),
            (tr("race.timeline.detail_overlap"), self._lbl_overlap),
            (tr("race.timeline.detail_delay"), self._lbl_delay),
        ])
        grid.addWidget(self._card_dyn, 0, 2)

        # Card 4: Telemetry Snapshot at start
        self._card_telem = self._create_card(
            tr("race.timeline.detail_sec_telemetry"),
            "[MUESTRA REAL EN t_start]",
            "#c084fc"
        )
        self._lbl_throttle = QLabel("—")
        self._lbl_rpm = QLabel("—")
        self._lbl_gear = QLabel("—")
        self._lbl_steering = QLabel("—")
        self._populate_card(self._card_telem, [
            (tr("race.timeline.detail_throttle"), self._lbl_throttle),
            (tr("race.timeline.detail_rpm"), self._lbl_rpm),
            (tr("race.timeline.detail_gear"), self._lbl_gear),
            (tr("race.timeline.detail_steering"), self._lbl_steering),
        ])
        grid.addWidget(self._card_telem, 0, 3)

        content_layout.addLayout(grid)

        # Footnote
        self._footnote = QLabel(tr("race.timeline.detail_note"))
        self._footnote.setObjectName("RaceDetailFootnote")
        self._footnote.setStyleSheet("font-size: 10px; color: #7d8590; padding-top: 2px;")
        content_layout.addWidget(self._footnote)

        root.addWidget(self._content)
        self._apply_theme()

    def _create_card(self, title_text, badge_text, accent_color):
        card = QFrame(self)
        card.setObjectName("RaceMetricSubCard")
        card.setStyleSheet(f"""
            QFrame#RaceMetricSubCard {{
                background-color: #0b0e14;
                border: 1px solid #1a2234;
                border-left: 3px solid {accent_color};
                border-radius: 4px;
                padding: 6px;
            }}
        """)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(3)

        top = QHBoxLayout()
        t_lbl = QLabel(title_text)
        t_lbl.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {accent_color};")
        top.addWidget(t_lbl)
        b_lbl = QLabel(badge_text)
        b_lbl.setStyleSheet("font-size: 10px; color: #64748b;")
        top.addWidget(b_lbl, 0, Qt.AlignRight)
        layout.addLayout(top)

        return card

    def _populate_card(self, card, rows):
        layout = card.layout()
        for label_text, val_widget in rows:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            lbl = QLabel(label_text + ":")
            lbl.setStyleSheet("font-size: 11px; color: #94a3b8;")
            val_widget.setStyleSheet("font-size: 11px; font-weight: 600; color: #f8fafc;")
            row.addWidget(lbl)
            row.addWidget(val_widget, 0, Qt.AlignRight)
            layout.addLayout(row)

    def _apply_theme(self):
        from stintoryx.ui.theme import COLORS
        bg = COLORS.get("bg_panel", "#11151f")
        border = COLORS.get("border", "#1f2738")
        self.setStyleSheet(f"""
            QFrame#RaceBrakeEventDetail {{
                background-color: {bg};
                border: 1px solid {border};
                border-radius: 6px;
            }}
        """)
        retheme_lab_styles(self)

    def show_event(self, ev, gps_base=0.0, timeline_view=None):
        """Populate the card with real metrics from the selected event."""
        if not ev:
            self.clear()
            return

        self._placeholder.hide()
        self._content.show()

        idx = ev.get('index', '?')
        self._title.setText(tr("race.timeline.detail_title").format(index=idx))

        # Class badge styling
        ev_class = ev.get('event_class', 'undetermined')
        if ev_class == 'dynamic':
            self._badge_class.setText(tr("race.timeline.tag_dynamic"))
            self._badge_class.setStyleSheet(
                "font-size: 10px; font-weight: 700; color: #34d399; background: #064e3b; "
                "border: 1px solid #059669; padding: 2px 6px; border-radius: 3px;"
            )
        elif ev_class == 'standstill':
            self._badge_class.setText(tr("race.timeline.tag_standstill"))
            self._badge_class.setStyleSheet(
                "font-size: 10px; font-weight: 700; color: #fbbf24; background: #451a03; "
                "border: 1px solid #d97706; padding: 2px 6px; border-radius: 3px;"
            )
        else:
            self._badge_class.setText(tr("race.timeline.tag_undetermined"))
            self._badge_class.setStyleSheet(
                "font-size: 10px; font-weight: 700; color: #94a3b8; background: #1e293b; "
                "border: 1px solid #334155; padding: 2px 6px; border-radius: 3px;"
            )

        retheme_lab_styles(self._badge_class)

        # Card 1: Time
        t_rel_start = ev.get("start_s", 0.0)
        t_rel_end = ev.get("end_s", 0.0)
        dur = max(0.0, t_rel_end - t_rel_start)
        t_gps_start = gps_base + t_rel_start
        t_gps_end = gps_base + t_rel_end

        self._lbl_t_rel.setText(f"{t_rel_start:.2f} s → {t_rel_end:.2f} s")
        self._lbl_dur.setText(f"{dur:.2f} s")
        self._lbl_t_gps.setText(f"{t_gps_start:.3f} s → {t_gps_end:.3f} s")

        # Card 2: Speed & Brake
        v_start_mps = ev.get("start_speed_mps")
        v_min_mps = ev.get("minimum_speed_mps")
        peak_brake_pct = ev.get("peak_brake", ev.get("peak_brake_0_1", 0.0)) * 100.0
        release_s = ev.get("release_after_peak_s")

        if v_start_mps is not None:
            self._lbl_v_start.setText(f"{v_start_mps * 3.6:.1f} km/h ({v_start_mps:.2f} m/s)")
        else:
            self._lbl_v_start.setText("—")

        if v_min_mps is not None:
            self._lbl_v_min.setText(f"{v_min_mps * 3.6:.1f} km/h ({v_min_mps:.2f} m/s)")
        else:
            self._lbl_v_min.setText("—")

        self._lbl_peak_brake.setText(f"{peak_brake_pct:.1f} %")
        self._lbl_release.setText(f"{release_s:.2f} s" if release_s is not None else "—")

        # Card 3: Dynamics & Control
        start_m = ev.get("start_m", 0.0)
        end_m = ev.get("end_m", 0.0)
        dist_m = max(0.0, end_m - start_m)
        overlap_s = ev.get("pedal_overlap_s", 0.0)
        delay_s = ev.get("throttle_reapplication_delay_s")

        self._lbl_dist.setText(f"{dist_m:.1f} m ({start_m:.0f} → {end_m:.0f})")
        self._lbl_overlap.setText(f"{overlap_s:.2f} s")
        self._lbl_delay.setText(f"{delay_s:.2f} s" if delay_s is not None else "—")

        # Card 4: Telemetry snapshot at brake start
        th_val = self._lookup_sample(timeline_view, "Throttle Pos", t_gps_start)
        rpm_val = self._lookup_sample(timeline_view, "Engine RPM", t_gps_start)
        gear_val = self._lookup_sample(timeline_view, "Gear", t_gps_start)
        st_val = self._lookup_sample(timeline_view, "Steering Pos", t_gps_start)

        self._lbl_throttle.setText(f"{th_val:.1f} %" if th_val is not None else "—")
        self._lbl_rpm.setText(f"{int(round(rpm_val))} RPM" if rpm_val is not None else "—")
        if gear_val is not None:
            g_int = int(round(gear_val))
            g_str = f"{g_int} (N)" if g_int == 0 else f"{g_int} (R)" if g_int < 0 else str(g_int)
            self._lbl_gear.setText(g_str)
        else:
            self._lbl_gear.setText("—")
        self._lbl_steering.setText(f"{st_val:.2f}" if st_val is not None else "—")

    def _lookup_sample(self, timeline_view, channel_name, t_abs):
        if not timeline_view or not hasattr(timeline_view, "series"):
            return None
        for s in timeline_view.series:
            if s.name == channel_name:
                hit = s.sample_at_or_before(t_abs)
                if hit is not None:
                    return hit[1]
        return None

    def clear(self):
        self._content.hide()
        self._placeholder.show()
