"""RACE-ENGINEER-05: guided session (sensations -> proposal -> plan -> result -> memory/journal)."""
import json
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.setups.race_engineer import read_setup, read_trials

SVM = """VehicleClassSetting="Test_Car Hypercar"
TrackName="Fuji"
[SUSPENSION]
FrontAntiSwaySetting=4//P5
RearAntiSwaySetting=2//P3
Front3rdFastBumpSetting=1//2
[CONTROLS]
RearBrakeSetting=23//49.6:50.4
BrakeMigrationSetting=2//2.5% F
TractionControlMapSetting=4//4
[REARWING]
RWSetting=8//P9
[FRONTLEFT]
RideHeightSetting=0//4.0 cm
FastBumpSetting=0//1 (blando)
[FRONTRIGHT]
RideHeightSetting=0//4.0 cm
FastBumpSetting=0//1 (blando)
[REARLEFT]
RideHeightSetting=20//8.0 cm
FastBumpSetting=0//1 (blando)
"""


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def setup(tmp_path):
    path = tmp_path / 'base.svm'
    path.write_text(SVM, encoding='utf-8')
    return read_setup(path)


def test_free_text_becomes_remarks_positives_and_only_needed_questions():
    r = ses.parse_sensations('Subvira en la entrada de las curvas lentas, sobre todo en C3. La frenada va bien '
                             'pero en la salida patina. En los pianos salta.')
    assert [(i['symptom'], i['phases'], i['corners'], i['speed']) for i in r['items']] == [
        ('understeer', ['entry'], ['C3'], 'low'), ('traction', ['exit'], [], None), ('kerbs', [], [], None)]
    assert [p['area'] for p in r['positives']] == ['braking'] and r['questions'] == []
    r = ses.parse_sensations('Subviraje. No me fío en frenada')
    assert [i['symptom'] for i in r['items']] == ['understeer', 'braking_instability']
    assert r['questions'] == ['phase:understeer']                     # asks only what changes the proposal
    r = ses.parse_sensations('Ya no sobrevira en apoyo, la tracción es buena')
    assert r['items'] == [] and {p['area'] for p in r['positives']} == {'stability', 'traction'}
    r = ses.parse_sensations('Understeer on entry in fast corners, rear is loose on exit at T7')
    assert [(i['symptom'], i['phases'], i['corners'], i['speed']) for i in r['items']] == [
        ('understeer', ['entry'], [], 'high'), ('oversteer', ['exit'], ['C7'], None)]
    assert ses.parse_sensations('pianos')['questions'] == ['kerbs_how']
    assert ses.parse_sensations('todo normal')['questions'] == ['nothing']


def test_proposal_respects_profile_likes_track_and_package_is_coordinated(setup):
    parsed = ses.parse_sensations('Subvira en la entrada en C3. La frenada va bien pero en la salida patina. '
                                  'En los pianos salta.')
    profile = coach.validate_profile({'priorities': ['braking_confidence', 'rotation']})
    opts = ses.propose(parsed['items'], setup, profile, {}, {'positives': parsed['positives'], 'kerbs': 'high'})
    bias = next(o for o in opts if o['key'] == 'RearBrakeSetting')
    assert bias['conflicts'] == ['braking_confidence'] and bias['notes'] == ['keeps_risk']   # braking is liked
    rear_arb = next(o for o in opts if o['key'] == 'RearAntiSwaySetting')
    assert rear_arb['conflicts'] == ['rotation']                     # risk-based conflict (new)
    first = [o for o in opts if o['item'] == 0][0]
    assert first['key'] == 'FrontAntiSwaySetting'                    # conflict-free options rank first
    height = next(o for o in opts if o['key'] == 'RideHeightSetting')
    assert height['axle_paired'] and height['mapping']['status'] in ('verified_quantity', 'unverified')
    pkg = ses.package(opts)
    # ENG-SYM: one balance change per run (understeer OR traction), plus the kerb change that does not interfere
    assert [o['item'] for o in pkg] == [0, 2] and len({(o['key'], o['section']) for o in pkg}) == 2
    assert all('interferes' in o['notes'] for o in opts if o['item'] == 1)
    test = ses.plan(pkg, parsed['items'], 'race')
    assert test['package'] and test['laps'] == coach.TEST_LAPS and test['checks'][0]['corners'] == ['C3']
    with pytest.raises(ValueError):
        ses.plan([pkg[0], pkg[0]], parsed['items'], 'race')
    with pytest.raises(ValueError):
        ses.plan([], parsed['items'], 'race')
    assert ses.propose(parsed['items'], None, profile) == []


def test_contradicting_telemetry_blocks_the_setup_change(setup, monkeypatch):
    parsed = ses.parse_sensations('Subvira en la entrada')
    monkeypatch.setattr(coach, 'relate_feedback', lambda result, entries: (
        [{'entry': coach.validate_feedback(entries)[0], 'status': 'contradicts', 'seen': {}, 'opposite': {'C1': .8}}],
        []))
    rel = ses.relate({'findings': []}, parsed['items'])
    assert rel[0]['status'] == 'contradicts' and ses.relate(None, parsed['items']) == [None]
    opts = ses.propose(parsed['items'], setup, coach.validate_profile({}), {}, None, (), rel)
    assert opts and all(o['blocked'] == 'feedback_contradicts' for o in opts) and ses.package(opts) == []


def test_plan_result_memory_and_journal_round_trip(setup, tmp_path):
    log, journal = tmp_path / 'sessions.json', tmp_path / 'trials.json'
    ctx = ses.context(' Piloto ', setup)
    assert ctx == ('Piloto', 'Test_Car Hypercar', 'Fuji')
    parsed = ses.parse_sensations('Subvira en la entrada')
    profile = coach.validate_profile({})
    opts = ses.propose(parsed['items'], setup, profile)
    chosen = ses.package(opts)
    rec = ses.save_plan(ctx, setup, 'race', 'seco', 'Subvira en la entrada', parsed, chosen,
                        ses.plan(chosen, parsed['items'], 'race'), log)
    data, error = ses.load_log(log)
    assert error is None and ses.history(data, ('piloto', 'test_car hypercar', 'FUJI'))[0]['status'] == 'planned'
    assert ses.history(data, ('Otro', ctx[1], ctx[2])) == []          # contexts never mix
    ses.record_result(rec['id'], 'worse', 'revert', 'peor en C3', log, journal)
    with pytest.raises(ValueError):
        ses.record_result(rec['id'], 'better', 'keep', '', log, journal)   # closed once
    row = read_trials(journal)[0]
    assert row['kind'] == 'guided' and row['decision'] == 'revert' and row['subjective'] is True
    assert row['change'].startswith(f"{chosen[0]['section']}/{chosen[0]['key']}:")
    data, _ = ses.load_log(log)
    again = ses.propose(parsed['items'], setup, profile, history=ses.history(data, ctx))
    tried = next(o for o in again if o['key'] == chosen[0]['key'])
    assert tried['previous'][0]['verdict'] == 'worse'
    assert ses.package(again)[0]['key'] != chosen[0]['key']           # a change judged worse here ranks later
    st = ses.strategy('race', profile, ses.history(data, ctx))
    assert st['avoid'][0]['key'] == chosen[0]['key'] and not st['pending']
    ses.save_prefs(ctx, log, kerbs='high', stiffness='soft')
    assert ses.load_log(log)[0]['track_prefs'][ses.track_key(ctx)] == {'kerbs': 'high', 'stiffness': 'soft'}
    with pytest.raises(ValueError):
        ses.save_prefs(ctx, log, kerbs='huge')


def test_damaged_log_is_reported_and_never_overwritten(setup, tmp_path):
    log = tmp_path / 'sessions.json'
    log.write_text('{broken', encoding='utf-8')
    assert ses.load_log(log)[1] == 'log_unreadable'
    parsed = ses.parse_sensations('Subvira en la entrada')
    chosen = ses.package(ses.propose(parsed['items'], setup, coach.validate_profile({})))
    with pytest.raises(json.JSONDecodeError):
        ses.save_plan(ses.context('a', setup), setup, 'race', '', '', parsed, chosen,
                      ses.plan(chosen, parsed['items'], 'race'), log)
    assert log.read_text(encoding='utf-8') == '{broken'


def test_session_page_runs_the_whole_loop(setup, tmp_path, qapp):
    from PySide6.QtCore import Qt
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        page = view._session
        assert not page._btn_plan.isEnabled()
        view.load_setup(tmp_path / 'base.svm')
        page._driver.setText('Piloto')
        page.refresh_setup()
        assert 'Test_Car Hypercar' in page._setup_label.text()
        assert page._strategy.toPlainText()
        page._feel.setPlainText('Subvira en la entrada en C3 y en la salida patina')
        page.interpret()
        checked = page._checked()
        assert len(checked) == 1 and page._btn_plan.isEnabled()        # ENG-SYM: one balance change per run
        traction = next(n for n, o in enumerate(page.options) if o['item'] == 1)
        page._list.item(traction).setCheckState(Qt.Checked)            # the driver may still add it...
        assert len(page._checked()) == 2
        page._list.item(traction).setCheckState(Qt.Unchecked)          # ...or test it in another run
        page.plan_test()
        assert page.pending and len(page.pending['changes']) == 1 and page._btn_result.isEnabled()
        page._verdict.setCurrentIndex(page._verdict.findData('better'))
        page._decision.setCurrentIndex(page._decision.findData('evolve'))
        page.record_result()
        assert page.pending is None and view._history.rowCount() == 1
        assert view._history.item(0, 4).text() in ('Evolucionar', 'Evolve')
        assert page._memory.count() == 1 and page.pending is None and not page._btn_result.isEnabled()
    finally:
        view.close()


# -- ING-02: evidence and provenance -------------------------------------------------------------------
from types import SimpleNamespace  # noqa: E402


def _carsetup(setup, space='S1', change=None):
    """CarSetup as LMU records it, built from the .svm values (SYNTHETIC); `change` = {svm key: new index}."""
    values = {}
    for p in setup.parameters:
        if not p.key.endswith('Setting') or p.section == 'ROOT':
            continue
        name = p.key[:-7].upper()
        key = f"WM_{name}-W_{dict(FRONTLEFT='FL', FRONTRIGHT='FR', REARLEFT='RL', REARRIGHT='RR')[p.section]}" \
            if p.section in ('FRONTLEFT', 'FRONTRIGHT', 'REARLEFT', 'REARRIGHT') else f'VM_{name}'
        try:
            idx = int(p.raw)
        except ValueError:
            continue
        idx = (change or {}).get((p.section, p.key), idx)
        values[key] = [idx, p.annotation, 0, 40]
    return {'values': values, 'space': space, 'changed_in_session': []}


def _session(setup, sha, *, cls='Hyper', circuit='Fuji Speedway', space='S1', change=None, times=(),
             at='2026-11-01T10_00_00Z'):
    laps = [SimpleNamespace(comparable=True, recorded_lap_time_s=t) for t in times]
    return SimpleNamespace(file_sha256=sha, file_name=f'{sha}.duckdb', file_path=f'{sha}.duckdb', car_class=cls,
                           car_name='Test #1', circuit_id=circuit, track_layout=circuit, session_type='Practice',
                           session_date=at or '', data_status='VERIFIED_READY', laps=laps,
                           raw_metadata={'RecordingTime': at} if at else {}, car_setup=_carsetup(setup, space, change))


WIDE = {('CONTROLS', 'RearBrakeSetting'): 5, ('CONTROLS', 'TractionControlMapSetting'): 9,
        ('SUSPENSION', 'FrontAntiSwaySetting'): 1, ('SUSPENSION', 'RearAntiSwaySetting'): 7}
NEAR = {('SUSPENSION', 'RearAntiSwaySetting'): 3}                    # one setting away: a similar setup


def test_telemetry_compatibility_and_setup_link_are_separate_axes(setup):
    ran = _session(setup, 'a')
    ev = ses.setup_evidence(setup, [setup], [ran])
    assert ev == {'spaces': {'S1'}, 'circuits': {('Fuji Speedway', 'Fuji Speedway')}}

    def axes(session, correction=None):
        c = ses.recording_context(session, setup, ev, correction)
        return c['telemetry'], c['link']
    assert axes(ran) == ('compatible', 'exact_values')                     # identical values: still not "the file"
    assert axes(_session(setup, 'n', change=NEAR)) == ('compatible', 'near_values')          # a hypothesis
    assert axes(_session(setup, 'w', change=WIDE)) == ('compatible', 'different')
    assert axes(_session(setup, 'm', change=WIDE), {'svm_sha': setup.digest}) == ('compatible', 'declared')
    assert axes(ran, {'svm_sha': setup.digest}) == ('compatible', 'exact_values')            # values outrank a claim
    lmp2 = _session(setup, 'c', cls='LMP2_ELMS', circuit='Algarve International Circuit', space='S9')
    assert axes(lmp2)[0] == 'incompatible'
    assert dict(ses.recording_context(lmp2, setup, ev)['checks'])['class'] == 'mismatch'
    assert axes(_session(setup, 'd', circuit='Algarve International Circuit'))[0] == 'other_circuit'
    assert axes(_session(setup, 'e', space='S9', change=WIDE))[0] == 'incompatible'          # other model, same class
    unknown = _session(setup, 'f')
    unknown.car_setup = {}
    assert axes(unknown) == ('unknown', 'unknown')
    assert ses.class_matches('Hyper', 'Ferrari_499P Hypercar WEC2026') and ses.class_matches(
        'LMP2_ELMS', 'ELMS2026 LMP2_ELMS Oreca_07') and not ses.class_matches('GT3', 'Test_Car Hypercar')


def test_improvement_is_attributed_only_after_a_verified_order_with_exactly_the_planned_change(setup):
    parsed = ses.parse_sensations('Subvira en la entrada')
    change = ses.package(ses.propose(parsed['items'], setup, coach.validate_profile({})))[0]
    assert change['key'] == 'FrontAntiSwaySetting'
    ref = _session(setup, 'ref', times=[100.0, 100.2, 100.1, 100.3, 100.2], at='2026-11-01T10_00_00Z')
    fast = [99.2, 99.3, 99.1, 99.4, 99.3]
    applied = {('SUSPENSION', 'FrontAntiSwaySetting'): 3}
    m = ses.evaluate(ref, _session(setup, 'run', change=applied, times=fast, at='2026-11-01T11_00_00Z'),
                     [change], 'race')
    assert m['chronology'] == 'verified' and m['attributable'] and m['measure']['verdict'] == 'better'
    for at, block in (('2026-11-01T09_00_00Z', 'chronology_reversed'), (None, 'chronology_unknown'),
                      ('2026-11-01T10_00_00Z', 'chronology_unknown'), ('renamed', 'chronology_unknown')):
        m = ses.evaluate(ref, _session(setup, 'r2', change=applied, times=fast, at=at), [change], 'race')
        assert m['measure']['verdict'] == 'better' and not m['attributable'] and m['blocks'] == [block]
    m = ses.evaluate(ref, _session(setup, 'r3', times=fast, at='2026-11-01T11_00_00Z'), [change], 'race')
    assert m['applied'] == 0 and m['missing'] and m['blocks'] == ['changes_not_applied'] and not m['attributable']
    m = ses.evaluate(ref, _session(setup, 'r4', change={**applied, **NEAR}, times=fast, at='2026-11-01T11_00_00Z'),
                     [change], 'race')
    assert m['unplanned'] and 'other_changes' in m['blocks'] and not m['attributable']
    assert ses.evaluate(ref, _session(setup, 'x', circuit='Sebring'), [change], 'race')['reason'] == 'other_circuit'
    assert ses.evaluate(ref, _session(setup, 'y', space='S9'), [change], 'race')['reason'] == 'other_car'
    assert ses.evaluate(ref, ref, [change], 'race')['reason'] == 'same_recording'


def _page(view, tmp_path, sessions):
    view._session_panel._real_sessions = sessions
    view.load_setup(tmp_path / 'base.svm')
    return view._session


def _link(view, page, session):
    view._coach._paths = [session.file_path]                     # analysis already loaded: not rerun
    page._recording.setCurrentIndex(page._recording.findData(session.file_sha256))
    page._pick_recording()


def test_session_page_full_flow_with_provenance_persisted(setup, tmp_path, qapp):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        ref = _session(setup, 'ref', times=[100.0, 100.2, 100.1, 100.3, 100.2])
        other_car = _session(setup, 'lmp2', cls='LMP2_ELMS', circuit='Algarve International Circuit', space='S9')
        page = _page(view, tmp_path, [ref, other_car])
        assert page._recording.findData('lmp2') < 0                        # another car is never offered
        _link(view, page, ref)
        assert page._linked_context()[1]['link'] == 'exact_values'
        page._feel.setPlainText('Subvira en la entrada')
        page.interpret()
        page.plan_test()
        assert page.pending['reference']['link'] == 'exact_values'
        run = _session(setup, 'run', change={('SUSPENSION', 'FrontAntiSwaySetting'): 3},
                       times=[99.2, 99.3, 99.1, 99.4, 99.3], at='2026-11-01T11_00_00Z')
        view._session_panel._real_sessions = [ref, other_car, run]
        page._fill_recordings()
        _link(view, page, run)
        page.record_result()
        stored = ses.history(ses.load_log(page._log_path)[0], page._ctx())[0]['result']['measured']
        assert stored['attributable'] and stored['chronology'] == 'verified' and stored['applied'] == 1
        row = read_trials(view._journal)[0]
        assert row['subjective'] is True and row['evidence']['reference']['link'] == 'exact_values'
        assert row['evidence']['measured']['attributable'] is True
        # The Portimão LMP2 analysed in Diagnosis is never evidence, and Diagnosis proposes no .svm change from it.
        view._coach.result = {'file_sha256': 'lmp2', 'file': 'lmp2.duckdb'}
        page._on_analyzed()
        assert page._measured_result() is None and page._reference() is None
        assert view._coach.setup_link('lmp2')['telemetry'] == 'incompatible'
    finally:
        view.close()


def test_similar_setups_measure_but_never_decide_and_legacy_is_not_upgraded(setup, tmp_path, qapp):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        near = _session(setup, 'near', change=NEAR, times=[100.0] * 5)
        page = _page(view, tmp_path, [_session(setup, 'base'), near])
        _link(view, page, near)
        assert page._reference()['link'] == 'near_values'          # a valid telemetry reference, link kept as is
        page.relations = [{'status': 'contradicts'}]
        assert page._relations_for_proposal() == [None]             # measured, but it never blocks/raises an option
        legacy = {'status': 'measured', 'measure': {'verdict': 'better', 'delta_s': -0.5, 'noise_s': 0.1,
                                                    'base_laps': 5, 'cand_laps': 5, 'required': 3},
                  'applied': 1, 'missing': [], 'unplanned': [], 'caveats': [], 'run': {'file': 'old.duckdb'}}
        shown = page._measured_text(legacy)                         # a record from before this rule
        assert 'descriptivo' in shown or 'descriptive' in shown
        line = page._memory_line({'changes': [], 'created': '2026-11-01', 'objective': 'race',
                                  'result': {'verdict': 'better', 'decision': 'keep', 'measured': legacy}})
        assert 'SUBJETIVO' in line or 'SUBJECTIVE' in line
    finally:
        view.close()


def test_where_said_before_the_symptom_belongs_to_it():
    item, = ses.parse_sensations('En la curva 3 lenta, saliendo, patina la trasera al acelerar.')['items']
    assert (item['symptom'], item['phases'], item['speed'], item['corners']) == ('traction', ['exit'], 'low', ['C3'])
    item, = ses.parse_sensations('Sobrevira saliendo de la curva 12 rapida')['items']
    assert (item['phases'], item['speed'], item['corners']) == (['exit'], 'high', ['C12'])


def test_tiers_back_a_change_only_with_a_measured_symptom_and_an_attributable_improvement():
    o = {'blocked': None, 'previous': []}
    assert ses.tier(o, None) == ses.tier(o, {'status': 'agrees'}) == 'exploratory'
    o['previous'] = [{'attributed': 'better'}]
    assert ses.tier(o, None) == 'exploratory' and ses.tier(o, {'status': 'agrees'}) == 'backed'
    assert ses.tier(dict(o, blocked='feedback_contradicts'), {'status': 'agrees'}) == 'blocked'
    m = {'status': 'measured', 'attributable': True, 'measure': {'verdict': 'better'}}
    assert ses._attributed({'result': {'measured': m}, 'changes': [{}]}) == 'better'
    assert ses._attributed({'result': {'measured': m}, 'changes': [{}, {}]}) is None        # a package: no single cause
    assert ses._attributed({'result': {'measured': dict(m, attributable=False)}, 'changes': [{}]}) is None
    assert ses._attributed({'result': {'verdict': 'better', 'measured': None}, 'changes': [{}]}) is None  # driver only
