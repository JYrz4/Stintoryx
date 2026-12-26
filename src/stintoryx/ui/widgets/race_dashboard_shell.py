"""Race Engineer chrome: header, accredited context cards and segmented navigation.

Presentation only. Wraps the existing pages; reads no files and computes nothing.
Every value shown comes from an already-loaded SVM (with its declared source).
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QStackedWidget,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)
from stintoryx.ui.i18n import tr
from stintoryx.ui.theme import COLORS

_VERIFIED_SOURCES = ('internal', 'user')


def sub_pages(pages):
    """RE-UX-UNIFY-01: segmented sub-navigation (the History pattern) over (label, widget) pages."""
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    row = QHBoxLayout()
    group = QButtonGroup(box)
    box.stack = stack = QStackedWidget()
    for index, (label, widget) in enumerate(pages):
        button = QPushButton(label)
        button.setObjectName('RaceNavButton')
        button.setCheckable(True)
        button.setAccessibleName(label)
        group.addButton(button, index)
        row.addWidget(button)
        stack.addWidget(widget)
    row.addStretch(1)
    group.idClicked.connect(stack.setCurrentIndex)
    stack.currentChanged.connect(lambda i: group.button(i).setChecked(True))
    group.button(0).setChecked(True)
    box.buttons = group.buttons
    layout.addLayout(row)
    layout.addWidget(stack, 1)
    return box


def _card(label_text):
    # 'StatusCard'/'CardLabel'/'CardValue' reuse the global theme QSS and Cyberpunk corners.
    card = QFrame()
    card.setObjectName('StatusCard')
    card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    box = QVBoxLayout(card)
    box.setContentsMargins(14, 10, 14, 10)
    box.setSpacing(2)
    label = QLabel(label_text.upper())
    label.setObjectName('CardLabel')
    value = QLabel('—')
    value.setObjectName('CardValue')
    hint = QLabel('')
    hint.setObjectName('RaceCardHint')
    for widget in (value, hint):
        widget.setTextFormat(Qt.PlainText)
        widget.setWordWrap(True)
    for widget in (label, value, hint):
        box.addWidget(widget)
    return card, value, hint


def nav_qss():
    """Card hints and the segmented navigation buttons of sub_pages (shared by Race, the Coach and Gaming)."""
    return (
        f"QLabel#RaceCardHint {{ color:{COLORS['text_dim']}; font-size:11px; }}"
        f"QLabel#RaceCardHint[partial=\"true\"] {{ color:{COLORS['warn']}; }}"
        f"QLabel#RaceGarageDiff {{ color:{COLORS['accent']}; font-weight:600; }}"
        f"QPushButton#RaceNavButton {{ background:{COLORS['bg_panel']}; color:{COLORS['text_dim']}; "
        f"border:1px solid {COLORS['border']}; border-radius:8px; padding:7px 14px; font-weight:600; }}"
        f"QPushButton#RaceNavButton:hover {{ color:{COLORS['text']}; border-color:{COLORS['accent']}; }}"
        f"QPushButton#RaceNavButton:checked {{ color:{COLORS['text']}; background:{COLORS['bg_active']}; "
        f"border:1px solid {COLORS['accent']}; border-bottom:2px solid {COLORS['accent']}; }}"
        f"QPushButton#RaceNavButton[compact=\"true\"] {{ padding:3px 8px; }}"
        # The checked 2 px bottom border took 1 px over the minimum height the global QSS
        # min-height grants, so tight layouts clipped it; the padding gives that pixel back.
        f"QPushButton#RaceNavButton:checked {{ padding-bottom:6px; }}"
        f"QPushButton#RaceNavButton[compact=\"true\"]:checked {{ padding-bottom:2px; }}")


class RaceDashboardShell(QWidget):
    def __init__(self, pages, parent=None):
        super().__init__(parent)
        self.setObjectName('RaceDashboardShell')
        self._pages = pages
        self.setStyleSheet(
            nav_qss() +
            # The native tab pane stayed light in dark themes, under theme-coloured text.
            f"#RaceDashboardShell QTabWidget::pane {{ background:{COLORS['bg_panel']}; "
            f"border:1px solid {COLORS['border']}; border-radius:10px; }}"
            f"#RaceDashboardShell QTabBar::tab {{ background:{COLORS['bg_hover']}; color:{COLORS['text_dim']}; "
            f"border:1px solid {COLORS['border']}; padding:5px 12px; }}"
            f"#RaceDashboardShell QTabBar::tab:selected {{ background:{COLORS['bg_active']}; color:{COLORS['text']}; "
            f"border-bottom:2px solid {COLORS['accent']}; }}")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        title = QLabel(tr('race.title'))
        title.setObjectName('SectionHeading')
        self._notice = notice = QLabel(tr('race.notice'))
        notice.setObjectName('SectionDescription')
        notice.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(notice)

        cards = QGridLayout()
        cards.setSpacing(10)
        self._base_card, self._base_value, self._base_hint = _card(tr('race.baseline_name'))
        self._candidate_card, self._candidate_value, self._candidate_hint = _card(tr('race.candidate_name'))
        self._track_card, self._track_value, self._track_hint = _card(tr('race.confirm_track'))
        self._recording_card, self._recording_value, self._recording_hint = _card(tr('race.telemetry.title'))
        for column, card in enumerate((self._base_card, self._candidate_card, self._track_card,
                                       self._recording_card)):
            cards.addWidget(card, 0, column)
            cards.setColumnStretch(column, 1)
        root.addLayout(cards)

        self._nav_grid = nav = QGridLayout()
        nav.setSpacing(6)
        self._nav_columns = 0
        self._nav = QButtonGroup(self)
        self._nav.setExclusive(True)
        self.sync_pages()
        root.addLayout(nav)
        # RE-VIS-03: instrument row (vehicle + circuit) shown above its page; filled by set_instruments.
        self._instrument_row = QWidget()
        self._instrument_layout = QHBoxLayout(self._instrument_row)
        self._instrument_layout.setContentsMargins(0, 0, 0, 0)
        self._instrument_layout.setSpacing(10)
        self._instrument_row.hide()
        self._instrument_page = None
        self._instrument_widgets = ()
        root.addWidget(self._instrument_row)
        self._nav.idClicked.connect(pages.setCurrentIndex)
        pages.currentChanged.connect(self._sync_nav)
        pages.currentChanged.connect(self._sync_instruments)
        pages.tabBar().hide()  # the segmented row replaces it; QTabWidget stays the page owner
        root.addWidget(pages, 1)
        self._sync_nav(pages.currentIndex())
        self._ctx_base, self._ctx_meta = None, {}
        self.models = None     # RACE-CONTEXT-03: host callable -> ((recording car id, source) | None, (Base car id, source) | None)
        self.set_setups(None, None)
        self.set_recording(None)

    def nav_buttons(self):
        return self._nav.buttons()

    def sync_pages(self):
        """One navigation button per page. WINDOWS-APP-02: the host may attach this shell first and add its pages
        afterwards (each page subtree is then re-parented, and re-styled, once instead of three times)."""
        for button in self._nav.buttons():
            self._nav.removeButton(button)
            self._nav_grid.removeWidget(button)
            button.deleteLater()
        for index in range(self._pages.count()):
            button = QPushButton(self._pages.tabText(index))
            button.setObjectName('RaceNavButton')
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setAccessibleName(self._pages.tabText(index))
            self._nav.addButton(button, index)
        self._nav_columns = 0
        if hasattr(self, '_instrument_widgets'):
            self._apply_compact()                  # compact property and reflow for the new buttons
        else:
            self._reflow_nav()
        self._sync_nav(self._pages.currentIndex())

    def _reflow_nav(self):
        # Equal columns as wide as the longest label; extra rows instead of clipped text.
        buttons = self._nav.buttons()
        if not buttons:
            return
        widest = max(b.sizeHint().width() for b in buttons) + 6
        columns = max(1, min(len(buttons), self.width() // widest))
        if columns == self._nav_columns:
            return
        self._nav_columns = columns
        for index, button in enumerate(buttons):
            self._nav_grid.addWidget(button, index // columns, index % columns)
        for column in range(len(buttons)):
            self._nav_grid.setColumnStretch(column, 1 if column < columns else 0)

    COMPACT_HEIGHT = 820
    INSTRUMENTS_FULL_HEIGHT = 1100

    def set_instruments(self, page, widgets, stretches=None):
        """Show `widgets` in one row above `page` while that page is current."""
        self._instrument_page = page
        self._instrument_widgets = tuple(widgets)
        for widget, stretch in zip(widgets, stretches or [1] * len(widgets)):
            self._instrument_layout.addWidget(widget, stretch)
        self._sync_instruments()
        self._apply_compact()

    def _sync_instruments(self, *_):
        page = self._instrument_page
        self._instrument_row.setVisible(page is not None and self._pages.currentWidget() is page)

    def _apply_compact(self):
        # Short windows (900x600): keep identity values and navigation, fold prose into tooltips.
        compact = self.height() < self.COMPACT_HEIGHT
        # Full gauges need vertical room for the analysis below them (1440p/4K); otherwise one line.
        instruments_compact = self.height() < self.INSTRUMENTS_FULL_HEIGHT
        for widget in self._instrument_widgets:
            if hasattr(widget, 'set_compact'):
                widget.set_compact(instruments_compact)
            else:
                widget.setVisible(not instruments_compact)  # secondary cards fold away
        for button in self._nav.buttons():
            if button.property('compact') != compact:
                button.setProperty('compact', compact)
                button.style().unpolish(button)
                button.style().polish(button)
        self._nav_columns = 0
        self._reflow_nav()
        self._notice.setVisible(not compact)
        self.setToolTip(self._notice.text() if compact else '')
        for hint in (self._base_hint, self._candidate_hint, self._track_hint, self._recording_hint):
            hint.setVisible(not compact and bool(hint.text()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow_nav()
        self._apply_compact()

    def _sync_nav(self, index):
        button = self._nav.button(index)
        if button is not None:
            button.setChecked(True)

    def set_setups(self, base, candidate):
        """Show only identity read from loaded SVMs; empty states otherwise."""
        self._ctx_base = base
        if hasattr(self, '_recording_hint'):
            self.set_recording(self._ctx_meta)     # RACE-CONTEXT-03: the recording card says if it fits this Base
        for setup, value, hint, empty in ((base, self._base_value, self._base_hint, tr('race.empty')),
                                          (candidate, self._candidate_value, self._candidate_hint, '')):
            value.setText(setup.name if setup else '—')
            self._set_hint(hint, setup.car if setup else empty, False)
        if base is None:
            self._track_value.setText('—')
            self._set_hint(self._track_hint, '', False)
            return
        track, source = base.track_identity
        self._track_value.setText(track or tr('race.unknown_track'))
        self._set_hint(self._track_hint, tr(f'race.source.{source}'), source not in _VERIFIED_SOURCES)

    def set_recording(self, meta):
        """IDENT-01: identity declared by the DuckDB recording; absent fields stay absent."""
        meta = meta if isinstance(meta, dict) else {}
        self._ctx_meta = meta
        circuit = meta.get('circuit_id') if meta.get('circuit_origin') == 'VERIFIED' else None
        car = meta.get('car_name') if meta.get('car_origin') == 'VERIFIED' else None
        session = meta.get('session_type') if meta.get('session_origin') == 'VERIFIED' else None
        self._recording_value.setText(circuit or '—')
        parts = []
        if car:
            car_class = meta.get('car_class')
            parts.append(f"{tr('race.timeline.header_car')}: {car}" + (f' ({car_class})' if car_class else ''))
        if session:
            parts.append(session)
        if not meta:
            self._set_hint(self._recording_hint, tr('race.telemetry.empty'), False)
        else:
            # Declared by LMU metadata, not physically verified; partial when a field is missing.
            fit = self._fit(circuit, meta.get('car_class') if car else None)
            if fit:
                parts.insert(0, fit[0])               # first: a long car name never hides it
            self._set_hint(self._recording_hint, ' · '.join(parts) or tr('common.not_available'),
                           not (circuit and car) or bool(fit and fit[1]))
        sources = [tr('race.timeline.source_declared_circuit')] if circuit else []
        sources += [tr('race.timeline.source_declared_car')] if car else []
        if self._ctx_base is not None:
            sources.append(f"{tr('race.baseline_name')}: {self._ctx_base.name} · {self._ctx_base.car}")
        self._recording_card.setToolTip('\n'.join(sources))

    def _fit(self, circuit, car_class):
        """RACE-CONTEXT-03: (text, differs) of the loaded recording against the Base setup, from what both declare;
        None when there is nothing to compare. Looking at another context is allowed, never silent."""
        base = self._ctx_base
        if base is None or not (circuit or car_class):
            return None
        from stintoryx.engineering.race_engineer_session import class_matches
        from stintoryx.core.race_identity import same_circuit
        from stintoryx.setups.setup_recordings import _here
        track = base.track_identity[0] if base.track_identity else ''
        from stintoryx.setups.setup_recordings import model_name
        known = same_circuit(track, circuit) if track and circuit else None
        if known is False:                        # only two known, different circuits: an unknown name never warns
            return tr('race.ctx.other_circuit', track=track), True
        if car_class and class_matches(car_class, base.car) is False:
            return tr('race.ctx.other_class'), True
        here = bool(known or (track and circuit and _here(track, {'circuit_id': circuit})))
        rec, mine = self.models() if callable(self.models) else (None, None)
        if rec and mine and rec[0] != mine[0]:    # same class, two models the setup spaces tell apart
            return tr('race.ctx.other_model', model=model_name(rec[0]) or rec[0]), True
        if rec and mine:
            hypothesis = 'probable' in (rec[1], mine[1])
            key = 'race.ctx.same_model' if here else 'race.ctx.same_model_track_unknown'
            return tr(key) + (' · ' + tr('race.ctx.hypothesis') if hypothesis else ''), hypothesis or not here
        if car_class and class_matches(car_class, base.car) and here:
            return tr('race.ctx.partial'), True    # same class and circuit only: the model is not confirmed
        return tr('race.ctx.unknown'), True

    def _set_hint(self, label, text, partial):
        label.setText(text)
        label.setVisible(bool(text) and self.height() >= self.COMPACT_HEIGHT)
        label.setProperty('partial', 'true' if partial else 'false')
        label.style().unpolish(label)
        label.style().polish(label)
