"""NEXO-UX-03: one working context (Base car on its circuit) across the Coach and the header; probable != MEASURED."""
from __future__ import annotations

import json
import os

from stintoryx.setups import setup_recordings as sr
from tests.test_coach_setup_link import BASE, CORE, _rec, _setup_cs, _wait, _world, qapp  # noqa: F401 (fixture)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ONE = CORE[6]


def test_a_probable_match_never_makes_the_model_measured(tmp_path):
    a, b, recs = _world(tmp_path)
    only_probable = [r for r in recs if r['file_sha256'] in ('r2', 'r4')]       # r2: 1 difference from A
    s = sr.survey(only_probable, [a, b], {})
    assert {m['source'] for m in s['spaces'].values()} == {'probable'}
    res = sr.link(a, only_probable, s, 'circuit')
    assert res['model'] == 'oreca' and res['model_source'] == 'probable'
    assert {r['sha']: r['model_source'] for r in res['rows']} == {'r2': 'probable', 'r4': 'probable'}
    models = sr.identity_models(only_probable, s)
    assert set(models.values()) == {('oreca', 'probable')}
    # one credited recording on the same space: MEASURED wins
    s2 = sr.survey(only_probable + [recs[0]], [a, b], {})
    assert sr.link(a, only_probable + [recs[0]], s2, 'circuit')['model_source'] == 'measured'
    # declaring the setup used (not the model): the model is inferred from that declaration
    other = [recs[7]]                                                            # its own space, nothing close
    s3 = sr.survey(other, [a, b], {'r8': {'svm_sha': a.digest, 'svm_name': a.name}})
    assert sr.link(a, other, s3, 'car')['model_source'] == 'declared'
    assert sr.strongest(['probable', None, 'declared']) == 'declared'


def _ferrari(tmp_path):
    ranges = {k: 70 for k in BASE}
    return _rec('f1', '2026-11-26T09_00_00Z', _setup_cs({k: 33 for k in CORE}, ranges=ranges), circuit='Fuji Speedway',
                kind='Practice', complete=4, partial=0, entry='AF Corse 2026 #50:LM', cls='Hyper', tmp=tmp_path)


def test_the_coach_follows_the_base_and_says_when_it_looks_elsewhere(tmp_path, qapp):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    a, b, recs = _world(tmp_path, files=True)
    recs = recs[:5] + [_ferrari(tmp_path)]
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    index = tmp_path / 'race_catalog_index.json'
    index.write_text(json.dumps({'files': {r['file_path']: {'session': r} for r in recs}}), encoding='utf-8')
    coach, box = view._coach_page, view._coach_page.setup_link
    coach.reload()
    assert coach._ctx.text() == ''                                 # no Base: nothing to follow
    view.set_folder(tmp_path / 'svm')
    view.load_setup(tmp_path / 'svm' / 'Road Atlanta' / 'Flying.svm')
    _wait(qapp, box)
    oreca = next(r for r in box.rows if r['sha'] == 'r1')['identity']
    # the history follows the Base: its car on its circuit, the type of its newest recording with valid laps
    assert coach._identity.currentData() == oreca and coach._type.currentData() == 'Qualify'
    assert [r['sha'] for r in coach.rows] == ['r1'] and 'Flying' in coach._ctx.text()
    assert not coach._btn_follow.isVisibleTo(coach)
    # the head says the model and how it is known in short; the long reason is the tooltip
    assert 'MEDIDO' in box._head.text() or 'MEASURED' in box._head.text()
    assert box._head.toolTip()
    # deliberately another car: its history at once, the previous session closed, the difference said
    coach.current = coach.rows[0]
    k = next(i for i in range(coach._model.count()) if coach._model.itemData(i) != coach._model.currentData())
    coach._model.setCurrentIndex(k)                                # COACH-03: another car is chosen by its model
    coach._model.activated.emit(k)
    assert coach.current is None and [r['sha'] for r in coach.rows] == []      # Ferrari: Practice, none at Road Atlanta
    coach._type.setCurrentIndex(coach._type.findData('Practice'))
    coach._type.activated.emit(coach._type.currentIndex())
    assert [r['sha'] for r in coach.rows] == ['f1'] and coach._btn_follow.isVisibleTo(coach)
    assert 'Flying' in coach._ctx.text() and coach._ctx.text() != text_follow(coach)
    # a survey refresh does not take a deliberate choice away
    box._emit_context()
    assert coach._identity.currentData() != oreca
    coach._btn_follow.click()
    assert coach._identity.currentData() == oreca and [r['sha'] for r in coach.rows] == ['r1']
    # the header: a recording of another circuit / class is flagged against the Base, a matching one is not
    meta = {'circuit_id': 'Fuji Speedway', 'circuit_origin': 'VERIFIED', 'car_name': 'AF Corse 2026 #50:LM',
            'car_origin': 'VERIFIED', 'car_class': 'Hyper'}
    view._shell.set_recording(meta)
    assert '≠' in view._shell._recording_hint.text()
    view._shell.set_setups(None, None)
    assert '≠' not in view._shell._recording_hint.text()
    view.shutdown()


def _hint(view, meta):
    view._shell.set_recording(meta)
    return view._shell._recording_hint.text(), view._shell._recording_hint.property('partial')


def test_the_header_tells_models_apart_and_never_confirms_what_it_cannot(tmp_path, qapp):
    from stintoryx.ui.i18n import tr
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    a, b, recs = _world(tmp_path, files=True)
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    (tmp_path / 'race_catalog_index.json').write_text(
        json.dumps({'files': {r['file_path']: {'session': r} for r in recs[:5]}}), encoding='utf-8')
    box = view._coach_page.setup_link
    view._coach_page.reload()
    view.set_folder(tmp_path / 'svm')
    view.load_setup(tmp_path / 'svm' / 'Road Atlanta' / 'Flying.svm')
    _wait(qapp, box)
    meta = {'circuit_id': 'Michelin Raceway Road Atlanta', 'circuit_origin': 'VERIFIED', 'car_name': 'RD #48:LM',
            'car_origin': 'VERIFIED', 'car_class': 'LMP2'}
    # the loaded recording's setup space credits the Base model: confirmed by model, not only by class
    view._telemetry_path = str(tmp_path / 'r1.duckdb')
    text, partial = _hint(view, meta)
    assert text.startswith(tr('race.ctx.same_model')) and partial == 'false'
    # a recording with no model evidence: same class and circuit is only a PARTIAL match
    view._telemetry_path = str(tmp_path / 'nothing.duckdb')
    text, partial = _hint(view, meta)
    assert text.startswith(tr('race.ctx.partial')) and partial == 'true'
    # another model of the same class, told apart by the setup spaces
    view._shell.models = lambda: (('ferrari_499p', 'measured'), ('oreca', 'measured'))
    text, partial = _hint(view, meta)
    assert text.startswith(tr('race.ctx.other_model', model='Ferrari 499P')) and partial == 'true'
    # same model only by a probable match: a HYPOTHESIS, flagged as partial
    view._shell.models = lambda: (('oreca', 'probable'), ('oreca', 'measured'))
    text, partial = _hint(view, meta)
    assert tr('race.ctx.hypothesis') in text and partial == 'true'
    # nothing comparable (unknown circuit name, no class): unknown, never '='
    view._shell.models = lambda: (None, None)
    text, partial = _hint(view, dict(meta, circuit_id='Some Unknown Ring', car_class=''))
    assert text.startswith(tr('race.ctx.unknown')) and partial == 'true'
    view.shutdown()


def test_history_lists_the_base_recordings_first_and_the_rest_deliberately(tmp_path, qapp):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QTableWidgetItem
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    hist = view._session_panel
    hist._real_sessions = [SimpleNamespace(file_sha256=s) for s in ('r1', 'f1', 'r2')]
    table = hist._real_sessions_table
    table.setRowCount(3)
    for row, name in enumerate(('Oreca Road Atlanta', 'Ferrari Fuji', 'Oreca Road Atlanta 2')):
        table.setItem(row, 0, QTableWidgetItem(name))

    def hidden():
        return [table.isRowHidden(r) for r in range(3)]
    hist.set_base_context(None, ())
    assert hidden() == [False, False, False] and not hist._base_scope.isVisibleTo(hist)
    hist.set_base_context('Flying.svm', {'r1', 'r2'})
    assert hidden() == [False, True, False] and '2' in hist._base_note.text()
    hist._base_scope.setCurrentIndex(hist._base_scope.findData('all'))      # deliberately the whole catalogue
    assert hidden() == [False, False, False]
    hist.set_base_context('Flying.svm', {'r1', 'r2'})                       # a survey refresh keeps that choice
    assert hidden() == [False, False, False]
    hist.set_base_context('Misil.svm', {'r2'})                              # a new Base is shown first again
    assert hidden() == [True, True, False]
    hist._catalog_filter.setText('Fuji')                                    # the text filter still applies
    assert hidden() == [True, True, True]
    hist._catalog_filter.setText('')
    hist.set_base_context('Empty.svm', set())                               # nothing of the Base: all, and said
    assert hidden() == [False, False, False] and 'Empty.svm' in hist._base_note.text()
    view.shutdown()


def test_strategy_evidence_follows_the_base_and_can_look_elsewhere(tmp_path, qapp):
    from stintoryx.ui.widgets.strategy_v3_panel import StrategyV3Panel
    from stintoryx.ui.widgets.strategy_v3_texts import text
    a, b, _recs = _world(tmp_path)
    pairs = (('Ferrari 499P', 'Fuji Speedway'), ('Ferrari 499P', 'Fuji Speedway'),
             ('Oreca 07', 'Michelin Raceway Road Atlanta'))
    races = [{'source': 'lmu', 'session': {'k': k}, 'path': f'p{k}', 'car_type': car, 'track': track}
             for k, (car, track) in enumerate(pairs)]
    v3 = StrategyV3Panel()
    v3.races = lambda: races
    v3.refresh_identities()
    assert v3._identity.currentData() == ('Ferrari 499P', 'Fuji Speedway') and v3._ctx.text() == ''
    v3.set_base(a)
    assert v3._identity.currentData() == ('Oreca 07', 'Michelin Raceway Road Atlanta')
    assert v3._ctx.text() == text('ctx.follow', name=a.name) and not v3._btn_follow.isVisibleTo(v3)
    v3._identity.setCurrentIndex(0)                                         # deliberately the Ferrari in Fuji
    v3._identity.activated.emit(0)
    v3.refresh_identities(select=v3._identity.currentData())               # a new race list keeps that choice
    assert v3._identity.currentData() == ('Ferrari 499P', 'Fuji Speedway') and v3._btn_follow.isVisibleTo(v3)
    assert a.name in v3._ctx.text() and v3.items == []                     # nothing of the other context is kept
    v3._btn_follow.click()
    assert v3._identity.currentData() == ('Oreca 07', 'Michelin Raceway Road Atlanta')
    v3.set_base(None)
    assert v3._ctx.text() == ''


def text_follow(coach):
    from stintoryx.ui.widgets.performance_coach_texts import text
    return text('ctx.follow', name=coach.setup_link.base.name)


def test_every_new_text_exists_in_spanish_and_english():
    from stintoryx.ui.widgets.performance_coach_texts import TEXTS
    es, en = TEXTS['es-ES'], TEXTS['en-US']
    for key in ('link.tag.measured', 'link.tag.probable', 'link.tag.declared', 'link.tag.none', 'link.msrc.probable',
                'ctx.follow', 'ctx.other', 'ctx.none', 'ctx.back'):
        assert es[key] and en[key] and es[key] != en[key]
    from stintoryx.i18n.locales.en_US import CATALOG as EN
    from stintoryx.i18n.locales.es_ES import CATALOG as ES
    for key in ('race.ctx.other_circuit', 'race.ctx.other_class', 'race.ctx.other_model', 'race.ctx.same_model',
                'race.ctx.same_model_track_unknown', 'race.ctx.hypothesis', 'race.ctx.partial', 'race.ctx.unknown',
                'race_nav.scope_base', 'race_nav.scope_all', 'race_nav.scope_on', 'race_nav.scope_off',
                'race_nav.scope_none'):
        assert ES[key] and EN[key] and ES[key] != EN[key]
    from stintoryx.ui.widgets.strategy_v3_texts import TEXTS as V3
    for key in ('ctx.follow', 'ctx.other', 'ctx.none', 'ctx.back'):
        assert V3['es-ES'][key] and V3['en-US'][key]


def test_the_plan_is_offered_the_base_circuit_never_written_alone(tmp_path, qapp):
    from stintoryx.ui.widgets.race_strategy_panel import RaceStrategyPanel
    a, b, _recs = _world(tmp_path)
    panel = RaceStrategyPanel(plans_path=tmp_path / 'plans.json')
    circuit = panel._fields['circuit']
    panel.set_base(a)
    assert circuit.text() == '' and panel._btn_base_track.isVisibleTo(panel)   # offered, not written
    circuit.setText('Fuji Speedway')                                          # a plan of another circuit
    assert '≠' in panel._base_note.text() and panel._btn_base_track.isVisibleTo(panel)
    panel._btn_base_track.click()                                             # deliberate
    assert circuit.text() == a.track_identity[0] and not panel._btn_base_track.isVisibleTo(panel)
    panel.set_base(None)
    assert not panel._base_note.isVisibleTo(panel)
