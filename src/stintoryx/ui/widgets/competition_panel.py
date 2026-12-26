"""COMPETITION-CENTER-01: the competition bar above the race pages. One event carried through Preparar (Setup,
Estrategia, Ingeniero), Competir (Telemetría > En directo) and Analizar (Historial > Análisis de carrera, Ingeniero >
Carrera). It reuses those views as they are; it only keeps the event (stintoryx.strategy.competition) and says what applies."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from stintoryx.strategy import competition as comp
from stintoryx.ui.widgets.competition_plan_texts import text as plan_text
from stintoryx.ui.widgets.competition_texts import text
from stintoryx.ui.widgets.race_history_panel import text_label

_COLOR = {'done': '#22c55e', 'current': '#38bdf8', 'todo': '#7d8590', 'blocked': '#f59e0b'}


def planned(inputs):
    """Estrategia's own calculation (build_view) of the event's inputs; (plan dict, None) or (None, error code)."""
    from stintoryx.ui.widgets.race_strategy_presenter import FormInputError, build_view
    try:
        view = build_view(inputs)
    except FormInputError as exc:
        return None, exc.code
    stints = view.options[0][1] if view.options else ()
    nrg = inputs.get('nrg_pct_per_lap') if inputs.get('nrg_status') == 'confirmed' else None
    try:
        nrg = float(str(nrg).replace(',', '.')) if nrg not in (None, '') else None
    except ValueError:
        nrg = None
    return {'laps': view.total_budgeted_laps - view.margin_laps, 'stops': stints[-1].number - 1 if stints else 0,
            'lap_s': view.average_lap_s, 'nrg_per_lap': nrg, 'max_stint': view.max_stint_laps}, None


def snapshot(inputs):
    """COMPETITION-CENTER-02: every value the analysis will read, as Estrategia calculates it NOW from `inputs`
    (plain numbers, equivalent laps as the engine counts them); (outputs, None) or (None, error code)."""
    from stintoryx.ui.widgets.race_strategy_presenter import FormInputError, build_view
    try:
        view = build_view(inputs)
    except FormInputError as exc:
        return None, exc.code
    plan, _err = planned(inputs)
    first = view.options[0] if view.options else ('', ())

    def i(key):
        try:
            return int(str(inputs.get(key) or '0').strip() or 0)
        except ValueError:
            return 0
    return {'laps': plan['laps'], 'stops': plan['stops'], 'max_stint': plan['max_stint'], 'lap_s': plan['lap_s'],
            'nrg_per_lap': plan['nrg_per_lap'], 'fuel_l_per_lap': view.fuel_l_per_lap,
            'total_fuel_l': round(view.total_fuel_needed_l, 2), 'formation_laps': i('formation_laps'),
            'safety_laps': i('safety_laps'), 'distribution': first[0], 'stints': [r.laps for r in first[1]],
            'pit_windows': [list(w) for w in view.pit_windows], 'tyre_limit_laps': view.tyre_limit_laps,
            'scenarios': [{'name': s.name, 'stops': s.pit_stops, 'max_stint': s.max_stint_laps} for s in view.scenarios],
            'alternatives': [{'name': n, 'stints': [r.laps for r in rows], 'stops': max(0, len(rows) - 1)}
                             for n, rows in view.options]}, None


from stintoryx.ui.widgets.strategy_v3_texts import alt_name, text as v3_text  # noqa: E402  STRATEGY-V3


def _num(v, fmt='{}'):
    return '—' if v is None else fmt.format(v)


class CompetitionBar(QWidget):
    phase_requested = Signal(str)            # prepare | compete | analyse

    def __init__(self, context, strategy, live, analysis_panel, path=comp.EVENTS_PATH, parent=None):
        """`context()` -> (driver, demo, Base setup); `strategy`: RaceStrategyPanel; `live()` -> {'source', 'state',
        'car', 'track'} of En directo; `analysis_panel`: RaceAnalysisPanel (its `analysed` signal and `open_race`)."""
        super().__init__(parent)
        self._context, self._strategy, self._live, self._analysis = context, strategy, live, analysis_panel
        self.path = path
        self.current, self.review_lines, self._seen = None, None, None
        # STRATEGY-V3: a V3 plan is evaluated against the race's CHAIN, read in the isolated reader
        from stintoryx.ui.widgets.strategy_v3_panel import _reader as v3_reader
        self._v3_reader, self._v3_cache, self._v3_key = v3_reader(self), {}, None
        self._v3_reader.finished.connect(self._on_v3_review)
        self._v3_reader.failed.connect(self._on_v3_failed)
        self._v3_error = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        title = QLabel(text('heading'))
        title.setObjectName('RaceCoachTitle')
        row.addWidget(title)
        self._events = QComboBox()
        self._events.setAccessibleName(text('event'))
        self._events.setMinimumContentsLength(28)
        self._events.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._events.activated.connect(lambda _i: self.open_event(self._events.currentData()))
        row.addWidget(self._events)
        self._btn_new = QPushButton(text('new'))
        self._btn_new.clicked.connect(self.new_event)
        self._btn_save = QPushButton(text('save'))
        self._btn_save.clicked.connect(self.save_strategy)
        row.addWidget(self._btn_new)
        row.addWidget(self._btn_save)
        self._phases = {}
        for n, phase in enumerate(comp.PHASES, 1):
            button = QPushButton()
            button.setObjectName('RaceNavButton')
            button.setAccessibleName(text(f'phase.{phase}'))
            button.clicked.connect(lambda _on=False, p=phase: self.phase_requested.emit(p))
            self._phases[phase] = (n, button)
            row.addWidget(button)
        row.addStretch(1)
        root.addLayout(row)
        self._id = text_label('')
        root.addWidget(self._id)
        self._summary = text_label('')               # one line; the whole detail only on demand (1440p height)
        self._detail = text_label('')
        self._detail.setVisible(False)
        root.addWidget(self._summary)
        root.addWidget(self._detail)
        # COMPETITION-CENTER-02: freeze the plan with its declared conditions; learn; conclude (inside «Detalle»)
        self._extra = QWidget()
        self._extra.setVisible(False)
        ex = QVBoxLayout(self._extra)
        ex.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self._weather, self._rain = QComboBox(), QComboBox()
        for box, key, prefix in ((self._weather, 'weather', 'w'), (self._rain, 'rain', 'r')):
            for v in comp.CONDITIONS[key]:
                box.addItem(plan_text(f'{prefix}.{v}'), v)
            box.setCurrentIndex(box.findData('unknown'))
            box.setAccessibleName(plan_text(f'cond.{key}'))
        self._track_c, self._compound = QLineEdit(), QLineEdit()
        self._track_c.setMaxLength(5)
        self._compound.setMaxLength(30)
        self._btn_freeze = QPushButton(plan_text('freeze'))
        self._btn_freeze.setObjectName('AccentButton')
        self._btn_freeze.clicked.connect(self.freeze_plan)
        for wdg in (QLabel(plan_text('cond.weather')), self._weather, QLabel(plan_text('cond.rain')), self._rain,
                    QLabel(plan_text('cond.track_c')), self._track_c, QLabel(plan_text('cond.compound')), self._compound):
            row.addWidget(wdg)
        row.addStretch(1)
        ex.addLayout(row)
        row = QHBoxLayout()
        self._btn_learn = QPushButton(plan_text('learn'))
        self._btn_learn.clicked.connect(self.learn)
        self._conclusion = QLineEdit()
        self._conclusion.setMaxLength(500)
        self._conclusion.setPlaceholderText(plan_text('conclusion_hint'))
        self._btn_conclude = QPushButton(plan_text('conclude'))
        self._btn_conclude.clicked.connect(self.conclude)
        row.addWidget(self._btn_freeze)          # a second row: the bar never widens the race pages
        row.addWidget(self._btn_learn)
        row.addWidget(self._conclusion, 1)
        row.addWidget(self._btn_conclude)
        ex.addLayout(row)
        root.addWidget(self._extra)
        self.learning, self.learning_lines, self._learn_gen = None, [], 0
        from stintoryx.ui.widgets.race_analysis_panel import AnalysisReader
        self._learn_reader = AnalysisReader(self)
        self._learn_reader.finished.connect(self._learned)
        self._learn_reader.failed.connect(lambda rid, why: rid == getattr(self, '_learn_rid', None)
                                          and self._status.setText(plan_text('learn_none')))
        row = QHBoxLayout()
        self._btn_detail = QPushButton(text('detail'))
        self._btn_detail.setCheckable(True)
        self._btn_detail.toggled.connect(self._show_detail)
        row.addWidget(self._btn_detail)
        self._btn_use = QPushButton(text('use_evidence'))
        self._btn_use.clicked.connect(self.use_evidence)
        self._btn_link = QPushButton(text('link'))
        self._btn_link.clicked.connect(self.link_race)
        self._btn_next = QPushButton(text('next'))
        self._btn_next.clicked.connect(self.prepare_next)
        self._btn_engineer = QPushButton(text('engineer'))
        self._btn_engineer.clicked.connect(lambda: self._analysis.ask_engineer())
        for b in (self._btn_use, self._btn_link, self._btn_next, self._btn_engineer):
            row.addWidget(b)
        self._status = text_label('')
        row.addWidget(self._status, 1)
        root.addLayout(row)
        if hasattr(analysis_panel, 'analysed'):
            analysis_panel.analysed.connect(lambda _a: self.refresh())
        self._timer = QTimer(self)                # En directo has no state signal: follow it while it runs
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._follow_live)
        self._timer.start()
        self.reload()

    # -- events ---------------------------------------------------------------------------------------------------
    def _mine(self):
        data, error = comp.load(self.path)
        driver, demo, _base = self._context()
        return comp.events_for(data, driver, demo), error

    def reload(self):
        """Driver or mode changed (or a restart): their events only; the last one opens again."""
        events, error = self._mine()
        current = self.current['id'] if self.current and any(e['id'] == self.current['id'] for e in events) else None
        self._events.blockSignals(True)
        self._events.clear()
        self._events.addItem(text('no_event'), None)
        for e in events:
            self._events.addItem(f"{e['created'][:10]} · {e['name'] or e['track']} · {e['car']}", e['id'])
        self._events.blockSignals(False)
        if error:
            self._status.setText(text('save_failed', why=text(f'why_err.{error}')))
        if self.current is not None and current is None:      # it belongs to another driver or mode now
            self.current, self.review_lines = None, None
        target = current or (events[0]['id'] if events and self.current is None and self._seen != self._who() else None)
        self._seen = self._who()
        if target:
            self.open_event(target, apply=current is None)
        else:
            self.refresh()

    def _who(self):
        driver, demo, _base = self._context()
        return (driver or '').strip().casefold(), bool(demo)

    def open_event(self, event_id, apply=True):
        """Continue an event: its strategy inputs go back into Estrategia; a linked race is opened again."""
        events, _error = self._mine()
        self.current = next((e for e in events if e['id'] == event_id), None)
        self.review_lines = None
        self.learning, self.learning_lines = None, []
        self._learn_reader.cancel(silent=True)
        self._learn_rid = None
        self._events.setCurrentIndex(max(0, self._events.findData(event_id)))
        if self.current is not None and apply:
            self._strategy._apply_inputs(self.current['inputs'])
        if self.current is not None and self.current.get('race') and hasattr(self._analysis, 'open_race'):
            race = self.current['race']
            if not comp.same_race(race, self._analysis.analysis):        # by session and LMU UTC start, not file name
                self._status.setText(text('rv.pending'))
                self._analysis.open_race(race['path'], race.get('session'))
        self.refresh()

    def _save(self, action):
        try:
            return action()
        except (OSError, ValueError) as exc:
            code = str(exc) if str(exc) in ('unreadable', 'foreign', 'incomplete', 'unknown') else 'unreadable'
            self._status.setText(text('save_failed', why=text(f'why_err.{code}')))
            return None

    def new_event(self):
        driver, demo, base = self._context()
        event = self._save(lambda: comp.create(driver, demo, base, self._strategy._raw_inputs(), path=self.path))
        if event:
            self.current = event
            self.reload()
            self._status.setText(text('created'))
        return event

    def _fit(self):
        driver, demo, base = self._context()
        return comp.fits(self.current, base, driver, demo) if self.current else 'no_event'

    def save_strategy(self):
        if self._fit() != 'ok':
            return None
        event = self._save(lambda: comp.update(self.current['id'], self.path, inputs=self._strategy._raw_inputs()))
        if event:
            self.current = event
            self._status.setText(text('saved'))
            self.refresh()
        return event

    # -- the analysed race ------------------------------------------------------------------------------------------
    def _analysed(self):
        a = getattr(self._analysis, 'analysis', None)
        return a if isinstance(a, dict) and self.current else None

    def _race_fit(self, a):
        return comp.race_fits(self.current, a['race']) if a else None

    def use_evidence(self):
        a = self._analysed()
        if not a or self._race_fit(a) != 'ok' or self._fit() != 'ok':
            return False
        ev = comp.evidence(a)
        if not ev['usable']:
            return False
        new = comp.evidence_inputs(self._strategy._raw_inputs(), ev)
        self._strategy._apply_inputs(new)
        # COMPETITION-CENTER-02: the import is kept (race, session, LMU UTC start, the exact values it set)
        ev['start_utc'] = a['race'].get('start_utc')
        self._save(lambda: comp.keep_evidence(self.current['id'], ev, comp.applied_by(ev, new), self.path))
        self._reload_current()
        self._status.setText(text('used', file=ev['file']))
        self.refresh()
        return True

    def _reload_current(self):
        events, _error = self._mine()
        self.current = next((e for e in events if e['id'] == (self.current or {}).get('id')), self.current)

    def link_race(self):
        a = self._analysed()
        if not a or self._race_fit(a) != 'ok' or self._fit() != 'ok':
            return None
        race = comp.race_ref(a)        # COMPETITION-CENTER-02: session, LMU UTC start, car, class, course, finish
        race['session'] = race['session'] or ''
        event = self._save(lambda: comp.update(self.current['id'], self.path, race=race))
        if event:
            self.current = event
            self._status.setText(text('linked', file=race['file']))
            self.refresh()
        return event

    def prepare_next(self):
        """A new event from this one's strategy plus what its linked race measured (never its setup)."""
        a = self._analysed()
        if not self.current or not self.current.get('race') or not comp.same_race(self.current['race'], a):
            return None
        driver, demo, base = self._context()
        if self._fit() != 'ok':
            return None
        ev = comp.evidence(a)
        event = self._save(lambda: comp.create(driver, demo, base, comp.evidence_inputs(self.current['inputs'], ev),
                                               path=self.path))
        if event:
            ev['start_utc'] = a['race'].get('start_utc')     # what was imported into the new event is kept as evidence
            new = comp.evidence_inputs(self.current['inputs'], ev)
            self._save(lambda: comp.keep_evidence(event['id'], ev, comp.applied_by(ev, new), self.path))
            self.current = None
            self.reload()
            self.open_event(event['id'])
            self._status.setText(text('next_created', file=ev['file']))
        return event

    # -- COMPETITION-CENTER-02 ----------------------------------------------------------------------------------------
    def freeze_plan(self):
        """Freeze what Estrategia calculates now for this event, with the declared conditions."""
        if self._fit() != 'ok':
            return None
        inputs = self._strategy._raw_inputs()
        outputs, error = snapshot(inputs)
        if outputs is None:
            self._status.setText(plan_text('freeze_failed', why=plan_text('err.outputs')))
            return None
        cond = {'weather': self._weather.currentData(), 'rain': self._rain.currentData(), 'track_c': self._track_c.text(),
                'compound': self._compound.text()}
        try:
            plan = comp.freeze(self.current['id'], outputs, inputs, cond, path=self.path)
        except (OSError, ValueError) as exc:
            why = str(exc)
            self._status.setText(plan_text('freeze_failed', why=plan_text(f'err.{why}') if f'err.{why}' in
                                           ('err.outputs', 'err.unknown', 'err.unreadable', 'err.foreign') else why))
            return None
        self._reload_current()
        self._status.setText(plan_text('frozen', at=plan['frozen_at'][:19].replace('T', ' '),
                                       support=plan_text(f"support.{plan['support']}")))
        self.refresh()
        return plan

    def learn(self):
        """Every LMU race of this event's car and circuit, analysed in the isolated process (summaries only)."""
        self._learn_reader.cancel(silent=True)    # a new attempt (even an empty one) ends the previous request
        self._learn_rid, self.learning = None, None
        if self.current is None:
            return False
        races, seen = [], set()
        for r in getattr(self._analysis, 'races', None) or ():
            key = (r.get('time'), r.get('session'), r.get('track'), r.get('car'))   # a copy of a result is one race
            if r.get('source') == 'lmu' and r.get('session') and key not in seen and comp.race_fits(
                    dict(self.current, demo=False), dict(r, car=r.get('car_type') or r['car'])) == 'ok':
                seen.add(key)
                races.append(r)
        if not races:
            self._status.setText(plan_text('learn_none'))
            self.refresh()
            return False
        omitted = max(0, len(races) - 60)          # the reader's limit, after deduplication: said, never silent
        self._learn_event = self.current['id']
        self._status.setText(plan_text('learn.reading', n=min(len(races), 60))
                             + (' ' + plan_text('learn.omitted', n=omitted) if omitted else ''))
        self._learn_rid = self._learn_reader.start({'mode': 'patterns', 'races': [
            {'path': r['path'], 'session': r['session']} for r in races[:60]]})
        return True

    def _learned(self, _rid, items):
        item = next((i for i in items if i.get('type') == 'patterns'), None)
        if item is None or self.current is None or _rid != getattr(self, '_learn_rid', None) \
                or getattr(self, '_learn_event', None) != self.current['id']:
            return None                           # an older request, or another event now
        self._status.setText('')
        self.learning = self.learning_from(item)
        self.refresh()
        return self.learning

    def learning_from(self, item):
        """Patterns of the races of this identity; deviations of this driver's events (same mode) whose linked race has
        a PRIOR frozen plan, one per distinct race; recommendations from both."""
        e = self.current
        course = (e.get('race') or {}).get('course')
        summaries = [s for s in item['summaries'] if comp.same_identity(e, s, course)]
        pats = comp.patterns(summaries)
        events, _error = self._mine()
        from stintoryx.sessions.race_link import chains
        sigs = {k: {tuple(x) for x in s.get('signature') or ()} for k, s in enumerate(item['summaries'])}
        chain_of, first_of, final_of = {}, {}, {}
        for n, group in enumerate(chains(sigs)):
            starts = [item['summaries'][k].get('start_utc') for k in group]
            first_of[n] = min(starts) if all(starts) else None
            last = max(starts) if all(starts) else None
            # the final is the LATEST result (race_multi.final_of's rule): undecided without every start or on a tie
            final_of[n] = item['summaries'][group[starts.index(last)]] if last is not None and starts.count(last) == 1 \
                else None
            for k in group:
                s = item['summaries'][k]
                chain_of[(s.get('start_utc'), s.get('session'))] = n
        reviews, seen = [], set()
        for ev in events:
            ref = ev.get('race')
            if not ref or comp.fits(ev, self._context()[2], *self._context()[:2]) not in ('ok',) \
                    or not comp.same_identity(e, ref, course):
                continue
            key = chain_of.get((ref.get('start_utc'), ref.get('session')), (ref.get('start_utc'), ref.get('session')))
            chained = isinstance(key, int)
            if chained and final_of[key] is None:
                continue                                         # no certifiable final: no observation
            # the plan frozen before the race's FIRST sitting, against the race's FINAL result
            slim = next((x for x in item.get('races') or () if comp.same_race(final_of[key] if chained else ref, x)), None)
            if slim is None:
                continue
            kind, plan = comp.plan_for_race(ev, (first_of[key] if chained else None) or ref.get('start_utc'))
            if kind == 'prior' and key not in seen:          # two sittings of one race are one observation
                seen.add(key)
                reviews.append((key, comp.review_plan(plan, slim)))
        devs = comp.deviations(reviews)
        return {'patterns': pats, 'deviations': devs, 'events': len(reviews),
                'recommendations': comp.recommendations(devs, pats, e['inputs'])}

    def conclude(self):
        if self.current is None:
            return None
        try:
            rec = comp.add_conclusion(self.current['id'], self._conclusion.text(), self.learning_lines, self.path)
        except (OSError, ValueError) as exc:
            why = str(exc)
            self._status.setText(plan_text('conclude_failed', why=plan_text(f'err.{why}') if why in (
                'empty', 'unknown', 'unreadable', 'foreign') else why))
            return None
        self._conclusion.clear()
        self._reload_current()
        self._status.setText(plan_text('concluded'))
        self.refresh()
        return rec

    # -- state ------------------------------------------------------------------------------------------------------
    def _show_detail(self, on):
        self._detail.setVisible(on)
        self._extra.setVisible(on)
        self._summary.setVisible(not on)

    def _follow_live(self):
        if (self._live() or {}).get('source'):
            self.refresh()

    def refresh(self):
        driver, demo, base = self._context()
        if self._who() != self._seen:
            self.reload()
            return
        e = self.current
        live_state = comp.live_fits(e, self._live()) if e else 'off'
        a = self._analysed()
        linked = bool(e and e.get('race') and comp.same_race(e['race'], a))
        rows = comp.phases(e, live_state, linked)
        for r in rows:
            n, button = self._phases[r['phase']]
            button.setText(f"{n} · {text('phase.' + r['phase'])} · {text('status.' + r['status'])}")
            button.setStyleSheet(f"color:{_COLOR[r['status']]};" + ('font-weight:bold;' if r['status'] == 'current' else ''))
            button.setToolTip(text(f"why.{r['why']}") if r['why'] else '')
        fit = self._fit()
        if e is None:
            self._id.setText(text('why.no_event'))
        else:
            self._id.setText(text('id', name=(e['name'] + ' · ') if e['name'] else '', driver=e['driver'], car=e['car'],
                                  track=e['track'] or '—', mode=text('mode.demo' if e['demo'] else 'mode.real'),
                                  base=(e.get('base') or {}).get('name') or '—', date=e['created'][:10])
                             + ('' if fit == 'ok' else ' — ' + text(f'fit.{fit}')))
        lines = []
        if e is not None:
            plan, error = planned(e['inputs'])
            if plan is None:
                from stintoryx.ui.widgets.race_strategy_panel import RaceStrategyPanel
                lines.append(text('plan_invalid', why=RaceStrategyPanel._t(error)))
            else:
                lines.append(plan_text('now_plan', text=text(
                    'plan', laps=plan['laps'], stops=plan['stops'], stint=plan['max_stint'],
                    lap=text('plan_lap', lap=f"{plan['lap_s']:.3f}") if plan['lap_s'] else '',
                    nrg=text('plan_nrg', nrg=plan['nrg_per_lap']) if plan['nrg_per_lap'] else '')))
            lines += self._plan_lines(e)
            why = next((r['why'] for r in rows if r['phase'] == 'compete'), None)
            if why:
                lines.append(f"{text('phase.compete')}: {text('why.' + why)}.")
            from stintoryx import live as live_gate
            if live_gate.LIVE_BLOCKED:
                lines.append(text('live.blocked'))
            race_fit = self._race_fit(a)
            n_strategy = len(lines)
            if a is None:
                lines.append(text('ev.none'))
            else:
                ev = comp.evidence(a)
                lines.append(text('ev.head', file=ev['file'], session=ev['session'] or '—'))
                if race_fit == 'ok':
                    lines.append(text('ev.values', lap=_num(ev['lap_s'], '{:.3f}'), ve=_num(ev['ve_per_lap']),
                                      fuel=_num(ev['fuel_per_lap_pct'])))
                else:
                    lines.append(text(f'ev.fit.{race_fit}'))
            if linked:
                lines += self._review_lines(e, a)
            lines += self._learning_lines()
        self._detail.setText('\n'.join(lines))
        # ENGINEER-AI-01: the same labelled lines, for the Engineer's conversation (nothing else is derived)
        self.chat_lines = {'strategy': lines[:n_strategy], 'results': lines[n_strategy:]} if e is not None else {}
        if e is not None and linked and getattr(self, '_review_data', None):   # ENGINEER-AI-04, row by row
            data = self._review_data
            self.chat_lines['results'] = [{'text': l, 'data': [data[l]]} if l in data else l
                                          for l in self.chat_lines['results']]
        compete = [l for l in lines if l.startswith(text('phase.compete') + ':')]
        short = text('rv.short', n=len(self.review_lines)) if linked and self.review_lines else None
        self._summary.setText(' · '.join(x for x in (lines[:1] + compete + [short]) if x))
        self._summary.setVisible(not self._btn_detail.isChecked())
        ok = fit == 'ok'
        race_ok = bool(a) and self._race_fit(a) == 'ok'
        self._btn_new.setEnabled(base is not None and bool((driver or '').strip()))
        self._btn_save.setEnabled(ok)
        self._btn_use.setEnabled(ok and race_ok and comp.evidence(a)['usable'])
        self._btn_link.setEnabled(ok and race_ok and not linked)
        self._btn_next.setEnabled(ok and linked)
        self._btn_engineer.setEnabled(bool(a))
        self._btn_freeze.setEnabled(ok)
        self._btn_learn.setEnabled(e is not None and not e['demo'])
        self._btn_conclude.setEnabled(e is not None)
        return rows

    # -- COMPETITION-CENTER-02 lines ------------------------------------------------------------------------------------
    def _plan_lines(self, e):
        plans = e.get('plans') or []
        if not plans:
            return [plan_text('plans_none')]
        p = plans[-1]
        o = p['outputs']
        if p.get('strategy'):
            return self._v3_plan_lines(p, len(plans))
        out = [plan_text('plans', n=len(plans), at=p['frozen_at'][:19].replace('T', ' '),
                         support=plan_text(f"support.{p['support']}"), laps=o['laps'], stops=o['stops'],
                         stint=o['max_stint'], lap=f" · {o['lap_s']:.3f} s" if o.get('lap_s') else '')]
        items = []
        for key, v in p['provenance'].items():
            name = plan_text(f'key.{key}')
            if v['kind'] == 'measured':
                items.append(plan_text('prov.measured', name=name, file=v['source']['file']))
            elif v['kind'] == 'declared':
                items.append(plan_text('prov.declared', name=name, as_=v.get('declared_as')))
            else:
                items.append(plan_text(f"prov.{v['kind']}", name=name))
        out.append(plan_text('prov', items='; '.join(items)))
        u = p['uncertainty']
        codes = [plan_text('unc.stops_range', lo=u['stops_range'][0], hi=u['stops_range'][1]) if c == 'stops_range'
                 else plan_text(f'unc.{c}') for c in u['codes']]
        out.append(plan_text('unc', items='; '.join(codes)) if codes else plan_text('unc.none'))
        out.append(plan_text('alt', items='; '.join(plan_text(
            'alt.item', name=plan_text(f"dist.{x['name']}") if x['name'] in ('long_first', 'balanced') else x['name'],
            stints='/'.join(str(n) for n in x['stints']), stops=x['stops']) for x in o.get('alternatives') or ())))
        if o.get('scenarios'):
            out.append(plan_text('scen', items='; '.join(plan_text(
                'scen.item', name=plan_text(f"scen.{s['name']}") if s['name'] in ('optimistic', 'baseline', 'conservative')
                else s['name'],
                stops=_num(s['stops']), stint=_num(s['max_stint'])) for s in o['scenarios'])))
        c = p['conditions']
        out.append(plan_text('cond', weather=plan_text(f"w.{c['weather']}"), rain=plan_text(f"r.{c['rain']}"),
                             track=_num(c['track_c'], '{} °C'), compound=c['compound'] or '—'))
        return out

    def _review_lines(self, e, a):
        """The race against the plan frozen BEFORE it started (LMU UTC start), never against a later calculation."""
        ref = e['race']
        self._review_data = {}                    # line text -> the structured evidence of the row that wrote it
        start = ref.get('start_utc') or a['race'].get('start_utc')
        chain = None
        if self._siblings(a):                     # other results of this car and circuit: maybe a resumed race
            chain = self._v3_result(e, None, a)   # its FIRST sitting and FINAL result, from the isolated reader
            if chain is None:
                self.review_lines = []
                return [text('rv.head', file=ref['file']), v3_text('rv3.chain_reading')]
            if chain.get('eligibility') != 'ok':
                self.review_lines = []
                return [text('rv.head', file=ref['file']), v3_text(f"rv3.elig.{chain.get('eligibility')}")]
            start = chain.get('first_start_utc') or start
        kind, plan = comp.plan_for_race(e, start)    # frozen before the race's first sitting, never during a pause
        if kind != 'prior':
            self.review_lines = []
            return [plan_text(f'rv2.{kind}')]
        from stintoryx.engineering import engineer_evidence
        v3 = None
        if chain is not None and not plan.get('strategy'):
            a = chain['slim']                      # the chain's FINAL classification, never an earlier sitting
        if plan.get('strategy'):
            v3 = self._v3_result(e, plan, a)
            if v3 is None:
                self.review_lines = []
                return [text('rv.head', file=ref['file']), v3_text('rv3.reading')]
            if v3.get('eligibility') == 'before' and v3.get('slim') and v3.get('first_start_utc'):
                kind2, plan2 = comp.plan_for_race(e, v3['first_start_utc'])
                if kind2 == 'prior' and not plan2.get('strategy'):
                    plan, v3, a = plan2, None, v3['slim']    # the plan that WAS prior to the race's first sitting
                else:
                    self.review_lines = []
                    return [text('rv.head', file=ref['file']), v3_text('rv3.elig.before')]
            elif v3.get('eligibility') != 'ok':
                self.review_lines = []
                return [text('rv.head', file=ref['file']), v3_text(f"rv3.elig.{v3.get('eligibility')}")]
            else:
                a = v3['slim']                     # the chain's FINAL classification, never an earlier sitting
        result = comp.review_plan(plan, a)
        self.review_lines = [r for r in result['rows'] if r['key'] in ('laps', 'stops', 'lap_s', 'nrg_per_lap', 'max_stint')
                             and r['kind'] in ('measured', 'calculated')]
        start = a['race'].get('start_utc')
        from datetime import datetime, timezone
        lines = [text('rv.head', file=ref['file']),
                 plan_text('rv2.prior', at=plan['frozen_at'][:19].replace('T', ' '),
                           start=datetime.fromtimestamp(start, timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))]
        if not result['finished']:
            lines.append(plan_text('rv2.dnf', finish=(a.get('summary') or {}).get('finish') or '—'))
        if result['circular']:
            lines.append(plan_text('rv2.circular', items=', '.join(plan_text(f'key.{k}') for k in result['circular'])))
        for r in result['rows']:
            k = r['key']
            if k in ('laps', 'stops', 'lap_s', 'nrg_per_lap', 'max_stint'):
                if r['kind'] == 'truncated':
                    lines.append(plan_text('rv2.truncated_total', what=text(f'rv.{k}')))
                else:
                    line = text('rv.na' if r['delta'] is None else 'rv.line', label=text(f"label.{r['kind']}"),
                                what=text(f'rv.{k}'), planned=_num(r['planned']), actual=_num(r['actual']),
                                delta=_num(r['delta'], '{:+}'))
                    lines.append(line)
                    ev = engineer_evidence.from_review(r) if r['delta'] is not None else None
                    if ev:
                        self._review_data[line] = ev
            elif k == 'pit_window':
                if r['kind'] == 'extra':
                    lines.append(plan_text('rv2.stop_extra', label=text('label.measured'), n=r['n'], lap=r['actual']))
                elif r['kind'] in ('missing', 'truncated'):
                    lines.append(plan_text('rv2.stop_' + r['kind'], n=r['n'], lo=r['planned'][0], hi=r['planned'][1]))
                else:
                    lines.append(plan_text('rv2.stop', label=text('label.calculated'), n=r['n'], lo=r['planned'][0],
                                           hi=r['planned'][1], lap=r['actual'],
                                           where=plan_text('rv2.stop.inside' if r['inside'] else 'rv2.stop.outside')))
            elif k == 'stint':
                if r['kind'] == 'truncated':
                    lines.append(plan_text('rv2.stint_truncated', n=r['n'], a=r['actual']))
                elif r['kind'] == 'calculated':
                    lines.append(plan_text('rv2.stint', label=text('label.calculated'), n=r['n'], p=r['planned'],
                                           a=r['actual'], d=_num(r['delta'], '{:+}')))
            elif k == 'tyres':
                lines.append(plan_text('rv2.tyres', stints='/'.join(str(x) for x in r['actual']) or '—',
                                       limit=_num(r['planned'])))
            elif k == 'fuel':
                lines.append(plan_text('rv2.fuel', p=_num(r['planned']), a=_num(r['actual'])))
        if v3 is not None:
            lines += self._v3_review_lines(v3['review'])
        found = [Path(x).name for x in getattr(self._analysis, '_matches', None) or ()]
        if found:
            lines.append(plan_text('recordings', items=', '.join(found)))
        lines.append(text('rv.no_cause'))
        return lines

    # -- STRATEGY-V3 ---------------------------------------------------------------------------------------------------
    def _v3_plan_lines(self, p, n):
        s, o = p['strategy'], p['outputs']
        prm, alt = s['params'], s['chosen_alt']
        out = [plan_text('plans', n=n, at=p['frozen_at'][:19].replace('T', ' '),
                         support=v3_text(f"support.{p['support']}"), laps=o['laps'], stops=o['stops'],
                         stint=o['max_stint'], lap=f" · {o['lap_s']:.3f} s" if o.get('lap_s') else ''),
               v3_text('plan.v3', n=len(prm.get('races') or ()), name=alt_name(alt),
                       cls=v3_text(f"class.{alt['feasible']}"), pace=_num(prm['pace_s']['base']),
                       lo=_num(prm['pace_s'].get('low')), hi=_num(prm['pace_s'].get('high')),
                       ve=_num(prm['ve_pct']['base']), fuel=_num(prm['fuel_pct']['base']),
                       loss=_num(prm['stop_loss_s']['base']))]
        from stintoryx.ui.widgets.strategy_v3_panel import StrategyV3Panel
        view = StrategyV3Panel.__new__(StrategyV3Panel)          # its line builder only (no widgets)
        view.prep = {'reasons': s['reasons'], 'alternatives': s['alternatives'], 'best': s['best'],
                     'ranked': s['ranked'], 'target': s['target'], 'sensitivity': s['sensitivity']}
        out.append(v3_text('plan.v3.reasons', items=' '.join(StrategyV3Panel.lines(view))))
        u = p['uncertainty']
        codes = [plan_text('unc.stops_range', lo=u['stops_range'][0], hi=u['stops_range'][1]) if c == 'stops_range'
                 else plan_text(f'unc.{c}') for c in u['codes']]
        out.append(plan_text('unc', items='; '.join(codes)) if codes else plan_text('unc.none'))
        c = p['conditions']
        out.append(plan_text('cond', weather=plan_text(f"w.{c['weather']}"), rain=plan_text(f"r.{c['rain']}"),
                             track=_num(c['track_c'], '{} °C'), compound=c['compound'] or '—'))
        return out

    def _identity_races(self, a):
        """(car, track) of the linked race's catalogue entry and every LMU race of that car and circuit."""
        cat = [r for r in getattr(self._analysis, 'races', None) or () if r.get('source') == 'lmu' and r.get('session')]
        mine = next((r for r in cat if r.get('path') == a['race'].get('path') or r.get('file') == a['race'].get('file')),
                    None)
        if mine is None:
            return None, []
        ident = (mine.get('car_type') or mine.get('car'), mine.get('track'))
        return ident, [r for r in cat if (r.get('car_type') or r.get('car'), r.get('track')) == ident]

    def _siblings(self, a):
        _ident, races = self._identity_races(a)
        return any(r.get('file') != a['race'].get('file') for r in races)

    def _v3_result(self, e, plan, a):
        """The reader's chain-aware evaluation of this V3 plan against the linked race (cached per event, plan and
        race); with plan None, only the race's chain (first sitting, final result). None while it is being read."""
        if plan is None:
            ident, races = self._identity_races(a)
            ident = tuple(ident or (None, None)) + (None,)
        else:
            ident = plan['strategy']['params'].get('identity') or (None, None, None)
            races = [r for r in getattr(self._analysis, 'races', None) or () if r.get('source') == 'lmu'
                     and r.get('session') and (r.get('car_type') or r.get('car')) == ident[0] and r.get('track') == ident[1]]
        catalogue = tuple(sorted((r['path'], r.get('time') or '') for r in races))
        key = (e['id'], plan['id'] if plan else None, a['race'].get('file'), a['race'].get('session'), catalogue)
        if key in self._v3_cache:
            return self._v3_cache[key]
        if self._v3_error == key:                  # shown once; the next refresh reads again
            self._v3_error = None
            return {'type': 'review', 'eligibility': 'unreadable'}
        if self._v3_key != key:
            me = a['race'].get('path') or next((r['path'] for r in races if r.get('file') == a['race'].get('file')), '')
            self._v3_key = key
            self._v3_rid = self._v3_reader.start({
                'mode': 'review', 'races': [{'path': r['path'], 'session': r['session']} for r in races], 'me': me,
                'strategy': plan['strategy'] if plan else None,
                'frozen_ts': comp._ts(plan['frozen_at']) if plan else None, 'course': ident[2]},
                item_count=max(1, len(races)))
        return None

    def _on_v3_failed(self, rid, _why):
        if rid != getattr(self, '_v3_rid', None):
            return None
        self._v3_error, self._v3_key = self._v3_key, None
        self.refresh()
        return None

    def _on_v3_review(self, rid, items):
        item = next((i for i in items if i.get('type') == 'review'), None)
        if item is None or rid != getattr(self, '_v3_rid', None) or self._v3_key is None:
            return None                            # an older request
        self._v3_cache[self._v3_key] = item
        self._v3_key = None
        self.refresh()
        return item

    def _v3_review_lines(self, rv):
        out = []
        for r in rv['rows']:
            what = v3_text(f"param.{r['key']}") if r['key'] != 'stops' else None
            if r['key'] == 'stops':
                out.append(v3_text('rv3.stops', p=r['planned'], a=r['actual']))
            elif r['kind'] == 'na' or r.get('low') is None:
                out.append(v3_text('rv3.na', what=what))
            else:
                out.append(v3_text('rv3.row', label=v3_text(f"kind.{r['kind']}"), what=what, p=_num(r['planned']),
                                   lo=_num(r['low']), hi=_num(r['high']), a=_num(r['actual']),
                                   where=v3_text(f"rv3.where.{r['where']}")))
        h = rv.get('hindsight')
        if h and h.get('best'):
            if h['chosen_rank']:
                rank = v3_text('rv3.rank', n=h['chosen_rank'])
            elif h.get('chosen_feasible') in ('robust', 'tight'):
                rank = v3_text('rv3.rank_untimed')
            elif h.get('chosen_feasible') == 'not_recalculated':
                rank = v3_text('rv3.rank_unknown')
            else:
                rank = v3_text('rv3.rank_none')
            out.append(v3_text('rv3.hindsight', best=h['best'], rank=rank))
        return out

    def _learning_lines(self):
        """[str] labelled: patterns (CALCULATED / MEASURED), deviations (CALCULATED), a HYPOTHESIS note,
        RECOMMENDATIONS, the driver's conclusions (SUBJECTIVE). Kept in learning_lines for the conclusion record."""
        e, L = self.current, self.learning
        out, kinds = [], []
        if L is not None:
            pats = L['patterns']
            out.append(plan_text('learn.head', races=pats['races'], files=pats.get('files', pats['races']),
                                 finished=pats['finished'], events=L['events']))
            kinds.append('calculated')
            for key in ('median_lap_s', 'trend_s_per_lap', 'stop_loss_s', 'fuel_per_lap_pct', 've_per_lap_pct'):
                p = pats[key]
                if p['value'] is not None:
                    out.append(plan_text(f'pat.{key}', v=p['value'], n=p['races'], sp=_num(p['spread'])))
                    kinds.append('measured' if key.endswith('_pct') else 'calculated')
            st = pats['stint_laps']
            if st['value'] is not None:
                out.append(plan_text('pat.stint_laps', v=st['value'], stints=st['stints'], n=st['races']))
                kinds.append('calculated')
            names = {'lap_s': text('rv.lap_s'), 'max_stint': text('rv.max_stint'), 'stops': text('rv.stops'),
                     'laps': text('rv.laps')}
            for key, d in L['deviations'].items():
                if d['beyond'] or d['within']:
                    out.append(plan_text('dev', what=names[key], tol=d['tolerance'], beyond=d['beyond'],
                                         within=d['within'], excluded=d['excluded'],
                                         status=plan_text(f"dev.{d['status']}", sign=plan_text(f"sign.{d['sign']}"))))
                    kinds.append('calculated')
            if any(d['status'] == 'repeated' for d in L['deviations'].values()):
                out.append(plan_text('hyp'))
                kinds.append('hypothesis')
            for code, v in L['recommendations']:
                vals = dict(v)
                if 'sign' in vals:
                    vals['sign'] = plan_text(f"sign.{vals['sign']}")
                out.append(plan_text(f'rec.{code}', **vals))
                kinds.append('recommendation')
        notes = [c['text'] for c in (e or {}).get('conclusions') or ()][-3:]
        if notes:
            out.append(plan_text('conclusions', items=' · '.join(f'«{n}»' for n in notes)))
            kinds.append('subjective')
        self.learning_lines = list(zip(kinds, out))
        return out
