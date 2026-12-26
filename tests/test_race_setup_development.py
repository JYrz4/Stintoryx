"""RACE-ENGINEER-04: guided setup development rebuilt from recordings (stages, measurement, learning)."""
from __future__ import annotations

import itertools

from stintoryx.setups import race_setup_development as dev
from stintoryx.setups import race_setup_memory as mem
from stintoryx.sessions.race_catalog import RealLapInfo, RealSessionInfo
from tests.test_race_setup_memory import BASE, car_setup_json

RANGES = {k: 40 for k in BASE}          # every setting 0..40: radical >= 10 steps, fine = 1 step
_n = itertools.count()


def run(changes=None, laps=(), day=1, circuit='Fuji Speedway', kind='Practice', weather='Despejado'):
    """One recording: setup = BASE + changes, verified LMU lap times `laps`."""
    i = next(_n)
    sha = f'{i:064x}'
    laps = [RealLapInfo(n + 1, True, t, 4000, 0, 4000, verification_status='verified', lap_uid=f'{sha}:{n}',
                        recorded_lap_time_s=t) for n, t in enumerate(laps)]
    return RealSessionInfo(sha[:16], f'C:/rec/{i}.duckdb', f'{i}.duckdb', 1, sha, circuit, 'GP', 'Team #7', 'Hyper',
                           kind, f'2026-11-{day:02d}T10_{i % 60:02d}_00Z', 100.0, len(laps), 0, laps,
                           'VERIFIED_READY', 'ok', {'WeatherConditions': weather},
                           mem.read_car_setup(car_setup_json(changes, RANGES)))


def guide(sessions, objective='race', marks=None):
    groups = mem.build_memory(sessions)
    group = next(g for g in groups if g['circuit'] == sessions[0].circuit_id)
    return dev.guide(group, groups, objective, marks)


SLOW, FAST = (90.0, 90.1, 90.05), (89.5, 89.6, 89.55)


def test_a_fresh_car_starts_in_exploration_with_a_direction_agnostic_swing():
    g = guide([run(laps=(90.0,))])
    assert g['stage'] == 'exploration' and g['reference'] is None and g['steps'] == []
    nxt = g['next']
    assert nxt['action'] == 'swing' and nxt['lever'] == 'VM_REAR_WING'
    assert (nxt['index'], nxt['min'], nxt['max'], nxt['target_index']) == (1, 0, 40, 40)   # the far end
    assert set(g['levers']) == {'VM_REAR_WING', 'VM_FRONT_ANTISWAY', 'VM_BRAKE_BALANCE', 'VM_DIFF_PRELOAD',
                                'WM_CAMBER-W_FL'}


def test_steps_compare_blocks_of_runs_and_only_call_a_difference_beyond_the_noise():
    # Two short outings on the base (LMU writes one file each) form one block of 4 laps.
    base = [run(laps=SLOW[:2], day=1), run(laps=SLOW[2:] + (90.1,), day=1)]
    g = guide(base + [run({'VM_REAR_WING': 11}, laps=FAST, day=2)])
    step = g['steps'][0]
    assert (step['from'], step['to'], step['kind'], step['single'], step['runs']) == (1, 2, 'radical', True, (2, 1))
    assert step['measure']['verdict'] == 'better' and step['measure']['delta_s'] < -step['measure']['noise_s']
    assert step['changes'][0]['old'] == 'v1' and step['changes'][0]['new'] == 'v11'
    assert g['next']['action'] == 'confirm' and (g['next']['back_to'], g['next']['keep']) == (1, 2)
    # Too few laps on one side: nothing is concluded.
    short = guide([run(laps=SLOW), run({'VM_REAR_WING': 11}, laps=FAST[:2], day=2)])['steps'][0]
    assert short['measure']['verdict'] == 'not_measured' and short['measure']['delta_s'] is None
    # Within the spread of the laps: no difference is claimed.
    noisy = guide([run(laps=(90.0, 90.6, 90.3)), run({'VM_REAR_WING': 11}, laps=(89.9, 90.5, 90.2), day=2)])
    assert noisy['steps'][0]['measure']['verdict'] == 'inconclusive'
    # A one-step change needs REFINE_LAPS on each side.
    fine = guide([run(laps=SLOW), run({'VM_REAR_WING': 2}, laps=FAST, day=2)])['steps'][0]
    assert fine['kind'] == 'fine' and fine['measure']['verdict'] == 'not_measured' and fine['measure']['required'] == 5


def test_packages_caveats_and_a_b_a_confirmation():
    g = guide([run(laps=SLOW), run({'VM_REAR_WING': 11, 'VM_FRONT_ANTISWAY': 20, 'VM_FUEL_LEVEL': 30}, laps=FAST, day=2)])
    step = g['steps'][0]
    assert not step['single'] and step['caveats'] == ['fuel'] and g['effects'] == {}   # a package teaches no lever
    assert {c['lever'] for c in step['changes']} == {'VM_REAR_WING', 'VM_FRONT_ANTISWAY'}
    g = guide([run(laps=SLOW), run({'VM_REAR_WING': 11}, laps=FAST, day=2), run(laps=SLOW, day=3)])
    assert g['steps'][0]['confirmed'] and g['steps'][1]['measure']['verdict'] == 'worse' and g['steps'][1]['revert']
    assert g['next']['action'] == 'swing'          # confirmed: back to exploring the next lever


def _explored(day0=1):
    """Base, then a measured radical swing on three levers, each from the base (A-B-A included)."""
    out = [run(laps=SLOW, day=day0)]
    for i, (key, value) in enumerate((('VM_REAR_WING', 11), ('VM_FRONT_ANTISWAY', 13), ('VM_DIFF_PRELOAD', 30))):
        faster = key == 'VM_REAR_WING'
        out.append(run({key: value}, laps=FAST if faster else (90.05, 90.1, 90.0), day=day0 + 1 + 2 * i))
        out.append(run(laps=SLOW, day=day0 + 2 + 2 * i))
    return out


def test_after_exploration_refinement_follows_the_measured_direction_then_validation():
    runs = _explored()
    g = guide(runs)
    assert g['stage'] == 'refinement' and set(g['explored']) == {'VM_REAR_WING', 'VM_FRONT_ANTISWAY', 'VM_DIFF_PRELOAD'}
    assert g['reference']['source'] == 'best_measured' and g['reference']['version'] == 2   # RW 11 was fastest
    nxt = g['next']
    assert nxt['action'] == 'step' and nxt['lever'] == 'VM_REAR_WING'
    assert (nxt['index'], nxt['target_index']) == (11, 12)       # one more step the way that helped
    # Three one-step changes that do not rise above the noise: validate the reference.
    five = (89.55, 89.5, 89.6, 89.55, 89.5)
    runs += [run({'VM_REAR_WING': 11}, laps=five, day=20)]
    for d, rw in ((21, 12), (22, 11), (23, 12)):
        runs.append(run({'VM_REAR_WING': rw}, laps=five, day=d))
    g = guide(runs)
    assert g['stage'] == 'validation' and g['next']['action'] == 'long_run' and g['next']['laps'] == 10
    assert guide(runs, 'qualifying')['next']['action'] == 'attempts'
    # Only the driver's own validation closes it, and it becomes the reference.
    groups = mem.build_memory(runs)
    vid = mem.version_id(runs[1].car_setup)
    g = dev.guide(groups[0], groups, 'race', {vid: {'validated': True}})
    assert g['stage'] == 'validated' and g['reference']['source'] == 'validated' and g['next'] is None


def test_lessons_from_the_same_car_at_another_track_guide_refinement():
    spa = [run(laps=SLOW, circuit='Spa'), run({'VM_DIFF_PRELOAD': 5}, laps=FAST, day=2, circuit='Spa')]
    fuji = _explored(day0=5)
    groups = mem.build_memory(spa + fuji)
    effects = dev.lever_effects(groups, groups[0]['space'])
    assert sorted(s['circuit'] for s in effects['VM_DIFF_PRELOAD']) == ['Fuji Speedway', 'Fuji Speedway', 'Spa']
    spa_step = next(s for s in effects['VM_DIFF_PRELOAD'] if s['circuit'] == 'Spa')
    assert spa_step['measure']['verdict'] == 'better' and spa_step['changes'][0]['steps'] == -14
    # Fuji's refinement can use what Spa taught: the diff preload helped going down.
    g = dev.guide(next(g for g in groups if g['circuit'] == 'Fuji Speedway'), groups, 'race')
    assert g['next']['action'] == 'step' and g['next']['evidence']['circuit'] in ('Spa', 'Fuji Speedway')
    # Objective changes the metric: qualifying compares best laps.
    assert dev.metric([90.0, 89.0, 91.0], 'qualifying') == 89.0 and dev.metric([90.0, 89.0, 91.0], 'race') == 90.0


def test_axle_pairs_count_as_one_lever_and_ranges_drive_the_step_kind():
    old = mem.read_car_setup(car_setup_json(None, RANGES))
    new = mem.read_car_setup(car_setup_json({'WM_CAMBER-W_FL': 18}, RANGES))
    rows = dev.changes(old, new)
    assert [(r['lever'], r['steps'], r['share']) for r in rows] == [('WM_CAMBER-W_FL', -10, 0.25)]
    assert dev.kind(rows) == 'radical' and dev.kind([]) == 'none'
    assert dev.lever_of('WM_SPRING-W_RR') == 'WM_SPRING-W_RL'
    legacy = {'values': {'VM_REAR_WING': [1, 'P2']}}       # indexed before ranges were stored
    assert not dev.adjustable(legacy, 'VM_REAR_WING')


def test_history_shows_the_development_block_for_the_selected_recording(tmp_path):
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from stintoryx.sessions import HistoryStore
    from tests.test_race_setup_memory import _dispose
    from stintoryx.ui.widgets.race_history_panel import RaceHistoryPanel
    QApplication.instance() or QApplication([])
    runs = _explored()
    panel = RaceHistoryPanel(HistoryStore(tmp_path / 'journal.json'), memory_path=tmp_path / 'memory.json')
    try:
        panel._apply_catalog(runs)
        newest = max(range(len(runs)), key=lambda i: runs[i].session_date)
        panel._real_sessions_table.selectRow(newest)
        text = panel._development.toPlainText()
        assert not panel._development.isHidden()
        assert ('REFINAMIENTO' in text or 'REFINEMENT' in text) and 'Rear Wing' in text
        assert ('11 → 12' in text) or ('paso 12' in text) or ('step 12' in text)
        panel._mark_validated.setChecked(True)          # the driver validates this version
        text = panel._development.toPlainText()
        assert 'VALIDADO' in text or 'VALIDATED' in text
        panel._apply_catalog([])
        assert panel._development.isHidden()
    finally:
        _dispose(panel)


def test_an_empty_menu_text_from_lmu_falls_back_to_the_index(tmp_path):
    from stintoryx.setups.race_engineer import read_setup
    from tests.test_race_setup_memory import write_svm
    assert mem.shown([21, '', 0, 45]) == '#21' and mem.shown([3, 'P3']) == 'P3'
    old = mem.read_car_setup(car_setup_json(None, RANGES))
    new = mem.read_car_setup(car_setup_json({'VM_REAR_WING': 12}, RANGES))
    new['values']['VM_REAR_WING'][1] = ''
    assert dev.changes(old, new)[0]['new'] == '#12'
    # Compound indices mean different things in .svm and CarSetup: without the text, no difference is claimed.
    old['values']['WM_COMPOUND-W_FL'][1] = ''
    svm = read_setup(write_svm(tmp_path, 'c.svm', {'WM_COMPOUND-W_FL': 0}))
    assert all(d[0] != 'WM_COMPOUND-W_FL' for d in mem.compare(old, svm)['stint'])
