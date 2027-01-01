"""Gaming sections for one game (GAMING-04): «Rendimiento» detail, «Historial» and «Perfil».

GamePerformancePanel is the detail page; it also builds `history_page` and `profile_page` and the shared game selector
`_games`, which the Gaming page places in its navigation row. Reads only the sessions history, the advisor and the
owner's profile, which is the only thing it writes (on the owner's click). No timer: the page reloads it when a
session ends. A session that measured the wrong process (stintoryx.system.game.performance.invalid_reason) is listed in the history,
marked, and never used for the detail, the recommendations or the comparisons.
"""
from __future__ import annotations

import time

from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from stintoryx.ui.widgets.game_performance_texts import advice_text, text

TONES = {'warn': '#f0883e', 'notice': '#e3b341', 'info': '#8b949e'}
COLS = ('date', 'valid', 'minutes', 'fps', 'low', 'stutter', 'gpu', 'temp', 'vram', 'cpu', 'cores', 'rtt')


def _label(value='', role='SectionDescription'):
    w = QLabel(value)
    w.setObjectName(role)
    w.setWordWrap(True)
    return w


def _f(summary, k):
    fr = summary.get('frames') or {}
    return '—' if fr.get(k) is None else fr[k]


def _hz(summary):
    return ((summary.get('env') or {}).get('monitor') or {}).get('hz')


def stutter_cell(summary):
    from stintoryx.system.game.advisor import stutters_comparable
    return _f(summary, 'stutter_per_min') if stutters_comparable(summary.get('frames'), _hz(summary)) else '—'


def frames_line(summary):
    fr = summary.get('frames') or {}
    if fr.get('status') != 'ok':
        return text('frames.status.' + (fr.get('status') or 'off'))
    vals = {k: _f(summary, k) for k in ('fps_avg', 'fps_1low', 'fps_01low', 'ft_p50', 'ft_p99', 'dropped_pct',
                                        'gpu_bound_pct', 'cpu_wait_pct', 'present_mode', 'vsync_pct', 'latency_ms',
                                        'coverage_pct')}
    return text('frames.line', stutter_per_min=stutter_cell(summary), **vals)


def _v(summary, m, k='avg'):
    st = (summary.get('stats') or {}).get(m)
    return '—' if not st or st.get(k) is None else st[k]


def _date(summary):
    return time.strftime('%d/%m %H:%M', time.localtime(summary['started']))


def advice_lines(items, limit=None):
    return '\n'.join(f"· [{text('kind.' + a['kind'])}] {advice_text(a)}" for a in items[:limit])


class GamePerformancePanel(QWidget):
    def __init__(self, data_dir=None, profiles_path=None, parent=None):
        super().__init__(parent)
        self.data_dir, self.profiles_path = data_dir, profiles_path
        self._games = QComboBox()
        self._games.setMinimumContentsLength(18)
        self._games.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._games.currentIndexChanged.connect(self._show_game)

        # -- Rendimiento (this widget) ---------------------------------------------------------------------------------
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 4, 0, 0)
        col.setSpacing(6)
        self._empty = _label(text('games.none'))
        col.addWidget(self._empty)
        self._headings = [_label(text('sec.last'), 'FutureHubSection'), _label(text('sec.advice'), 'FutureHubSection')]
        col.addWidget(self._headings[0])
        self._last = _label()
        self._frames = _label()
        self._invalid = _label()
        for w in (self._last, self._frames, self._invalid):
            col.addWidget(w)
        col.addWidget(self._headings[1])
        self._advice = _label()
        col.addWidget(self._advice)
        col.addStretch(1)

        # -- Historial ------------------------------------------------------------------------------------------------
        self.history_page = QWidget()
        hcol = QVBoxLayout(self.history_page)
        hcol.setContentsMargins(0, 4, 0, 0)
        self._hist = QTableWidget(0, len(COLS))
        self._hist.setHorizontalHeaderLabels([text(f'col.{c}') for c in COLS])
        self._hist.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._hist.verticalHeader().hide()
        self._hist.setShowGrid(False)
        self._hist.setWordWrap(False)
        self._hist.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._hist.horizontalHeader().setStretchLastSection(True)
        hcol.addWidget(self._hist, 1)
        hcol.addWidget(_label(text('hist.note')))

        # -- Perfil ---------------------------------------------------------------------------------------------------
        self.profile_page = QWidget()
        pcol = QVBoxLayout(self.profile_page)
        pcol.setContentsMargins(0, 4, 0, 0)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        self._target = QSpinBox()
        self._target.setRange(0, 1000)
        self._target.setSpecialValueText(text('profile.no_target'))
        form.addRow(text('profile.target'), self._target)
        self._priority = QComboBox()
        from stintoryx.system.game.profiles import PRIORITIES
        for p in PRIORITIES:
            self._priority.addItem(text('prio.' + p), p)
        form.addRow(text('profile.priority'), self._priority)
        self._settings = QLineEdit()
        self._settings.setPlaceholderText(text('profile.settings'))
        self._settings.setMaxLength(2000)
        form.addRow(text('profile.settings_label'), self._settings)
        self._notes = QLineEdit()
        self._notes.setPlaceholderText(text('profile.notes'))
        self._notes.setMaxLength(2000)
        form.addRow(text('profile.notes_label'), self._notes)
        pcol.addLayout(form)
        srow = QHBoxLayout()
        self._save = QPushButton(text('btn.save'))
        self._save.clicked.connect(self.save_profile)
        srow.addWidget(self._save)
        self._msg = _label()
        srow.addWidget(self._msg, 1)
        pcol.addLayout(srow)
        pcol.addWidget(_label(text('profile.why')))
        pcol.addStretch(1)
        self.reload()

    # -- reading ---------------------------------------------------------------------------------------------------
    def reload(self):
        from stintoryx.system.game import performance as GP
        keep = self._games.currentData()
        self._games.blockSignals(True)
        self._games.clear()
        for g in GP.games(self.data_dir):
            self._games.addItem(f"{g['game']} · {g['sessions']}", g['game_id'])
        self._games.blockSignals(False)
        self._empty.setVisible(self._games.count() == 0)
        if keep is not None and self._games.findData(keep) >= 0:
            self._games.setCurrentIndex(self._games.findData(keep))
        self._show_game()

    def last_valid(self, gid=None):
        """(last valid session, its advice) of a game, or (None, []). Shared with the «Resumen» section."""
        from stintoryx.system.game import advisor, performance as GP, profiles
        gid = gid or self._games.currentData()
        rows = GP.history(self.data_dir, gid) if gid else []
        good = GP.valid(rows)
        if not good:
            return None, []
        last = good[-1]
        prof = (profiles.load(self.profiles_path)[0]).get(gid) or {}
        return last, advisor.advise(last, GP.baseline(good[:-1]), prof)

    def _show_game(self, *_a):
        from stintoryx.system.game import performance as GP, profiles
        gid = self._games.currentData()
        rows = GP.history(self.data_dir, gid) if gid else []
        last, items = self.last_valid(gid)
        bad = [r for r in rows if GP.invalid_reason(r)]
        self._invalid.setText(text('invalid.count', n=len(bad)) if bad else '')
        self._invalid.setVisible(bool(bad))
        self._headings[0].setVisible(bool(rows))
        self._headings[1].setVisible(last is not None)
        if last is None:
            self._last.setText(text('last.no_valid') if rows else '')
            self._frames.setText('')
            self._advice.setText('')
        else:
            self._last.setText(text('last.line', date=_date(last), minutes=last['minutes'], gpu=_v(last, 'gpu'),
                                    gpu95=_v(last, 'gpu', 'p95'), temp=_v(last, 'gpu_temp', 'max'),
                                    vram=_v(last, 'vram_pct', 'p95'), cpu=_v(last, 'cpu'), cores=_v(last, 'game_cores'),
                                    bg=_v(last, 'background_cpu'), rtt=_v(last, 'rtt_ms')))
            self._frames.setText(frames_line(last))
            self._advice.setText(advice_lines(items))
        self._hist.setRowCount(min(50, len(rows)))
        for r, s in enumerate(reversed(rows[-50:])):
            why = GP.invalid_reason(s)
            cells = (_date(s), text('invalid.' + why) if why else text('valid.yes'), s['minutes'], _f(s, 'fps_avg'),
                     _f(s, 'fps_1low'), stutter_cell(s), _v(s, 'gpu'), _v(s, 'gpu_temp', 'max'),
                     _v(s, 'vram_pct', 'p95'), _v(s, 'cpu'), _v(s, 'game_cores'), _v(s, 'rtt_ms'))
            for c, v in enumerate(cells):
                item = QTableWidgetItem(str(v))
                if why:
                    item.setToolTip(text('a.invalid_session'))
                self._hist.setItem(r, c, item)
        prof = (profiles.load(self.profiles_path)[0]).get(gid) or {}
        self._target.setValue(prof.get('target_fps') or 0)
        idx = self._priority.findData(prof.get('priority') or 'balanced')
        self._priority.setCurrentIndex(max(0, idx))
        self._settings.setText(prof.get('settings') or '')
        self._notes.setText(prof.get('notes') or '')

    # -- the only write: the owner's profile -----------------------------------------------------------------------
    def save_profile(self):
        from stintoryx.system.game import profiles
        gid = self._games.currentData()
        if not gid:
            return False
        try:
            profiles.save_profile(gid, {'name': self._games.currentText().split(' · ')[0],
                                        'target_fps': self._target.value() or None,
                                        'priority': self._priority.currentData(), 'settings': self._settings.text(),
                                        'notes': self._notes.text()}, self.profiles_path)
        except (OSError, ValueError) as exc:
            self._msg.setText(text('err', why=str(exc)))
            return False
        self._msg.setText(text('saved'))
        self._show_game()
        return True
