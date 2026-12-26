"""RE-VIS-03: visual context adapter. Provenance is explicit; absent data is never filled in."""

from tests.recordings import SARTHE
from pathlib import Path

import pytest

from stintoryx.telemetry import race_visual_context as ctx

REAL_SARTHE = SARTHE
FULL = {'car_name': 'Car X', 'car_class': 'GT3', 'car_origin': 'VERIFIED', 'circuit_id': 'Track Y',
        'circuit_origin': 'VERIFIED', 'session_type': 'Practice', 'session_origin': 'VERIFIED',
        'track_layout': 'GP', 'layout_origin': 'VERIFIED',
        'channel_catalog': [{'name': n, 'hz': hz, 'unit': u} for n, hz, u in (
            ('Ground Speed', 100, 'km/h'), ('Engine RPM', 100, 'RPM'), ('Throttle Pos', 50, '%'),
            ('Brake Pos', 50, '%'), ('TyresPressure', 10, 'kPa'), ('GPS Latitude', 10, 'deg'),
            ('GPS Longitude', 10, 'deg'), ('Lap Dist', 10, 'm'), ('Fuel Level', 20, 'L'))]}


class Series:
    """Duck-typed stand-in for a timeline series (real samples only)."""

    def __init__(self, name, unit, times, values, basis='reconstructed', kind='continuous', hz=10):
        self.name, self.unit, self.times, self.values = name, unit, times, values
        self.basis, self.kind, self.hz, self.phase_s = basis, kind, hz, 1 / hz

    def sample_at_or_before(self, t):
        from stintoryx.ui.widgets.race_timeline import TimelineSeries
        return TimelineSeries(self.name, self.unit, self.times, self.values, kind=self.kind,
                              basis=self.basis, hz=self.hz).sample_at_or_before(t)


def test_identity_declared_or_not_available():
    ident = ctx.identity(FULL)
    assert {k: v['value'] for k, v in ident.items()} == {
        'car': 'Car X', 'car_class': 'GT3', 'circuit': 'Track Y', 'layout': 'GP', 'session': 'Practice'}
    assert all(v['provenance'] == ctx.DECLARED for v in ident.values())
    missing = ctx.identity({'car_name': 'Car X', 'car_class': 'GT3', 'car_origin': 'NOT_AVAILABLE'})
    assert all(v['value'] is None and v['provenance'] == ctx.NOT_AVAILABLE for v in missing.values())
    assert ctx.identity(None)['circuit']['value'] is None


def test_instrument_status_and_snapshot_never_interpolate():
    speed = Series('Ground Speed', 'km/h', [0.0, 0.1, 0.2], [100.0, 110.0, 120.0])
    gear = Series('Gear', '', [0.0, 0.15], [3, 4], basis='measured', kind='step')
    inst = {i['key']: i for i in ctx.instruments(FULL, [speed, gear], [('Steering Pos', 'non_harmonic_rate')])}
    assert inst['speed']['status'] == ctx.RECONSTRUCTED and inst['speed']['range'] == (100.0, 120.0)
    assert inst['gear']['status'] == ctx.MEASURED
    assert inst['steering']['status'] == ctx.PARTIAL and inst['steering']['reason'] == 'non_harmonic_rate'
    assert inst['rpm']['status'] == ctx.CATALOG_ONLY and inst['rpm']['hz'] == 100
    assert inst['distance']['status'] == ctx.CATALOG_ONLY
    no_catalog = {i['key']: i for i in ctx.instruments({}, [], [])}
    assert no_catalog['rpm']['status'] == ctx.NOT_AVAILABLE
    snap = ctx.snapshot([speed, gear], 0.17)
    assert snap['speed']['value'] == 110.0 and snap['speed']['sample_time'] == 0.1  # last real sample
    assert snap['speed']['age_s'] == pytest.approx(0.07) and snap['gear']['value'] == 4
    assert 'speed' not in ctx.snapshot([speed], 0.5)  # beyond one own period: no value
    assert ctx.snapshot([speed], None) == {}
    assert [ctx.gear_label(v) for v in (0, -1, 3, None)] == ['N', 'R', '3', None]


def test_groups_spatial_and_track_origin():
    groups = {g['key']: [c['name'] for c in g['channels']] for g in ctx.channel_groups(FULL)}
    assert groups['tyres'] == ['TyresPressure'] and 'Fuel Level' in groups['powertrain']
    assert ctx.spatial(FULL)['status'] == 'gps_declared_not_read'
    distance_only = dict(FULL, channel_catalog=[{'name': 'Lap Dist', 'hz': 10, 'unit': 'm'}])
    assert ctx.spatial(distance_only)['status'] == 'distance_only'
    assert ctx.spatial(dict(FULL, channel_catalog=[{'name': 'Fuel Level', 'hz': 1, 'unit': 'L'}]))['status'] == 'none'
    assert ctx.spatial({})['status'] == 'unknown'
    assert ctx.track(FULL)['origin'] == 'lmu_metadata'
    assert ctx.track({}, svm_track='From SVM')['origin'] == 'svm_file'
    assert ctx.track({})['origin'] == 'none' and ctx.track({})['layout']['value'] is None


def test_real_lmu_recording_context_if_present():
    pytest.importorskip('duckdb')
    if not REAL_SARTHE.is_file():
        pytest.skip('Real Sarthe recording not present')
    from stintoryx.telemetry.race_duckdb import read_preview
    from stintoryx.ui.widgets.race_timeline import TimelineSeries
    report = read_preview(REAL_SARTHE)
    meta = report['session_metadata']
    ident = ctx.identity(meta)
    assert ident['car']['value'].startswith('Peugeot') and ident['car_class']['value'] == 'Hyper'
    assert ident['layout']['provenance'] == ctx.DECLARED and ident['session']['value'] == 'Practice'
    assert ctx.spatial(meta)['status'] == 'gps_declared_not_read'
    assert 'DriverName' not in str(meta) and 'SteamID' not in str(meta)
    series = [TimelineSeries(ch['name'], ch['unit'], ch['times'], ch['values'], kind='continuous',
                             basis='reconstructed', hz=ch['hz']) for ch in report['timeline']['channels']
              if ch['status'] == 'reconstructed']
    inst = {i['key']: i['status'] for i in ctx.instruments(meta, series)}
    assert inst['speed'] == inst['rpm'] == inst['throttle'] == inst['brake'] == ctx.RECONSTRUCTED
    assert inst['gear'] == ctx.NOT_AVAILABLE  # Gear is an event table, not in channelsList; events not passed
