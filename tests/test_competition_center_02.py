"""COMPETITION-CENTER-02: frozen plan, provenance, analysis against the prior plan, learning between races.
SYNTHETIC events, inputs and LMU result files (tmp_path); the real-data run is the documented demonstration."""
import json
import os
from datetime import datetime, timezone

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.strategy import competition as comp
from stintoryx.sessions import race_analysis as ra
from tests.test_competition_center import INPUTS
from tests.test_race_analysis import race_xml
from tests.test_race_context import _setup

PAST, FUTURE = 1795031180, 1900000000           # 2026-11-18 (before now) / 2030 (after any freeze in a test run)


def _xml(path, utc, car='Ferrari 499P', shift=0.0, **kw):
    """A synthetic LMU race result with its UTC DateTime and car name. `shift` (s) is added to every lap time, so two
    synthetic races are not the same race (RACE-DATA-01 groups result files that repeat the same lap times)."""
    import re
    p = race_xml(path, **kw)
    s = p.read_text(encoding='utf-8').replace('<DateTime>1795031180</DateTime>', f'<DateTime>{utc}</DateTime>')
    if shift:
        s = re.sub(r'>(\d+\.\d{4})</Lap>', lambda m: f'>{float(m.group(1)) + shift:.4f}</Lap>', s)
    p.write_text(s.replace('Me car', car).replace('Me type', car), encoding='utf-8')
    return p


def _outputs(**kw):
    o = {'laps': 8, 'stops': 1, 'max_stint': 5, 'lap_s': 91.0, 'nrg_per_lap': None, 'fuel_l_per_lap': 3.0,
         'total_fuel_l': 30.0, 'formation_laps': 1, 'safety_laps': 1, 'distribution': 'long_first', 'stints': [5, 5],
         'pit_windows': [[1, 5, 5]], 'tyre_limit_laps': None,
         'scenarios': [{'name': 'optimistic', 'stops': 1, 'max_stint': 6}, {'name': 'conservative', 'stops': 2, 'max_stint': 4}],
         'alternatives': [{'name': 'long_first', 'stints': [5, 5], 'stops': 1}]}
    o.update(kw)
    return o


def _event(tmp_path, demo=False):
    path = tmp_path / 'events.json'
    setup = _setup(tmp_path)
    return comp.create('Piloto', demo, setup, INPUTS, path=path), path


# ------------------------------------------------------------------------------------------ provenance and freezing
def test_an_input_is_measured_only_while_it_holds_what_an_earlier_race_import_set(tmp_path):
    e, path = _event(tmp_path)
    ev = {'file': 'past.xml', 'session': 'Race', 'lap_s': 91.0, 've_per_lap': 2.5, 'start_utc': PAST}
    comp.keep_evidence(e['id'], ev, {'average_lap_seconds': '91.000', 'nrg_pct_per_lap': '2.50'}, path)
    inputs = dict(INPUTS, average_lap_seconds='91.000', nrg_pct_per_lap='2.50', lap_source='estimated')
    plan = comp.freeze(e['id'], _outputs(), inputs, {'weather': 'dry', 'track_c': '31'}, path=path)
    p = plan['provenance']
    assert p['average_lap_seconds']['kind'] == 'measured' and p['average_lap_seconds']['source']['file'] == 'past.xml'
    assert p['fuel_l_per_lap']['kind'] == 'declared' and plan['support'] == 'partial'    # litres never from LMU
    assert plan['conditions'] == {'weather': 'dry', 'rain': 'unknown', 'track_c': 31.0, 'compound': None}
    edited = dict(inputs, average_lap_seconds='91.0')                    # the field was edited afterwards
    again = comp.freeze(e['id'], _outputs(), edited, path=path)
    assert again['provenance']['average_lap_seconds']['kind'] == 'declared' and again['support'] == 'simulated'
    retyped = comp.freeze(e['id'], _outputs(), inputs, path=path)        # binding dropped at the edit: not restored
    assert retyped['provenance']['average_lap_seconds']['kind'] == 'declared'
    stored = comp.load(path)[0]['events'][0]
    assert len(stored['plans']) == 3 and stored['plans'][0]['id'] == plan['id']   # frozen plans are never edited


def test_a_declared_measured_source_or_an_import_without_utc_start_is_never_measured(tmp_path):
    e, path = _event(tmp_path)
    comp.keep_evidence(e['id'], {'file': 'x.xml', 'session': 'Race', 'lap_s': 91.0}, {'average_lap_seconds': '91.000'},
                       path)                                              # no UTC start: cannot be placed in time
    plan = comp.freeze(e['id'], _outputs(), dict(INPUTS, average_lap_seconds='91.000', lap_source='measured'), path=path)
    assert plan['provenance']['average_lap_seconds'] == {'kind': 'declared', 'declared_as': 'measured', 'value': 91.0}
    assert 'lap_not_measured' in plan['uncertainty']['codes'] and plan['uncertainty']['stops_range'] == [1, 2]
    (tmp_path / 'd').mkdir()
    d, dpath = _event(tmp_path / 'd', demo=True)
    assert comp.freeze(d['id'], _outputs(), INPUTS, path=dpath)['provenance']['race_laps']['kind'] == 'demo'
    with pytest.raises(ValueError, match='outputs'):
        comp.freeze(e['id'], {'laps': 8}, INPUTS, path=path)


def test_the_file_stays_version_1_and_an_older_reader_keeps_every_event(tmp_path):
    e, path = _event(tmp_path)
    comp.freeze(e['id'], _outputs(), INPUTS, path=path)
    data = json.loads(path.read_text(encoding='utf-8'))
    assert data['version'] == 1 and data['events'][0]['plans']
    # COMPETITION-CENTER-01's own reader rule (version 1, valid events) still reads it, and its update keeps the plans
    old_valid = lambda x: isinstance(x.get('inputs'), dict) and isinstance(x.get('demo'), bool)
    assert all(old_valid(x) for x in data['events'])
    updated = comp.update(e['id'], path, inputs=INPUTS)
    assert updated['plans'] and json.loads(path.read_text(encoding='utf-8'))['events'][0]['plans']


# ------------------------------------------------------------------------------------------ the time order
def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


@pytest.mark.parametrize('plans, start, kind', [
    ([], PAST, 'none'),
    ([PAST - 3600], None, 'no_start'),
    ([PAST - 3600, PAST - 60, PAST + 60], PAST, 'prior'),
    ([PAST + 60, PAST + 120], PAST, 'posterior'),
])
def test_only_a_plan_frozen_before_the_lmu_utc_start_is_a_prediction(plans, start, kind):
    e = {'plans': [{'id': str(k), 'frozen_at': _iso(t)} for k, t in enumerate(plans)]}
    got, plan = comp.plan_for_race(e, start)
    assert got == kind
    if kind == 'prior':
        assert plan['id'] == '1'                                         # the LAST one before the start
    naive = {'plans': [{'id': 'n', 'frozen_at': '2026-11-18T10:00:00'}]}  # no UTC offset: never placed
    assert comp.plan_for_race(naive, PAST)[0] == 'none'


def test_the_session_utc_start_comes_from_lmu_not_from_the_local_time_string(tmp_path):
    p = _xml(tmp_path / 'r.xml', PAST)
    s = p.read_text(encoding='utf-8').replace('<Minutes>30</Minutes>', '<DateTime>1795031300</DateTime><Minutes>30</Minutes>')
    p.write_text(s, encoding='utf-8')
    a = ra.analyze(p, 'Race')
    assert a['race']['start_utc'] == 1795031300 and a['race']['start_source'] == 'xml_session'
    a2 = ra.analyze(_xml(tmp_path / 'f.xml', PAST), 'Race')
    assert a2['race']['start_utc'] == PAST and a2['race']['start_source'] == 'xml_file'
    ref = comp.race_ref(a)
    renamed = dict(a, race=dict(a['race'], file='copy.xml'))
    assert comp.same_race(ref, renamed) and not comp.same_race(ref, dict(a, race=dict(a['race'], start_utc=1)))


# ------------------------------------------------------------------------------------------ the comparison
def _plan(**kw):
    return {'outputs': _outputs(**kw), 'provenance': {'average_lap_seconds': {'kind': 'declared'}}}


def test_stops_are_compared_in_official_laps_as_a_sequence(tmp_path):
    a = ra.analyze(_xml(tmp_path / 'r.xml', PAST, laps=8, stop_lap=4), 'Race')
    rows = comp.review_plan(_plan(pit_windows=[[1, 5, 5]]), a)['rows']    # equivalent lap 5 = official lap 4
    stop = next(r for r in rows if r['key'] == 'pit_window')
    assert stop['planned'] == [4, 4] and stop['actual'] == 4 and stop['inside'] is True
    rows = comp.review_plan(_plan(pit_windows=[[1, 3, 3], [2, 7, 7]], stops=2), a)['rows']
    stops = [r for r in rows if r['key'] == 'pit_window']
    assert [r['kind'] for r in stops] == ['calculated', 'missing'] and stops[0]['inside'] is False
    extra = comp.review_plan(_plan(pit_windows=[], stops=0, stints=[10]), a)['rows']
    assert [r['kind'] for r in extra if r['key'] == 'pit_window'] == ['extra']
    stints = [r for r in rows if r['key'] == 'stint']
    assert stints[0]['planned'] == 5 - 1                                   # first stint without the formation lap
    tyres = next(r for r in rows if r['key'] == 'tyres')
    fuel = next(r for r in rows if r['key'] == 'fuel')
    assert tyres['kind'] == 'na' and tyres['why'] == 'no_change_signal' and fuel['why'] == 'units'


def test_a_race_that_did_not_finish_never_compares_what_it_could_not_observe(tmp_path):
    a = ra.analyze(_xml(tmp_path / 'r.xml', PAST, laps=8, stop_lap=4, me_laps=6, finish='DNF'), 'Race')
    result = comp.review_plan(_plan(pit_windows=[[1, 5, 5], [2, 9, 9]], stops=2, stints=[5, 4, 2]), a)
    kinds = {r['key']: r['kind'] for r in result['rows'] if r['key'] in ('laps', 'stops', 'max_stint')}
    assert set(kinds.values()) == {'truncated'} and not result['finished']
    stops = [r for r in result['rows'] if r['key'] == 'pit_window']
    assert [r['kind'] for r in stops] == ['calculated', 'truncated']
    assert [r['kind'] for r in result['rows'] if r['key'] == 'stint'][-1] in ('truncated', 'na')


def test_inputs_imported_from_the_same_or_a_later_race_are_circular(tmp_path):
    a = ra.analyze(_xml(tmp_path / 'r.xml', PAST), 'Race')
    plan = _plan()
    plan['provenance'] = {'average_lap_seconds': {'kind': 'measured', 'source': {
        'file': 'r.xml', 'session': 'Race', 'start_utc': PAST}}}
    assert comp.review_plan(plan, a)['circular'] == ['average_lap_seconds']
    plan['provenance']['average_lap_seconds']['source'] = {'file': 'old.xml', 'session': 'Race', 'start_utc': PAST - 86400}
    assert comp.review_plan(plan, a)['circular'] == []


# ------------------------------------------------------------------------------------------ learning
def _summary(start, laps=40, finished=True, lap=92.9, stints=(20, 20), loss=80.0, trend=-0.02):
    return {'file': f'{start}.xml', 'session': 'Race', 'start_utc': start, 'laps': laps, 'finished': finished,
            'median_lap_s': lap, 'stints': list(stints), 'stop_loss_s': loss, 'trend_s_per_lap': trend,
            'fuel_per_lap_pct': 1.6, 've_per_lap_pct': 2.4, 'car': 'Ferrari 499P', 'track': 'Fuji Speedway',
            'course': 'Fuji Speedway'}


def test_patterns_count_each_race_once_and_leave_out_short_ones():
    s = [_summary(1), _summary(1), _summary(2, lap=93.1), _summary(3, laps=5, lap=80.0)]
    p = comp.patterns(s)
    assert p['races'] == 2 and p['median_lap_s'] == {'value': 93.0, 'races': 2, 'spread': 0.2}
    assert p['stint_laps']['stints'] == 4


def test_race_summary_drops_the_stint_a_retirement_cut(tmp_path):
    a = ra.analyze(_xml(tmp_path / 'r.xml', PAST, laps=8, stop_lap=4, me_laps=6, finish='DNF'), 'Race')
    s = comp.race_summary(a)
    assert s['finished'] is False and s['stints'] == [4]                  # the 2-lap stint it ended in is not a length


def _rows(**deltas):
    return {'rows': [{'key': k, 'delta': v} for k, v in deltas.items()]}


def test_a_deviation_is_repeated_only_with_the_same_sign_in_two_distinct_races():
    devs = comp.deviations([(1, _rows(lap_s=0.5)), (2, _rows(lap_s=0.6)), (3, _rows(lap_s=0.1))])
    assert devs['lap_s']['status'] == 'repeated' and devs['lap_s']['sign'] == 1 and devs['lap_s']['within'] == 1
    assert comp.deviations([(1, _rows(lap_s=0.5)), (2, _rows(lap_s=-0.6))])['lap_s']['status'] == 'mixed'
    # the review's counterexample: two retirements before the second planned stop never make a stops pattern
    dnf = {'rows': [{'key': 'stops', 'delta': None, 'kind': 'truncated'}]}
    d = comp.deviations([(1, dnf), (2, dnf)])['stops']
    assert d['status'] == 'none' and d['excluded'] == 2


def test_recommendations_come_from_the_facts_and_never_apply_anything():
    pats = comp.patterns([_summary(1), _summary(2, lap=93.1)])
    devs = comp.deviations([(1, _rows(lap_s=0.5)), (2, _rows(lap_s=0.6))])
    codes = dict(comp.recommendations(devs, pats, {'average_lap_seconds': '92.0', 'nrg_status': 'unknown'}))
    assert codes['use_measured_lap']['value'] == 93.0 and 'simulator_pit_loss' in codes and 'energy_measured' in codes
    assert 'measured_stint_length' in codes


def test_the_analysis_process_returns_compact_summaries_of_several_races(tmp_path):
    import subprocess
    import sys
    files = [_xml(tmp_path / f'r{k}.xml', PAST + k, laps=12, stop_lap=6) for k in range(2)]
    req = {'mode': 'patterns', 'races': [{'path': str(f), 'session': 'Race'} for f in files]
           + [{'path': str(tmp_path / 'missing.xml'), 'session': 'Race'}]}
    out = subprocess.run([sys.executable, '-B', '-m', 'stintoryx.sessions.race_analysis'], input=json.dumps(req) + '\n',
                         capture_output=True, text=True, timeout=120, cwd=str(__import__('pathlib').Path(__file__).parents[1]))
    item = json.loads(out.stdout.splitlines()[0])
    assert item['type'] == 'patterns' and len(item['summaries']) == 2 and len(item['races']) == 2
    assert item['errors'][0]['file'] == 'missing.xml' and item['races'][0]['stops'] == [{'lap': 6}]


# ------------------------------------------------------------------------------------------ interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _view(tmp_path):
    from tests.test_competition_center import _view as base_view
    return base_view(tmp_path)


def _wait(qapp, cond, timeout=60):
    import time
    t0 = time.time()
    while not cond():
        qapp.processEvents()
        if time.time() - t0 > timeout:
            raise AssertionError('timeout')
        time.sleep(0.02)


def test_prepare_freeze_race_analyse_learn_conclude(tmp_path, qapp):
    from stintoryx.ui.widgets.competition_plan_texts import text as plan_text
    view = _view(tmp_path)
    bar, panel = view._competition, view._session_panel.analysis_panel
    try:
        event = bar.new_event()                                          # Preparar
        past = ra.analyze(_xml(tmp_path / 'past.xml', PAST, laps=12, stop_lap=6), 'Race')
        panel.show_analysis(past)                                        # an earlier race of this car and circuit
        assert bar.use_evidence()
        bar._btn_detail.setChecked(True)
        bar._weather.setCurrentIndex(bar._weather.findData('dry'))
        plan = bar.freeze_plan()
        assert plan['provenance']['average_lap_seconds']['kind'] == 'measured' and plan['support'] == 'partial'
        assert plan_text('support.partial') in bar._detail.text() and 'past.xml' in bar._detail.text()
        race = ra.analyze(_xml(tmp_path / 'race.xml', FUTURE, laps=20, stop_lap=11, shift=0.0123), 'Race')   # after the freeze
        panel.show_analysis(race)
        assert bar.link_race()['race']['start_utc'] == FUTURE              # Analizar: the race's own UTC start is kept
        bar.refresh()
        detail = bar._detail.text()
        assert 'ANTES' in detail and {r['key'] for r in bar.review_lines} >= {'laps', 'stops', 'lap_s'}
        assert plan_text('rv2.stop.inside') in detail or plan_text('rv2.stop.outside') in detail
        assert any('NO DISPONIBLE' in l and 'L/vuelta' in l for l in detail.splitlines())     # fuel: never converted
        rows = [{'source': 'lmu', 'path': str(tmp_path / n), 'session': 'Race', 'car': 'Ferrari 499P',
                 'track': 'Fuji Speedway', 'time': n} for n in ('past.xml', 'race.xml')]
        panel.races = rows
        assert bar.learn()                                               # Aprender: the isolated process, both races
        _wait(qapp, lambda: bar.learning is not None)
        assert bar.learning['patterns']['races'] == 2 and bar.learning['events'] == 1
        assert any(k == 'recommendation' for k, _t in bar.learning_lines)
        assert 'CALCULADO' in bar._detail.text() and 'RECOMENDACIÓN' in bar._detail.text()
        bar._conclusion.setText('El ritmo de carrera fue el previsto; revisar la pérdida en boxes.')
        rec = bar.conclude()                                             # Conservar
        assert rec['text'].startswith('El ritmo') and rec['lines']
        assert comp.load(tmp_path / 'race_events.json')[0]['events'][0]['conclusions'][0]['text'] == rec['text']
        assert any('El ritmo' in str(x) for x in bar.chat_lines['results'])    # the Engineer reads it, labelled
    finally:
        view.close()


def test_a_plan_frozen_after_the_race_is_never_a_prediction_in_the_interface(tmp_path, qapp):
    from stintoryx.ui.widgets.competition_plan_texts import text as plan_text
    view = _view(tmp_path)
    bar, panel = view._competition, view._session_panel.analysis_panel
    try:
        bar.new_event()
        race = ra.analyze(_xml(tmp_path / 'race.xml', PAST, laps=20, stop_lap=11), 'Race')   # raced BEFORE the freeze
        panel.show_analysis(race)
        bar.freeze_plan()
        bar.link_race()
        bar.refresh()
        assert plan_text('rv2.posterior') in bar._detail.text() and bar.review_lines == []
    finally:
        view.close()


@pytest.mark.parametrize('size', [(2560, 1440), (3840, 2160)])
def test_the_competition_detail_fits_at_1440p_and_4k(tmp_path, qapp, size):
    view = _view(tmp_path)
    try:
        bar = view._competition
        bar.new_event()
        bar.freeze_plan()
        view.resize(*size)
        view.show()
        qapp.processEvents()
        before = bar.minimumSizeHint().width()                          # COMPETITION-CENTER-01's own bar
        bar._btn_detail.setChecked(True)
        qapp.processEvents()
        assert view.height() <= size[1] and bar.minimumSizeHint().width() <= before    # CC-02 never widens it
        for b in (bar._btn_freeze, bar._btn_learn, bar._btn_conclude):
            assert b.isVisible() and b.width() >= b.minimumSizeHint().width()
    finally:
        view.close()


# ------------------------------------------------------------------------------------------ final review (Codex) regressions
def test_a_partial_import_never_claims_a_value_it_did_not_set():
    new = dict(INPUTS, average_lap_seconds='91.000', nrg_pct_per_lap='2.50')         # 2.50 typed by hand
    assert comp.applied_by({'lap_s': 91.0, 've_per_lap': None}, new) == {'average_lap_seconds': '91.000'}
    assert comp.applied_by({'lap_s': None, 've_per_lap': 2.5}, new) == {'nrg_pct_per_lap': '2.50'}


def test_a_saved_edit_breaks_the_binding_and_a_retype_does_not_restore_it(tmp_path):
    e, path = _event(tmp_path)
    comp.keep_evidence(e['id'], {'file': 'past.xml', 'session': 'Race', 'lap_s': 91.0, 'start_utc': PAST},
                       {'average_lap_seconds': '91.000'}, path)
    comp.update(e['id'], path, inputs=dict(INPUTS, average_lap_seconds='93.000'))      # edited and SAVED
    plan = comp.freeze(e['id'], _outputs(), dict(INPUTS, average_lap_seconds='91.000'), path=path)   # retyped
    assert plan['provenance']['average_lap_seconds']['kind'] == 'declared'


def test_the_longest_stint_is_the_scheduled_one_in_official_laps(tmp_path):
    a = ra.analyze(_xml(tmp_path / 'r.xml', PAST, laps=8, stop_lap=0), 'Race')       # one 8-lap stint, finished
    rows = comp.review_plan(_plan(max_stint=13, stints=[10], stops=0, pit_windows=[]), a)['rows']
    longest = next(r for r in rows if r['key'] == 'max_stint')
    assert longest['planned'] == 8 and longest['delta'] == 0            # 10 equivalent - 1 formation - 1 safety


@pytest.mark.parametrize('last_lap, kind', [(12, 'truncated'), (15, 'missing')])
def test_a_retirement_inside_a_window_never_makes_a_missed_stop(tmp_path, last_lap, kind):
    a = ra.analyze(_xml(tmp_path / 'r.xml', PAST, laps=20, stop_lap=0, me_laps=last_lap, finish='DNF'), 'Race')
    rows = comp.review_plan(_plan(pit_windows=[[1, 11, 15]], stops=1, stints=[12, 10]), a)['rows']   # official 10-14
    assert next(r for r in rows if r['key'] == 'pit_window')['kind'] == kind


def test_the_same_utc_second_on_another_circuit_is_another_race(tmp_path):
    a = ra.analyze(_xml(tmp_path / 'r.xml', PAST), 'Race')
    ref = comp.race_ref(a)
    spa = dict(a, race=dict(a['race'], track='Spa-Francorchamps', course='Spa-Francorchamps'))
    assert comp.same_race(ref, a) and not comp.same_race(ref, spa)


def test_chat_evidence_belongs_to_the_line_it_was_written_with(tmp_path, qapp):
    from stintoryx.engineering import engineer_evidence as ee
    view = _view(tmp_path)
    bar, panel = view._competition, view._session_panel.analysis_panel
    try:
        bar.new_event()
        bar.freeze_plan()
        panel.show_analysis(ra.analyze(_xml(tmp_path / 'race.xml', FUTURE, laps=21, stop_lap=11), 'Race'))
        bar.link_race()
        bar.refresh()
        tagged = [x for x in bar.chat_lines['results'] if isinstance(x, dict)]
        assert tagged
        names = {'laps': 'rv.laps', 'stops': 'rv.stops', 'lap_time': 'rv.lap_s', 'energy': 'rv.nrg_per_lap',
                 'max_stint': 'rv.max_stint'}
        from stintoryx.ui.widgets.competition_texts import text
        for x in tagged:                     # each line's metric, plan and race figures are its own evidence's
            ev = x['data'][0]
            assert f"{text(names[ev['q']])}:" in x['text']
            assert f"plan {ev['ref']}," in x['text'] and f"carrera {ev['yours']} (" in x['text']
    finally:
        view.close()


def test_an_empty_learning_attempt_cancels_the_running_one(tmp_path, qapp):
    view = _view(tmp_path)
    bar, panel = view._competition, view._session_panel.analysis_panel
    try:
        bar.new_event()
        panel.races = [{'source': 'lmu', 'path': str(_xml(tmp_path / 'a.xml', PAST, laps=12, stop_lap=6)),
                        'session': 'Race', 'car': 'Ferrari 499P', 'track': 'Fuji Speedway', 'time': 't'}] * 3
        assert bar.learn()
        first = bar._learn_rid
        panel.races = []
        assert not bar.learn() and bar._learn_rid is None                 # the first request is cancelled ...
        bar._learned(first, [{'type': 'patterns', 'summaries': [], 'races': [], 'errors': []}])
        assert bar.learning is None                                       # ... and its answer is never shown
    finally:
        view.close()


def test_copies_of_a_result_are_one_race_before_the_reader_limit(tmp_path, qapp):
    view = _view(tmp_path)
    bar, panel = view._competition, view._session_panel.analysis_panel
    try:
        bar.new_event()
        sent = []
        bar._learn_reader.start = lambda req, **kw: sent.append(req) or 7
        row = {'source': 'lmu', 'session': 'Race', 'car': 'Ferrari 499P', 'track': 'Fuji Speedway'}
        panel.races = [dict(row, path=f'C:/x/copy{k}.xml', time='2026/11/17 13:08:11') for k in range(70)] \
            + [dict(row, path='C:/x/old.xml', time='2026/11/16 16:14:51')]
        assert bar.learn()
        assert [r['path'] for r in sent[0]['races']] == ['C:/x/copy0.xml', 'C:/x/old.xml']
    finally:
        view.close()


def test_deviations_only_use_races_of_the_same_course(tmp_path, qapp):
    view = _view(tmp_path)
    bar = view._competition
    try:
        e = bar.new_event()
        bar.current = dict(e, race={'course': 'A', 'car': 'Ferrari 499P', 'track': 'Fuji Speedway'})
        ref_b = {'file': 'b.xml', 'session': 'Race', 'start_utc': FUTURE, 'course': 'B', 'car': 'Ferrari 499P',
                 'track': 'Fuji Speedway'}
        bar._mine = lambda: ([dict(e, race=ref_b, plans=[{'id': 'p', 'frozen_at': _iso(PAST)}])], None)
        item = {'summaries': [], 'races': [{'race': dict(ref_b), 'summary': {}, 'stops': [], 'stints': [], 'laps': [],
                                            'strategy': {'lines': []}}]}
        assert bar.learning_from(item)['events'] == 0                     # course B never informs course A
    finally:
        view.close()
