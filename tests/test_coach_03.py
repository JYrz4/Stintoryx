"""COACH-03: one training context (car model, circuit and layout, LMU entry, session type) following the Base, the
four sections, short tests, and observed vs supported evolution. SYNTHETIC catalogue entries; the real-copy
demonstration is docs/COACH_03.md."""
from __future__ import annotations

import json
import os

from stintoryx.driving import performance_coach as pc
from stintoryx.setups import setup_recordings as sr
from tests.test_coach_setup_link import _rec, _setup_cs, _wait, _world, qapp  # noqa: F401 (fixture)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _sess(date, times, setup='aa', weather='Clear', kind='Practice', changed=()):
    return {'date': date, 'type': kind, 'weather': weather, 'setup': setup, 'setup_changed': list(changed),
            'laps': [{'t': t} for t in times], 'identity': {'car': 'X', 'car_class': 'GT3', 'circuit': 'C', 'layout': 'C'}}


def test_contexts_include_short_tests_and_keep_each_lmu_identity(tmp_path):
    a, b, recs = _world(tmp_path)
    index = {'files': {r['file_path']: {'session': r} for r in recs}}
    ctxs = pc.contexts(index)
    keys = {c['key'] for c in ctxs}
    assert {pc.ident_key(pc.identity_of(r)) for r in recs} == keys               # every entry, never merged
    genesis = next(c for c in ctxs if 'Genesis' in c['car'])
    assert genesis['laps'] == 0 and genesis['partial'] == 1                     # a short test only: still a context
    assert [c['last'] for c in ctxs] == sorted((c['last'] for c in ctxs), reverse=True)
    assert len(pc.identities(index)) < len(ctxs)                                # history keeps its eligible-only rule


def test_only_a_repeated_change_beyond_noise_in_certifiable_conditions_is_supported():
    base = _sess('d1', [100.0, 100.1, 99.9])
    better = [_sess('d2', [99.5, 99.6, 99.4]), _sess('d3', [99.4, 99.5, 99.6])]
    assert pc.history_verdict([base])['status'] == 'insufficient'
    v = pc.history_verdict([base] + better)
    assert v['status'] == 'supported' and v['delta'] < 0 and v['why'] is None
    other_setup = [base, better[0], dict(better[1], setup='bb')]
    v = pc.history_verdict(other_setup)
    assert v['status'] == 'observed' and v['why'] == 'setup'                    # faster, but not supported
    changed = [base, better[0], dict(better[1], setup_changed=['brake_bias'])]
    assert pc.history_verdict(changed)['why'] == 'setup_changed'
    once = [base, better[0], _sess('d3', [100.0, 100.1, 99.9])]
    assert pc.history_verdict(once) == dict(pc.history_verdict(once), status='observed', why='within_noise')
    worse = [base, _sess('d2', [100.6, 100.7, 100.5]), _sess('d3', [100.7, 100.6, 100.8])]
    assert pc.history_verdict(worse)['status'] == 'worse'
    few = [base, _sess('d2', [99.0, 99.1]), _sess('d3', [99.0])]                # under MIN_LAPS: not measurable
    assert pc.history_verdict(few)['status'] == 'insufficient'


def test_another_context_lists_its_recordings_without_associating_them(tmp_path):
    a, b, recs = _world(tmp_path)
    surveyed = sr.survey(recs, [a, b], {})
    genesis = pc.ident_key(pc.identity_of(recs[6]))
    rows = sr.focus_rows(recs, {genesis}, surveyed, a)['rows']
    assert [r['sha'] for r in rows] == ['r7'] and rows[0]['relation'] == 'not_base' and rows[0]['diffs'] is None
    oreca = pc.ident_key(pc.identity_of(recs[0]))
    mine = {r['sha']: r['relation'] for r in sr.focus_rows(recs, {oreca}, surveyed, a)['rows']}
    assert mine['r1'] == 'credited' and mine['r2'] == 'probable'                # the existing survey, not a new one
    assert all(r['relation'] == 'not_base' for r in sr.focus_rows(recs, {oreca}, None, None)['rows'])   # no Base


def test_the_coach_context_follows_the_base_groups_by_model_and_never_mixes_entries(tmp_path, qapp):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    from stintoryx.ui.widgets.performance_coach_texts import TEXTS, text
    a, b, recs = _world(tmp_path, files=True)
    # a second LMU entry of the same car (same setup space, credited too) at the same circuit
    recs.append(_rec('r9', '2026-11-23T10_00_00Z', _setup_cs(), complete=3, partial=0, entry='Forestier #29:LM',
                     kind='Qualify', tmp=tmp_path))
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    (tmp_path / 'race_catalog_index.json').write_text(
        json.dumps({'files': {r['file_path']: {'session': r} for r in recs}}), encoding='utf-8')
    coach, box = view._coach_page, view._coach_page.setup_link
    coach.reload()
    view.set_folder(tmp_path / 'svm')
    view.load_setup(tmp_path / 'svm' / 'Road Atlanta' / 'Flying.svm')
    _wait(qapp, box)
    assert coach._model.currentText() == 'Oreca 07' and 'Road Atlanta' in coach._circuit.currentText()
    entries = [coach._identity.itemData(i) for i in range(coach._identity.count())]
    assert len(entries) == 2 and coach._identity.isVisibleTo(coach)             # two entries: chosen, not merged
    # the Base's newest recording with valid laps (r9, entry #29, Qualify) sets entry and type
    assert coach._identity.currentData() == pc.ident_key(pc.identity_of(recs[-1]))
    assert coach._type.currentData() == 'Qualify' and [r['sha'] for r in coach.rows] == ['r9']
    assert box.focus is None and {r['sha'] for r in box.rows} >= {'r1', 'r2', 'r9'}
    # the other entry of the same model: its own history only (never merged with #29's)
    coach._identity.setCurrentIndex(entries.index(pc.ident_key(pc.identity_of(recs[0]))))
    coach._identity.activated.emit(coach._identity.currentIndex())
    assert [r['sha'] for r in coach.rows] == ['r1'] and box.focus is None   # still the Base's car and circuit
    # another car on purpose: its recordings, not associated; its short test listed; history said empty
    k = next(i for i in range(coach._model.count()) if 'Genesis' in coach._model.itemText(i))
    assert coach._model.itemText(k).endswith(text('ctx.unidentified', car='', cls='')[len(' [] '):])
    coach._model.setCurrentIndex(k)
    coach._model.activated.emit(k)
    assert box.focus is not None and [r['relation'] for r in box.rows] == ['not_base']
    assert coach._btn_follow.isVisibleTo(coach) and coach.rows == [] and coach._table.rowCount() == 0
    assert text('ctx.no_laps', partial=1) == coach._summary.text()
    assert [x['file_sha256'] for x in coach.short_tests.sessions] == ['r7']
    coach._btn_follow.click()
    assert coach._model.currentText() == 'Oreca 07' and box.focus is None
    # sections: History link -> Evolution; opportunities -> Exercises
    coach.show_section('recordings')
    assert coach.show_in_history('r1') and coach._sections.stack.currentWidget() is coach._section_pages['evolution']
    assert [b.text() for b in coach._sections.buttons()] == [text(f'sec.{s}') for s in
                                                            ('recordings', 'evolution', 'drills', 'lab')]
    assert set(TEXTS['es-ES']) == set(TEXTS['en-US'])
    view.shutdown()
