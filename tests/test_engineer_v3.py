"""ENGINEER-V3: style, physical diagnosis, recommendations, protocols and A/B/A. SYNTHETIC data (tmp_path); the
real-data run is the documented demonstration."""
import json
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import engineer_v3 as v3
from stintoryx.engineering import race_engineer_session as ses

IDENT = {'car': 'AF Corse 2026 #83:WEC', 'car_class': 'Hyper', 'layout': 'Fuji Speedway', 'circuit': 'Fuji Speedway'}


# ------------------------------------------------------------------------------------------------ style
def test_a_declared_style_keeps_its_history_and_never_overwrites_a_damaged_file(tmp_path):
    path = tmp_path / 'style.json'
    a = v3.declare_style('Piloto', False, {'braking': 'trail', 'rotation': 'pointy'}, 'me gusta que gire', path)
    b = v3.declare_style('Piloto', False, {'braking': 'straight_line'}, path=path)
    v3.declare_style('Ana', False, {'tyres': 'protect'}, path=path)
    data, err = v3.load_style(path)
    assert err is None and [e['id'] for e in v3.style_history(data, ' piloto ')] == [a['id'], b['id']]
    assert v3.current_style(data, 'Piloto') == {'braking': 'straight_line'} and a['note'] == 'me gusta que gire'
    for bad in ({'braking': 'late'}, {'unknown': 'x'}, {}):
        with pytest.raises(ValueError):
            v3.declare_style('Piloto', False, bad, path=path)
    with pytest.raises(ValueError, match='demo'):
        v3.declare_style('Piloto', True, {'braking': 'trail'}, path=path)
    path.write_text('{roto', encoding='utf-8')
    with pytest.raises(ValueError):
        v3.declare_style('Piloto', False, {'braking': 'trail'}, path=path)
    assert path.read_text(encoding='utf-8') == '{roto'


def test_measured_traits_come_from_the_lab_and_are_labelled_calculated():
    from tests.test_performance_lab import prof, synth
    profiles = [prof(synth(n, bp=(560.0 + s, 1580.0))) for n, s in enumerate([0, 10, 20, 5, 15], 1)]
    traits = {t['key']: t for t in v3.measured_traits(profiles, {'sha': 's', 'file': 'f', 'date': 'd'})}
    assert traits['brake_spread_m']['value'] > 0 and traits['brake_spread_m']['cls'] == 'calculated'
    assert traits['rebrake_share']['value'] == 0 and traits['release_to_gas_s']['source']['sha'] == 's'
    assert v3.measured_traits(profiles[:2]) == []


def test_a_style_flags_options_whose_risk_takes_away_what_it_asks_for():
    assert v3.style_notes({'rotation': 'pointy'}, {'risk': 'mid_understeer'}) == [('rotation', 'pointy')]
    assert v3.style_notes({'rotation': 'stable'}, {'risk': 'mid_understeer'}) == []


# ------------------------------------------------------------------------------------------------ diagnosis
def _items(words):
    return ses.parse_sensations(words)['items']


LAB = {'top': [{'seg': 'Z1', 'assoc': 'undetermined', 'r': None,
                'corr': [{'metric': 'brake_m', 'rho': -0.8, 'n': 20, 'validated': True, 'fast': 600, 'slow': 580}]},
               {'seg': 'Z4', 'assoc': 'lap_order', 'r': 0.7, 'corr': []}],
       'rows': [{'seg': 'S0'}, {'seg': 'Z1'}, {'seg': 'Z4'}]}


@pytest.mark.parametrize('words, rel, lab, category', [
    ('subvira en la entrada', 'agrees', None, 'setup'),
    ('subvira en la entrada', 'contradicts', None, 'insufficient'),
    ('subvira en la entrada', None, None, 'insufficient'),
    ('subvira en la entrada con neumáticos fríos', 'agrees', None, 'conditions'),
    ('subvira en la entrada', 'agrees', LAB, 'driving'),                 # fast laps brake later in Z1 (entry metric)
    ('sobrevira a la salida', 'agrees', {'top': [LAB['top'][1]]}, 'conditions'),   # the only segment follows the order
    ('sobrevira a la salida', 'agrees', LAB, 'setup'),               # one of two segments evolving: not the session
    ('subvira en la entrada', None, {'top': [dict(LAB['top'][0], assoc='lap_order')]}, 'conditions'),  # its corr ignored
    ('sobrevira a la salida', 'agrees', {'top': [LAB['top'][0]]}, 'setup'),        # an entry correlation: not exit
])
def test_each_sensation_gets_a_category_from_the_evidence(words, rel, lab, category):
    items = _items(words)
    d = v3.diagnose(items, [{'status': rel}] if rel else [None], [], lab)
    assert d[0]['category'] == category
    assert d[0]['evidence'][0][0] == 'subjective'                      # the sensation is never measured
    assert all(seg not in d[0]['segments'] for seg in d[0]['evolving'])   # an evolving segment is never a test target
    if category == 'driving':
        assert any(e[0] == 'correlation' and e[2]['seg'] == 'Z1' for e in d[0]['evidence']) and 'Z1' in d[0]['segments']


# ------------------------------------------------------------------------------------------------ recommendations
def _option(code='understeer_entry', key='RearBrakeSetting', raw='21', risk='entry_stability', target=22, tier='exploratory',
            blocked=None, item=0):
    return {'item': item, 'code': code, 'key': key, 'section': 'CONTROLS', 'raw': raw, 'annotation': '52.3:47.7',
            'direction': 'bias_rearward', 'risk': risk, 'tier': tier, 'blocked': blocked, 'conflicts': [], 'notes': [],
            'mapping': {'status': 'verified_quantity', 'target_raw': target}, 'previous': []}


def test_limits_come_from_the_recorded_range_and_block_a_target_outside_it():
    cs = {'values': {'VM_BRAKE_BALANCE': [21, '52.3:47.7', 0, 28]}}
    assert v3.limits(_option(target=22), cs)['status'] == 'inside'
    assert v3.limits(_option(target=28), cs)['status'] == 'at_limit'
    assert v3.limits(_option(target=29), cs)['status'] == 'outside'
    assert v3.limits(_option(target=22), {'values': {}})['status'] == 'unknown'            # never invented
    assert v3.limits(_option(target=None), cs)['status'] == 'no_target'                    # no verified step: no number
    d = [{'item': 0, 'category': 'setup', 'options': [0], 'segments': []}]
    rec = v3.recommend(d, [_option(target=29)], car_setup=cs)
    assert rec[0]['blocked'] == 'outside_range'


def test_recommendations_are_prioritised_and_carry_objective_effect_risk_support_and_refutation():
    cs = {'values': {'VM_BRAKE_BALANCE': [21, '52.3:47.7', 0, 28], 'VM_FRONT_ANTISWAY': [3, 'P4', 0, 8]}}
    opts = [_option(item=0), _option(item=1, key='FrontAntiSwaySetting', raw='3', target=2, risk='slower_response'),
            _option(item=2, code='oversteer_exit', key='TractionControlMapSetting', raw='5', risk='power_cut')]
    diag = [{'item': 0, 'category': 'driving', 'options': [0], 'segments': ['Z1']},
            {'item': 1, 'category': 'setup', 'options': [1], 'segments': []},
            {'item': 2, 'category': 'conditions', 'options': [2], 'segments': []}]
    rec = v3.recommend(diag, opts, style={'rotation': 'pointy'}, car_setup=cs)
    assert [r['category'] for r in rec] == ['setup', 'driving', 'conditions'] and rec[0]['priority'] == 1
    top = rec[0]
    assert top['param'] == 'FrontAntiSwaySetting' and top['limits']['status'] == 'inside'
    assert top['effect'] == {'metric': 'min_kmh', 'direction': 'higher'} and top['area'] == 'rotation'
    assert 'aba_segment_better' in top['support'] and 'aba_segment_worse' in top['refute']
    assert top['style'] == [('rotation', 'pointy')]                  # its risk (slower response) works against it
    assert rec[2]['limits']['status'] == 'unknown'                    # TC not in this CarSetup: LMU's menu decides


# ------------------------------------------------------------------------------------------------ protocols
def test_protocols_are_short_or_complete_and_watch_the_lab_segments_of_their_phase():
    p = v3.protocol('braking', LAB)
    assert p['laps'] == 3 and p['legs'] == ('A', 'B', 'A2') and p['segments'] == ['Z1']
    assert v3.protocol('traction', LAB, kind='full')['laps'] == 5
    assert v3.protocol('traction', LAB)['segments'] == ['Z1', 'Z4']   # no exit correlation: every segment
    assert v3.protocol('apex', None, kind='full', objective='qualifying')['laps'] == 3
    with pytest.raises(ValueError):
        v3.protocol('rotations', LAB)


# ------------------------------------------------------------------------------------------------ A/B/A
def _leg(date, setup, weather='Despejado', changed=(), circuit='Fuji Speedway'):
    return {'identity': dict(IDENT, circuit=circuit), 'type': 'Practice', 'weather': weather, 'setup': setup,
            'setup_changed': list(changed), 'date': date}


LEGS = {'A': _leg('2026-11-01T10', 'base'), 'B': _leg('2026-11-01T11', 'cand'), 'A2': _leg('2026-11-01T12', 'base')}


def _times(a, b, a2, n=5):
    return {'Z1': {'A': [a] * n, 'B': [b] * n, 'A2': [a2] * n}}


@pytest.mark.parametrize('times, feel, verdict', [
    (_times(13.30, 13.10, 13.32), 'better', 'supports'),
    (_times(13.30, 13.10, 13.32), None, 'supports'),
    (_times(13.30, 13.10, 13.32), 'worse', 'undecided'),           # data says better, the driver says worse
    (_times(13.30, 13.50, 13.32), None, 'contradicts'),
    (_times(13.30, 13.31, 13.32), 'worse', 'contradicts'),         # nothing measured, the driver felt it worse
    (_times(13.30, 13.10, 13.12), 'better', 'undecided'),          # A2 drifted to B: session evolution, not the change
    (_times(13.30, 13.10, 13.32, n=2), 'better', 'undecided'),     # too few laps
])
def test_aba_needs_b_to_beat_both_a_legs_beyond_noise_and_drift(times, feel, verdict):
    r = v3.aba(LEGS, times, feel)
    assert r['verdict'] == verdict
    if verdict == 'supports':
        assert r['clean'] and r['segments']['Z1']['margin'] >= 0.05


@pytest.mark.parametrize('legs, why', [
    (dict(LEGS, A2=_leg('2026-11-01T12', 'other')), 'not_reverted'),
    (dict(LEGS, B=_leg('2026-11-01T11', 'base')), 'nothing_changed'),
    (dict(LEGS, B=_leg('2026-11-01T11', 'cand', weather='Lluvia')), 'weather'),
    (dict(LEGS, B=_leg('2026-11-01T11', 'cand', changed=['VM_BRAKE_BALANCE'])), 'setup_changed'),
    (dict(LEGS, B=_leg('2026-11-01T11', 'cand', circuit='Other GP')), 'identity'),   # the circuit is part of the identity
    (dict(LEGS, A=_leg('2026-11-01T13', 'base')), 'order'),
    ({k: v for k, v in LEGS.items() if k != 'A2'}, 'missing_leg'),
])
def test_an_unclean_aba_never_decides(legs, why):
    r = v3.aba(legs, _times(13.30, 13.10, 13.32), 'better')
    assert r['verdict'] == 'undecided' and why in r['reasons'] and not r['clean']


def test_the_planned_change_must_be_really_applied_and_reverted():
    ab = {'status': 'measured', 'missing': ['RearBrakeSetting [CONTROLS]'], 'unplanned': [], 'chronology': 'verified'}
    r = v3.aba(LEGS, _times(13.30, 13.10, 13.32), 'better', ab=ab)
    assert r['verdict'] == 'undecided' and 'ab_changes' in r['reasons']
    ba = {'status': 'measured', 'missing': [], 'unplanned': ['VM_REAR_WING: 3 -> 4'], 'chronology': 'verified'}
    assert 'ba_changes' in v3.aba(LEGS, _times(13.30, 13.10, 13.32), None, ba=ba)['reasons']


def test_the_aba_record_is_attributable_only_for_one_clean_change():
    good = v3.aba(LEGS, _times(13.30, 13.10, 13.32), 'better')
    ab = {'status': 'measured', 'measure': {'verdict': 'same'}, 'attributable': False, 'missing': [], 'unplanned': []}
    ba_ok = {'status': 'measured', 'missing': [], 'unplanned': []}
    m = v3.measured_record(good, ab, [{'key': 'RearBrakeSetting', 'target': 4}], ba=ba_ok)
    assert m['attributable'] and m['measure']['verdict'] == 'better' and m['measure']['basis'] == 'aba_segments'
    assert m['ab_measure'] == {'verdict': 'same'} and m['kind'] == 'aba'
    # the Guided session's existing rule then sees this change as tested and better
    session = {'changes': [{'key': 'RearBrakeSetting', 'target': 4}], 'result': {'measured': m}}
    assert ses._attributed(session) == 'better'
    assert not v3.measured_record(good, ab, [{'key': 'a', 'target': 1}, {'key': 'b', 'target': 1}],
                                  ba=ba_ok)['attributable']                                  # a package: no
    unverified = v3.measured_record(good, None, [{'key': 'a'}])                           # no A->B setup check
    assert not unverified['attributable'] and 'not_verified' in unverified['blocks']
    unclean = v3.aba(dict(LEGS, A2=_leg('2026-11-01T12', 'other')), _times(13.30, 13.10, 13.32), 'better')
    assert not v3.measured_record(unclean, ab, [{'key': 'a'}])['attributable']


# ------------------------------------------------------------------------------------------------ interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _v3_view(tmp_path, monkeypatch):
    """The Coach + Lab view of PERFORMANCE-COACH-02's tests (SYNTHETIC catalogue, stints and D1 laps) with a SYNTHETIC
    Fuji Base .svm loaded in the Guided session."""
    from tests import test_performance_lab as lab_tests
    from tests.test_race_context import _setup
    monkeypatch.setitem(lab_tests.SHIFT, 'a3', list(lab_tests.SHIFT['a1']))     # A2 drives like A (no drift)
    view = lab_tests._lab_view(tmp_path, monkeypatch)
    _setup(tmp_path)
    view.set_folder(tmp_path)
    view.load_setup(tmp_path / 'base.svm')
    view._session._driver.setText('Piloto')
    view._session.refresh_setup()
    return view


def test_engineer_v3_cycle_diagnose_propose_prepare_aba_keep(tmp_path, qapp, monkeypatch):
    from stintoryx.ui.widgets.engineer_v3_texts import text
    view = _v3_view(tmp_path, monkeypatch)
    s, coach, p = view._session, view._coach_page, view._v3
    try:
        assert p.diagnose() == [] and p._diag.text() == text('need_read')
        coach.analyse_history()
        coach.analyse_session(0)
        coach.lab.analyse()
        s._feel.setPlainText('Subvira en la entrada')
        s.interpret()
        diag = p.diagnose()                                              # 1 · Diagnosticar
        assert diag and diag[0]['category'] == 'insufficient'            # no linked recording, 6 laps: no correlation
        assert text('lab_on', file='a1.duckdb', n=6) == p._lab.text() and 'SUBJETIVO' in p._diag.text()
        assert p.recs and p.recs[0]['priority'] == 1 and 'Rango real' in p._detail.text()   # Proponer
        proto = p.prepare()                                              # 2 · Preparar prueba
        assert proto['legs'] == ('A', 'B', 'A2') and proto['laps'] == 3 and 'A2' in p._proto.text()
        assert p.to_session() and s.pending and len(s.pending['changes']) == 1
        rows = coach.rows                                                # 3 · Evaluar A/B/A (B carries the change)
        rows[1]['setup'] = 'candidate'
        for leg, k in (('A', 0), ('B', 1), ('A2', 2)):
            p._legs[leg].setCurrentIndex(p._legs[leg].findData(rows[k]['sha']))
        p._feel.setCurrentIndex(p._feel.findData('better'))
        p.evaluate()
        assert p.result['verdict'] == 'supports' and p.result['segments']['Z1']['verdict'] == 'better'
        assert p.result['segments']['Z2']['verdict'] == 'same' and text('aba.supports') in p._aba.text()
        s._verdict.setCurrentIndex(s._verdict.findData('better'))         # 4 · Conservar
        s._decision.setCurrentIndex(s._decision.findData('keep'))
        assert p.keep() and s.pending is None
        stored = json.loads((tmp_path / 'race_engineer_sessions.json').read_text(encoding='utf-8'))['sessions'][0]
        m = stored['result']['measured']
        assert m['kind'] == 'aba' and m['measure']['verdict'] == 'better' and m['aba']['verdict'] == 'supports'
        # the History catalogue is not loaded here: which setting changed is not verified -> never attributed
        assert not m['attributable'] and 'not_verified' in m['blocks'] and ses._attributed(stored) is None
        assert 'A/B/A' in p._status.text() or p._status.text() == text('kept')
    finally:
        view.close()


def test_the_style_is_declared_with_history_and_never_in_demo(tmp_path, qapp, monkeypatch):
    from stintoryx.ui.widgets.engineer_v3_texts import text
    view = _v3_view(tmp_path, monkeypatch)
    p = view._v3
    try:
        p._style['braking'].setCurrentIndex(p._style['braking'].findData('trail'))
        assert p.save_style() == {'braking': 'trail'}
        p._style['rotation'].setCurrentIndex(p._style['rotation'].findData('stable'))
        assert p.save_style() == {'braking': 'trail', 'rotation': 'stable'}
        data, _ = v3.load_style(tmp_path / 'race_driver_style.json')
        assert len(v3.style_history(data, 'Piloto')) == 2 and text('style_hist', n=2, date=data['entries'][-1]['at'][:10]) \
            in p._style_info.text()
        view._session._demo.setChecked(True)
        assert p.save_style() is None and text('err.demo') in p._status.text()
    finally:
        view.close()


def test_an_unclean_aba_in_the_interface_decides_nothing(tmp_path, qapp, monkeypatch):
    view = _v3_view(tmp_path, monkeypatch)
    p, coach = view._v3, view._coach_page
    try:
        coach.analyse_history()
        p.refresh()
        rows = coach.rows                                                # every leg on the same setup
        for leg, k in (('A', 0), ('B', 1), ('A2', 2)):
            p._legs[leg].setCurrentIndex(p._legs[leg].findData(rows[k]['sha']))
        p.evaluate()
        assert p.result['verdict'] == 'undecided' and 'nothing_changed' in p.result['reasons']
        p._legs['B'].setCurrentIndex(0)
        assert p.evaluate()['reasons'] == ['missing_leg']
    finally:
        view.close()


@pytest.mark.parametrize('size', [(2560, 1440), (3840, 2160)])
def test_engineer_v3_fits_at_1440p_and_4k(tmp_path, qapp, monkeypatch, size):
    view = _v3_view(tmp_path, monkeypatch)
    try:
        view.resize(*size)
        view.show()
        view._open_engineer_page('session')
        qapp.processEvents()
        assert view.height() <= size[1]
        p = view._v3
        assert p.minimumSizeHint().width() <= 1500
        for b in (p._btn_diag, p._btn_prep, p._btn_aba, p._btn_keep, p._btn_style):
            assert b.width() >= b.minimumSizeHint().width()
    finally:
        view.close()
