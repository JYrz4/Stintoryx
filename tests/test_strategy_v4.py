"""STRATEGY-V4 / PIT-WALL-03: every resource has its say in the stop call; a stint whose own use leaves the observed
spread widens it (the median is not moved); the saving a stop-free finish takes is said, not offered; several captures
of one race replay as one session. SYNTHETIC lines only (labelled); the real comparison is docs/STRATEGY_V4.md."""
import json
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx import live
from stintoryx.strategy import pit_wall as pw
from stintoryx.live.hub import LiveHub


def _race(uses, pit_after=None, laps_total=30):
    """SYNTHETIC VE-only lap-limited race: `uses[n]` % on lap n+1; a refill to 100 % on lap `pit_after` + 1."""
    base = {'contract': live.CONTRACT, 'session_uid': 'synthetic:v4', 'evidence': 'synthetic'}
    yield dict(base, type='event', event='SESSION_START', capture_ns=1)
    yield dict(base, type='status', state='LIVE', reason='', capture_ns=1)
    ve, stops = 100.0, 0
    for k, u in enumerate(uses):
        n = k + 1
        pit = pit_after is not None and n == pit_after + 1
        if pit:
            ve, stops = 100.0, stops + 1
        first, ve = ve, ve - u
        ns = int(n * 100e9)
        lap = {'lap_uid': f'v{n}', 'lap_number': n, 'lap_time_s': 100.0, 'complete': True, 'count_flag': 2,
               'invalidated': False, 'pit': pit, 'channels': {'Virtual Energy': {'values': [{'first': first, 'last': ve}]}}}
        yield dict(base, type='event', event='LAP_COMPLETED', lap=lap, capture_ns=ns)
        frame = {'lap': n, 'fuel_l': None, 'fuel_capacity_l': None, 've': ve / 100, 'phase': 5, 'in_pits': False,
                 'remaining_s': None, 'max_laps': laps_total, 'car': 'Synthetic', 'car_class': 'Hypercar',
                 'track': 'Synthetic', 'session_kind': 'Race'}
        yield dict(base, type='frame', state='LIVE', frame=dict(pw.FRAME_NOT_GIVEN, **frame), capture_ns=ns)
        yield dict(base, type='standings', capture_ns=ns, cars=[{'slot': 1, 'is_player': True, 'place': 1,
                   'car_class': 'Hypercar', 'laps': n, 'pitstops': stops, 'in_pits': False}])


def _hub(lines):
    hub = LiveHub()
    for item in lines:
        hub.ingest(item)
    return hub


def _res(level, low, med, high, need):
    return {'level': level, 'use': {'low': low, 'median': med, 'high': high, 'kind': 'p10_p90', 'n': 8, 'stint': None},
            'laps_left': {'low': round(level / high, 2), 'median': round(level / med, 2), 'high': round(level / low, 2)},
            'full_stint': {'low': None, 'median': None, 'high': None}}


def _r(resources, limit, need):
    return {'status': 'ready', 'laps': 8, 'resources': resources, 'unknown': [], 'limit': limit, 'to_go': round(need),
            'need': need, 'done': 10, 'stops': {'low': 1, 'median': 1, 'high': 1},
            'window': {'low': None, 'median': None, 'high': None}, 'lap_s': 100.0, 'pace': None, 'pit_loss_s': None}


def test_a_resource_short_even_at_its_best_use_is_a_stop_whoever_limits_by_median():
    hub = _hub(_race([3.0] * 8))
    # fuel limits by median (8.0 laps) but its wide spread reaches 9.6; VE is 8.3 at best: short of 10 by 1.7 laps
    fuel, ve = _res(16.0, 1.67, 2.0, 2.2, 10), _res(20.0, 2.4, 2.45, 2.5, 10)
    r = _r({'fuel': fuel, 've': ve}, 'fuel', 10.0)
    sits = pw.situations(hub, r, None)
    stop = next(s for s in sits if s['code'] == 'stop_needed')
    assert r['call'] == 'stop' and stop['data']['limit'] == 've'          # the resource that forces it is said
    # both reach at their worst: ok; one reaches only at its best: marginal (unchanged rule, per resource)
    ok = _r({'fuel': _res(30.0, 1.9, 2.0, 2.1, 10), 've': _res(30.0, 2.4, 2.45, 2.5, 10)}, 'fuel', 10.0)
    pw.situations(hub, ok, None)
    assert ok['call'] == 'ok'
    tight = _r({'fuel': _res(20.0, 1.8, 2.0, 2.3, 10), 've': _res(30.0, 2.4, 2.45, 2.5, 10)}, 'fuel', 10.0)
    pw.situations(hub, tight, None)
    assert tight['call'] == 'marginal'


def test_this_stints_own_use_widens_the_spread_and_is_said():
    uses = [3.0, 3.05, 2.95, 3.0, 3.02, 2.98, 3.0, 3.0, 3.1] + [2.6, 2.62, 2.58, 2.6]   # pit on lap 9, then saving
    hub = _hub(_race(uses, pit_after=8))
    r = pw.resources(hub)
    ve = r['resources']['ve']
    assert ve['use']['stint']['n'] >= 2 and ve['use']['stint']['outside']
    assert ve['use']['low'] <= ve['use']['stint']['median'] < ve['use']['stint']['before']['low']   # widened
    assert ve['use']['median'] == pw.band(hub._pace.energy.per_lap)[1]                          # median kept
    sits = pw.situations(hub, r, None)
    changed = next(s for s in sits if s['code'] == 'use_changed')
    assert changed['data']['rel'] < 0 and changed['data']['limit'] == 've'
    # no stop yet: nothing to compare, nothing widened
    plain = pw.resources(_hub(_race([3.0, 3.05, 2.95, 3.0, 3.02])))
    assert plain['resources']['ve']['use']['stint'] is None
    # one lap of the new stint is not enough (STINT_MIN_LAPS)
    one = pw.resources(_hub(_race(uses[:10], pit_after=8)))
    assert one['resources']['ve']['use']['stint'] is None


def test_the_saving_a_stop_free_finish_takes_is_said_only_between_the_offer_and_the_info_limit():
    hub = _hub(_race([3.0] * 8))
    # 20 % VE at 2.45 for 9.5 laps: needs 2.11 a lap -> 14 % (above the 8 % offered): said, not offered
    r = _r({'ve': _res(20.0, 2.4, 2.45, 2.5, 9.5)}, 've', 9.5)
    codes = {s['code']: s for s in pw.situations(hub, r, None)}
    assert 'save_needed' in codes and 'save_to_skip' not in codes
    assert pw.SAVE_MAX_PCT < codes['save_needed']['data']['pct'] <= pw.SAVE_INFO_MAX_PCT
    # far from it (a 60 % saving is no alternative): nothing said
    far = _r({'ve': _res(10.0, 2.4, 2.45, 2.5, 9.5)}, 've', 9.5)
    assert 'save_needed' not in {s['code'] for s in pw.situations(hub, far, None)}
    # the largest saving of the resources short of the flag is the one said
    two = _r({'fuel': _res(17.0, 1.9, 2.0, 2.1, 9.5), 've': _res(20.0, 2.4, 2.45, 2.5, 9.5)}, 'fuel', 9.5)
    s = next(x for x in pw.situations(hub, two, None) if x['code'] == 'save_needed')
    assert s['data']['limit'] == max(s['data']['each'], key=s['data']['each'].get) and set(s['data']['each']) == {'fuel', 've'}


def test_several_captures_of_one_race_replay_as_one_session(tmp_path):
    lines = list(_race([3.0] * 10))
    a, b = tmp_path / 'a.jsonl', tmp_path / 'b.jsonl'
    a.write_text('\n'.join(json.dumps(x) for x in lines[:17]), encoding='utf-8')
    second = [dict(x, session_uid='another-trial-run') for x in lines[:1] + lines[17:]]   # a new trial, same race
    b.write_text('\n'.join(json.dumps(x) for x in second), encoding='utf-8')
    merged = list(pw.captures_lines([a, b]))
    assert sum(1 for x in merged if x.get('event') == 'SESSION_START') == 1
    assert {x['session_uid'] for x in merged if 'session_uid' in x} == {'synthetic:v4'}
    hub = _hub(merged)
    assert len(hub.laps) == 10                            # the second file's laps join the first one's
    assert pw.main(['replay', '--capture', str(a), str(b)]) == 0


def test_the_new_situations_have_spanish_and_english_texts():
    from stintoryx.ui.widgets.race_live_texts import TEXTS
    for code in ('save_needed', 'use_changed'):
        assert TEXTS['es-ES'][f'wall.{code}'] and TEXTS['en-US'][f'wall.{code}']
        assert pw.ACTIONS[code] == 'note'
