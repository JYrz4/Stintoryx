"""ENGINEER-CONTEXT-01: Ingeniero > Carrera. The Engineer's view of one race opened from Historial > Análisis de carrera:
stintoryx.sessions.race_context over that analysis, the guided-session memory, the Diagnosis (coach) of that race's recording and the
driver's remarks. Read-only: a test is planned only in Guided session, under its own identity checks."""
from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QTextBrowser, QVBoxLayout, QWidget

from stintoryx.sessions import race_context as rc
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.ui.widgets.race_analysis_texts import text
from stintoryx.ui.widgets.race_history_panel import text_label
from stintoryx.ui.widgets.race_stint_texts import lap_time

SECTIONS = ('pace', 'consistency', 'positions', 'stops', 'contacts', 'car', 'sources', 'memory')
_COLOR = {'measured': '#22c55e', 'calculated': '#3b82f6', 'subjective': '#f59e0b', 'hypothesis': '#a855f7',
          'na': '#7d8590', 'coach': '#38bdf8'}


def _t(value):
    return text('na') if not value else lap_time(value)


def _n(value, fmt='{}'):
    return text('na') if value is None else fmt.format(value)


def item_text(item):
    """One report item in the driver's words (its kind is shown apart, never inside the sentence)."""
    k = item['key']
    if item['kind'] == 'coach':
        return item['text']
    if k == 'best':
        return text('ctx.best', time=_t(item['time_s']), lap=item['lap'])
    if k == 'class_best':
        return text('ctx.class_best', driver=item['driver'], time=_t(item['time_s']), lap=item['lap'])
    if k == 'class_pace':
        return text('ctx.class_pace', you=_t(item['you_s']), cls=_t(item['class_s']), rank=item['rank'], cars=item['cars'])
    if k == 'stint':
        return text('ctx.stint', n=item['n'], first=item['first'], last=item['last'], median=_t(item['median_s']),
                    trend=_n(item['trend'], '{:+.3f}'))
    if k == 'spread':
        return text('ctx.spread', n=item['n'], median=_t(item['median_s']), iqr=item['iqr_s'])
    if k == 'slow_lap':
        return text('ctx.slow_lap', lap=item['lap'], time=_t(item['time_s']), over=item['over_s'],
                    contact=text('ctx.slow_contact' if item['contact'] else 'ctx.slow_none'))
    if k == 'start_finish':
        return text('ctx.start_finish', grid=item['grid'], cgrid=_n(item['class_grid']), p=item['position'],
                    cp=_n(item['class_position']))
    if k == 'stop_positions':
        return text('ctx.stop_positions', lap=item['lap'], a=item['before'], b=item['after'])
    if k == 'worst_lap':
        return text('ctx.worst_lap', n=item['lost'], lap=item['lap'], contact=text('ctx.worst_contact') if item['contact'] else '')
    if k == 'stops':
        return text('ctx.stops', n=_n(item['n']), stopped=item['stopped'], cars=item['cars'])
    if k == 'stop_loss':
        return text('ctx.stop_loss', lap=item['lap'], loss=_n(item['loss_s']), cls=_n(item['class_s'], '{} s'))
    if k in ('ve_load', 'fuel_load'):
        return text(f'ctx.{k}', start=item['start'], need=item['need'], laps=item['laps'], cls=_n(item['class_start']),
                    end=_n(item['end']))
    if k == 'contacts':
        big = item['biggest'] or {}
        return text('ctx.contacts', n=item['n'], laps=', '.join(str(x) for x in item['laps']) or '—',
                    mag=_n(big.get('magnitude')), lap=_n(big.get('lap')), other=big.get('other') or text('na'))
    if k == 'test':
        changes = '; '.join(item['changes']) or '—'
        if item['verdict'] is None:
            return text('ctx.test_pending', date=item['date'], changes=changes)
        return text('ctx.test', date=item['date'], changes=changes, verdict=item['verdict'],
                    measured=text('ctx.test_measured') if item['measured'] else '')
    if k in ('car_none', 'car_many', 'car_not_analyzed', 'coach_none'):
        return text(f'ctx.{k}', file=item.get('file') or '')
    return text(f'ctx.{k}', **{key: v for key, v in item.items() if key not in ('kind', 'key')})


def hypothesis_text(h):
    values = {k: (', '.join(str(x) for x in v) if isinstance(v, list) else v) for k, v in h.items()
              if k not in ('kind', 'key', 'test')}
    return text(f"ctx.h.{h['key']}", **values), text(f"ctx.t.{h['test']['key']}", **{k: v for k, v in h['test'].items()
                                                                                   if k != 'key'})


def _line(kind, body):
    color = _COLOR.get(kind, '#7d8590')
    return (f'<p style="margin:2px 0"><span style="color:{color};font-weight:bold">'
            f'{html.escape(text(f"ctx.label.{kind}"))}</span> · {html.escape(body)}</p>')


def report_html(report, item_label=None, relation_text=None):
    out = []
    for key in SECTIONS:
        if key not in report['sections']:          # RACE-DATA-02: 'sources' exists only for a rebuilt race
            continue
        out.append(f'<h3 style="margin:10px 0 2px 0">{html.escape(text(f"ctx.sec.{key}"))}</h3>')
        out += [_line(i['kind'], item_text(i)) for i in report['sections'][key]]
        if key == 'memory' and report.get('pending'):
            out.append(_line('subjective', text('ctx.pending', date=report['pending']['date'])))
    out.append(f'<h3 style="margin:10px 0 2px 0">{html.escape(text("ctx.sec.remarks"))}</h3>')
    if not report['remarks']:
        out.append(_line('na', text('ctx.no_words')))
    for r in report['remarks']:
        if item_label is None:                   # outside the Engineer view: the guided session's own symptom names
            from stintoryx.ui.widgets.race_coach_texts import text as coach_text
            what = coach_text(f"ses.sym.{r['item']['symptom']}")
        else:
            what = item_label(r['item'])
        status = (text('ctx.remark.contrasted', rel=(relation_text(r['relation']) if relation_text else
                                                     r['relation']['status']).lstrip(' —'))
                  if r['status'] == 'contrasted' else text(f"ctx.remark.{r['status']}"))
        out.append(_line('subjective', text('ctx.remark', what=what, status=status)))
    out.append(f'<h3 style="margin:10px 0 2px 0">{html.escape(text("ctx.sec.hypotheses"))}</h3>')
    for h in report['hypotheses']:
        claim, test = hypothesis_text(h)
        out.append(_line('hypothesis', claim))
        out.append(f'<p style="margin:0 0 6px 18px">{html.escape(test)}</p>')
    if not report['hypotheses']:
        out.append(_line('na', '—'))
    return ''.join(out)


class RaceContextPanel(QWidget):
    back_requested = Signal()
    prepare_requested = Signal(str)          # the remarks, for Guided session (it decides if they can be used)

    def __init__(self, identity, log, coach, session=None, parent=None):
        """`identity()` -> (driver, demo, Base setup); `log()` -> the guided-session log; `coach`: the Diagnosis
        panel (its result, recommendations and titles are reused as they are); `session`: Guided session, for its
        remark labels."""
        super().__init__(parent)
        self._identity, self._log, self._coach, self._session = identity, log, coach, session
        self.analysis, self.matches, self.report, self.coverage = None, [], None, None
        root = QVBoxLayout(self)
        title = QLabel(text('ctx.heading'))
        title.setObjectName('SectionHeading')
        root.addWidget(title)
        root.addWidget(text_label(text('ctx.hint')))
        self._id = text_label(text('ctx.empty'))
        root.addWidget(self._id)
        row = QHBoxLayout()
        self._btn_back = QPushButton(text('ctx.back'))
        self._btn_back.clicked.connect(self.back_requested.emit)
        self._btn_tel = QPushButton(text('ctx.analyze_tel'))
        self._btn_tel.clicked.connect(self.analyze_telemetry)
        row.addWidget(self._btn_back)
        row.addWidget(self._btn_tel)
        row.addStretch(1)
        root.addLayout(row)
        self._view = QTextBrowser()
        self._view.setAccessibleName(text('ctx.heading'))
        root.addWidget(self._view, 1)
        root.addWidget(text_label(text('ctx.words')))
        self._words = QPlainTextEdit()
        self._words.setMaximumHeight(80)
        self._words.setAccessibleName(text('ctx.words'))
        root.addWidget(self._words)
        row = QHBoxLayout()
        self._status = text_label('')
        self._btn_relate = QPushButton(text('ctx.relate'))
        self._btn_relate.clicked.connect(self.refresh)
        self._btn_prepare = QPushButton(text('ctx.prepare'))
        self._btn_prepare.clicked.connect(self.prepare)
        row.addWidget(self._status, 1)
        row.addWidget(self._btn_relate)
        row.addWidget(self._btn_prepare)
        root.addLayout(row)
        if hasattr(coach, 'analyzed'):
            coach.analyzed.connect(lambda _ok: self.refresh())
        self._sync()

    # -- context -----------------------------------------------------------------------------------------
    def set_race(self, analysis, matches, coverage=None):
        """A race chosen in Análisis de carrera: its analysis and the catalogue recordings of that very race.
        RACE-DATA-02 `coverage`: the race rebuilt from several recordings (race_multi.engineer_coverage)."""
        self.analysis, self.matches, self.coverage = analysis, list(matches or ()), coverage
        self._words.clear()
        self._status.setText('')
        self.refresh()

    def _telemetry(self):
        if not self.matches:
            return {'status': 'none'}, None
        result = getattr(self._coach, 'result', None)
        shown = [str(Path(p)) for p in getattr(self._coach, '_shown_paths', None) or ()]
        coverage = getattr(self, 'coverage', None)
        if len(self.matches) > 1:
            # RACE-DATA-02: with a rebuilt race, the Diagnosis on screen counts when it is of ONE of its recordings,
            # and only for the laps that recording covers
            path = next((m for m in self.matches if shown == [str(Path(m))]), None) if coverage else None
            if path is None or result is None:
                return {'status': 'many'}, None
        else:
            path = self.matches[0]
            if result is None or shown != [str(Path(path))]:   # the Diagnosis on screen is of another recording
                return {'status': 'not_analyzed', 'file': Path(path).name}, None
        if str(Path(path)) in (coverage or {}).get('mixed', ()):
            return {'status': 'mixed', 'file': Path(path).name}, None    # its findings may come from replaced laps
        titles = [self._coach._title(rec) for rec in getattr(self._coach, 'recs', None) or ()]
        out = {'status': 'analyzed', 'file': Path(path).name, 'titles': titles}
        scope = (coverage or {}).get('by_path', {}).get(str(Path(path)))
        if scope:
            out['scope'] = ', '.join(f'{a}-{b}' if a != b else str(a) for a, b in scope)
        return out, result

    def refresh(self):
        if self.analysis is None:
            self._id.setText(text('ctx.empty'))
            self._view.setHtml('')
            self.report = None
            self._sync()
            return
        driver, demo, base = self._identity()
        telemetry, result = self._telemetry()
        self.report = rc.report(self.analysis, driver=driver, demo=demo, base=base, log=self._log(), telemetry=telemetry,
                                coach_result=result, words=self._words.toPlainText(),
                                coverage=getattr(self, 'coverage', None))
        ident = self.report['identity']
        b = ident['base']
        base_text = text('ctx.id_base', name=b['name'], car=b['car'], track=b['track'] or '—', sha=b['digest']) if b \
            else text('ctx.no_base')
        race = ident['race']
        self._id.setText(text('ctx.id', track=race['track'] or '—', file=race['file'], session=race['session'] or '—',
                              car=race['car'] or '—', cls=race['car_class'] or '—', driver=ident['driver'] or '—',
                              base=base_text, memory=text(f"ctx.mem.{ident['memory']}")))
        label = getattr(self._session, '_item_label', None)
        relation = getattr(self._session, '_relation_text', None)
        self._view.setHtml(report_html(self.report, label, relation))
        if self._words.toPlainText().strip() and not self.report['remarks']:
            self._status.setText(text('ctx.remark_none'))
        self._sync()

    def _sync(self):
        tel = (self.report or {}).get('telemetry') or {}
        self._btn_tel.setEnabled(tel.get('status') == 'not_analyzed')
        self._btn_relate.setEnabled(self.analysis is not None)
        self._btn_prepare.setEnabled(self.analysis is not None)

    def analyze_telemetry(self):
        """The recording of THIS race, analysed by the existing Diagnosis (the report follows when it finishes)."""
        if len(self.matches) == 1 and hasattr(self._coach, 'analyze_paths'):
            self._coach.analyze_paths([self.matches[0]])
            return True
        return False

    def prepare(self):
        """The remarks go to Guided session only for the same driver, REAL mode and a Base of this car and circuit."""
        if self.report is None:
            return False
        memory = self.report['identity']['memory']
        if memory != 'linked':
            self._status.setText(text('ctx.prepare_blocked', why=text(f'ctx.mem.{memory}')))
            return False
        if not self._words.toPlainText().strip() and not self.report['hypotheses']:
            self._status.setText(text('ctx.no_words'))   # ENGINEER-V2: the race's hypotheses alone may go too
            return False
        self.prepare_requested.emit(self._words.toPlainText().strip())
        self._status.setText(text('ctx.prepared'))
        return True
