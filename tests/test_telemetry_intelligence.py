"""Synthetic regression cases for exploratory LMU telemetry."""
import json

import duckdb

from stintoryx.ui.widgets.race_telemetry import _range_comparison_status

from stintoryx.driving import short_maneuvers
from stintoryx.engineering import race_engineer_coach as coach, trial_context
from stintoryx.telemetry.race_duckdb import clock_quality, read_condition_events, read_exploration
from tests.test_engineer_intelligence import _run, partial_db


def test_compound_state_keeps_columns_and_changes(tmp_path):
    path = partial_db(tmp_path / 'synthetic.duckdb')
    with duckdb.connect(str(path)) as conn:
        conn.execute('DROP TABLE TyresCompound')
        conn.execute('CREATE TABLE TyresCompound(ts DOUBLE, value1 INT, value2 INT, value3 INT, value4 INT)')
        conn.execute('INSERT INTO TyresCompound VALUES (0, 1, 2, 3, 400), (5, 1, 5, 3, 400), (6, 1, 5, 3, 400)')
        series = read_condition_events(conn, {'TyresCompound'}, 'TyresCompound')
    assert series['status'] == 'valid'
    channels = dict.fromkeys(('Fuel Level', 'Track Temperature', 'TyresTempCentre', 'Tyres Wear'))
    unknown = coach._maneuver_context(channels, {'TyresCompound': series}, 4, 7, 0, 10)
    assert unknown['TyresCompound']['first'] is None
    series['alignment'] = 'lap_origin_checked'
    context = coach._maneuver_context(channels, {'TyresCompound': series}, 4, 7, 0, 10)
    compound = context['TyresCompound']
    assert compound['first'] == (1, 2, 3, 400) and compound['last'] == (1, 5, 3, 400)
    assert compound['transitions'] == [{'ts': 5, 'value': (1, 5, 3, 400)}]
    a, b = _run('A'), _run('B')
    a['conditions']['compound'] = (1, 2, 3, 4)
    b['conditions']['compound'] = [1, 5, 3, 4]
    b['maneuvers'][0]['context'] = json.loads(json.dumps(context))
    result = short_maneuvers.compare(a, b)
    assert 'compound' in result['confounders']
    assert 'window_conditions_changed' in result['confounders']
    assert trial_context.differences({'compound': '1'}, a['conditions'], require_known=True)[1].count('compound') == 1


def test_event_states_cover_abs_domain_and_invalid_clock():
    with duckdb.connect() as conn:
        assert read_condition_events(conn, set(), 'ABS')['status'] == 'absent'
        conn.execute('CREATE TABLE ABS(ts DOUBLE, value INT)')
        assert read_condition_events(conn, {'ABS'}, 'ABS')['status'] == 'empty'
        conn.execute('INSERT INTO ABS VALUES (1, 7)')
        unknown = read_condition_events(conn, {'ABS'}, 'ABS')
        assert unknown['status'] == 'unknown' and unknown['unknown_codes'] == 1 and unknown['rows'] == [(1, 7)]
        conn.execute('INSERT INTO ABS VALUES (1, 0)')
        assert read_condition_events(conn, {'ABS'}, 'ABS')['status'] == 'incompatible'
    assert clock_quality([0, .01, .0175, .0275], 100)['state'] == 'irregular'
    bad = clock_quality([0, .01, .01, .005, .05], 100)
    assert (bad['duplicates'], bad['regressions'], bad['possible_gaps']) == (1, 1, 1)


def test_exploration_uses_declared_rate_and_isolates_invalid_column(tmp_path):
    path = partial_db(tmp_path / 'synthetic-exploration.duckdb')
    with duckdb.connect(str(path)) as conn:
        conn.execute("INSERT INTO channelsList VALUES ('RideHeights', 27, 'm'), ('TyresPressure', 10, 'bar')")
        conn.execute("CREATE TABLE RideHeights AS SELECT 0.06 value1, -0.03 value2, "
                     "CAST('NaN' AS DOUBLE) value3, 0.07 value4 FROM range(28)")
        conn.execute('CREATE TABLE TyresPressure AS SELECT 1 AS value')
    result = read_exploration(path, 'RideHeights', 2, None)
    assert result['declared_hz'] == 27 and result['samples'] == 28 and result['coverage_s'] == 1
    assert result['status'] == 'ok' and result['minimum'] < 0
    assert result['clock'] == 'sample_index' and result['alignment'] == 'unknown'
    assert result['recording_context']['track_layout'] == 'Grand Prix'
    assert _range_comparison_status(result, result) == 'duplicate'
    same = dict(result, recording_sha='different')
    assert _range_comparison_status(result, same) == 'same_context'
    assert _range_comparison_status(result, dict(same, recording_context={})) == 'unverified_context'
    changed = dict(same, recording_context={'track_layout': 'Short'})
    assert _range_comparison_status(result, changed) == 'different_recording_context'
    assert read_exploration(path, 'RideHeights', 3, None)['status'] == 'invalid_values'
    assert read_exploration(path, 'TyresPressure', 1, None)['status'] == 'incompatible'
