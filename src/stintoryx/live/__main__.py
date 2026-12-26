"""LIVE-SOURCE-01 L2: the reader process. `python -B -m stintoryx.live`, one JSON request on stdin, JSON lines out.

Request: {"mapping": "Stintoryx-Test-...", "hz": 50, "frame_hz": 30, "standings_hz": 5, "max_seconds": null,
          "headers_dir": null}
Lines:   {"type": "status" | "frame" | "standings" | "event", "contract": "NEXO_LIVE/1", "capture_ns": ...}
The process never writes to the mapping, takes no lock, waits on no game event and opens no socket. It ends
when its stdout is closed (Stintoryx gone), on max_seconds, or on an invalid request.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from collections import deque
from pathlib import Path

from stintoryx import live
from stintoryx.live.layout import HEADER_SHA256
from stintoryx.live.state import Incompatible, LiveTracker, read_snapshot, standings

_NAME = re.compile(r'^Stintoryx-Test-[0-9A-Za-z-]{1,64}$')
RETRY_S, IDLE_HZ, RELEASE_IDLE_S, MAX_FAILURES = 2.0, 2.0, 5.0, 3
MAX_QUEUED_EVENTS, STALL_EXIT_CODE = 1000, 3


class ConsumerStalled(OSError):
    """Stintoryx stopped reading for longer than stall_s, or its pipe closed: the reader stops instead of blocking."""


class Outbox:
    """Bounded, non-blocking output: the read loop never waits on the pipe, a writer thread does.
    * frames and standings: only the newest waits; an older one not yet written is dropped and counted;
    * status / events / done: kept in order up to MAX_QUEUED_EVENTS; beyond that the oldest is dropped and counted;
    * a write blocked for more than stall_s (consumer stopped) makes the next put() raise ConsumerStalled.
    Every status line carries dropped_frames and dropped_events, so no loss is silent."""

    LATEST = ('frame', 'standings')

    def __init__(self, write, stall_s=5.0, max_events=MAX_QUEUED_EVENTS, clock=time.monotonic):
        self._write, self.stall_s, self._clock = write, stall_s, clock
        self._cond = threading.Condition()
        self._latest, self._ordered = {}, deque()
        self.max_events, self.dropped_frames, self.dropped_events = max_events, 0, 0
        self._busy_since, self.error, self._closed = None, None, False
        self._thread = threading.Thread(target=self._run, name='live-outbox', daemon=True)
        self._thread.start()

    def put(self, item):
        with self._cond:
            if self.error is not None:
                raise ConsumerStalled(32, self.error)
            if self._busy_since is not None and self._clock() - self._busy_since > self.stall_s:
                self.error = 'consumer_stalled'
                raise ConsumerStalled(110, self.error)
            kind = item.get('type')
            if kind in self.LATEST:
                if kind in self._latest:
                    self.dropped_frames += kind == 'frame'
                self._latest[kind] = item
            else:
                if len(self._ordered) >= self.max_events:
                    self._ordered.popleft()
                    self.dropped_events += 1
                self._ordered.append(item)
            self._cond.notify()

    def _next(self):
        if self._ordered:
            item = self._ordered.popleft()
        else:
            kind = next((k for k in self.LATEST if k in self._latest), None)
            if kind is None:
                return None
            item = self._latest.pop(kind)
        if item.get('type') == 'status':
            item = dict(item, dropped_frames=self.dropped_frames, dropped_events=self.dropped_events)
        return item

    def _run(self):
        while True:
            with self._cond:
                item = self._next()
                while item is None and not self._closed:
                    self._cond.wait(0.5)
                    item = self._next()
                if item is None:
                    return
                self._busy_since = self._clock()
            try:
                self._write(item)
            except (OSError, ValueError) as exc:     # pipe closed: Stintoryx is gone
                with self._cond:
                    self.error = type(exc).__name__
                return
            with self._cond:
                self._busy_since = None

    def close(self, timeout=2.0):
        """Flush what is queued for up to `timeout` seconds; True when everything was written."""
        with self._cond:
            self._closed = True
            self._cond.notify()
        self._thread.join(timeout)
        return not self._thread.is_alive() and self.error is None


def check_headers(folder):
    """'ok' only when the installed SDK headers are the ones layout.py was transcribed from."""
    folder = Path(folder) if folder else None
    if folder is None or not folder.is_dir():
        return 'headers_missing'
    for name, digest in HEADER_SHA256.items():
        path = folder / name
        if not path.is_file():
            return 'headers_missing'
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            return 'abi_headers_changed'
    return 'ok'


def _number(payload, key, default, lo, hi):
    value = payload.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
        raise ValueError('invalid_request')
    return float(value)


def validate(payload):
    if not isinstance(payload, dict):
        raise ValueError('invalid_request')
    name = payload.get('mapping')
    granted = False
    if name == live.GAME_MAPPING:
        # the app's per-session confirmation counts only while the code allows session grants (owner's decision)
        granted = live.LIVE_BLOCKED and live.APP_SESSION_GRANTS and payload.get('session_confirmed') is True
        if live.LIVE_BLOCKED and not granted:
            raise ValueError('live_blocked')
    elif not isinstance(name, str) or not _NAME.match(name):
        raise ValueError('invalid_mapping')
    out = {'mapping': name, 'hz': _number(payload, 'hz', 50, 1, 100),
           'frame_hz': _number(payload, 'frame_hz', 30, 1, 60), 'standings_hz': _number(payload, 'standings_hz', 5, 0.5, 10)}
    seconds = payload.get('max_seconds')
    out['max_seconds'] = None if seconds is None else _number(payload, 'max_seconds', 0, 0.1, 86400)
    out['headers_dir'] = payload.get('headers_dir')
    out['stall_s'] = _number(payload, 'stall_s', 5, 0.2, 60)
    out['granted'] = granted
    out['race_log'] = name == live.GAME_MAPPING and payload.get('race_log') is True
    return out


def run(request, emit, *, view_factory=None, clock=time.monotonic_ns, stop=None):
    """Read loop; `emit(dict)` raises OSError when Stintoryx has gone. Returns the number of reads."""
    if request['mapping'] == live.GAME_MAPPING and live.LIVE_BLOCKED:
        # The gate holds here too, not only in validate(): a direct call never opens the game's mapping.
        emit({'type': 'status', 'state': 'DISCONNECTED', 'reason': 'live_blocked', 'capture_ns': clock()})
        return 0
    evidence = 'synthetic' if str(request['mapping']).startswith(live.TEST_MAPPING_PREFIX) else 'game'
    if view_factory is None:
        from stintoryx.live.win32_view import Win32View
        view_factory = Win32View
    stop = stop or threading.Event()
    tracker, view = LiveTracker(), None
    start = clock()
    connected_once, failures, reads = False, 0, 0
    last_state, last_status_ns, idle_since = None, 0, None
    next_frame = next_standings = 0

    def status(state, reason, now, extra=None):
        nonlocal last_state, last_status_ns
        if (state, reason) != last_state or now - last_status_ns >= 1e9:
            emit(dict({'type': 'status', 'state': state, 'reason': reason, 'capture_ns': now, 'evidence': evidence},
                      **(extra or {})))
            last_state, last_status_ns = (state, reason), now

    if request['mapping'] == live.GAME_MAPPING:
        headers = check_headers(request['headers_dir'])
        if headers != 'ok':
            status('INCOMPATIBLE', headers, clock())
            return 0
    while not stop.is_set():
        now = clock()
        if request['max_seconds'] is not None and (now - start) / 1e9 >= request['max_seconds']:
            break
        if view is None:
            try:
                view = view_factory(request['mapping'])
                connected_once, failures = True, 0
            except OSError as exc:
                status('DISCONNECTED' if connected_once else 'WAITING_GAME', f'win32_{exc.errno}', now)
                stop.wait(RETRY_S)
                continue
        try:
            snap = read_snapshot(view)
            failures = 0
        except Incompatible as exc:
            status('INCOMPATIBLE', str(exc), now)
            view.close()
            view = None
            stop.wait(RETRY_S)
            continue
        except (OSError, ValueError):
            failures += 1
            if failures >= MAX_FAILURES:
                view.close()
                view = None
                status('DISCONNECTED', 'read_failed', now)
            stop.wait(1 / request['hz'])
            continue
        reads += 1
        out = tracker.update(snap, now)
        st = out['status']
        for event in out['events']:
            emit(dict(event, type='event', session_uid=st['session_uid'], capture_ns=now, evidence=evidence))
        status(st['state'], st['reason'], now, {'session_uid': st['session_uid'], 'coherence': st['coherence'],
                                                'torn': st['torn'], 'game_version': snap['game_version'],
                                                'partial_laps': tracker.partial_laps})
        active = st['state'] in ('LIVE', 'STALE')
        if out['frame'] is not None and now >= next_frame:
            emit({'type': 'frame', 'state': st['state'], 'sequence': st['sequence'], 'capture_ns': now,
                  'session_uid': st['session_uid'], 'evidence': evidence, 'frame': out['frame']})
            next_frame = now + 1e9 / request['frame_hz']
        if active and now >= next_standings:
            emit({'type': 'standings', 'capture_ns': now, 'session_uid': st['session_uid'], 'cars': standings(snap)})
            next_standings = now + 1e9 / request['standings_hz']
        # Idle for a while (menu, pause): release the view, so a producer that has gone is noticed on reopen
        # (our own open handle would otherwise keep its mapping alive).
        idle_since = None if active else (idle_since or now)
        if idle_since is not None and (now - idle_since) / 1e9 >= RELEASE_IDLE_S:
            view.close()
            view, idle_since = None, None
        # Fixed cadence. While active, time.sleep (high resolution on Windows since Python 3.11): Event.wait rounds
        # to the ~15.6 ms system tick, so a 20 ms wait took 31 ms (G2 read at 31 Hz instead of 50).
        remaining = max(0.0, 1 / (request['hz'] if active else IDLE_HZ) - (clock() - now) / 1e9)
        if active:
            time.sleep(remaining)
        else:
            stop.wait(remaining)
    if view is not None:
        view.close()
    return reads


def _write(item):
    sys.stdout.write(json.dumps(dict(item, contract=live.CONTRACT), allow_nan=False) + '\n')
    sys.stdout.flush()


def main():
    try:
        request = validate(json.loads(sys.stdin.readline(65536) or 'null'))
    except ValueError as exc:
        reason = str(exc) if str(exc) in ('live_blocked', 'invalid_mapping', 'invalid_request') else 'invalid_request'
        _write({'type': 'status', 'state': 'DISCONNECTED', 'reason': reason, 'capture_ns': time.monotonic_ns()})
        return 2
    if request['granted']:
        live.LIVE_BLOCKED = False            # this reader process only, for this one session; it ends with it
        if not request['headers_dir']:
            from stintoryx.live.trial import _headers
            request['headers_dir'] = _headers(None)
    outbox = Outbox(_write, stall_s=request['stall_s'])
    logger, emit = None, outbox.put
    if request['race_log']:                  # RACE-LOG-01: only an authorized session of the game is saved
        from stintoryx.live.race_log import RaceLogger
        logger = RaceLogger(Outbox, outbox.put)

        def emit(item):
            logger.observe(item)
            outbox.put(item)
    try:
        run(request, emit)
        outbox.put({'type': 'done', 'capture_ns': time.monotonic_ns()})
    except ConsumerStalled as exc:
        if logger is not None:
            logger.close()
        # Stintoryx stopped reading (pipe full) or went away (pipe closed): leave at once; a normal interpreter exit
        # would try to flush stdout again and could block or fail.
        os._exit(STALL_EXIT_CODE if exc.strerror == 'consumer_stalled' else 0)
    except KeyboardInterrupt:
        if logger is not None:
            logger.close()
        return 130
    if logger is not None:
        logger.close()
    outbox.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
