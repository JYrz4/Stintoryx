"""LIVE-SOURCE-01 L2: synthetic LMU_Data producer for QA and for a demo without the game.

It writes ONLY its own private mapping (Stintoryx-Test-<id>) with the pinned layout, never the game's. Writer fills
a SharedMemoryLayout; DemoRace is a small invented multiclass race (labelled synthetic everywhere).
`python -B -m stintoryx.live.synthetic` with {"mapping": "Stintoryx-Test-...", "max_seconds": 600, "speed": 1.0} on stdin
keeps the mapping alive and updates it at 100 Hz until max_seconds passes, Stintoryx kills it, or its stdin
reaches EOF (Stintoryx closed or died).
"""
from __future__ import annotations

import json
import math
import mmap
import sys
import threading
import time

from stintoryx.live import layout as L
from stintoryx.live.state import KELVIN

from stintoryx.live import TEST_MAPPING_PREFIX


def _NAME_OK(name):
    return (isinstance(name, str) and name.startswith(TEST_MAPPING_PREFIX)
            and 0 < len(name) - len(TEST_MAPPING_PREFIX) <= 64)


class Writer:
    """Field-level writes into one layout instance (mmap-backed or in memory)."""

    def __init__(self, data: L.SharedMemoryLayout):
        self.data = data.data

    def session(self, *, track='Synthetic Circuit', session=10, start_et=0.0, end_et=3600.0, max_laps=0,
                realtime=True, phase=5, track_temp=30.0, air_temp=22.0, raining=0.0, version=1000):
        i = self.data.scoring.scoringInfo
        i.mTrackName, i.mSession, i.mStartET, i.mEndET = track.encode()[:63], session, start_et, end_et
        i.mMaxLaps, i.mInRealtime, i.mGamePhase = max_laps, realtime, phase
        i.mTrackTemp, i.mAmbientTemp, i.mRaining = track_temp, air_temp, raining
        self.data.generic.gameVersion = version

    def clock(self, et):
        self.data.scoring.scoringInfo.mCurrentET = et
        self.data.scoring.scoringInfo.mSessionTimeRemaining = max(0.0, self.data.scoring.scoringInfo.mEndET - et)

    def cars(self, cars):
        """cars: [{'slot', 'driver', 'vehicle', 'cls', 'place', 'laps', 'lap_dist', ...}] (scoring)."""
        sc = self.data.scoring
        sc.scoringInfo.mNumVehicles = len(cars)
        for k, c in enumerate(cars):
            v = sc.vehScoringInfo[k]
            v.mID, v.mDriverName = c['slot'], c.get('driver', f"Driver {c['slot']}").encode()[:31]
            v.mVehicleName, v.mVehicleClass = c.get('vehicle', 'Synthetic car').encode()[:63], c.get('cls', 'Hypercar').encode()[:31]
            v.mPlace, v.mTotalLaps, v.mLapDist = c.get('place', k + 1), c.get('laps', 0), c.get('lap_dist', 0.0)
            v.mIsPlayer, v.mControl = c.get('is_player', False), c.get('control', 0 if c.get('is_player') else 1)
            v.mInPits, v.mPitState, v.mNumPitstops = c.get('in_pits', False), c.get('pit_state', 0), c.get('pitstops', 0)
            v.mLastLapTime, v.mBestLapTime = c.get('last', -1.0), c.get('best', -1.0)
            v.mLastSector1, v.mLastSector2 = c.get('last_s1', -1.0), c.get('last_s2', -1.0)
            v.mCurSector1, v.mCurSector2 = c.get('cur_s1', -1.0), c.get('cur_s2', -1.0)
            v.mSector = c.get('sector', 1)
            v.mTimeBehindNext, v.mTimeBehindLeader = c.get('gap_next', 0.0), c.get('gap_leader', 0.0)
            v.mLapsBehindLeader = c.get('laps_behind', 0)
            v.mNumPenalties, v.mFlag, v.mCountLapFlag = c.get('penalties', 0), c.get('flag', 0), c.get('count_flag', 2)

    def telemetry(self, slots, player_slot=None):
        """Active telemetry vehicles (mID order) and the player's flag."""
        t = self.data.telemetry
        t.activeVehicles = len(slots)
        for k, slot in enumerate(slots):
            t.telemInfo[k].mID = slot
        t.playerHasVehicle = player_slot is not None
        t.playerVehicleIdx = slots.index(player_slot) if player_slot in slots else 0

    def player(self, slot, *, elapsed, speed=0.0, rpm=0.0, gear=0, throttle=0.0, brake=0.0, fuel=50.0, ve=0.8,
               tyre_c=(80.0, 80.0, 80.0, 80.0), pressure=(170.0,) * 4, wear=(1.0,) * 4, brake_c=(400.0,) * 4,
               ride=(0.03,) * 4, impact_et=0.0, impact=0.0, track_limits=0, invalidated=False, vehicle='Synthetic car'):
        t = next(x for x in self.data.telemetry.telemInfo[:self.data.telemetry.activeVehicles] if x.mID == slot)
        t.mElapsedTime, t.mLocalVel.z, t.mEngineRPM, t.mGear = elapsed, -speed, rpm, gear
        t.mUnfilteredThrottle, t.mUnfilteredBrake, t.mFuel, t.mFuelCapacity, t.mVirtualEnergy = throttle, brake, fuel, 100.0, ve
        t.mVehicleName, t.mLastImpactET, t.mLastImpactMagnitude = vehicle.encode()[:63], impact_et, impact
        t.mTrackLimitsSteps, t.mLapInvalidated = track_limits, invalidated
        for k, w in enumerate(t.mWheel):
            w.mTemperature[0], w.mTemperature[1], w.mTemperature[2] = (tyre_c[k] + 2 + KELVIN, tyre_c[k] + KELVIN,
                                                                     tyre_c[k] - 2 + KELVIN)
            for j, d in enumerate((2, 0, -2)):
                w.mTireInnerLayerTemperature[j] = tyre_c[k] + d + KELVIN      # same values as the surface here
            w.mTireCarcassTemperature = tyre_c[k] - 5 + KELVIN
            # as LMU does (LIVE-TRIAL-G3): brake temperature in Kelvin
            w.mPressure, w.mWear, w.mBrakeTemp, w.mRideHeight = pressure[k], wear[k], brake_c[k] + KELVIN, ride[k]


class DemoRace:
    """An invented 4-car, 2-class race on a 4,500 m loop (~95 s laps): yellow in sector 2 on lap 3, an impact on
    lap 4, a pit stop at the end of lap 6. Deterministic for a given time."""

    LENGTH, LAP_S, PLAYER = 4500.0, 95.0, 7
    FIELD = ((7, 'You', 'Hypercar', 1.000), (12, 'Rival A', 'Hypercar', 1.004), (31, 'Rival B', 'LMP2', 1.06),
             (55, 'Rival C', 'GT3', 1.12))

    def __init__(self, writer: Writer):
        self.w = writer
        writer.session(track='Synthetic Circuit', session=10, end_et=3600.0)
        writer.telemetry([s for s, *_ in self.FIELD], self.PLAYER)

    def step(self, et):
        self.w.clock(et)
        cars = []
        for slot, driver, cls, pace in self.FIELD:
            lap_s = self.LAP_S * pace
            done, into = divmod(et, lap_s)
            # the player stops at the end of lap 6, Rival A (same class) at the end of lap 5
            pit = (slot == self.PLAYER and done == 6 or slot == 12 and done == 5) and into < 25
            cars.append({'slot': slot, 'driver': driver, 'vehicle': f'Synthetic {cls}', 'cls': cls, 'laps': int(done),
                         'lap_dist': self.LENGTH * into / lap_s, 'is_player': slot == self.PLAYER,
                         'last': round(lap_s + (0.3 if done == 4 else 0), 3) if done else -1.0,
                         'best': round(lap_s, 3) if done else -1.0, 'last_s1': round(lap_s * 0.31, 3) if done else -1,
                         'last_s2': round(lap_s * 0.66, 3) if done else -1, 'sector': 1 if into < lap_s * 0.31 else
                         2 if into < lap_s * 0.66 else 0, 'cur_s1': lap_s * 0.31 if into >= lap_s * 0.31 else -1,
                         'cur_s2': lap_s * 0.66 if into >= lap_s * 0.66 else -1, 'in_pits': pit, 'pit_state': 3 if pit and 8 < into < 18 else 0,
                         'pitstops': 1 if done > (6 if slot == self.PLAYER else 5 if slot == 12 else 99)
                         or pit and into > 18 else 0, 'progress': done + into / lap_s, 'lap_s': lap_s})
        cars.sort(key=lambda c: -c['progress'])
        lead = cars[0]['progress']
        for place, c in enumerate(cars, 1):
            behind = lead - c['progress']
            c.update(place=place, laps_behind=int(behind), gap_leader=round(behind * c['lap_s'], 3))
        self.w.cars(cars)
        info = self.w.data.scoring.scoringInfo
        yellow = 3 <= et / self.LAP_S < 3.4
        info.mYellowFlagState, info.mSectorFlag[1] = (1 if yellow else 0), (1 if yellow else 0)
        done, into = divmod(et, self.LAP_S)
        phase = 2 * math.pi * into / self.LAP_S
        speed = 55 + 25 * math.sin(phase * 4)
        wear_left = max(0.0, 1.0 - 0.012 * (done % 7 + into / self.LAP_S))
        self.w.player(self.PLAYER, elapsed=et, speed=speed, rpm=6000 + 2500 * math.sin(phase * 4), gear=4,
                      throttle=max(0.0, math.sin(phase * 4)), brake=max(0.0, -math.sin(phase * 4)),
                      fuel=max(0.0, 90 - 3.1 * (done % 7 + into / self.LAP_S)), ve=max(0.0, 1 - 0.07 * (done % 7 + into / self.LAP_S)),
                      tyre_c=tuple(75 + 10 * min(1, et / 300) + k for k in range(4)), wear=(wear_left,) * 4,
                      brake_c=tuple(350 + 250 * max(0.0, -math.sin(phase * 4)) for _ in range(4)),
                      ride=tuple(0.03 - 0.032 * max(0.0, math.sin(phase * 8)) ** 8 for _ in range(4)),
                      impact_et=4 * self.LAP_S + 40 if et > 4 * self.LAP_S + 40 else 0.0,
                      impact=12.5 if et > 4 * self.LAP_S + 40 else 0.0, vehicle='Synthetic Hypercar')


def open_private(name):
    """The producer's own named mapping and a writable layout over it (test/demo only)."""
    if not _NAME_OK(name):
        raise ValueError('invalid_mapping')
    block = mmap.mmap(-1, L.LAYOUT_SIZE, tagname=name)
    return block, L.SharedMemoryLayout.from_buffer(block)


def main():
    request = json.loads(sys.stdin.readline(65536) or 'null')
    if not isinstance(request, dict) or not _NAME_OK(request.get('mapping')):
        return 2
    speed = float(request.get('speed', 1.0))
    seconds = float(request.get('max_seconds', 600))
    block, data = open_private(request['mapping'])
    stop = threading.Event()
    if request.get('watch_stdin', True):
        # stdin stays open while Stintoryx lives (SyntheticProducer.CLOSE_STDIN = False): EOF = Stintoryx stopped or died,
        # even after a crash, so the demo never outlives it. Only this process stops; nothing else is touched.
        threading.Thread(target=lambda: (sys.stdin.read(), stop.set()), daemon=True).start()
    race, start = DemoRace(Writer(data)), time.monotonic()
    try:
        while not stop.is_set() and time.monotonic() - start < seconds:
            race.step((time.monotonic() - start) * speed)
            stop.wait(0.01)
    finally:
        race = data = None          # drop every exported pointer before closing the mapping
        block.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
