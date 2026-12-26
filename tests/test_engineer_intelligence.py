"""SYNTHETIC manoeuvre, memory and reasoning scenarios for the existing Engineer."""
from copy import deepcopy
import json

from stintoryx.driving import short_maneuvers as short
from stintoryx.engineering import engineer_v4 as v4


def _samples(shift=0, latitude=35):
    # Slow starts and tails, with a sustained brake and a measured speed recovery between them.
    samples = []
    for i in range(150):
        d = 100 + 4 * i
        brake = 0.8 if 43 <= i <= 62 else 0
        if i < 15 or i >= 130:
            speed, gas = 20, 0
        elif i < 43:
            speed, gas = 46, 0.8
        elif i <= 62:
            speed, gas = 46 - (18 - shift) * (i - 43) / 19, 0
        else:
            speed, gas = min(48, 28 + shift + (i - 63) * 0.35), 0.9
        samples.append([i / 10, d, speed, brake, gas, None, None, None, None,
                        latitude + d / 111_195, 138 + (d - 360)**2 / 90_000_000, None])
    return samples


def _run(sha, shift=0, latitude=35):
    run = short.extract([_samples(shift, latitude)])
    assert len(run['maneuvers']) == 1 and all(run['maneuvers'][0]['anchors'])
    assert {w['window_kind'] for w in run['filtered']} == {'pit_exit_crawl', 'cooldown_tail'}
    return dict(run, sha=sha, aligned=True, game_version='test-build',
                identity={'car_id': 'Synthetic GT3', 'car_class': 'GT3', 'circuit_id': 'Fuji Speedway',
                          'track_layout': 'GP', 'session_type': 'Practice'},
                conditions={'fuel_start_l': 50, 'tyre_temp_c': 85, 'track_temp_c': 34, 'tyre_wear_pct': 5,
                            'wetness': 0, 'compound': 'Medium'},
                setup={'space': 'synthetic-setup', 'values': {'VM_REAR_WING': [4, 'P5', 1, 8]}})


def test_short_runs_need_identity_gps_and_conditions_to_compare():
    a, b = _run('A'), _run('B', shift=0.5)
    intent = v4.short_intent('Quiero probar la rotación en curvas lentas')
    assert intent == {'areas': ['rotation'], 'speed': 'low'}
    got = short.compare(a, b, _run('A2'), intent=intent)
    assert got['comparable'] and got['evidence_level'] == 'partial_directional_signal'
    assert not got['causal'] and not got['full_lap_validated']
    assert got['matched_maneuvers'][0]['A2'] and got['matched_maneuvers'][0]['deltas']['min_kmh'] > 0
    for wrong in (_run('B', latitude=35.01), dict(b, identity=dict(b['identity'], car_id='Other GT3')),
                  dict(b, identity=dict(b['identity'], track_layout=''))):
        result = short.compare(a, wrong, intent=intent)
        assert result['evidence_level'] == 'not_comparable' and not result['matched_maneuvers']
    unaligned = deepcopy(b)
    unaligned['maneuvers'][0]['anchors'] = []
    assert short.compare(a, unaligned)['blockers'] == ['no_aligned_pairs']
    b['conditions'].update(fuel_start_l=68, compound='Wet')
    result = short.compare(a, b, intent=intent)
    assert not result['comparable'] and result['evidence_level'] == 'descriptive_only_confounded'
    assert {'fuel_start_l', 'compound'} <= set(result['confounders'])


def partial_db(path, shift=0, compound=1, version='synthetic-1'):
    import duckdb

    rows = _samples(shift)
    channels = {'GPS Time': ('s', [r[0] for r in rows]), 'Lap Dist': ('m', [r[1] for r in rows]),
                'Ground Speed': ('km/h', [r[2] * 3.6 for r in rows]), 'Brake Pos': ('%', [r[3] * 100 for r in rows]),
                'Throttle Pos': ('%', [r[4] * 100 for r in rows]), 'GPS Latitude': ('deg', [r[9] for r in rows]),
                'GPS Longitude': ('deg', [r[10] for r in rows]), 'Fuel Level': ('L', [50] * len(rows)),
                'Track Temperature': ('C', [34] * len(rows))}
    setup = {'VM_REAR_WING': {'available': True, 'value': 4, 'stringValue': 'P5', 'minValue': 0, 'maxValue': 10}}
    with duckdb.connect(str(path)) as conn:
        conn.execute('CREATE TABLE channelsList(channelName VARCHAR, frequency INTEGER, unit VARCHAR)')
        for name, (unit, values) in channels.items():
            conn.execute('INSERT INTO channelsList VALUES (?, 10, ?)', [name, unit])
            conn.execute(f'CREATE TABLE "{name}"(value DOUBLE)')
            conn.executemany(f'INSERT INTO "{name}" VALUES (?)', [(v,) for v in values])
        for name, unit, value in (('TyresTempCentre', 'C', 85.0), ('Tyres Wear', '%', 5.0)):
            conn.execute('INSERT INTO channelsList VALUES (?, 10, ?)', [name, unit])
            conn.execute(f'CREATE TABLE "{name}" AS SELECT {value} value1, {value} value2, {value} value3, {value} value4 FROM range(?)',
                         [len(rows)])
        for name, value in (('Lap', 0), ('Minimum Path Wetness', 0), ('TyresCompound', compound)):
            conn.execute(f'CREATE TABLE "{name}"(ts DOUBLE, value INTEGER)')
            conn.execute(f'INSERT INTO "{name}" VALUES (0, ?)', [value])
        conn.execute('CREATE TABLE "Lap Time"(ts DOUBLE, value DOUBLE)')
        conn.execute('CREATE TABLE metadata(key VARCHAR, value VARCHAR)')
        conn.executemany('INSERT INTO metadata VALUES (?, ?)', (
            ('CarName', 'SYNTHETIC GT3'), ('TrackName', 'Fuji Speedway'), ('TrackLayout', 'Grand Prix'),
            ('CarClass', 'GT3'), ('SessionType', 'Practice'), ('RecordingTime', '2026-12-01T10_00_00Z'),
            ('GameVersion', version), ('CarSetup', json.dumps(setup))))
    return path


def test_scoped_preferences_and_measured_memory_take_context_into_account():
    from stintoryx.engineering import race_engineer_coach as coach, race_engineer_session as sessions, trial_context
    from stintoryx.engineering import setup_interactions

    profile = coach.validate_profile({'stiffness': 'soft', 'scoped_preferences': [
        {'scope': 'car_class', 'car_class': 'GT3', 'priorities': ['rotation']},
        {'scope': 'car', 'car': 'SYNTHETIC GT3', 'stiffness': 'stiff'},
        {'scope': 'circuit', 'circuit': 'Sebring', 'stiffness': 'excepted'},
        {'scope': 'car_circuit', 'car': 'SYNTHETIC GT3', 'circuit': 'Fuji Speedway', 'stiffness': 'balanced'},
    ]})
    got = v4.preferences(profile, 'Fuji', car='SYNTHETIC GT3', car_class='GT3',
                         said={'areas': ['traction'], 'area_speed': {'traction': 'low'}, 'goals': ['pace']})
    assert got['areas'] == {'rotation': None, 'traction': 'low'} and got['session_goal'] == ('pace',)
    assert got['stiffness'] == 'balanced' and got['stiffness_from'] == 'car_circuit'
    assert v4.preferences(profile, 'Sebring International Raceway', car='SYNTHETIC GT3')['stiffness_from'] == 'excepted'
    item = {'item': 0, 'option': 0, 'direction': 'stiffer', 'blocked': None, 'category': 'setup'}
    option = {'key': 'RearAntiSwaySetting', 'section': 'SUSPENSION', 'direction': 'stiffer'}
    v4.annotate([item], [option], {}, items=[{'speed': 'high', 'symptom': 'understeer'},
                                           {'speed': 'low', 'symptom': 'traction'}])
    assert item['interaction']['regime_risk'] and item['interaction']['side_effect'] == 'rear_traction'
    assert 'DiffPreloadSetting' in setup_interactions.describe('RearAntiSwaySetting', 'stiffer',
                                                              {'DiffPreloadSetting'})['coupled']
    base = {'game_version': 'synthetic-1', 'conditions': {'fuel_start_l': 40, 'compound': 'hard'}}
    measure = {'status': 'measured', 'kind': 'aba', 'attributable': True, 'measure': {'verdict': 'better'},
               'trial_legs': {'A': base, 'B': base, 'A2': base}}
    trial = trial_context.record(measure, None, [option], 'all')
    assert trial['grade'] == 'aba_replicated'
    closed = {'created': '2026-12-01', 'changes': [option], 'result': {'verdict': 'better', 'decision': 'keep',
                                                                      'measured': measure, 'trial_context': trial}}
    prior = sessions._past(closed, {'game_version': 'synthetic-2'})
    assert prior['attributed'] is None and prior['revalidate'] == ['game_version']
    assert sessions._past(closed, base)['attributed'] == 'better'
    measure['trial_legs']['B'] = dict(base, conditions={'fuel_start_l': 80, 'compound': 'wet'})
    assert trial_context.record(measure, None, [option], 'all')['grade'] == 'correlated_observation'


def test_model_draft_denies_unavailable_measurement_and_omitted_conflict():
    from stintoryx.engineering import engineer_chat as chat

    facts = [{'id': 'F1', 'kind': 'measured', 'text': 'La velocidad se midió en la grabación.'},
             {'id': 'F2', 'kind': 'na', 'text': 'Contradicción activa en la sensación de entrada.'}]
    valid = {'kind': 'measured', 'text': 'La velocidad se midió en la grabación.', 'sources': ['F1']}
    false = dict(valid, text='La temperatura de los neumáticos confirma el resultado.')
    _, rejected = chat.verify([false], facts, unavailable=('TyresTempCentre',))
    assert chat.abstain([], rejected) == 'unavailable_channel'
    accepted, rejected = chat.verify([valid], facts, contradictions=('F2',))
    assert chat.abstain(accepted, rejected) == 'contradiction_omitted'
    ack = {'kind': 'missing', 'text': 'Hay una contradicción activa en la sensación de entrada.', 'sources': ['F2']}
    assert chat.verify([valid, ack], facts, contradictions=('F2',)) == ([valid, ack], [])

def test_crossing_speed_band_preserves_spatial_match_and_reports_ambiguity():
    a, b = _run('A'), _run('B')
    b['maneuvers'][0].update(speed_band='medium', min_kmh=111)
    a['maneuvers'][0].update(speed_band='low', min_kmh=109)
    result = short.compare(a, b)
    match, = result['matched_maneuvers']
    assert match['spatial_identity'] == 'unique_gps'
    assert match['deltas']['min_kmh'] == 2
    assert match['dynamic_confounds'] == ['speed_regime']
    assert not result['comparable'] and not result['causal']
    b['maneuvers'].append(dict(b['maneuvers'][0], maneuver_id='other'))
    ambiguous = short.compare(a, b)
    assert not ambiguous['matched_maneuvers'] and len(ambiguous['pending_pairs']) == 2


def test_edge_candidate_can_restore_coverage_without_double_counting():
    rows = _samples()
    for row in rows[79:]:
        row[2:5] = [20, 0, 0]
    result = short.extract([rows])
    original, = result['maneuvers']
    candidate, = result['candidates']
    assert original['exit_kmh_plus100m'] is None
    assert candidate['exit_kmh_plus100m'] is not None
    assert candidate['exclusion_reasons'] == ['cooldown_tail']
    restored, = short.selected(result, [candidate['maneuver_id']])['maneuvers']
    assert restored is candidate


def test_partial_reader_window_context_and_unaccredited_catalogue(tmp_path):
    import duckdb
    from stintoryx.engineering.race_engineer_coach import extract, NoVerifiedLap
    from hashlib import sha256
    import pytest

    path = partial_db(tmp_path / 'synthetic-contract.duckdb')
    with duckdb.connect(str(path)) as conn:
        conn.execute("INSERT INTO channelsList VALUES ('FrontRideHeight', 10, 'm')")
        conn.execute('CREATE TABLE FrontRideHeight AS SELECT 0.06 AS value FROM range(150)')
    before = sha256(path.read_bytes()).digest()
    with pytest.raises(NoVerifiedLap) as caught:
        extract(path)
    analysis = caught.value.segments['maneuver_analysis']
    assert analysis['channel_contract']['FrontRideHeight']['state'] == 'unaccredited'
    assert analysis['channel_contract']['TyresPressure']['state'] == 'unavailable'
    window, = analysis['maneuvers']
    assert window['gps_window_s'][0] < window['gps_window_s'][1]
    assert window['context']['Fuel Level']['values'] == dict(first=50, last=50, min=50, max=50)
    assert len(window['context']['TyresTempCentre']['values']) == 4
    assert sha256(path.read_bytes()).digest() == before


def test_diagnosis_keeps_opposing_observations_and_four_hypotheses():
    from stintoryx.engineering import engineer_v3 as v3

    diag, = v3.diagnose([{'speed': 'high', 'symptom': 'understeer', 'phases': ['mid']}],
                        [{'status': 'agrees', 'seen': {1: .9}, 'opposite': {2: .6}}], [])
    assert diag['category'] == 'insufficient'
    assert {h['family'] for h in diag['hypotheses']} == {
        'pilot_input', 'vehicle_mechanical', 'vehicle_aero', 'conditions'}
    assert all(h['contradiction'] and h['unknowns'] and h['discriminating_test'] for h in diag['hypotheses'])


def test_verifier_rejects_phase_switches_and_denial_of_active_conflict():
    from stintoryx.engineering import engineer_chat as chat

    facts = [{'id': 'F1', 'kind': 'measured', 'text': 'The speed at corner entry was 150 km/h.'},
             {'id': 'F2', 'kind': 'na', 'text': 'Hay contradicción entre entrada y salida.'}]
    phase = {'kind': 'measured', 'text': 'The speed at corner exit was 150 km/h.', 'sources': ['F1']}
    _, rejected = chat.verify([phase], facts)
    assert chat.abstain([], rejected) == 'phase'
    missing = {'kind': 'missing', 'text': 'No hay contradicción.', 'sources': ['F2']}
    accepted, rejected = chat.verify([missing], facts, contradictions=['F2'])
    assert chat.abstain(accepted, rejected) == 'contradiction_omitted'
    for phrase in ('No hay datos de pista y la altura delantera indica 60 mm.',
                   'No data for the track and front ride height shows 60 mm.'):
        draft = dict(missing, text=phrase)
        _, rejected = chat.verify([draft], facts, unavailable=['Dynamic Ride Height'])
        assert chat.abstain([], rejected) == 'unavailable_channel'
