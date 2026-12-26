"""STRATEGY-V3: endurance strategy from verified race history. SYNTHETIC LMU analyses (identified as such); the real
history is the demonstration. Covers the evidence units, resumed races, the candidates and their feasibility, the
paired comparison, freezing into COMPETITION-CENTER-02 and the chain-aware evaluation."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.strategy import strategy_v3 as sv  # noqa: E402

UTC0 = 1795031180


def _race(utc, laps=40, stops=(13, 26), pace=90.0, fuel=2.0, ve=3.0, file='r.xml', vehicle='Car #7', model='Oreca 07',
          finish='Finished Normally', start_et=72.4, redrive=None, loss=70.0):
    """A SYNTHETIC analysed LMU result. `redrive=(from_lap, delta_s)`: laps from there driven at another pace
    (another attempt after a reload: same lap numbers, other times and session starts)."""
    rows, et, fuel_lvl, ve_lvl, stint = [], start_et, 100.0, 100.0, 1
    stints, first = [], 1
    for n in range(1, laps + 1):
        t = pace + (8.0 if n == 1 else 0.0) + (redrive[1] if redrive and n >= redrive[0] else 0.0) + n * 0.001
        out = n - 1 in stops
        used_f, used_v = (fuel * 1.5, ve * 1.5) if n == 1 else (fuel, ve)
        if out:                                     # the out-lap: refilled to 100 %, its 'used' includes the refill
            fuel_lvl, ve_lvl = 100.0 - fuel, 100.0 - ve
            uf, uv = -60.0, None
        else:
            fuel_lvl, ve_lvl = fuel_lvl - used_f, ve_lvl - used_v
            uf, uv = used_f, used_v
        if n in stops:
            t += 25.0                               # in-lap
        if out:
            t += 45.0
        rows.append({'lap': n, 'time_s': round(t, 4), 'et_start': round(et, 4), 'et': round(et + t, 4), 'pit': n in stops,
                     'out': out, 'p': 1, 'cp': 1, 'fuel_pct': round(fuel_lvl, 2), 'fuel_used_pct': uf,
                     've_pct': round(ve_lvl, 2), 've_used_pct': uv, 'wear_pct': 0.0, 'compound': 'Medium'})
        et += t
        if n in stops or n == laps:
            stints.append({'n': stint, 'first': first, 'last': n, 'laps': n - first + 1, 'trend_s_per_lap': 0.01,
                           'compound': 'Medium'})
            stint, first = stint + 1, n + 1
    return {'race': {'file': file, 'path': f'X:/results/{file}', 'session': 'Race', 'start_utc': utc, 'start_source': 'xml_session', 'car': model,
                     'vehicle': vehicle, 'track': 'Algarve International Circuit', 'course': 'Algarve GP', 'car_class': 'LMP2', 'minutes': None,
                     'time': '2026/11/20 10:00:00'},
            'laps': rows, 'stints': stints, 'stops': [{'lap': s, 'loss_s': loss + k} for k, s in enumerate(stops)],
            'summary': {'finish': finish, 'laps': laps, 'stops': len(stops), 'median_lap_s': pace},
            'strategy': {'lines': []}, 'events': []}


def test_each_value_is_taken_on_its_own_unit():
    ev = sv.race_evidence(_race(UTC0))
    assert len(ev['pace_s']) == 40 - 1 - 2 - 2                     # lap 1, two in-laps, two out-laps out
    assert set(ev['fuel_pct']) == {2.0} and set(ev['ve_pct']) == {3.0}   # the out-lap's refill is never consumption
    assert ev['stint_laps'] == [13, 13, 14] and len(ev['stops']) == 2
    assert ev['stops'][0]['fuel_added_pct'] == pytest.approx(100.0 - (100 - 2 * 1.5 - 12 * 2.0), abs=0.01)
    assert ev['start_extra'] == {'fuel': 1.0, 've': 1.5}            # lap 1 over a median lap: CALCULATED
    assert [l['kind'] for l in ev['loads']] == ['start', 'service', 'service']   # joint loads, never mixed


def test_a_resumed_race_counts_once_by_its_final_result_and_copies_never_tie():
    a = _race(UTC0, file='a.xml', laps=30, stops=(13,))
    b = _race(UTC0 + 86400, file='b.xml', laps=40, redrive=(20, 1.5))      # reload of the lap-19 save
    copy_b = dict(b, race=dict(b['race'], file='b_copy.xml'))
    other = _race(UTC0 + 3600, file='o.xml', start_et=500.0)              # another race: other session clock
    items = sv.evidence_from_results({'a.xml': a, 'b.xml': b, 'b_copy.xml': copy_b, 'o.xml': other})
    chain = next(i for i in items if 'a.xml' in i['files'])
    assert chain['final'] == 'b.xml' and chain['copies'] == ['b_copy.xml'] and 'evidence' in chain
    assert max(chain['evidence']['pace_s']) > 91.0                          # B's re-driven laps, not A's replaced
    p = sv.parameters(items)
    assert p['pace_s']['races'] == 2 and len(p['races']) == 2


def test_an_incomplete_read_or_few_laps_keeps_a_race_out():
    a = _race(UTC0)
    assert sv.evidence_from_results({'a.xml': a}, incomplete='unreadable')[0]['excluded'] == 'unreadable'
    assert sv.evidence_from_results({'s.xml': _race(UTC0, laps=8, stops=())})[0]['excluded'] == 'few_laps'


def test_one_stop_gives_no_range_for_the_loss():
    p = sv.parameters(sv.evidence_from_results({'a.xml': _race(UTC0, stops=(20,))}))
    assert p['stop_loss_s']['kind'] == 'insufficient' and p['stop_loss_s']['low'] is None
    assert p['pace_s']['kind'] == 'measured' and p['pace_s']['sample'] == 'lap'


def _params(pace=(89.0, 90.0, 91.0), fuel=(1.6, 2.0, 4.1), ve=None, loss=(60.0, 70.0, 80.0), refill=(1.0, 50.0, 100.0),
            trend=(-0.01, 0.0, 0.02)):
    def p(v, kind='measured', unit='%', sample='lap'):
        if v is None:
            return {'kind': 'na', 'unit': unit, 'sample': sample, 'base': None, 'low': None, 'high': None, 'n': 0,
                    'races': 0}
        return {'kind': kind, 'unit': unit, 'sample': sample, 'low': v[0], 'base': v[1], 'high': v[2], 'n': 50,
                'races': 2}
    out = {'pace_s': p(pace, unit='s'), 'fuel_pct': p(fuel), 've_pct': p(ve),
           'stop_loss_s': p(loss, 'calculated', 's', 'stop'),
           'refill_fuel_pct': p(refill, 'estimated', '%', 'stop'), 'refill_ve_pct': p(refill if ve else None),
           'trend_s_per_lap': p(trend, 'calculated', 's/lap', 'stint'), 'stint_laps': p(None),
           'start_extra_fuel_pct': p(None), 'start_extra_ve_pct': p(None), 'loads': [], 'minutes': None,
           'tyre_wear': 'na', 'identity': ('Oreca 07', 'Algarve International Circuit', 'Algarve GP'), 'races': []}
    return out


def test_the_first_robust_plan_is_always_a_candidate():
    """Review counterexample: 100 laps, 50 per stint at base use, 24 at high use: 1 stop at base, 4 needed at high."""
    alts = sv.alternatives(_params(fuel=(1.0, 2.0, 4.1)), {'laps': 100, 'fuel_budget_pct': 100.0})
    stops = sorted({a['stops'] for a in alts})
    assert stops[0] <= 1 and any(a['feasible'] == 'robust' and a['distribution'] == 'balanced' for a in alts)
    first_robust = min(a['stops'] for a in alts if a['feasible'] == 'robust')
    assert first_robust == 4 and max(stops) == 5


def test_a_plan_only_feasible_at_low_use_is_marked_so():
    alts = sv.alternatives(_params(fuel=(1.0, 2.0, 2.5)), {'laps': 100, 'fuel_budget_pct': 100.0})
    one = next(a for a in alts if a['stops'] == 0 and a['distribution'] == 'balanced')
    assert one['feasible'] == 'low_only'                         # 100 laps x 1.0 % fits; x 2.0 % does not
    assert one['id'] not in [a['id'] for a in sv.compare(alts, {'laps': 100})['ranked']]   # never ranked


def test_a_timed_race_counts_its_laps_with_its_own_stops():
    """Review counterexample: 3600 s at 90 s and two stops of 75 s: 39 laps, not 40 (the simulator's last-lap rule)."""
    assert sv.laps_in(60, 90.0, 2, 75.0) == 39 and sv.laps_in(60, 90.0, 0, 0.0) == 40
    assert sv.laps_in(60, 90.0, 0, 0.0) == 40 and sv.laps_in(61.5, 90.0, 0, 0.0) == 41   # exact multiple: no extra lap


def test_the_comparison_is_paired_at_the_same_corner():
    """Review counterexample: absolute ranges overlap, yet one stop wins by 60-80 s at every common corner."""
    prep = sv.prepare(_params(fuel=(1.9, 2.0, 2.1), loss=(60.0, 70.0, 80.0)), {'laps': 100, 'fuel_budget_pct': 100.0})
    alts = {a['id']: a for a in prep['alternatives']}
    assert prep['best'] == 's1-balanced-e0-t0'
    two = alts['s2-balanced-e0-t0']
    assert two['vs_best']['relation'] == 'tradeoff' or two['vs_best']['relation'] == 'worse'
    assert two['vs_best']['diffs'] == [60.0, 80.0]


def test_a_slower_but_more_robust_plan_is_a_tradeoff():
    prep = sv.prepare(_params(fuel=(1.9, 1.95, 2.05)), {'laps': 100, 'fuel_budget_pct': 100.0})
    alts = {a['id']: a for a in prep['alternatives']}
    best = alts[prep['best']]
    assert best['feasible'] == 'tight' and best['stops'] == 1
    assert any(a['feasible'] == 'robust' and (a.get('vs_best') or {}).get('relation') == 'tradeoff'
               for a in prep['alternatives'])


def test_nothing_is_ranked_on_a_metric_that_does_not_exist():
    params = _params(fuel=(1.9, 2.0, 2.1), ve=(2.9, 3.0, 3.1))
    target = {'laps': 100, 'fuel_budget_pct': 100.0, 've_budget_pct': 100.0, 'tyre_limit_laps': 60}
    alts = sv.alternatives(params, target, savings=(5,), tyre_every=(1, 2))
    saving = [a for a in alts if a['saving_pct']]
    tyres = [a for a in alts if a['tyre_every']]
    assert saving and all(not a['timed'] for a in saving)
    assert all('saving_cost_na' in a['why'] for a in saving if a['feasible'] != 'infeasible')
    assert tyres and all(not a['timed'] for a in tyres)
    declared = sv.alternatives(params, dict(target, saving_cost_s_per_lap=0.2), savings=(5,))
    assert any(a['saving_pct'] and a['timed'] for a in declared)                # DECLARED cost: timed (ESTIMATE)


def test_a_stop_unlike_the_observed_ones_is_not_timed():
    params = _params(fuel=(1.9, 2.0, 2.1), refill=(95.0, 98.0, 100.0))       # observed: near-full refills only
    alts = {a['id']: a for a in sv.alternatives(params, {'laps': 100, 'fuel_budget_pct': 100.0})}
    assert not alts['s3-balanced-e0-t0']['timed'] and 'service_not_comparable_fuel' in alts['s3-balanced-e0-t0']['why']


def test_invalidating_conditions_are_given_with_their_observed_range():
    prep = sv.prepare(_params(fuel=(1.9, 1.95, 2.05), trend=(0.0, 0.01, 0.5)), {'laps': 100, 'fuel_budget_pct': 100.0})
    codes = {c['code']: c for c in prep['sensitivity']['invalid_if']}
    assert codes['fuel_over']['value'] == 2.0 and codes['fuel_over']['inside_range']
    assert codes['trend_over']['inside_range'] and 'not_modelled' in codes


# ------------------------------------------------------------------------------------------ freeze and evaluate
def _event(tmp_path, car='Oreca 07', track='Algarve International Circuit', demo=False):
    from stintoryx.strategy import competition as comp
    path = tmp_path / 'race_events.json'
    from types import SimpleNamespace
    base = SimpleNamespace(name='Base', digest='abc', car=car, track_identity=(track,))
    e = comp.create('Driver', demo, base, {'race_laps': '40'}, path=path)
    return comp, path, e


def _frozen(tmp_path, monkeypatch=None):
    comp, path, e = _event(tmp_path)
    items = sv.evidence_from_results({'a.xml': _race(UTC0)})
    params = sv.parameters(items)
    target = {'laps': 40, 'formation_laps': 1, 'fuel_budget_pct': 100.0, 've_budget_pct': 100.0}
    prep = sv.prepare(params, target)
    alt = next(a for a in prep['alternatives'] if a['id'] == prep['best'])
    plan = comp.freeze_strategy(e['id'], sv.snapshot(params, prep, alt['id']), sv.outputs(params, target, alt),
                                path=path)
    return comp, path, e, plan, params


def test_a_v3_plan_is_a_complete_competition_plan(tmp_path):
    comp, path, e, plan, params = _frozen(tmp_path)
    data, err = comp.load(path)
    stored = data['events'][0]
    assert err is None and stored['inputs'] == e['inputs'] and stored.get('evidence', []) == []   # untouched
    assert set(comp.OUTPUT_KEYS) <= set(plan['outputs']) and plan['outputs']['fuel_l_per_lap'] is None
    assert plan['support'] == 'partial' and 'fuel_not_measured' in plan['uncertainty']['codes']
    review = comp.review_plan(plan, _race(UTC0 + 7 * 86400, file='later.xml', start_et=900.0))
    assert {r['key'] for r in review['rows']} >= {'laps', 'stops', 'pit_window', 'stint', 'fuel'}


def test_freezing_needs_the_events_identity_and_a_real_event(tmp_path):
    comp, path, e = _event(tmp_path, car='Ferrari 499P')
    items = sv.evidence_from_results({'a.xml': _race(UTC0)})
    params = sv.parameters(items)
    target = {'laps': 40, 'fuel_budget_pct': 100.0}
    prep = sv.prepare(params, target)
    alt = next(a for a in prep['alternatives'] if a['id'] == prep['best'])
    with pytest.raises(ValueError, match='identity'):
        comp.freeze_strategy(e['id'], sv.snapshot(params, prep, alt['id']), sv.outputs(params, target, alt), path=path)


def test_evaluation_is_by_chain_and_only_after_the_freeze(tmp_path):
    comp, path, e, plan, params = _frozen(tmp_path)
    s, frozen = plan['strategy'], comp._ts(plan['frozen_at'])
    sitting_b = _race(frozen + 3600, file='b.xml', redrive=(30, 1.0))       # a later sitting of the evidence race
    assert sv.eligibility(s, {'b.xml': sitting_b}, 'b.xml', frozen, 'Algarve GP') == 'evidence'
    first = _race(frozen - 60, file='x1.xml', start_et=900.0, laps=20, stops=(13,))
    later = _race(frozen + 3600, file='x2.xml', start_et=900.0, redrive=(15, 0.5))
    assert sv.eligibility(s, {'x1.xml': first, 'x2.xml': later}, 'x2.xml', frozen, 'Algarve GP') == 'before'
    fresh = _race(frozen + 3600, file='f.xml', start_et=900.0, pace=91.5)
    assert sv.eligibility(s, {'f.xml': fresh}, 'f.xml', frozen, 'Algarve GP') == 'ok'
    assert sv.eligibility(s, {'f.xml': fresh}, 'f.xml', frozen, 'Other') == 'other_course'
    rv = sv.review(s, fresh)
    rows = {r['key']: r for r in rv['rows']}
    assert rows['pace_s']['where'] == 'above' and rows['fuel_pct']['where'] == 'inside'
    assert rv['hindsight'] and rv['hindsight']['best']                     # CALCULATED in hindsight


# ------------------------------------------------------------------------------------------ interface
@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_select_prepare_compare_choose_freeze_and_evaluate(tmp_path, qapp):
    """The whole flow on SYNTHETIC history: evidence -> target -> alternatives -> choice -> frozen plan in the event ->
    a later race evaluated by the Competition Center (the reader's work done in-process, as its main() does)."""
    from types import SimpleNamespace
    from stintoryx.strategy import competition as comp
    from tests.test_competition_center import _view
    view = _view(tmp_path)
    try:
        bar, v3 = view._competition, view._strategy.v3
        base = SimpleNamespace(name='Base', digest='abc', car='Oreca 07', track_identity=('Algarve International Circuit',))
        e = comp.create('Driver', False, base, {'race_laps': '40'}, path=bar.path)
        bar.current, bar._fit = e, (lambda: 'ok')
        v3.items = sv.evidence_from_results({'a.xml': _race(UTC0), 'b.xml': _race(UTC0 + 86400, file='b.xml',
                                                                                     start_et=500.0)})
        v3._show_evidence()
        v3._recompute()
        from stintoryx.ui.widgets.strategy_v3_panel import PARAM_KEYS
        assert v3._params.rowCount() == len(PARAM_KEYS)
        for key, value in (('laps', '40'), ('fuel_budget', '100'), ('ve_budget', '100')):
            v3._fields[key].setText(value)
        prep = v3.prepare()
        assert prep['best'] and v3._alts.rowCount() == len(prep['alternatives']) and v3.metrics['prepare_ms'] < 50
        row = next(r for r in range(v3._alts.rowCount()) if v3._alts.item(r, 0).data(0x0100) == prep['best'])
        v3._alts.selectRow(row)
        plan = v3.freeze()
        stored = next(x for x in comp.load(bar.path)[0]['events'] if x['id'] == e['id'])
        assert plan and plan['strategy']['chosen'] == prep['best'] and stored['plans'][-1]['id'] == plan['id']
        bar.current = stored
        assert any('V3' in line for line in bar._plan_lines(stored))               # the Engineer's 'strategy' lines
        later = _race(comp._ts(plan['frozen_at']) + 3600, file='later.xml', start_et=900.0, pace=90.8)
        bar.current = dict(bar.current, race=comp.race_ref(later))
        sent = []
        bar._v3_reader.start = lambda req, **kw: sent.append(req) or 41
        first = bar._review_lines(bar.current, later)
        assert first[-1] == __import__('stintoryx.ui.widgets.strategy_v3_texts', fromlist=['text']).text('rv3.reading')
        assert sent and sent[0]['mode'] == 'review' and sent[0]['course'] == 'Algarve GP'
        elig = sv.eligibility(plan['strategy'], {'later.xml': later}, 'later.xml', sent[0]['frozen_ts'], 'Algarve GP')
        bar._on_v3_review(41, [{'type': 'review', 'eligibility': elig, 'final': 'later.xml',
                                'review': sv.review(plan['strategy'], later), 'slim': comp.slim(later)}])
        lines = bar._review_lines(bar.current, later)
        assert elig == 'ok' and any('retrospectiva' in l or 'hindsight' in l for l in lines)
        assert any(sv.VERSION not in l for l in lines)
    finally:
        view.close()


def test_the_page_fits_at_900_1440p_and_4k(qapp):
    from PySide6.QtWidgets import QScrollArea
    from stintoryx.ui.widgets.race_strategy_panel import RaceStrategyPanel
    panel = RaceStrategyPanel()
    try:
        panel.v3.items = sv.evidence_from_results({'a.xml': _race(UTC0)})
        panel.v3._show_evidence()
        panel.v3._recompute()
        panel.v3._fields['laps'].setText('40')
        panel.v3._fields['fuel_budget'].setText('100')
        panel.v3.prepare()
        panel.show()
        panel._sections.stack.setCurrentIndex(2)
        for size in ((900, 600), (2560, 1440), (3840, 2160)):
            panel.resize(*size)
            qapp.processEvents()
            scroll = panel.v3.parentWidget().parentWidget().parentWidget()     # content -> viewport -> scroll
            assert isinstance(scroll, QScrollArea) and scroll.widget().width() <= scroll.viewport().width()
            assert panel.v3._btn_freeze.isVisible()
    finally:
        panel.close()


def test_a_rebuilt_race_opens_its_identity_as_strategy_evidence(tmp_path, qapp):
    from tests.test_competition_center import _view
    view = _view(tmp_path)
    try:
        asked = []
        view._strategy.v3.read = lambda ident=None: asked.append(ident) or True
        story = view._session_panel.analysis_panel.story
        story.analysis = story._race = _race(UTC0)
        assert story.use_for_strategy() == ('Oreca 07', 'Algarve International Circuit')
        assert asked == [('Oreca 07', 'Algarve International Circuit')] and view._strategy._sections.stack.currentIndex() == 2
    finally:
        view.close()


# ------------------------------------------------------------------------------------------ final review (Codex)
def test_formation_laps_count_in_the_first_stints_need():
    """Review counterexample: 40 laps + 1 formation lap at 2.5 %/lap need 102.5 %: zero stops is not feasible."""
    alts = {a['id']: a for a in sv.alternatives(_params(fuel=(2.4, 2.5, 2.6)), {'laps': 40, 'formation_laps': 1,
                                                                            'fuel_budget_pct': 100.0})}
    assert alts.get('s0-balanced-e0-t0', {'feasible': 'infeasible'})['feasible'] in ('low_only', 'infeasible')
    assert alts['s1-balanced-e0-t0']['thresholds']['fuel'] == round(100 / 21, 3)      # 20 laps + formation, not 100/20


def test_a_declared_saving_cost_slows_the_laps_of_a_timed_race():
    """Review counterexample: 60 min at 90 s + 5 s/lap of declared saving cost: 38 laps, not 40."""
    x = sv.evaluate(_params(fuel=(1.0, 1.0, 1.0), ve=(1.0, 1.0, 1.0)), {'minutes': 60, 'fuel_budget_pct': 100.0,
                    've_budget_pct': 100.0, 'saving_cost_s_per_lap': 5.0}, 0, 'balanced', saving_pct=10)
    assert x['laps']['base'] == 38 and x['base']['laps'] == 38


def test_a_declared_limit_without_its_measured_use_is_indeterminate():
    x = sv.evaluate(_params(fuel=(1.0, 1.0, 1.0)), {'laps': 40, 'fuel_budget_pct': 100.0, 've_budget_pct': 100.0},
                    0, 'balanced')
    assert x['feasible'] == 'indeterminate' and 'rate_na_ve' in x['why']
    y = sv.evaluate(_params(fuel=(1.9, 2.0, 2.1), refill=None), {'laps': 100, 'fuel_budget_pct': 100.0}, 1, 'balanced')
    assert not y['timed'] and 'service_unknown_fuel' in y['why']           # no observed refill: not ranked


def test_a_declared_saving_can_lower_the_fewest_stops():
    """Review counterexample: 40 laps at 3 %/lap of energy need one stop; a declared 25 % saving allows none."""
    alts = sv.alternatives(_params(fuel=(1.0, 1.0, 1.0), ve=(3.0, 3.0, 3.0)),
                           {'laps': 40, 'fuel_budget_pct': 100.0, 've_budget_pct': 100.0}, savings=(25,))
    assert any(a['stops'] == 0 and a['saving_pct'] == 25 and a['feasible'] != 'infeasible' for a in alts)


def test_a_saving_of_100_percent_is_refused():
    with pytest.raises(ValueError, match='saving'):
        sv.evaluate(_params(ve=(1.0, 1.0, 1.0)), {'laps': 40, 'fuel_budget_pct': 100.0, 've_budget_pct': 100.0}, 0,
                    'balanced', saving_pct=100)


def test_a_copy_of_the_final_result_never_blocks_the_evaluation():
    later = _race(UTC0 + 99999, file='later.xml', start_et=900.0)
    found, me = sv.dedupe({'later.xml': later, 'later_copy.xml': dict(later, race=dict(later['race'],
                                                                                           file='later_copy.xml'))},
                          'later_copy.xml')
    assert list(found) == ['later.xml'] and me == 'later.xml'


def test_the_hindsight_keeps_the_frozen_policies(tmp_path):
    items = sv.evidence_from_results({'a.xml': _race(UTC0)})
    params = sv.parameters(items)
    target = {'laps': 40, 'fuel_budget_pct': 100.0, 've_budget_pct': 100.0, 'saving_cost_s_per_lap': 0.1}
    prep = sv.prepare(params, target, savings=(5,))
    chosen = next(a for a in prep['alternatives'] if a['saving_pct'] == 5 and a['feasible'] in ('robust', 'tight'))
    snap = sv.snapshot(params, prep, chosen['id'])
    rv = sv.review(snap, _race(UTC0 + 99999, file='f.xml', start_et=900.0))
    assert rv['hindsight']['chosen_feasible'] != 'not_recalculated'


def _bar_with_v3_plan(tmp_path):
    from types import SimpleNamespace
    from stintoryx.strategy import competition as comp
    from tests.test_competition_center import _view
    view = _view(tmp_path)
    bar = view._competition
    base = SimpleNamespace(name='Base', digest='abc', car='Oreca 07', track_identity=('Algarve International Circuit',))
    e = comp.create('Driver', False, base, {'race_laps': '40'}, path=bar.path)
    items = sv.evidence_from_results({'a.xml': _race(UTC0)})
    params = sv.parameters(items)
    target = {'laps': 40, 'fuel_budget_pct': 100.0, 've_budget_pct': 100.0}
    prep = sv.prepare(params, target)
    alt = next(a for a in prep['alternatives'] if a['id'] == prep['best'])
    plan = comp.freeze_strategy(e['id'], sv.snapshot(params, prep, alt['id']), sv.outputs(params, target, alt),
                                path=bar.path)
    stored = next(x for x in comp.load(bar.path)[0]['events'] if x['id'] == e['id'])
    return view, bar, stored, plan


def test_the_evaluation_reads_again_when_the_catalogue_changes_and_after_a_failure(tmp_path, qapp):
    from stintoryx.strategy import competition as comp
    view, bar, e, plan = _bar_with_v3_plan(tmp_path)
    try:
        later = _race(comp._ts(plan['frozen_at']) + 3600, file='later.xml', start_et=900.0)
        e = dict(e, race=comp.race_ref(later))
        sent = []
        bar._v3_reader.start = lambda req, **kw: sent.append(req) or len(sent)
        assert bar._v3_result(e, plan, later) is None and len(sent) == 1
        bar._on_v3_failed(1, 'timeout')                                  # a transient failure: never cached
        assert bar._v3_result(e, plan, later)['eligibility'] == 'unreadable'
        assert bar._v3_result(e, plan, later) is None and len(sent) == 2   # ... and read again
        bar._on_v3_review(2, [{'type': 'review', 'eligibility': 'before'}])
        assert bar._v3_result(e, plan, later)['eligibility'] == 'before'
        panel = view._session_panel.analysis_panel
        panel.races = [{'source': 'lmu', 'session': 'Race', 'car_type': 'Oreca 07', 'car': 'Car #7',
                        'track': 'Algarve International Circuit', 'path': 'X:/results/new.xml', 'file': 'new.xml',
                        'time': 't'}]                                     # a new sitting appeared in the catalogue
        assert bar._v3_result(e, plan, later) is None and len(sent) == 3
    finally:
        view.close()


def test_an_ineligible_v3_plan_gives_way_to_the_plan_before_the_first_sitting(tmp_path, qapp):
    from stintoryx.strategy import competition as comp
    view, bar, e, plan = _bar_with_v3_plan(tmp_path)
    try:
        older = dict(plan, id='old', frozen_at='2026-01-01T00:00:00+00:00', strategy=None)
        older.pop('strategy')
        e = dict(e, plans=[older, plan])
        race = _race(comp._ts(plan['frozen_at']) + 3600, file='b.xml', start_et=900.0)
        e = dict(e, race=comp.race_ref(race))
        key = None
        bar._v3_reader.start = lambda req, **kw: 7
        bar._v3_result(e, plan, race)
        bar._on_v3_review(7, [{'type': 'review', 'eligibility': 'before', 'first_start_utc': UTC0,
                               'slim': comp.slim(race), 'final': 'b.xml'}])
        lines = bar._review_lines(e, race)
        assert any('2026-01-01' in l for l in lines)                       # the v1 plan frozen before the first sitting
    finally:
        view.close()


def test_opening_the_page_directly_loads_the_identities_and_checks_ranges(tmp_path, qapp):
    from tests.test_competition_center import _view
    view = _view(tmp_path)
    try:
        panel = view._session_panel.analysis_panel
        panel.races = [{'source': 'lmu', 'session': 'Race', 'car_type': 'Oreca 07', 'car': 'Car #7',
                        'track': 'Algarve International Circuit', 'path': 'X:/r.xml', 'file': 'r.xml', 'time': 't'}]
        v3 = view._strategy.v3
        view.show()                                                        # a direct entry: no Reconstruction step
        view._pages.setCurrentWidget(view._strategy)
        view._strategy._sections.stack.setCurrentIndex(2)
        qapp.processEvents()
        assert v3._identity.count() == 1 and v3._btn_read.isEnabled()
        for key, value in (('laps', '40'), ('fuel_budget', '100'), ('saving', '100')):
            v3._fields[key].setText(value)
        assert v3.target() == (None, 'range')
        v3._fields['saving'].setText('')
        v3._fields['fuel_reserve'].setText('120')
        assert v3.target() == (None, 'range')
    finally:
        view.close()
