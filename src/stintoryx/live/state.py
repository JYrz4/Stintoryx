"""LIVE-SOURCE-01 L1: decode one LMU_Data snapshot and turn snapshots into states, frames and events.

No Qt, no I/O besides view.copy(). Rules (see the LIVE-SOURCE-01 proposal):
* player = exactly one scoring vehicle with mIsPlayer and mControl == 0, whose mID is among the active
  telemetry vehicles (playerVehicleIdx is only a hint). Otherwise no car data is emitted;
* session id = hash of track, session, start/end, max laps, server and player slot, plus a restart epoch
  (mCurrentET going back or a new slot). Kept in memory only;
* PAUSED when mCurrentET stops for pause_s in realtime; STALE when the player's mElapsedTime stops for
  stale_ticks reads while scoring advances;
* copy without the SDK lock: the player's telemetry is read twice and a frame is dropped when the copies
  differ ('torn'); equal copies are still only 'unlocked_unverified' (they do not prove a transaction).
* temperatures: Kelvin in the SDK, emitted in Celsius; 'left/center/right' are the car's sides.
* scales accredited against LMU's own recordings (LIVE-TRIAL-G3): mWear = remaining fraction, mVirtualEnergy =
  fraction (DuckDB: %), mRegen = kW (DuckDB 'Regen Rate': W). Battery/SoC scales are still not verified.
"""
from __future__ import annotations

import ctypes
import hashlib
import math

from stintoryx.live import layout as L

_O, _SD, _TD = L.SharedMemoryObjectOut, L.SharedMemoryScoringData, L.SharedMemoryTelemetryData
OFF_GENERIC = _O.generic.offset
OFF_INFO = _O.scoring.offset + _SD.scoringInfo.offset
OFF_VEHICLES = _O.scoring.offset + _SD.vehScoringInfo.offset
OFF_TELEMETRY = _O.telemetry.offset
OFF_TELEM_INFO = _O.telemetry.offset + _TD.telemInfo.offset
SZ_VEH, SZ_TEL = ctypes.sizeof(L.VehicleScoringInfo), ctypes.sizeof(L.TelemInfo)
KELVIN = 273.15
UNVERIFIED = ('battery', 'soc')
SESSION_KINDS = ((0, 0, 'TestDay'), (1, 4, 'Practice'), (5, 8, 'Qualify'), (9, 9, 'Warmup'), (10, 13, 'Race'))


class Incompatible(ValueError):
    """The block does not look like the pinned ABI: nothing else is interpreted."""


def _text(raw):
    return raw.decode('utf-8', 'replace').strip() if isinstance(raw, bytes) else ''


def _f(value, digits=4):
    return round(float(value), digits) if isinstance(value, (int, float)) and math.isfinite(value) else None


def session_kind(code):
    return next((name for lo, hi, name in SESSION_KINDS if lo <= code <= hi), 'Unknown')


# --------------------------------------------------------------------------------------------- decoding
def read_snapshot(view):
    """One snapshot: scoring info, the scoring vehicles and the player's telemetry (read twice)."""
    if view.size < L.LAYOUT_SIZE:
        raise Incompatible('mapping_small')
    generic = L.SharedMemoryGeneric.from_buffer_copy(view.copy(OFF_GENERIC, ctypes.sizeof(L.SharedMemoryGeneric)))
    info = L.ScoringInfo.from_buffer_copy(view.copy(OFF_INFO, ctypes.sizeof(L.ScoringInfo)))
    n = info.mNumVehicles
    if not 0 <= n <= L.MAX_VEHICLES:
        raise Incompatible('vehicle_count')
    raw = view.copy(OFF_VEHICLES, n * SZ_VEH)
    vehicles = [L.VehicleScoringInfo.from_buffer_copy(raw, i * SZ_VEH) for i in range(n)]
    active, hint, has_vehicle = view.copy(OFF_TELEMETRY, 3)
    if active > L.MAX_VEHICLES:
        raise Incompatible('telemetry_count')
    snap = {'game_version': generic.gameVersion, 'info': info, 'vehicles': vehicles, 'player': None,
            'telem': None, 'sync': 'no_player', 'coherent': None}
    players = [v for v in vehicles if v.mIsPlayer]
    if len(players) > 1:
        snap['sync'] = 'two_players'
        return snap
    if not players:
        return snap
    player = snap['player'] = players[0]
    if player.mControl != 0:
        snap['sync'] = 'not_in_control'
        return snap
    ids = [int.from_bytes(view.copy(OFF_TELEM_INFO + i * SZ_TEL, 4), 'little', signed=True) for i in range(active)]
    if not has_vehicle or ids.count(player.mID) != 1:
        snap['sync'] = 'desynced'
        return snap
    offset = OFF_TELEM_INFO + ids.index(player.mID) * SZ_TEL
    first, second = view.copy(offset, SZ_TEL), view.copy(offset, SZ_TEL)
    snap['coherent'] = first == second
    snap['telem'] = L.TelemInfo.from_buffer_copy(second)
    snap['sync'] = 'synced'
    return snap


def _wheel(w):
    # LIVE-TRIAL-G3 (real LMU vs its own DuckDB recording of the same session):
    # * mBrakeTemp arrives in KELVIN (exactly +273.2 on all four wheels), although the header says Celsius;
    # * mTemperature (tread surface) runs ~11 C below DuckDB's TyresTemp*; the inner layer
    #   (mTireInnerLayerTemperature) is read too and feeds the channels compared with recordings (G3b checks it).
    c = lambda k: _f(k - KELVIN, 2) if isinstance(k, float) and math.isfinite(k) and k > 0 else None
    return {'temp_l': c(w.mTemperature[0]), 'temp_c': c(w.mTemperature[1]), 'temp_r': c(w.mTemperature[2]),
            'inner_l': c(w.mTireInnerLayerTemperature[0]), 'inner_c': c(w.mTireInnerLayerTemperature[1]),
            'inner_r': c(w.mTireInnerLayerTemperature[2]),
            'carcass': c(w.mTireCarcassTemperature), 'pressure_kpa': _f(w.mPressure, 2), 'wear': _f(w.mWear),
            'brake_c': c(w.mBrakeTemp), 'ride_height_m': _f(w.mRideHeight), 'flat': bool(w.mFlat),
            'detached': bool(w.mDetached)}


def player_frame(snap):
    """The player's car as a plain dict (LiveFrame body). Units: SI, Celsius, kPa, litres."""
    t, p, i = snap['telem'], snap['player'], snap['info']
    v = t.mLocalVel
    speed = math.sqrt(v.x * v.x + v.y * v.y + v.z * v.z) if all(map(math.isfinite, (v.x, v.y, v.z))) else None
    sector = {0: 3, 1: 1, 2: 2}.get(p.mSector)
    return {
        'player_slot': p.mID, 'car': _text(t.mVehicleName) or _text(p.mVehicleName), 'model': _text(t.mVehicleModel),
        'car_class': _text(p.mVehicleClass), 'veh_file': _text(p.mVehFilename), 'track': _text(i.mTrackName),
        'session_kind': session_kind(i.mSession), 'phase': i.mGamePhase, 'et': _f(i.mCurrentET, 3),
        'remaining_s': _f(i.mSessionTimeRemaining, 1), 'max_laps': i.mMaxLaps,'speed_mps': _f(speed, 3), 'rpm': _f(t.mEngineRPM, 0),
        'max_rpm': _f(t.mEngineMaxRPM, 0), 'gear': t.mGear, 'throttle': _f(t.mUnfilteredThrottle, 3),
        'brake': _f(t.mUnfilteredBrake, 3), 'steering': _f(t.mUnfilteredSteering, 3),
        'clutch': _f(t.mUnfilteredClutch, 3), 'tc': t.mTC, 'abs': t.mABS, 'motor_map': t.mMotorMap,
        'tc_active': bool(t.mTCActive), 'abs_active': bool(t.mABSActive), 'limiter': bool(t.mSpeedLimiterActive),
        'fuel_l': _f(t.mFuel, 3), 'fuel_capacity_l': _f(t.mFuelCapacity, 1), 've': _f(t.mVirtualEnergy),
        'soc': _f(t.mSoC), 'battery': _f(t.mBatteryChargeFraction), 'regen': _f(t.mRegen, 2),
        'water_c': _f(t.mEngineWaterTemp, 1), 'oil_c': _f(t.mEngineOilTemp, 1),
        'wheels': [_wheel(w) for w in t.mWheel], 'dents': list(t.mDentSeverity), 'detached': bool(t.mDetached),
        'last_impact_et': _f(t.mLastImpactET, 3), 'last_impact_magnitude': _f(t.mLastImpactMagnitude, 2),
        'lap': p.mTotalLaps, 'lap_dist': _f(p.mLapDist, 1), 'sector': sector, 'delta_best': _f(t.mDeltaBest, 3),
        'lap_invalidated': bool(t.mLapInvalidated), 'track_limits_steps': t.mTrackLimitsSteps,
        'in_pits': bool(p.mInPits), 'pit_state': p.mPitState, 'place': p.mPlace,
        'gap_ahead_s': _f(t.mTimeGapCarAhead, 3), 'gap_behind_s': _f(t.mTimeGapCarBehind, 3),
        'weather': {'raining': _f(i.mRaining, 3), 'dark_cloud': _f(i.mDarkCloud, 3),
                    'wet_min': _f(i.mMinPathWetness, 3), 'wet_avg': _f(i.mAvgPathWetness, 3),
                    'wet_max': _f(i.mMaxPathWetness, 3), 'air_c': _f(i.mAmbientTemp, 1),
                    'track_c': _f(i.mTrackTemp, 1), 'grip': i.mTrackGripLevel},
        'unverified': list(UNVERIFIED),
    }


def standings(snap):
    """Every car (names only to show them, never stored; no SteamID or server address)."""
    out = []
    for v in snap['vehicles']:
        out.append({'slot': v.mID, 'place': v.mPlace, 'driver': _text(v.mDriverName), 'car': _text(v.mVehicleName),
                    'car_class': _text(v.mVehicleClass), 'laps': v.mTotalLaps, 'lap_dist': _f(v.mLapDist, 1),
                    'gap_next_s': _f(v.mTimeBehindNext, 3), 'gap_leader_s': _f(v.mTimeBehindLeader, 3),
                    'laps_behind_leader': v.mLapsBehindLeader, 'last_s': _f(v.mLastLapTime, 3),
                    'best_s': _f(v.mBestLapTime, 3), 'in_pits': bool(v.mInPits), 'pit_state': v.mPitState,
                    'pitstops': v.mNumPitstops, 'penalties': v.mNumPenalties, 'finish': v.mFinishStatus,
                    'control': v.mControl, 'is_player': bool(v.mIsPlayer), 'flag': v.mFlag})
    return sorted(out, key=lambda r: (r['place'] or 999, r['slot']))


# --------------------------------------------------------------------------------------------- lap aggregation
def _scaled(value, factor):
    return None if value is None else value * factor


def _per_wheel(key):
    return lambda f: [w[key] for w in f['wheels']]


# channel name (STINT-01 / DuckDB vocabulary) -> values of one frame; same lap shape as stintoryx.telemetry.race_stint
LIVE_CHANNELS = {
    'TyresTempLeft': _per_wheel('inner_l'), 'TyresTempCentre': _per_wheel('inner_c'),
    'TyresTempRight': _per_wheel('inner_r'),
    'TyresSurfaceTempCentre': _per_wheel('temp_c'),     # live only: the tread surface (mTemperature)
    'TyresCarcassTemp': _per_wheel('carcass'),
    'TyresPressure': _per_wheel('pressure_kpa'),
    'Tyres Wear': lambda f: [w['wear'] * 100 if w['wear'] is not None else None for w in f['wheels']],
    'Brakes Temp': _per_wheel('brake_c'), 'RideHeights': _per_wheel('ride_height_m'),
    # in DuckDB's units (G3): Virtual Energy in %, Regen Rate in W
    'Fuel Level': lambda f: [f['fuel_l']], 'Virtual Energy': lambda f: [_scaled(f['ve'], 100)],
    'Regen Rate': lambda f: [_scaled(f['regen'], 1000)],
    'Track Temperature': lambda f: [f['weather']['track_c']], 'Ambient Temperature': lambda f: [f['weather']['air_c']],
}
LIVE_SCALE = {}          # every lap channel's scale was checked against LMU's recordings (G3)


class _Bucket:
    def __init__(self, et, seen_start):
        self.et0, self.seen_start = et, seen_start
        self.stats, self.pit, self.impacts, self.detached, self.invalidated = {}, False, 0, False, False

    def add(self, frame):
        for name, fn in LIVE_CHANNELS.items():
            values = fn(frame)
            cols = self.stats.setdefault(name, [None] * len(values))
            for k, x in enumerate(values):
                if x is None:
                    continue
                s = cols[k]
                if s is None:
                    cols[k] = s = {'n': 0, 'sum': 0.0, 'min': x, 'max': x, 'first': x, 'zero': 0}
                s['n'] += 1
                s['sum'] += x
                s['min'], s['max'], s['last'] = min(s['min'], x), max(s['max'], x), x
                s['zero'] += x <= 0
        self.pit |= frame['in_pits']
        self.detached |= frame['detached'] or any(w['detached'] for w in frame['wheels'])
        self.invalidated |= frame['lap_invalidated']

    def channels(self):
        out = {}
        for name, cols in self.stats.items():
            if not cols or any(c is None for c in cols):
                continue
            values = [{'avg': round(c['sum'] / c['n'], 4), 'min': c['min'], 'max': c['max'], 'first': c['first'],
                       'last': c['last']} for c in cols]
            if name == 'RideHeights':
                for v, c in zip(values, cols):
                    v['at_or_below_zero'] = c['zero']
            out[name] = {'n': cols[0]['n'], 'values': values}
        return out


def channel_status():
    """STINT-01 channel_status for live laps: same keys as stintoryx.telemetry.race_stint.CHANNELS."""
    from stintoryx.telemetry.race_stint import CHANNELS
    out = {}
    for name, (unit, columns, group, scale, note) in CHANNELS.items():
        info = {'unit': unit, 'group': group, 'scale': LIVE_SCALE.get(name, scale), 'columns': columns,
                'note': 'live_scale' if name in LIVE_SCALE else note}
        out[name] = dict(info, status='ok' if name in LIVE_CHANNELS else 'absent')
    return out


# --------------------------------------------------------------------------------------------- tracker
class LiveTracker:
    """Snapshots -> {'status', 'frame', 'events'}; deterministic, given the monotonic clock passed in."""

    def __init__(self, pause_s=2.0, stale_ticks=5, lap_time_wait_s=1.0):
        self.pause_s, self.stale_ticks, self.lap_time_wait_s = pause_s, stale_ticks, lap_time_wait_s
        self.epoch, self.session_uid, self.sequence, self.torn = 0, None, 0, 0
        self._key = self._et = self._et_ns = self._elapsed = None
        self._elapsed_same = 0
        self._prev = None                      # previous player observables
        self._bucket = None
        self._pending = None                   # completed lap waiting for LMU's lap time
        self.partial_laps = 0

    # -- session ------------------------------------------------------------------------------------
    def _session(self, snap, events):
        i, p = snap['info'], snap['player']
        known = self._key or (None,) * 7
        # NaN != NaN: an unreadable start/end keeps the last value instead of being a new session on every read
        start, end = (round(v, 3) if math.isfinite(v) else k for v, k in ((i.mStartET, known[2]), (i.mEndET, known[3])))
        key = (_text(i.mTrackName), i.mSession, start, end, i.mMaxLaps, _text(i.mServerName), p.mID)
        seen = tuple(n if k is None else k for k, n in zip(known, key))     # first readable value: the same session
        back = self._et is not None and math.isfinite(i.mCurrentET) and i.mCurrentET + 0.5 < self._et
        restart = self._key is not None and (key != seen or back)
        if restart:
            self.epoch += 1
        elif self._key is not None:
            self._key = seen
        if self._key is None or restart:
            self._key = key
            self.session_uid = hashlib.sha1(repr((key, self.epoch)).encode()).hexdigest()[:16]
            events.append({'event': 'RESTART' if restart else 'SESSION_START', 'session_uid': self.session_uid,
                           'session_kind': session_kind(i.mSession), 'track': key[0]})
            self._prev, self._bucket, self._pending = None, None, None

    # -- main ---------------------------------------------------------------------------------------
    def update(self, snap, now_ns):
        events, i = [], snap['info']
        if snap['sync'] in ('two_players', 'desynced'):
            return self._out('CONFLICT', snap['sync'], None, events)
        if not i.mInRealtime or snap['player'] is None or snap['sync'] == 'not_in_control':
            reason = 'not_realtime' if not i.mInRealtime else 'player_not_in_control' \
                if snap['sync'] == 'not_in_control' else 'no_player'
            return self._out('MENU', reason, None, events)
        self._session(snap, events)
        if not math.isfinite(i.mCurrentET):        # never kept as the clock: the next good value is not a step back
            return self._out('INCOMPATIBLE', 'non_finite_clock', None, events)
        if self._et is None or i.mCurrentET != self._et:
            self._et, self._et_ns = i.mCurrentET, now_ns
        if (now_ns - self._et_ns) / 1e9 > self.pause_s:
            return self._out('PAUSED', 'et_frozen', None, events)
        if not snap['coherent']:
            self.torn += 1
            return self._out('LIVE', 'torn_copy_dropped', None, events)
        t = snap['telem']
        self._elapsed_same = self._elapsed_same + 1 if t.mElapsedTime == self._elapsed else 0
        self._elapsed = t.mElapsedTime
        frame = player_frame(snap)
        if not all(math.isfinite(x) for x in (t.mElapsedTime, i.mCurrentET)):
            return self._out('INCOMPATIBLE', 'non_finite_clock', None, events)
        state = 'STALE' if self._elapsed_same >= self.stale_ticks else 'LIVE'
        self._events(snap, frame, now_ns, events)
        if state == 'LIVE' and self._bucket is not None:
            self._bucket.add(frame)
        self.sequence += 1
        return self._out(state, 'telemetry_frozen' if state == 'STALE' else '', frame, events)

    def _out(self, state, reason, frame, events):
        return {'status': {'state': state, 'reason': reason, 'session_uid': self.session_uid,
                           'coherence': 'unlocked_unverified', 'torn': self.torn, 'sequence': self.sequence},
                'frame': frame, 'events': events}

    def _events(self, snap, frame, now_ns, events):
        p, i, t = snap['player'], snap['info'], snap['telem']
        cur = {'laps': p.mTotalLaps, 'sector': frame['sector'], 'in_pits': frame['in_pits'], 'pit_state': p.mPitState,
               'flags': (i.mGamePhase, i.mYellowFlagState, tuple(i.mSectorFlag), p.mFlag, bool(p.mUnderYellow)),
               'penalties': p.mNumPenalties, 'limits': t.mTrackLimitsSteps, 'impact': t.mLastImpactET,
               'damage': (tuple(t.mDentSeverity), bool(t.mDetached),
                          tuple((bool(w.mFlat), bool(w.mDetached)) for w in t.mWheel)),
               'last_lap': p.mLastLapTime}
        prev, self._prev = self._prev, cur
        if prev is None:
            self._bucket = _Bucket(frame['et'], seen_start=False)
            return
        if cur['laps'] != prev['laps']:
            if cur['laps'] == prev['laps'] + 1:
                self._pending = {'lap': cur['laps'], 'since': now_ns, 'old_time': prev['last_lap'],
                                 'bucket': self._bucket, 'et_end': frame['et'], 'scor': None}
            else:
                events.append({'event': 'LAP_COUNTER_JUMP', 'from': prev['laps'], 'to': cur['laps']})
            self._bucket = _Bucket(frame['et'], seen_start=cur['laps'] == prev['laps'] + 1)
        if self._pending is not None:
            changed = p.mLastLapTime != self._pending['old_time'] and p.mLastLapTime > 0
            if changed or (now_ns - self._pending['since']) / 1e9 >= self.lap_time_wait_s:
                events.append(self._lap_event(self._pending, p, snap))
                self._pending = None
        if cur['sector'] != prev['sector'] and cur['sector'] in (2, 3):
            done = cur['sector'] - 1
            value = p.mCurSector1 if done == 1 else p.mCurSector2 - p.mCurSector1
            events.append({'event': 'SECTOR_COMPLETED', 'sector': done, 'time_s': _f(value, 3) if value > 0 else None})
        if cur['in_pits'] != prev['in_pits']:
            events.append({'event': 'PIT_ENTER' if cur['in_pits'] else 'PIT_EXIT', 'lap': cur['laps']})
        if cur['pit_state'] == 3 and prev['pit_state'] != 3:
            events.append({'event': 'PIT_STOP', 'lap': cur['laps']})
        if cur['flags'] != prev['flags']:
            phase, yellow, sectors, flag, under = cur['flags']
            events.append({'event': 'FLAG_CHANGE', 'phase': phase, 'yellow_state': yellow, 'sector_flags': list(sectors),
                           'blue': flag == 6, 'under_yellow': under})
            if phase == 8 and prev['flags'][0] != 8:
                events.append({'event': 'SESSION_END'})
        if cur['penalties'] != prev['penalties']:
            events.append({'event': 'PENALTY', 'count': cur['penalties']})
        if cur['limits'] != prev['limits']:
            events.append({'event': 'TRACK_LIMITS', 'steps': cur['limits']})
        if cur['impact'] != prev['impact'] and cur['impact'] > 0:
            events.append({'event': 'IMPACT', 'et': _f(cur['impact'], 3),
                           'magnitude': frame['last_impact_magnitude']})
            if self._bucket is not None:
                self._bucket.impacts += 1
        if cur['damage'] != prev['damage']:
            events.append({'event': 'DAMAGE', 'dents': frame['dents'], 'detached': frame['detached'],
                           'wheels': [{'flat': w['flat'], 'detached': w['detached']} for w in frame['wheels']]})

    def _lap_event(self, pending, p, snap):
        from stintoryx.telemetry.race_stint import lap_sectors
        time = _f(p.mLastLapTime, 3) if p.mLastLapTime > 0 else None
        sectors = lap_sectors([(0, p.mLastSector1)], [(0, p.mLastSector2)], time)
        bucket = pending['bucket']
        lap = {'lap_uid': f"{self.session_uid}:{pending['lap']}", 'lap_number': pending['lap'], 'lap_time_s': time,
               'time_source': 'lmu_lap_time', 'gps_start_s': bucket.et0, 'gps_end_s': pending['et_end'],
               'sectors': sectors, 'pit': bucket.pit, 'impacts': bucket.impacts, 'detached': bucket.detached,
               'compound': None, 'invalidated': bucket.invalidated, 'count_flag': p.mCountLapFlag,
               'complete': bucket.seen_start, 'channels': bucket.channels() if bucket.seen_start else {}}
        if not bucket.seen_start:
            self.partial_laps += 1
        return {'event': 'LAP_COMPLETED', 'lap': lap}
