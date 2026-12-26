"""ENGINEER-V5: the driver's declared preferences (per corner speed, a general suspension preference with circuit
exceptions), recommendations ordered by evidence first and preference second, what was learnt (per change, per area,
under which conditions) reused later, short tests as descriptive legs, and the knowledge the Coach reads.
SYNTHETIC data (tmp_path); the real-copy demonstration is docs/ENGINEER_V5.md."""
import json
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import engineer_v3 as v3
from stintoryx.engineering import engineer_v4 as v4
from stintoryx.engineering import race_engineer_coach as coach
from tests.test_engineer_v4 import qapp  # noqa: F401 (fixture)


# ------------------------------------------------------------------------------------------------ declared preferences
def test_the_profile_keeps_only_valid_declared_preferences(tmp_path):
    p = coach.validate_profile({'priorities': ['rotation', 'traction'], 'focus': {'rotation': 'high', 'traction': 'x',
                                                                                 'mid_stability': 'low'},
                                'stiffness': 'soft', 'stiffness_except': ['Sebring', 'Sebring', 3, ' ']})
    assert p['focus'] == {'rotation': 'high'}                  # an unchosen priority or an unknown speed: dropped
    assert p['stiffness'] == 'soft' and p['stiffness_except'] == ['Sebring']
    assert coach.validate_profile({'stiffness_except': ['Sebring']})['stiffness_except'] == []   # no preference: no exception
    old = coach.validate_profile({'priorities': ['traction']})            # an older profile: nothing invented
    assert old['focus'] == {} and old['stiffness'] is None
    assert coach.load_profile(tmp_path / 'none.json')['focus'] == {}


def test_a_general_preference_holds_except_where_declared_and_a_circuit_preference_wins():
    prof = coach.validate_profile({'priorities': ['rotation', 'mid_stability', 'braking_confidence', 'traction'],
                                   'focus': {'rotation': 'high', 'mid_stability': 'low'},
                                   'stiffness': 'soft', 'stiffness_except': ['Sebring']})
    fuji = v4.preferences(prof, 'Fuji Speedway')
    assert fuji['areas'] == {'rotation': 'high', 'stability': 'low', 'braking': None, 'traction': None}
    assert (fuji['stiffness'], fuji['stiffness_from']) == ('soft', 'profile')
    seb = v4.preferences(prof, 'Sebring International Raceway')
    assert seb['stiffness_from'] == 'excepted' and seb['excepted'] == 'Sebring'
    assert v4.preferences(prof, 'Fuji Speedway', {'stiffness': 'stiff'})['stiffness_from'] == 'track'
    said = v4.preferences(None, 'Fuji', said={'areas': ['rotation'], 'area_speed': {'rotation': 'low'}})
    assert said['areas'] == {'rotation': 'low'}


def test_the_chat_keeps_each_corner_speed_with_its_area():
    got = v4.intake('Quiero más rotación en curvas rápidas y más estabilidad en curvas lentas')
    assert got['areas'] == ['rotation', 'stability'] and got['area_speed'] == {'rotation': 'high', 'stability': 'low'}
    assert v4.intake('Priorizo la tracción')['area_speed'] == {}


def _r(option, area, direction='softer', category='setup', tier='exploratory', item=0):
    return {'option': option, 'blocked': None, 'area': area, 'direction': direction, 'category': category,
            'tier': tier, 'item': item}


def test_preferences_only_break_ties_inside_the_same_evidence_and_never_hide_or_upgrade():
    opts = [{'key': k, 'section': 'S', 'direction': 'x', 'axle_paired': False} for k in 'ABCDE']
    prefs = v4.preferences(coach.validate_profile({'priorities': ['rotation'], 'focus': {'rotation': 'high'},
                                                   'stiffness': 'soft'}), 'Fuji')
    items = [{'speed': 'high'}, {'speed': 'low'}]
    recs = [_r(0, 'traction', 'stiffer'),                       # against the suspension preference
            _r(1, 'traction', 'stiffer', tier='backed'),        # against it, but backed by your tests: evidence first
            _r(2, 'rotation', 'more', item=1),                  # rotation, but in a slow corner
            _r(3, 'rotation', 'more'),                          # rotation in a fast corner: declared match
            _r(4, 'rotation', 'more', category='insufficient')]
    out = v4.annotate(recs, opts, {}, prefs=prefs, items=items)
    assert [r['option'] for r in out] == [1, 3, 2, 0, 4]
    by = {r['option']: r for r in out}
    assert by[3]['pref'] == ['area'] and by[3]['goal_area'] and by[2]['pref'] == ['area_other_speed']
    assert by[0]['pref'] == ['stiffness_against'] and by[1]['tier'] == 'backed' and by[0]['tier'] == 'exploratory'
    seb = v4.preferences(coach.validate_profile({'stiffness': 'soft', 'stiffness_except': ['Sebring']}), 'Sebring')
    assert v4.fit(_r(0, None, 'stiffer'), None, seb) == ['stiffness_excepted']
    unknown = v4.fit(_r(0, 'rotation', 'more'), None, prefs)
    assert unknown == ['area_speed_unknown']


def test_slow_corner_preference_does_not_promote_aero_above_a_comparable_mechanical_option():
    options = [{'key': key, 'section': 'S', 'direction': 'x', 'axle_paired': False}
               for key in ('RWSetting', 'RearAntiSwaySetting')]
    prefs = v4.preferences(None, 'Fuji', said={'areas': ['traction'], 'area_speed': {'traction': 'low'}})
    aero = _r(0, 'traction', 'more_rear_wing')
    mechanical = _r(1, 'stability', 'softer')
    ordered = v4.annotate([aero, mechanical], options, {}, prefs=prefs, items=[{'speed': 'low'}])
    assert [r['option'] for r in ordered] == [1, 0]
    assert ordered[1]['pref'] == ['area'] and ordered[1]['tier'] == 'exploratory'

    backed_aero = _r(0, 'traction', 'more_rear_wing', tier='backed')
    ordered = v4.annotate([mechanical, backed_aero], options, {}, prefs=prefs, items=[{'speed': 'low'}])
    assert ordered[0]['option'] == 0  # an evidence-backed option retains its tier


# ------------------------------------------------------------------------------------------------ learning and reuse
def _closed(sid, created, verdict, reports=None, short=False, attributed=None, run=None, conditions=''):
    aba = {'reports': reports or [], **({'short': {'rows': []}} if short else {})}
    measured = {'status': 'measured', 'kind': 'aba', 'run': {'sha': run or sid}, 'aba': aba,
                'attributable': attributed is not None, 'measure': {'verdict': attributed or 'not_measured'}}
    return {'id': sid, 'created': created, 'objective': 'race', 'setup': {'name': 'b.svm'}, 'conditions': conditions,
            'changes': [{'key': 'FrontAntiSway', 'section': 'FRONTLEFT', 'direction': 'softer', 'raw': '5'}],
            'result': {'verdict': verdict, 'decision': 'keep', 'measured': measured, 'applied': 'all'}}


def test_what_was_learnt_keeps_area_feelings_conditions_and_never_turns_a_short_test_into_a_measurement():
    mixed = [{'said': 'better', 'areas': ['braking'], 'text': 'frena mejor'},
             {'said': 'worse', 'areas': ['traction'], 'text': 'tracciona peor'}]
    book = v4.ledger([_closed('a', '2026-11-20', 'mixed', mixed, short=True, conditions='pista seca, 24 °C')])
    e = next(iter(book.values()))
    assert e['entries'][0]['feels'] == [['braking', 'better'], ['traction', 'worse']]
    assert e['entries'][0]['short'] and not e['entries'][0]['measured'] and e['status'] == 'subjective_only'
    (l,) = v4.lessons(book)
    assert l['lesson'] == 'mixed' and l['cls'] == 'subjective' and l['short'] and l['conditions'] == ['pista seca, 24 °C']
    later = v4.ledger([_closed('a', '2026-11-20', 'better'), _closed('b', '2026-11-21', 'better', attributed='better')])
    (l,) = v4.lessons(later)
    assert (l['lesson'], l['cls'], l['n']) == ('worked', 'measured', 2)
    (l,) = v4.lessons(v4.ledger([_closed('a', '1', 'worse')]))
    assert (l['lesson'], l['cls']) == ('failed', 'subjective')


def _seg(brakes, km, coast, overlap, lo, hi, dur=60.0):
    return {'segments': [{'duration_s': dur, 'coasting_share': coast, 'pedal_overlap_s': overlap,
                          'min_kmh': lo, 'max_kmh': hi}], 'count': 1, 'duration_s': dur,
            'distance_m': km * 1000, 'brake_events': brakes}


def test_short_tests_give_rates_and_are_never_attributable():
    cmp = v4.short_compare({'A': _seg(4, 2.0, 0.10, 0.6, 80, 250), 'B': _seg(6, 2.0, 0.05, 0.3, 85, 252), 'A2': None})
    rows = {r['metric']: r for r in cmp['rows']}
    assert rows['brakes_per_km']['A'] == 2.0 and rows['brakes_per_km']['B'] == 3.0 and rows['coast_pct']['B'] == 5.0
    assert rows['overlap_s_per_min']['A'] == 0.6 and cmp['legs']['A2'] is None and cmp['label'] == 'descriptive'
    assert v4.short_profile({'segments': [], 'distance_m': 0}) is None
    res = {'verdict': 'undecided', 'reasons': ['short_test'], 'segments': {}, 'clean': False, 'short': cmp}
    m = v3.measured_record(res, None, [{'key': 'k', 'target': 2}])
    assert not m['attributable'] and 'short_test' in m['blocks']


# ------------------------------------------------------------------------------------------------ the whole cycle
def test_cycle_diagnose_recommend_short_test_feel_keep_and_reuse(tmp_path, qapp, monkeypatch):
    from tests.test_engineer_v3 import _v3_view
    from stintoryx.ui.widgets.engineer_v3_texts import text
    view = _v3_view(tmp_path, monkeypatch)
    s, coach_page, p, cyc = view._session, view._coach_page, view._v3, view._cycle
    try:
        s._coach.profile = coach.validate_profile({'priorities': ['rotation', 'braking_confidence', 'traction'],
                                                   'focus': {'rotation': 'high'}, 'stiffness': 'soft',
                                                   'stiffness_except': ['Sebring']})
        coach_page.analyse_history()
        s._feel.setPlainText('Subvira en la entrada de las curvas rápidas')
        s.interpret()
        p.diagnose()                                                         # 1 · diagnosis, personalised order
        assert 'preferencias DECLARADAS aquí' in p._dossier.text() and 'en curvas rápidas' in p._dossier.text()
        assert any(r['pref'] for r in p.recs) and 'Tus preferencias (DECLARADO' in p._detail.text()
        p.prepare()                                                          # 2 · recommendation -> test
        assert p.to_session() and s.pending
        # two short tests of this context (no complete laps), already read by the Coach's short-test reader
        box = coach_page.short_tests
        a, b = (dict(coach_page.setup_link.sessions[0], file_sha256=sha, session_date=date, partial_segment_count=2)
                for sha, date in (('sa', '2026-11-26T10_00_00Z'), ('sb', '2026-11-26T10_30_00Z')))
        box.sessions, box.results = [b, a], {'sa': _seg(4, 2.0, 0.1, 0.6, 80, 250), 'sb': _seg(5, 2.0, 0.08, 0.4, 84, 251)}
        p.refresh()
        assert p._legs['B'].findData('sb') > 0 and 'PRUEBA CORTA' in p._legs['B'].itemText(p._legs['B'].findData('sb'))
        cyc.ask('Con el cambio rota mejor, pero con el cambio la tracción es peor')   # 3 · the driver's valuation
        for leg, sha in (('A', 'sa'), ('B', 'sb')):
            p._legs[leg].setCurrentIndex(p._legs[leg].findData(sha))
        p._legs['A2'].setCurrentIndex(0)
        p.evaluate()                                                         # 4 · analysis, descriptive
        assert p.result['verdict'] == 'undecided' and 'short_test' in p.result['reasons'] and p.result['short']
        assert 'DESCRIPTIVO' in p._aba.text() and text('v5.sm.brakes_per_km') in p._aba.text()
        assert not p.measured['attributable'] and 'short_test' in p.measured['blocks']
        s._verdict.setCurrentIndex(s._verdict.findData('mixed'))
        s._decision.setCurrentIndex(s._decision.findData('keep'))
        assert p.keep() and s.pending is None                                # 5 · learning
        stored = json.loads((tmp_path / 'race_engineer_sessions.json').read_text(encoding='utf-8'))['sessions'][0]
        assert stored['result']['measured']['aba']['short'] and not stored['result']['measured']['attributable']
        assert 'RESULTADO MIXTO' in p._learned.text() and 'prueba corta' in p._learned.text()
        # 6 · reuse: the next diagnosis shows it on the same change, and the Coach reads the same knowledge
        p.diagnose()
        tested = next(r for r in p.recs if r['knowledge'])
        assert tested['knowledge']['entries'][0]['feels'] and tested['knowledge']['status'] == 'subjective_only'
        notes = p.shared_notes()
        assert any(c == 'declared' for c, _t in notes) and any('RESULTADO MIXTO' in t for _c, t in notes)
        assert any('le dijiste al Ingeniero' in t for _c, t in notes)
        assert coach_page.engineer_notes == p.shared_notes
    finally:
        view.close()
        v4.publish(None)


def test_empty_exercises_say_what_to_do_and_pending_short_tests_are_counted(tmp_path, qapp, monkeypatch):
    from tests.test_engineer_v3 import _v3_view
    from stintoryx.ui.widgets.performance_coach_texts import TEXTS, text
    from stintoryx.ui.widgets.performance_lab_texts import TEXTS as LAB
    view = _v3_view(tmp_path, monkeypatch)
    coach_page = view._coach_page
    try:
        coach_page.analyse_history()
        coach_page._close_session()
        coach_page._show_drills_state()
        assert coach_page._drills_head.text() == text('drills.none', min=3)          # what to do, not a blank page
        box = coach_page.short_tests
        box.sessions, box.results = [{'file_sha256': 'x', 'file_name': 'x'}, {'file_sha256': 'y'}], {'y': {}}
        box.render()
        assert box._btn.text() == text('short.read_n', n=1)
        for cat in (TEXTS, LAB):                     # no step numbers or buttons of the old single page
            assert not any(' · ' in v and v[:1].isdigit() for v in cat['es-ES'].values())
            assert not any('2 · ' in v for lang in ('es-ES', 'en-US') for v in cat[lang].values())
            assert set(cat['es-ES']) == set(cat['en-US'])
    finally:
        view.close()


def test_monza_is_one_circuit_and_each_declared_match_counts():
    from stintoryx.core.race_identity import circuit_key, same_circuit
    assert same_circuit('Monza', 'Autodromo Nazionale Monza') is True and circuit_key('Monza') == 'monza'
    prefs = v4.preferences(coach.validate_profile({'priorities': ['rotation'], 'stiffness': 'soft'}), 'Monza')
    opts = [{'key': k, 'section': 'S', 'direction': 'x', 'axle_paired': False} for k in 'AB']
    out = v4.annotate([_r(0, 'rotation', 'more'), _r(1, 'rotation', 'softer')], opts, {}, prefs=prefs)
    assert [r['option'] for r in out] == [1, 0] and out[0]['pref'] == ['area', 'stiffness_with']
