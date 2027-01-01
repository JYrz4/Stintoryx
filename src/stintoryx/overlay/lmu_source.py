"""The driver's pedals and steering from LMU's shared memory, for the overlay only.

Read-only (FILE_MAP_READ through live.win32_view), no SDK lock, no game events, nothing injected. LMU_Data is opened
only when the driver authorized it for this session AND the installed SDK headers match an audited version, checked
right before every open. The general LIVE source keeps its own gate and stays blocked.
"""
from __future__ import annotations

import hashlib
import math
import re
import struct
from ctypes import sizeof
from pathlib import Path

from stintoryx.live import GAME_MAPPING, TEST_MAPPING_PREFIX
from stintoryx.live.layout import (HEADER_SHA256, LAYOUT_SIZE, MAX_VEHICLES, ScoringInfo, SharedMemoryObjectOut,
                                   SharedMemoryScoringData, SharedMemoryTelemetryData, TelemInfo, VehicleScoringInfo)
from stintoryx.live.win32_view import ReadOnlyMapping
from stintoryx.overlay.samples import InputOrigin, InputSample, Reading, SourceState

# The 2026 header only adds the WEC_2026 / ELMS_2026 enum values: same structs, same offsets.
AUDITED_HEADERS = {name: {digest} for name, digest in HEADER_SHA256.items()}
AUDITED_HEADERS['InternalsPlugin.hpp'].add('18e27fb025da54ea358e84b4dc7627018cc635a7f50322174d9859aa015edf52')
TEST_MAPPING = re.compile(re.escape(TEST_MAPPING_PREFIX) + r'[0-9A-Za-z_-]{1,64}')

_INFO = SharedMemoryObjectOut.scoring.offset + SharedMemoryScoringData.scoringInfo.offset
_VEHICLES = SharedMemoryObjectOut.scoring.offset + SharedMemoryScoringData.vehScoringInfo.offset
_TELEMETRY = SharedMemoryObjectOut.telemetry.offset
_TELEM_INFO = _TELEMETRY + SharedMemoryTelemetryData.telemInfo.offset
_SZ_VEH, _SZ_TEL = sizeof(VehicleScoringInfo), sizeof(TelemInfo)
_HOT = TelemInfo.mFilteredClutch.offset + 8       # start of TelemInfo up to the pedals: 352 of its 1888 bytes
_PEDALS = {'received': TelemInfo.mUnfilteredThrottle.offset, 'processed': TelemInfo.mFilteredThrottle.offset}
_ORIGIN = {'received': InputOrigin.LMU_RECEIVED, 'processed': InputOrigin.LMU_PROCESSED}
_int32 = struct.Struct('<i').unpack_from
_double = struct.Struct('<d').unpack_from
_pedals = struct.Struct('<4d').unpack_from        # throttle, brake, steering, clutch

RESCAN_TICKS = 100          # find the player again at least once a second
RETRY_S = 1.0               # LMU closed: how often to look for it
RECHECK_S = 5.0             # unknown headers: how often to look at them again
IDLE_RELEASE_S = 5.0        # not driving: let go of the mapping (a closed game's memory would otherwise live on)
FROZEN_RELEASE_S = 2.0      # the clock does not move: same


def check_headers(folder) -> str:
    """'ok' only if the three installed SDK headers are audited versions."""
    try:
        for name, digests in AUDITED_HEADERS.items():
            if hashlib.sha256((Path(folder) / name).read_bytes()).hexdigest() not in digests:
                return 'abi_headers_changed'
    except (OSError, TypeError):
        return 'headers_missing'
    return 'ok'


def _text(raw: bytes) -> str:
    return raw.split(b'\0', 1)[0].decode('utf-8', 'replace').strip()


def _bounded(value, low, high):
    return min(high, max(low, value)) if math.isfinite(value) else None


class LmuInputSource:
    def __init__(self, mapping=GAME_MAPPING, *, authorized=False, headers_dir=None, channel_mode='received'):
        self.mapping, self.authorized, self.headers_dir = mapping, authorized is True, headers_dir
        self.channel_mode = channel_mode
        self.torn = 0
        self._view = None
        self._seen = False                 # LMU was there at some point of this session
        self._retry_at = 0.0
        self._waiting = Reading(SourceState.WAITING, 'mapping_unavailable')
        self._elapsed = self._session = None
        self._advanced_at = 0.0
        self._idle_since = None
        self._slot = None                  # (scoring index, telemetry index, mID) of the player's car
        self._names = ('', '')
        self._ticks = 0

    def start(self) -> None:
        self._retry_at = 0.0

    def stop(self) -> None:
        view, self._view, self._slot, self._idle_since = self._view, None, None, None
        if view is not None:
            view.close()

    def _wait(self, now, state, reason, seconds=RETRY_S) -> Reading:
        self.stop()
        self._retry_at = now + seconds
        self._waiting = Reading(state, reason)
        return self._waiting

    def _open(self, now) -> Reading | None:
        """None when the mapping is open; otherwise why it is not."""
        if self.mapping == GAME_MAPPING:
            if not self.authorized:
                return Reading(SourceState.BLOCKED, 'not_authorized')
        elif not TEST_MAPPING.fullmatch(self.mapping):
            return Reading(SourceState.BLOCKED, 'invalid_mapping_name')
        if self._view is not None:
            return None
        if now < self._retry_at:
            return self._waiting
        if self.mapping == GAME_MAPPING and (headers := check_headers(self.headers_dir)) != 'ok':
            return self._wait(now, SourceState.INCOMPATIBLE, headers, RECHECK_S)
        try:
            self._view = ReadOnlyMapping(self.mapping)
        except OSError:
            state = SourceState.DISCONNECTED if self._seen else SourceState.WAITING
            return self._wait(now, state, 'mapping_unavailable')
        if self._view.size < LAYOUT_SIZE:
            return self._wait(now, SourceState.INCOMPATIBLE, 'mapping_too_small', RECHECK_S)
        self._seen, self._advanced_at = True, now
        return None

    def _idle(self, now, state, reason) -> Reading:
        self._slot = None
        if self._idle_since is None:
            self._idle_since = now
        elif now - self._idle_since >= IDLE_RELEASE_S:
            self.stop()                    # opened again (and checked again) on the next tick
        return Reading(state, reason)

    def _slot_holds(self) -> bool:
        """The cached slots still belong to the same car, and the player is driving it."""
        if self._slot is None or self._ticks >= RESCAN_TICKS:
            return False
        scoring, telemetry, player = self._slot
        copy = self._view.copy
        car = _VEHICLES + scoring * _SZ_VEH
        active, _, has_vehicle = copy(_TELEMETRY, 3)
        return bool(
            copy(_INFO + ScoringInfo.mInRealtime.offset, 1)[0]
            and scoring < _int32(copy(_INFO + ScoringInfo.mNumVehicles.offset, 4))[0] <= MAX_VEHICLES
            and _int32(copy(car + VehicleScoringInfo.mID.offset, 4))[0] == player
            and copy(car + VehicleScoringInfo.mIsPlayer.offset, 1)[0]
            and copy(car + VehicleScoringInfo.mControl.offset, 1)[0] == 0
            and has_vehicle and telemetry < active <= MAX_VEHICLES)

    def _find_player(self, now) -> Reading | None:
        """Locate the one car driven by the player; a Reading if there is none."""
        copy = self._view.copy
        info = ScoringInfo.from_buffer_copy(copy(_INFO, sizeof(ScoringInfo)))
        count = info.mNumVehicles
        if not 0 <= count <= MAX_VEHICLES:
            return self._wait(now, SourceState.INCOMPATIBLE, 'vehicle_count_invalid')
        if not info.mInRealtime:
            return self._idle(now, SourceState.PAUSED, 'not_realtime')
        raw = copy(_VEHICLES, count * _SZ_VEH)
        players = [i for i in range(count) if raw[i * _SZ_VEH + VehicleScoringInfo.mIsPlayer.offset]]
        if len(players) != 1:
            return self._idle(now, SourceState.WAITING, 'player_not_in_control')
        car = VehicleScoringInfo.from_buffer_copy(raw, players[0] * _SZ_VEH)
        if car.mControl != 0:
            return self._idle(now, SourceState.WAITING, 'player_not_in_control')
        active, _, has_vehicle = copy(_TELEMETRY, 3)
        if not has_vehicle or active > MAX_VEHICLES:
            return self._idle(now, SourceState.WAITING, 'telemetry_inactive')
        ids = [_int32(copy(_TELEM_INFO + i * _SZ_TEL + TelemInfo.mID.offset, 4))[0] for i in range(active)]
        if ids.count(car.mID) != 1:
            return self._idle(now, SourceState.WAITING, 'player_desynced')
        self._slot, self._ticks = (players[0], ids.index(car.mID), car.mID), 0
        self._names = (_text(bytes(car.mVehicleName)), _text(bytes(info.mTrackName)))
        return None

    def read(self, now: float) -> Reading:
        refused = self._open(now)
        if refused is not None:
            return refused
        try:
            if not self._slot_holds():
                refused = self._find_player(now)
                if refused is not None:
                    return refused
            self._ticks += 1
            _, telemetry, player = self._slot
            offset = _TELEM_INFO + telemetry * _SZ_TEL
            # Without the SDK lock a copy may straddle an update: keep it only if two in a row are identical.
            raw = self._view.copy(offset, _HOT)
            if raw != self._view.copy(offset, _HOT):
                self.torn += 1
                return Reading(SourceState.CONNECTED, 'torn_copy_dropped')
        except (OSError, ValueError):
            return self._wait(now, SourceState.DISCONNECTED, 'read_failed')
        self._idle_since = None
        if _int32(raw, TelemInfo.mID.offset)[0] != player:
            self._slot = None              # the slots moved since they were checked: look again next tick
            return Reading(SourceState.CONNECTED, 'slot_moved')
        elapsed = _double(raw, TelemInfo.mElapsedTime.offset)[0]
        if not math.isfinite(elapsed):
            return Reading(SourceState.INCOMPATIBLE, 'non_finite_clock')
        if elapsed == self._elapsed:
            if now - self._advanced_at >= FROZEN_RELEASE_S:
                self.stop()
                return Reading(SourceState.STALE, 'telemetry_frozen')
            return Reading(SourceState.CONNECTED, 'awaiting_tick')
        session = (player, *self._names)
        reset = self._session not in (None, session) or (self._elapsed is not None and elapsed < self._elapsed - 0.5)
        if reset:
            self._slot = None              # new session or car: identify it again before trusting the names
        self._elapsed, self._session, self._advanced_at = elapsed, session, now
        throttle, brake, steering, clutch = _pedals(raw, _PEDALS[self.channel_mode])
        return Reading(SourceState.CONNECTED, sample=InputSample(
            _bounded(throttle, 0.0, 1.0), _bounded(brake, 0.0, 1.0), _bounded(clutch, 0.0, 1.0),
            _bounded(steering, -1.0, 1.0), _ORIGIN[self.channel_mode], *self._names), session_reset=reset)
