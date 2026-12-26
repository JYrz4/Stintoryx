"""RACE-ENGINEER-03: recording <-> .svm association, the driver's setup memory and the History flow."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from stintoryx.setups import race_setup_memory as mem
from stintoryx.sessions.race_catalog import RealLapInfo, RealSessionInfo
from stintoryx.setups.race_engineer import read_setup

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# CarSetup key -> (.svm section, .svm key, default raw, menu text)
BASE = {'VM_REAR_WING': ('REARWING', 'RWSetting', 1, 'P2'),
        'VM_FRONT_ANTISWAY': ('SUSPENSION', 'FrontAntiSwaySetting', 3, 'P3'),
        'VM_BRAKE_BALANCE': ('CONTROLS', 'RearBrakeSetting', 14, '53.7:46.3'),
        'VM_FUEL_LEVEL': ('GENERAL', 'FuelSetting', 89, '0.94'),
        'WM_CAMBER-W_FL': ('FRONTLEFT', 'CamberSetting', 28, '-1.2 deg'),
        'WM_COMPOUND-W_FL': ('FRONTLEFT', 'CompoundSetting', 1, 'Soft'),
        'VM_DIFF_PRELOAD': ('DRIVELINE', 'DiffPreloadSetting', 19, '95 Nm'),
        'VM_FRONT_TOEIN': ('SUSPENSION', 'FrontToeInSetting', 14, '-0.12 deg'),
        'VM_REAR_TOEIN': ('SUSPENSION', 'RearToeInSetting', 24, '0.47 deg')}


def car_setup_json(changes=None, ranges=None):
    values = {k: v[2] for k, v in BASE.items()}
    values.update(changes or {})
    return json.dumps({'symmetric': True, **{k: {'value': values[k], 'stringValue': f'v{values[k]}',
                                                   'minValue': 0, 'maxValue': (ranges or {}).get(k, 50),
                                                   'available': True} for k in BASE},
                       'VM_GEAR_9': {'value': 0, 'stringValue': 'N/D', 'available': False}})


def write_svm(folder: Path, name: str, changes=None, car='Synthetic_GT3 Hypercar') -> Path:
    raw = {k: v[2] for k, v in BASE.items()}
    raw.update(changes or {})
    sections = {}
    for key, (section, svm_key, _, text) in BASE.items():
        sections.setdefault(section, []).append(f'{svm_key}={raw[key]}//{text}')
    body = f'VehicleClassSetting="{car}"\nUpgradeSetting=(0,0,0,0)\n'
    body += ''.join(f'\n[{s}]\n' + '\n'.join(lines) + '\n' for s, lines in sections.items())
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(body, encoding='utf-8')
    return path


def session(sha='a' * 64, changes=None, date='2026-11-10T10_00_00Z', kind='Practice', laps=(), weather='Despejado'):
    laps = [RealLapInfo(i + 1, True, t, 4000, 0, 4000, verification_status='verified', lap_uid=f'{sha}:{i}',
                        recorded_lap_time_s=t) for i, t in enumerate(laps)]
    return RealSessionInfo(sha[:16], f'C:/rec/{sha[:6]}.duckdb', f'{sha[:6]}.duckdb', 1, sha, 'Fuji Speedway', 'GP',
                           'Team #7:WEC', 'Hyper', kind, date, 100.0, len(laps), 0, laps, 'VERIFIED_READY', 'ok',
                           {'WeatherConditions': weather}, mem.read_car_setup(car_setup_json(changes)))


def test_car_setup_is_read_compactly_and_the_space_ignores_track_dependent_ranges():
    cs = mem.read_car_setup(car_setup_json())
    assert cs['values']['VM_REAR_WING'] == [1, 'v1', 0, 50] and 'VM_GEAR_9' not in cs['values']   # unavailable left out
    assert cs['changed_in_session'] == []
    # Fuel capacity / compounds depend on the track or weather: same car, same space.
    other_fuel = mem.read_car_setup(car_setup_json(ranges={'VM_FUEL_LEVEL': 70, 'WM_COMPOUND-W_FL': 6}))
    assert other_fuel['space'] == cs['space']
    assert mem.read_car_setup(car_setup_json(ranges={'VM_REAR_WING': 9}))['space'] != cs['space']
    for bad in (None, '', '{', '[]', json.dumps({'VM_X': {'value': True, 'available': True}})):
        assert mem.read_car_setup(bad) == {}
    assert mem.version_id(cs) == mem.version_id(mem.read_car_setup(car_setup_json({'VM_FUEL_LEVEL': 40})))
    assert mem.version_id(cs) != mem.version_id(mem.read_car_setup(car_setup_json({'VM_REAR_WING': 2})))


def test_association_states_are_evidence_based(tmp_path):
    rec = session().car_setup
    same = read_setup(write_svm(tmp_path / 'Fuji', 'same.svm', {'VM_FUEL_LEVEL': 40, 'WM_COMPOUND-W_FL': 0}))
    near = read_setup(write_svm(tmp_path / 'Fuji', 'near.svm', {'VM_REAR_WING': 2, 'VM_DIFF_PRELOAD': 20}))
    far = read_setup(write_svm(tmp_path / 'Fuji', 'far.svm', {k: 0 for k in BASE}))
    a = mem.associate(rec, [far, same])
    assert (a['status'], a['setup'].name, a['diff']['core']) == ('confirmed', 'same.svm', [])
    assert mem.associate(rec, [near, same])['status'] == 'ambiguous'   # a rival within MARGIN: not proof
    assert {d[0] for d in a['diff']['stint']} == {'VM_FUEL_LEVEL', 'WM_COMPOUND-W_FL'}   # shown, not counted
    # Compound indices differ between files ('100% Soft' #0 vs 'Soft' #1): the same tyre is no difference.
    soft = mem.read_car_setup(car_setup_json())
    soft['values']['WM_COMPOUND-W_FL'][1] = '100% Soft'
    svm_soft = read_setup(write_svm(tmp_path / 'Fuji', 'soft.svm', {'WM_COMPOUND-W_FL': 0}))
    assert mem.compare(soft, svm_soft)['stint'] == []
    assert mem.label('VM_FRONT_3RD_FASTBUMP') == 'Front 3rd Fastbump'
    a = mem.associate(rec, [far, near])
    assert (a['status'], a['setup'].name, len(a['diff']['core'])) == ('probable', 'near.svm', 2)
    near2 = read_setup(write_svm(tmp_path / 'Spa', 'near2.svm', {'VM_FRONT_ANTISWAY': 4}))
    a = mem.associate(rec, [near, near2])
    assert a['status'] == 'ambiguous' and a['rivals'] == ['near.svm']
    a = mem.associate(rec, [far])
    assert a['status'] == 'unknown' and a['setup'].name == 'far.svm'        # nearest still reported
    assert mem.associate({}, [same])['status'] == 'no_data'
    # A setup of another car (most settings missing) is never a candidate.
    other = tmp_path / 'other.svm'
    other.write_text('VehicleClassSetting="Other"\n[REARWING]\nRWSetting=1//P2\n', encoding='utf-8')
    assert mem.associate(rec, [read_setup(other)]) == dict(mem.associate(rec, []), status='unknown')
    # The driver's correction wins and is reported as such.
    fix = {'svm_sha': near.digest, 'svm_name': near.name}
    a = mem.associate(rec, [same, near], fix)
    assert (a['status'], a['source'], a['setup'].name) == ('manual', 'manual', 'near.svm')
    assert mem.associate(rec, [same], fix)['status'] == 'manual_missing'


def test_memory_corrections_and_marks_persist_and_a_damaged_file_is_never_overwritten(tmp_path):
    path = tmp_path / 'race_setup_memory.json'
    setup = read_setup(write_svm(tmp_path, 'a.svm'))
    assert mem.load_memory(path) == (mem._empty(), None)
    mem.save_correction('r' * 64, setup, path)
    mem.save_mark('v1', path, favorite=True)
    mem.save_mark('v1', path, validated=True, objective='race', note='estable')
    data, error = mem.load_memory(path)
    assert error is None and data['corrections']['r' * 64]['svm_sha'] == setup.digest
    assert {k: data['marks']['v1'][k] for k in ('favorite', 'validated', 'objective', 'note')} == \
        {'favorite': True, 'validated': True, 'objective': 'race', 'note': 'estable'}
    mem.save_correction('r' * 64, None, path)
    assert mem.load_memory(path)[0]['corrections'] == {}
    for bad in ({'favorite': 'yes'}, {'objective': 'sprint'}, {'color': 'red'}, {}):
        with pytest.raises(ValueError):
            mem.save_mark('v1', path, **bad)
    for damaged in (b'{not json', b'{"version": 2, "corrections": {}, "marks": {}}'):
        path.write_bytes(damaged)
        assert mem.load_memory(path)[1] == 'memory_unreadable'
        with pytest.raises(ValueError):
            mem.save_mark('v1', path, favorite=True)
        assert path.read_bytes() == damaged


def test_memory_groups_versions_by_car_and_track_without_ranking_by_lap_time():
    v1a = session('a' * 64, date='2026-11-01T10_00_00Z', laps=(91.2, 90.8))
    v1b = session('b' * 64, {'VM_FUEL_LEVEL': 30}, date='2026-11-02T10_00_00Z', kind='Qualify', laps=(90.1,))
    v2 = session('c' * 64, {'VM_REAR_WING': 3}, date='2026-11-03T10_00_00Z', kind='Race', laps=(89.0,), weather='Lluvia')
    groups = mem.build_memory([v2, v1b, v1a], {'marks': {mem.version_id(v1a.car_setup): {'validated': True}}})
    assert len(groups) == 1 and groups[0]['cars'] == {'Team #7:WEC'}
    first, second = groups[0]['versions']
    assert len(first['sessions']) == 2 and first['laps'] == 3 and first['best_s'] == 90.1
    assert first['objectives'] == {'practice', 'qualifying'} and first['mark'] == {'validated': True}
    assert second['changes'] == [('VM_REAR_WING', 'v1', 'v3')] and second['best_s'] == 89.0
    assert second['mark'] == {} and second['weather'] == {'Lluvia'}     # faster, but not validated
    assert mem.recall(v2, groups) == (groups[0], second)
    assert mem.recall(session('d' * 64), []) == (None, None)
    assert mem.label('WM_CAMBER-W_FL') == 'Camber FL'


def test_index_reinspects_entries_without_car_setup_and_waits_for_a_wal(tmp_path):
    from stintoryx.sessions.race_catalog_index import CatalogIndex
    folder = tmp_path / 'Telemetry'
    folder.mkdir()
    old, writing = folder / 'a.duckdb', folder / 'b.duckdb'
    for path in (old, writing):
        path.write_bytes(b'DUCK')
        os.utime(path, (time.time() - 60, time.time() - 60))
    (folder / 'b.duckdb.wal').write_bytes(b'')
    index = CatalogIndex(tmp_path / 'index.json')
    stat = old.stat()
    legacy = session().to_dict()
    legacy.pop('car_setup')
    index.files[str(old.resolve())] = {'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns, 'session': legacy,
                                       'indexed_at': '2026-11-10T10:00:00+00:00'}
    plan = index.plan([str(folder)])
    assert [p for p, _, _ in plan.inspect] == [str(old.resolve())]
    assert plan.pending == [str(writing.resolve())]
    assert RealSessionInfo.from_dict(legacy).car_setup == {}


def _dispose(panel):
    from PySide6.QtCore import QCoreApplication, QEvent
    if panel._watcher is not None:
        panel._watcher.stop()
    panel._reader.cancel(silent=True)
    panel.close()
    panel.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_history_shows_the_association_keeps_the_correction_and_the_marks(tmp_path, qapp):
    from stintoryx.core.lmu_paths import LmuFolders
    from stintoryx.sessions import HistoryStore
    from stintoryx.ui.widgets.race_history_panel import RaceHistoryPanel
    lmu = tmp_path / 'LMU'
    (lmu / 'UserData' / 'Telemetry').mkdir(parents=True)
    setups = lmu / 'UserData' / 'player' / 'Settings'
    write_svm(setups / 'Fuji', 'base.svm')
    other = write_svm(setups / 'Spa', 'tweak.svm', {k: 0 for k in BASE})
    before = {p: p.read_bytes() for p in setups.rglob('*.svm')}
    memory = tmp_path / 'race_setup_memory.json'
    rec = session(laps=(90.5,))

    def panel_with(sessions):
        panel = RaceHistoryPanel(HistoryStore(tmp_path / 'journal.json'), memory_path=memory)
        panel._reader.cancel(silent=True)
        panel.set_lmu_folders(LmuFolders(None, detect_steam=lambda: lmu))
        panel._apply_catalog(sessions)
        panel._real_sessions_table.selectRow(0)
        return panel

    panel = panel_with([rec])
    try:
        text = panel._auto_setup.text()
        # ING-02 closure: identical recorded values are named as such, never as a confirmed file
        assert 'base.svm' in text and ('VALORES IDÉNTICOS' in text or 'IDENTICAL VALUES' in text)
        assert 'Team #7:WEC' in panel._memory_label.text() and not panel._marks_row.isHidden()
        panel.choose_svm(other)                      # the driver corrects it
        assert 'tweak.svm' in panel._auto_setup.text() and panel._associated_svm.svm_name == 'tweak.svm'
        panel._mark_validated.setChecked(True)
        panel._mark_objective.setCurrentIndex(2)
        panel._mark_objective.activated.emit(2)
    finally:
        _dispose(panel)
    panel = panel_with([rec])                        # a new start remembers both
    try:
        assert 'tweak.svm' in panel._auto_setup.text() and panel._svm_path == other
        assert panel._mark_validated.isChecked() and panel._mark_objective.currentData() == 'race'
        panel._clear_svm()                           # back to automatic
        assert 'base.svm' in panel._auto_setup.text()
    finally:
        _dispose(panel)
    assert {p: p.read_bytes() for p in setups.rglob('*.svm')} == before     # .svm stay read-only


def test_detected_lmu_folder_is_watched_once_and_a_removal_is_respected(tmp_path, qapp, monkeypatch):
    from stintoryx.core.lmu_paths import LmuFolders
    from stintoryx.core.settings_service import SettingsService
    from stintoryx.sessions import HistoryStore
    from tests.test_race_catalog_watcher import FakeReader
    from stintoryx.ui.widgets import race_catalog_watcher
    from stintoryx.ui.widgets.race_history_panel import RaceHistoryPanel
    monkeypatch.setattr(race_catalog_watcher, 'CatalogReader', lambda parent=None: FakeReader(parent))
    lmu = tmp_path / 'LMU'
    (lmu / 'UserData' / 'Telemetry').mkdir(parents=True)
    settings = SettingsService(tmp_path / 'settings.json')

    def panel():
        p = RaceHistoryPanel(HistoryStore(tmp_path / 'journal.json'), index_path=tmp_path / 'index.json',
                             settings=settings)
        p.set_lmu_folders(LmuFolders(settings, detect_steam=lambda: lmu))
        return p

    first = panel()
    try:
        assert settings.get('race_catalog_folders') == [str((lmu / 'UserData' / 'Telemetry').resolve())]
        assert settings.get('race_catalog_lmu_auto_watch') is True
        first._remove_watched_folder()
    finally:
        _dispose(first)
    second = panel()
    try:
        assert settings.get('race_catalog_folders') == []          # the driver's removal stands
    finally:
        _dispose(second)
