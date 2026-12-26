"""RACE-ENGINEER-ADAPT-01: corner/phase diagnosis, evidence gates, setup fingerprint and run comparison.

Synthetic laps only here; real recordings are validated separately (see the delivery report).
"""
from __future__ import annotations

import math

import pytest

from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.setups.race_engineer import Parameter, Setup

LAP_M = 3000.0
CORNERS = ((1000.0, 20.0), (2200.0, 30.0))   # (apex distance, apex speed m/s)


def lap(uid, *, brake_shift=0.0, vmin_drop=0.0, understeer=0.0, tc=False, time_offset=0.0):
    """A 10 Hz lap: 60 m/s straights, two braking corners; steering follows a known balance model."""
    samples, t, d = [], 0.0, 0.0
    while d < LAP_M:
        v, b, a = 60.0, 0.0, 1.0
        for k, (apex, vmin) in enumerate(CORNERS):
            vmin -= vmin_drop if k == 1 else 0.0
            shift = brake_shift if k == 1 else 0.0
            if apex - 250 - shift <= d < apex:
                frac = (d - (apex - 250 - shift)) / (250 + shift)
                v, b, a = 60 - (60 - vmin) * frac, 0.9 * (1 - frac) + 0.05, 0.0
            elif apex <= d < apex + 250:
                frac = (d - apex) / 250
                v, b, a = vmin + (60 - vmin) * frac, 0.0, 0.5 + 0.5 * frac
        ay_g = 1.5 if any(abs(d - apex) < 120 for apex, _ in CORNERS) else 0.0
        steer = -(1200 * ay_g * coach.G / v ** 2 + 0.2 * ay_g * coach.G)
        if ay_g and b < 0.1 and a < 0.3:
            steer *= 1 + understeer                       # mid-corner understeer: more steering
        samples.append([round(t, 2), d, v, b, a, steer, ay_g, -b, bool(tc and a > 0.5 and ay_g), None, None, False])
        t += 0.1
        d += v * 0.1
    return {'lap_uid': uid, 'lap_number': int(uid[1:]), 'lap_time_s': round(t + time_offset, 3),
            'samples': samples, 'conditions': {'track_temp_c': 30.0, 'tyre_temp_c': 80.0, 'wetness': 0.0,
                                               'compound': 0, 'brake_bias_rear': 0.45, 'tc_level': 3, 'abs_level': 2}}


def run(laps, sha='a' * 64, **identity):
    ident = {'car_id': 'Team #1', 'car_class': 'GT3', 'circuit_id': 'Test', 'track_layout': 'GP'}
    ident.update(identity)
    return {'file': 'x.duckdb', 'file_sha256': sha, 'identity': ident, 'channel_status': {},
            'events_on_gps_clock': True, 'laps': laps}


@pytest.fixture(autouse=True)
def g_channels_verified(monkeypatch):
    # The synthetic laps carry no GPS: the per-recording channel check is tested on real data.
    monkeypatch.setattr(coach, 'lateral_g_check', lambda laps: {'lateral_corr': 0.9, 'longitudinal_corr': -0.99, 'ok': True})


def test_corners_and_driving_loss_point_at_the_habit_of_the_slow_laps():
    laps = [lap('L1'), lap('L2'), lap('L3', brake_shift=40, vmin_drop=2), lap('L4', brake_shift=40, vmin_drop=2),
            lap('L5', brake_shift=40, vmin_drop=2)]          # the median lap is a slow one: a real loss
    result = coach.analyze(run(laps))
    corners = result['corners']
    assert [round(c['apex_m'] / 100) for c in corners] == [10, 22]
    assert result['summary']['balance_available'] and result['summary']['balance_model']['r2'] > 0.99
    loss = next(f for f in result['findings'] if f['code'] == 'corner_time_loss')
    assert loss['corners'] == ['C2'] and 'brakes_earlier' in loss['evidence']['habits']
    assert loss['cause_primary'] == 'driver_input' and loss['label'] == 'measured'
    rec = next(r for r in coach.recommendations(result) if r['finding'] == 'corner_time_loss')
    assert rec['driving'][0]['advice'] == 'brake_at_reference' and rec['setup'] is None and rec['benefit_s'] > 0


def test_repeated_balance_symptom_becomes_a_setup_hypothesis_only_past_the_gate():
    laps = [lap(f'L{i}', understeer=0.5) for i in range(1, 6)]
    result = coach.analyze(run(laps))
    us = next(f for f in result['findings'] if f['code'] == 'understeer_mid')
    assert us['cause_primary'] == 'setup_or_vehicle' and us['label'] == 'estimated'
    assert us['causal_confidence'] == 'undetermined' and len(us['possible_causes']) == 3
    # RACE-ENGINEER-02: steering-model balance is model-dependent -> setup only with the driver's feel
    assert us['model_dependent'] and us['confidence_level'] in ('medium', 'low')
    assert next(r for r in coach.recommendations(result) if r['finding'] == 'understeer_mid')['setup_block'] == 'model_dependent'
    felt = coach.relate_feedback(result, [{'symptom': 'understeer', 'phase': 'mid', 'corners': []}])[1]
    assert next(r for r in coach.recommendations(result, findings=felt)
                if r['finding'] == 'understeer_mid')['setup_block'] == 'no_setup_linked'
    setup = Setup('s.svm', 'h', 'GT3 Car', '', '', (
        Parameter('SUSPENSION', 'FrontAntiSwaySetting', '4', 'P4 20x2mm'),
        Parameter('SUSPENSION', 'RearAntiSwaySetting', '2', 'P2'),
        Parameter('FRONTWING', 'FWSetting', '0', 'N/A')))       # not adjustable: never proposed
    rec = next(r for r in coach.recommendations(result, setup, findings=felt) if r['finding'] == 'understeer_mid')
    assert rec['setup']['key'] == 'FrontAntiSwaySetting' and rec['setup']['direction'] == 'softer'
    assert rec['test']['protocol'] == 'baseline_candidate_baseline'
    assert all(o['key'] != 'FWSetting' for o in [rec['setup'], *rec['setup_alternatives']])
    wrong_car = Setup('w.svm', 'h', 'Other Car', '', '', setup.parameters + (
        Parameter('CONTROLS', 'TractionControlMapSetting', '9', '9'),))          # session ran TC 3
    blocked = next(r for r in coach.recommendations(result, wrong_car, findings=felt) if r['finding'] == 'understeer_mid')
    assert blocked['setup'] is None and blocked['setup_block'] == 'setup_not_associated'
    # the profile changes what is reported, never the measurement
    tolerant = coach.analyze(run(laps), {'understeer_tolerance': 'high'})
    assert tolerant['summary']['balance_model'] == result['summary']['balance_model']
    # too few laps: no pattern at all
    assert not coach.analyze(run(laps[:2]))['findings']
    # unstable conditions block the setup route
    for i, item in enumerate(laps):
        item['conditions']['track_temp_c'] = 25.0 + 4 * i
    unstable = next(f for f in coach.analyze(run(laps))['findings'] if f['code'] == 'understeer_mid')
    assert unstable['cause_primary'] == 'external_conditions' and coach.setup_eligible(unstable)


def test_profile_conflicts_rank_last_and_profile_file_is_validated(tmp_path):
    setup = Setup('s.svm', 'h', 'GT3 Car', '', '', (
        Parameter('CONTROLS', 'RearBrakeSetting', '8', '55.0:45.0'),
        Parameter('SUSPENSION', 'FrontAntiSwaySetting', '4', 'P4')))
    options = coach.setup_options('understeer_entry', setup, coach.validate_profile({}))
    assert options[0]['key'] == 'FrontAntiSwaySetting' and options[-1]['conflicts_with'] == ['braking_confidence']
    path = tmp_path / 'profile.json'
    saved = coach.save_profile({'objective': 'qualifying', 'entry_style': 'reckless', 'priorities': ['traction', 'x']}, path)
    assert saved['objective'] == 'qualifying' and saved['entry_style'] == 'aggressive' and saved['priorities'] == ['traction']
    assert coach.load_profile(path) == saved
    missing = coach.load_profile(tmp_path / 'missing.json')
    assert missing == dict(coach.DEFAULT_PROFILE, focus={}, stiffness=None, stiffness_except=[])


def test_setup_fingerprint_uses_session_values_against_the_svm():
    result = coach.analyze(run([lap('L1'), lap('L2'), lap('L3')]))
    same = Setup('a.svm', 'h', 'GT3', '', '', (Parameter('CONTROLS', 'RearBrakeSetting', '8', '55.0:45.0'),
                                                Parameter('CONTROLS', 'TractionControlMapSetting', '3', '3')))
    other = Setup('b.svm', 'h', 'GT3', '', '', (Parameter('CONTROLS', 'RearBrakeSetting', '6', '57.0:43.0'),))
    assert coach.setup_fingerprint(result, same)['status'] == 'consistent'
    assert coach.setup_fingerprint(result, other)['status'] == 'conflict'
    assert coach.setup_fingerprint(result, None) is None


def test_compare_runs_gates_and_verdicts():
    base = coach.analyze(run([lap(f'L{i}', brake_shift=40, vmin_drop=2) for i in range(1, 5)]))
    better = coach.analyze(run([lap(f'L{i}') for i in range(1, 5)], sha='b' * 64))
    out = coach.compare(base, better, {'corner': 'C2', 'metric': 'entry_s'})
    assert out['comparable'] and out['verdict'] == 'improved' and out['target']['delta'] < 0 and out['causal'] is False
    assert coach.compare(better, base, {'corner': 'C2', 'metric': 'entry_s'})['verdict'] == 'worse'
    other_car = coach.analyze(run([lap(f'L{i}') for i in range(1, 5)], sha='c' * 64, car_class='LMP2'))
    assert coach.compare(base, other_car)['reasons'] == ['different_car_class']
    assert 'same_recording' in coach.compare(base, base)['reasons']
    short = coach.analyze(run([lap('L1'), lap('L2')], sha='d' * 64))
    assert coach.compare(base, short)['verdict'] == 'not_comparable'


def test_merge_joins_one_stint_and_refuses_mixed_identities():
    a, b = run([lap('L1')], sha='a' * 64), run([lap('L1')], sha='b' * 64)
    merged = coach.merge([a, b])
    assert len(merged['laps']) == 2 and len({x['lap_uid'] for x in merged['laps']}) == 2
    with pytest.raises(ValueError, match='different_identity'):
        coach.merge([a, run([lap('L1')], sha='c' * 64, circuit_id='Other')])
    with pytest.raises(ValueError, match='duplicate_recording'):
        coach.merge([a, a])


def test_in_progress_recording_is_never_read(tmp_path):
    f = tmp_path / 'x.duckdb'
    f.write_bytes(b'x')
    (tmp_path / 'x.duckdb.wal').write_bytes(b'x')
    with pytest.raises(ValueError, match='recording_in_progress'):
        coach.extract(f)


def test_driver_feedback_agrees_contradicts_or_lacks_data_and_persists(tmp_path):
    understeer = coach.analyze(run([lap(f'L{i}', understeer=0.5) for i in range(1, 6)]))
    rel, findings = coach.relate_feedback(understeer, [
        {'symptom': 'understeer', 'phase': 'mid', 'corners': ['c1']},
        {'symptom': 'oversteer', 'phase': 'mid', 'corners': ['C2']},
        {'symptom': 'braking_instability', 'corners': []},
        {'symptom': 'bogus'}])
    assert [r['status'] for r in rel] == ['agrees', 'contradicts', 'not_seen']
    assert rel[0]['seen'] == {'C1': 1.0} and rel[1]['opposite'] == {'C2': 1.0}
    us = next(f for f in findings if f['code'] == 'understeer_mid')
    assert us['feedback'] == 'agrees' and us['priority'] > next(
        f for f in understeer['findings'] if f['code'] == 'understeer_mid')['priority']
    assert understeer['findings'][0].get('feedback') is None             # the measurement is untouched
    # a contradicted measured symptom never yields a setup proposal
    oversteer_said = coach.relate_feedback(understeer, [{'symptom': 'oversteer', 'phase': 'mid', 'corners': []}])[1]
    assert coach.setup_eligible(next(f for f in oversteer_said if f['code'] == 'understeer_mid')) == 'feedback_contradicts'
    # balance not measurable -> no data
    blind = dict(understeer, summary=dict(understeer['summary'], balance_available=False))
    assert coach.relate_feedback(blind, [{'symptom': 'understeer', 'corners': ['C1']}])[0][0]['status'] == 'no_data'
    # one repeated corner + the driver's remark is enough to open the setup route (still a hypothesis)
    single = coach.analyze(run([lap(f'L{i}', understeer=0.5) for i in range(1, 6)]))
    f = next(x for x in single['findings'] if x['code'] == 'understeer_mid')
    f['evidence']['corners_repeated'], f['corners'], f['cause_primary'] = 1, ['C1'], 'driver_input'
    confirmed = next(x for x in coach.relate_feedback(single, [{'symptom': 'understeer', 'corners': ['C1']}])[1]
                     if x['code'] == 'understeer_mid')
    assert confirmed['cause_primary'] == 'setup_or_vehicle' and coach.setup_eligible(confirmed) is None
    # persistence per stint; other stints kept; empty list removes the stint
    path = tmp_path / 'fb.json'
    coach.save_feedback('A', [{'symptom': 'traction', 'phase': 'mid', 'corners': ['C5', 'x']}], 'a.duckdb', path)
    coach.save_feedback('B', [{'symptom': 'low_confidence'}], 'b.duckdb', path)
    assert coach.load_feedback('A', path) == [{'symptom': 'traction', 'phase': 'any', 'corners': ['C5']}]
    coach.save_feedback('B', [], path=path)
    assert coach.load_feedback('B', path) == [] and coach.load_feedback('A', path)


def test_svm_mapping_only_gives_numbers_when_your_files_prove_them():
    assert coach.parse_annotation('49.6:50.4') == ('ratio', 49.6, 50.4)
    assert coach.parse_annotation('110 Nm') == ('quantity', 110.0, 'Nm')
    assert coach.parse_annotation('E-P4') == ('ordinal', 4) and coach.parse_annotation('D22 S-H') == ('text',)
    car = 'Car X'
    files = [Setup(f'{n}.svm', 'h', car, '', '', (Parameter('CONTROLS', 'RearBrakeSetting', str(raw), ann),
                                                   Parameter('SUSPENSION', 'FrontAntiSwaySetting', str(raw), f'P{raw}'),
                                                   Parameter('DRIVELINE', 'DiffPreloadSetting', str(raw), f'{90 + 5 * raw} Nm')))
             for n, (raw, ann) in enumerate(((21, '50.5:49.5'), (23, '49.6:50.4'), (25, '48.8:51.2')))]
    ev = coach.svm_evidence(files)
    bias = {'section': 'CONTROLS', 'key': 'RearBrakeSetting', 'raw': '23', 'annotation': '49.6:50.4', 'direction': 'bias_forward'}
    m = coach.parameter_mapping(bias, car, ev)
    assert m['status'] == 'verified_quantity' and m['target_raw'] == 22 and m['expected'].startswith('~50.0')
    assert coach.parameter_mapping(dict(bias, direction='bias_rearward'), car, ev)['target_raw'] == 24
    assert coach.parameter_mapping(bias, 'Other car', ev)['status'] == 'unverified'          # one point only
    arb = {'section': 'SUSPENSION', 'key': 'FrontAntiSwaySetting', 'raw': '23', 'annotation': 'P23', 'direction': 'softer'}
    assert coach.parameter_mapping(arb, car, ev)['status'] == 'ordinal_only'                  # order, not physics
    low = {'section': 'DRIVELINE', 'key': 'DiffPreloadSetting', 'raw': '0', 'annotation': '90 Nm', 'direction': 'less_preload'}
    assert coach.parameter_mapping(low, car, ev)['status'] == 'at_limit'


def test_priority_and_confidence_are_explained_and_contradictions_resolved():
    laps = [lap('L1'), lap('L2')] + [lap(f'L{i}', brake_shift=40, vmin_drop=2) for i in (3, 4, 5, 6, 7, 8)]
    result = coach.analyze(run(laps))
    loss = next(f for f in result['findings'] if f['code'] == 'corner_time_loss')
    parts = loss['priority_parts']
    assert loss['confidence_level'] == 'high' and parts['laps_factor'] == 1.0
    assert abs(loss['priority'] - parts['impact_s'] * parts['repetition'] * parts['confidence'] * parts['style']) < 1e-3
    row = {'balance': {'mid': 0.9}, 'countersteer_s': {'mid': 0.5}, 'tc_exit_s': 0, 'abs_entry_s': 0}
    assert coach._symptom_hits(row, 0.15, 0.35) == {'oversteer_mid'}          # never both in one phase
