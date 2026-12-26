"""LIVE-ENGINEER-01: on-demand answers from accredited live facts (no model, no Qt, read-only).

Each answer is a list of lines: observation (MEASURED / CALCULATED), hypothesis, recommendation or NOT AVAILABLE.
Every number comes from LiveHub (latest frame, counted laps, live_strategy, race_view). Nothing is answered outside
LIVE. A change over the stint never names the setup as its cause: driving, traffic, conditions, fuel load and tyre
life stay open. Setup diagnosis stays in the Guided Session, whose engine needs a Base .svm and the driver's words.
"""
from __future__ import annotations

import copy
from statistics import median

from stintoryx.telemetry import race_stint as rs
from stintoryx.live.hub import LiveHub

TOPICS = ('energy', 'tyres', 'brakes', 'stint', 'driving', 'race', 'car')
TREND_LAPS = 6
# Smallest change worth reporting (HYPOTHESIS, to tune with real stints): above normal lap-to-lap scatter.
MIN_DELTA = {'lap_time': 0.3, 'fuel': 0.05, 've': 0.05, 'tyre_front': 2.0, 'tyre_rear': 2.0, 'pressure_front': 2.0,
             'pressure_rear': 2.0, 'carcass_front': 2.0, 'carcass_rear': 2.0, 'brake_front': 20.0, 'brake_rear': 20.0,
             'wear_front': 0.1, 'wear_rear': 0.1}
TOPIC_TRENDS = {'energy': ('fuel', 've'), 'tyres': ('tyre_front', 'tyre_rear', 'carcass_front', 'carcass_rear',
                                                    'pressure_front', 'pressure_rear', 'wear_front', 'wear_rear'),
                'brakes': ('brake_front', 'brake_rear'), 'stint': ('lap_time', 'fuel', 've')}
SIDE_DELTA = {'tyre': 5.0, 'brake': 40.0}
MAX_AGE_MS = 2000.0
# where each answer line comes from (longest matching key prefix); shown with the answer
SOURCES = (('now_fuel', 'frame.fuel_l'), ('now_ve', 'frame.ve'), ('energy_invalid', 'frame.fuel_l, frame.ve'),
           ('now_tread', 'frame.wheels.inner_c'), ('now_carcass', 'frame.wheels.carcass'),
           ('now_pressure', 'frame.wheels.pressure_kpa'), ('now_wear', 'frame.wheels.wear'),
           ('now_brakes', 'frame.wheels.brake_c'), ('use_', 'live_strategy'), ('range', 'live_strategy'),
           ('rec_stop', 'live_strategy'), ('need_counted', 'live_strategy'), ('trend', 'counted laps'),
           ('no_trend', 'counted laps'), ('need_', 'counted laps'), ('track_temp', 'counted laps'),
           ('stint_', 'counted laps'), ('sector', 'counted laps.sectors'), ('side', 'counted laps'),
           ('no_side', 'counted laps'), ('race_', 'race_view'), ('ahead', 'race_view'), ('behind', 'race_view'),
           ('rec_window', 'race_view'), ('target', 'race_view'), ('standings', 'race_view'))


def _line(kind, label, key, **values):
    source = next((s for prefix, s in SOURCES if key.startswith(prefix)), None)
    return {'kind': kind, 'label': label, 'key': key, 'values': values, 'source': source}


def identity(hub):
    """Who these facts belong to: an answer is valid only for this session, car and circuit."""
    f = (hub.frame or {}).get('frame') or {}
    return hub.session_uid, f.get('car'), f.get('car_class'), f.get('track')


def snapshot(hub):
    """An independent copy of the hub's facts, so the answer can be worked out off the Qt thread."""
    out = LiveHub()
    out.status, out.frame, out.frame_ns = copy.deepcopy(hub.status), copy.deepcopy(hub.frame), hub.frame_ns
    out.cars, out.laps, out.positions = copy.deepcopy(hub.cars), list(hub.laps), list(hub.positions)
    out.session_uid, out.evidence, out._rival = hub.session_uid, hub.evidence, copy.deepcopy(hub._rival)
    return out


def _obs(label, key, **values):
    return _line('observation', label, key, **values)


def _na(key, **values):
    return _line('missing', 'not_available', key, **values)


def counted_laps(hub):
    return [lap for lap in hub.laps if lap.get('complete') and not lap.get('pit') and not lap.get('invalidated')
            and lap.get('count_flag') == 2 and lap.get('lap_time_s')]


def trend(series, min_delta):
    """A repeated change: median of the last 3 of TREND_LAPS laps against the 3 before, larger than the threshold
    and the lap-to-lap scatter, with all 3 recent laps on the new side. None otherwise."""
    if len(series) < TREND_LAPS or None in series[-TREND_LAPS:]:
        return None
    old, new = series[-TREND_LAPS:-3], series[-3:]
    base, recent = median(old), median(new)
    delta = recent - base
    window = series[-TREND_LAPS:]
    scatter = median(abs(b - a) for a, b in zip(window, window[1:]))
    if abs(delta) <= max(min_delta, scatter) or not all((v - base) * delta > 0 for v in new):
        return None
    return {'from_value': round(base, 3), 'to_value': round(recent, 3), 'delta': round(delta, 3), 'laps': TREND_LAPS}


def _axle(lap, channel, wheels):
    v = rs.wheel_value(lap, channel)
    return sum(v[w] for w in wheels) / 2 if v and None not in v.values() else None


def _wear(lap, wheels):
    w = rs.wear_per_lap(lap)
    return sum(w[k] for k in wheels) / 2 if w and None not in w.values() else None


def _series(laps):
    front, rear = ('FL', 'FR'), ('RL', 'RR')
    out = {'lap_time': [l['lap_time_s'] for l in laps], 'fuel': [rs.used(l, 'Fuel Level') for l in laps],
           've': [rs.used(l, 'Virtual Energy') for l in laps]}
    for key, channel in (('tyre', 'TyresTempCentre'), ('carcass', 'TyresCarcassTemp'), ('pressure', 'TyresPressure'),
                         ('brake', 'Brakes Temp')):
        out[f'{key}_front'] = [_axle(l, channel, front) for l in laps]
        out[f'{key}_rear'] = [_axle(l, channel, rear) for l in laps]
    out['wear_front'], out['wear_rear'] = [_wear(l, front) for l in laps], [_wear(l, rear) for l in laps]
    return out


def _trend_lines(laps, topic):
    series, lines = _series(laps), []
    for metric in TOPIC_TRENDS[topic]:
        found = trend(series[metric], MIN_DELTA[metric])
        if found:
            lines.append(_obs('calculated', f'trend.{metric}', **found))
    if len(laps) < TREND_LAPS:
        return [_na('need_trend_laps', have=len(laps), need=TREND_LAPS)]
    if not lines:
        return [_obs('calculated', 'no_trend', laps=TREND_LAPS)]
    temps = [(l['channels'].get('Track Temperature') or {}).get('values') for l in laps[-TREND_LAPS:]]
    temps = [t[0].get('avg') for t in temps if t]
    if len(temps) == TREND_LAPS and abs(median(temps[-3:]) - median(temps[:3])) >= 1.0:
        lines.append(_obs('measured', 'track_temp_changed', from_value=round(median(temps[:3]), 1),
                          to_value=round(median(temps[-3:]), 1)))
    lines.append(_line('hypothesis', 'hypothesis', 'causes_open'))
    lines.append(_line('recommendation', 'calculated', 'rec_watch'))
    return lines


def _energy(hub, f, laps):
    lines = []
    fuel, cap, ve = f.get('fuel_l'), f.get('fuel_capacity_l'), f.get('ve')
    if (fuel is not None and (fuel < 0 or (cap and fuel > cap))) or (ve is not None and not 0 <= ve <= 1):
        return [_na('energy_invalid')]                      # contradictory levels: no range is built on them
    if f.get('fuel_l') is not None:
        lines.append(_obs('measured', 'now_fuel', fuel=round(f['fuel_l'], 2)))
    if f.get('ve') is not None:
        lines.append(_obs('measured', 'now_ve', ve=round(f['ve'] * 100, 1)))
    s = hub.live_strategy()
    if s.get('status') != 'ready':
        return lines + [_na('need_counted_laps', have=s.get('laps', 0), need=2)]
    if s.get('fuel_per_lap'):
        lines.append(_obs('calculated', 'use_fuel', value=round(s['fuel_per_lap'], 3), laps=s['laps']))
    if s.get('ve_per_lap'):
        lines.append(_obs('calculated', 'use_ve', value=round(s['ve_per_lap'], 3), laps=s['laps']))
    if s.get('laps_left') is None:
        return lines + [_na('range_unavailable')]
    lines.append(_obs('calculated', f"range.{s['limit']}", laps_left=round(s['laps_left'], 1), last_lap=s.get('last_lap')))
    lines += _trend_lines(laps, 'energy')
    if s.get('stop_needed') and s['laps'] >= 3:
        lines.append(_line('recommendation', 'calculated', 'rec_stop_estimate', last_lap=s.get('last_lap')))
    return lines


def _wheels(f, key, factor=1.0, digits=1):
    values = [w.get(key) for w in f.get('wheels') or ()]
    if len(values) != 4 or None in values:
        return None
    return dict(zip(('fl', 'fr', 'rl', 'rr'), (round(v * factor, digits) for v in values)))


def _tyres(_hub, f, laps):
    lines = []
    for key, source, factor in (('now_tread', 'inner_c', 1.0), ('now_carcass', 'carcass', 1.0),
                                ('now_pressure', 'pressure_kpa', 1.0), ('now_wear', 'wear', 100.0)):
        values = _wheels(f, source, factor)
        lines.append(_obs('measured', key, **values) if values else _na(f'{key}_na'))
    return lines + _trend_lines(laps, 'tyres')


def _brakes(_hub, f, laps):
    values = _wheels(f, 'brake_c', digits=0)
    return ([_obs('measured', 'now_brakes', **values)] if values else [_na('now_brakes_na')]) + _trend_lines(laps, 'brakes')


def _stint(_hub, _f, laps):
    if not laps:
        return [_na('need_counted_laps', have=0, need=2)]
    times = [l['lap_time_s'] for l in laps]
    return [_obs('measured', 'stint_laps', laps=len(laps), best=round(min(times), 3), last=round(times[-1], 3)),
            _obs('calculated', 'stint_pace', pace=round(median(times), 3))] + _trend_lines(laps, 'stint')


def _driving(_hub, _f, laps):
    recent = [l for l in laps[-TREND_LAPS:] if (l.get('sectors') or {}).get('status') == 'ok']
    lines = [_na('no_brake_points')]
    if len(recent) < 4:
        return [_na('need_sector_laps', have=len(recent), need=4)] + lines
    spread = {k: max(l['sectors'][k] for l in recent) - min(l['sectors'][k] for l in recent) for k in ('s1', 's2', 's3')}
    worst = max(spread, key=spread.get)
    return [_obs('calculated', 'sector_spread', sector=int(worst[1]), spread=round(spread[worst], 3), laps=len(recent)),
            _line('hypothesis', 'hypothesis', 'sector_causes_open')] + lines


def _race(hub, _f, _laps):
    r = hub.race_view()
    if r is None:
        return [_na('standings_na')]
    lines = [_obs('measured', 'race_place', cp=r['class_place'], cn=r['class_cars'], p=r['place'], n=r['cars'])]
    for side in ('ahead', 'behind'):
        c = r[side]
        if c is None:
            lines.append(_obs('measured', f'{side}_none'))
        elif c['gap_s'] is None:
            lines.append(_obs('measured', f'{side}_laps', driver=c['driver'] or '—', laps=abs(c['laps_diff'])))
        else:
            lines.append(_obs('measured', f'{side}_gap', driver=c['driver'] or '—', gap=abs(c['gap_s']), stops=c['pitstops'] or 0))
    t = r.get('target')
    if t:
        lines.append(_obs('calculated', 'race_target', laps=t['laps_to_go'], stops='—' if t['stops'] is None else t['stops']))
        if t.get('window'):
            lines.append(_line('recommendation', 'calculated', 'rec_window', first=t['window'][0], last=t['window'][1]))
    else:
        lines.append(_na('target_na'))
    return lines + [_na('rival_energy_na')]


def _car(_hub, _f, laps):
    lines = [_na('damage_na')]
    recent = laps[-3:]
    if len(recent) < 3:
        return [_na('need_side_laps', have=len(recent), need=3)] + lines
    found = False
    for name, channel in (('tyre', 'TyresTempCentre'), ('brake', 'Brakes Temp')):
        for axle, (left, right) in (('front', ('FL', 'FR')), ('rear', ('RL', 'RR'))):
            pairs = [rs.wheel_value(l, channel) for l in recent]
            if all(p and p.get(left) is not None and p.get(right) is not None for p in pairs):
                delta = median(p[left] - p[right] for p in pairs)
                if abs(delta) >= SIDE_DELTA[name]:
                    found = True
                    lines.insert(0, _obs('calculated', f'side.{name}.{axle}', delta=round(abs(delta), 1), laps=3,
                                         side=1 if delta > 0 else 2))
    if found:
        lines.append(_line('hypothesis', 'hypothesis', 'side_causes_open'))
    else:
        lines.insert(0, _obs('calculated', 'no_side_difference', laps=3))
    return lines


_ANSWERS = {'energy': _energy, 'tyres': _tyres, 'brakes': _brakes, 'stint': _stint, 'driving': _driving, 'race': _race,
            'car': _car}


def answer(hub, topic, now_ns=None):
    """{'topic', 'status': 'answered' | 'abstain', 'lap', 'context', 'lines'}. Abstains outside LIVE, for an unknown
    topic or when the newest frame is older than MAX_AGE_MS (now_ns on the frames' monotonic clock)."""
    frame = (hub.frame or {}).get('frame')
    age = None if now_ns is None else hub.age_ms(now_ns)
    context = {'session_uid': hub.session_uid, 'car': (frame or {}).get('car'), 'car_class': (frame or {}).get('car_class'),
               'track': (frame or {}).get('track'), 'session_kind': (frame or {}).get('session_kind'),
               'evidence': hub.evidence, 'age_ms': None if age is None else round(age)}
    if topic not in _ANSWERS or frame is None or (hub.status or {}).get('state') != 'LIVE':
        return {'topic': topic, 'status': 'abstain', 'lap': None, 'context': context, 'lines': [_na('not_live')]}
    if age is not None and age > MAX_AGE_MS:
        return {'topic': topic, 'status': 'abstain', 'lap': None, 'context': context, 'lines': [_na('stale_data')]}
    return {'topic': topic, 'status': 'answered', 'lap': frame.get('lap'), 'context': context,
            'lines': _ANSWERS[topic](hub, frame, counted_laps(hub))}
