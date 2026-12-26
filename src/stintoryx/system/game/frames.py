"""GAMING-02: real frame metrics with PresentMon (Intel, MIT), run as the NORMAL user while a game is recorded. No Qt.

Least privilege, measured rather than assumed:
* Stintoryx never runs as administrator. PresentMon's real-time ETW session only needs the user to be in the built-in
  "Performance Log Users" group (S-1-5-32-559); that one-time change is the owner's (see docs/GAMING.md).
* The standalone console exe is pinned by SHA-256 (published by the release) and checked before EVERY start; a
  different file is never run.
* One PresentMon per recorded game, targeted by process id, stdout only (no CSV on disk), no input tracking, ending
  with the game (--terminate_on_proc_exit) or when the session ends.
* Only aggregates leave this module: a fixed 0.1 ms histogram of frame times (bounded memory for any session
  length), drops, stutters, GPU busy and CPU wait shares, present mode and V-Sync. Never the Application column,
  a path or a window title.

Definitions (stated, so sessions compare like for like):
* avg FPS = frames / seconds of frames; 1 % low = 1000 / the 99th percentile frame time; 0.1 % low = the 99.9th.
* stutter (GAMING-04) = a frame time >= 1.8x the median of the previous 32 frames AND longer than it by one refresh
  of the game's monitor (at least 8 ms), so that a refresh is really repeated; long frames closer than 250 ms are
  one stutter. Tested against a window with known stalls; the on-screen durations PresentMon reports unelevated
  were tried and rejected (13 to 36 false stutters per 20 s without any stall).
* GPU-bound share = frames whose GPU busy time is >= 90 % of their frame time (measured, not inferred).
* CPU wait share = frames where the CPU waited >= 25 % of the frame (a frame cap or V-Sync holding it back).
"""
from __future__ import annotations

import csv
import hashlib
import io
import os
import statistics
import subprocess
import threading
import time
from collections import Counter, deque
from pathlib import Path

from stintoryx.core.paths import APP_DIR

TOOL_DIR = APP_DIR / 'tools' / 'presentmon'               # not in git (.gitignore); the owner authorises the download
EXE_NAME = 'PresentMon-2.6.0-x64.exe'
EXE_SHA256 = 'b2a706bc6ad475749e3b7e3409263aa1e6906d45bdcf993f6dbc0f660188f1af'   # GitHub release v2.6.0 digest
EXE_URL = 'https://github.com/GameTechDev/PresentMon/releases/download/v2.6.0/' + EXE_NAME
SESSION = 'Stintoryx_Frames'
PERF_LOG_USERS = 'S-1-5-32-559'
CREATE_NO_WINDOW, BELOW_NORMAL = 0x08000000, 0x00004000
BIN_MS, MAX_MS = 0.1, 1000.0                           # histogram: 10 000 bins; longer frames go in the last bin
STUTTER_X, STUTTER_MIN_MS, WINDOW = 1.8, 8.0, 32
STUTTER_GAP_MS = 250.0          # long frames closer than this are ONE stutter (a stall and its catch-up frame)
STUTTER_DEF = 2                 # GAMING-04 definition; older sessions are only comparable below the refresh rate
GPU_BOUND_RATIO, CPU_WAIT_RATIO = 0.90, 0.25

# column names differ between PresentMon releases (with and without the "Ms" prefix): first present wins
COLS = {'ft': ('MsBetweenPresents', 'FrameTime'), 'disp': ('MsBetweenDisplayChange', 'DisplayedTime'),
        'gpu_busy': ('MsGPUBusy', 'GPUBusy'), 'cpu_busy': ('MsCPUBusy', 'CPUBusy'), 'cpu_wait': ('MsCPUWait', 'CPUWait'),
        'latency': ('MsPCLatency', 'DisplayLatency', 'MsUntilDisplayed'), 'mode': ('PresentMode',),
        'sync': ('SyncInterval',), 'tearing': ('AllowsTearing',), 'displayed': ('DisplayedTime', 'MsBetweenDisplayChange')}


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None                                    # 'NA', '' and garbage are "no value", never 0
    return v if v == v and v >= 0 else None


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def in_perf_log_users():
    """True if this process's token is in Performance Log Users (or is elevated). Windows only; False elsewhere."""
    if os.name != 'nt':
        return False
    import ctypes
    from ctypes import wintypes
    adv = ctypes.WinDLL('advapi32', use_last_error=True)
    if ctypes.windll.shell32.IsUserAnAdmin():
        return True
    sid = ctypes.c_void_p()
    if not adv.ConvertStringSidToSidW(PERF_LOG_USERS, ctypes.byref(sid)):
        return False
    try:
        member = wintypes.BOOL()
        return bool(adv.CheckTokenMembership(None, sid, ctypes.byref(member)) and member.value)
    finally:
        ctypes.windll.kernel32.LocalFree(sid)


def status(tool_dir=None, member=in_perf_log_users):
    """('ready', exe) | ('missing'|'tampered'|'no_permission', None). Cheap: a 1 MB hash and one token check."""
    exe = Path(tool_dir or TOOL_DIR) / EXE_NAME
    if not exe.is_file():
        return 'missing', None
    try:
        if file_sha256(exe) != EXE_SHA256:
            return 'tampered', None
    except OSError:
        return 'missing', None
    if not member():
        return 'no_permission', None
    return 'ready', exe


def start(pid, tool_dir=None, stats=None):
    """(FrameCapture or None, status). Never raises: frames are an extra, the session is recorded anyway."""
    st, exe = status(tool_dir)
    if st != 'ready' or not pid:
        return None, st
    try:
        return FrameCapture(exe, pid, stats=stats), 'ready'
    except OSError:
        return None, 'failed'


def command(exe, pid):
    return [str(exe), '--process_id', str(int(pid)), '--output_stdout', '--no_console_stats', '--v2_metrics',
            '--session_name', f'{SESSION}_{int(pid)}', '--stop_existing_session', '--terminate_on_proc_exit', '--no_track_input']


class FrameStats:
    """Aggregates PresentMon CSV rows for ONE process. Bounded memory whatever the session length."""

    def __init__(self):
        self.bins = [0] * (int(MAX_MS / BIN_MS) + 1)
        self.frames = self.dropped = self.stutters = 0
        self.total_ms = 0.0
        self.gpu_bound = self.cpu_wait = self.timed = 0     # `timed`: frames that had GPU busy / CPU wait columns
        self.modes, self.sync = Counter(), Counter()
        self.tearing = 0
        self.latency_total, self.latency_n = 0.0, 0
        self.recent = deque(maxlen=WINDOW)
        # GAMING-04, measured on BeamNG.drive at 142 FPS on a 60 Hz screen: a single 16.7 ms frame among 7 ms ones was
        # read as a stutter (385/min), though the screen shows nothing different. A stutter must be at least one
        # refresh longer than usual, so that a refresh is really repeated. Set from the monitor the game runs on.
        self.refresh_ms = None
        self._since_hitch = STUTTER_GAP_MS              # frame time elapsed since the last stutter
        self.live = deque(maxlen=240)                        # (monotonic, frame ms) for the live FPS only
        self.idx = None
        self.errors = 0

    def header(self, row):
        names = {n.strip(): i for i, n in enumerate(row)}
        idx = {k: next((names[c] for c in cands if c in names), None) for k, cands in COLS.items()}
        if idx['ft'] is None:
            return False
        self.idx = idx
        return True

    def row(self, row, now=None):
        idx = self.idx
        get = lambda k: row[idx[k]] if idx.get(k) is not None and idx[k] < len(row) else None   # noqa: E731
        ft = _num(get('ft'))
        if ft is None or ft == 0:
            self.errors += ft is None
            return
        self.frames += 1
        self.total_ms += ft
        self.bins[min(len(self.bins) - 1, int(ft / BIN_MS))] += 1
        if idx.get('displayed') is not None and _num(get('displayed')) is None:
            self.dropped += 1                                # 'NA': presented but never shown
        self._since_hitch += ft
        if len(self.recent) >= 8:
            med = statistics.median(self.recent)
            jump = max(STUTTER_MIN_MS, 0.9 * self.refresh_ms) if self.refresh_ms else STUTTER_MIN_MS
            if ft >= STUTTER_X * med and ft - med >= jump:
                if self._since_hitch - ft >= STUTTER_GAP_MS:
                    self.stutters += 1
                self._since_hitch = 0.0
        self.recent.append(ft)
        gb, cw = _num(get('gpu_busy')), _num(get('cpu_wait'))
        if gb is not None or cw is not None:
            self.timed += 1
            self.gpu_bound += gb is not None and gb >= GPU_BOUND_RATIO * ft
            self.cpu_wait += cw is not None and cw >= CPU_WAIT_RATIO * ft
        mode = (get('mode') or '').strip()
        if mode:
            self.modes[mode] += 1
        s = _num(get('sync'))
        if s is not None:
            self.sync[int(s)] += 1
        if (get('tearing') or '').strip() in ('1', 'True', 'true'):
            self.tearing += 1
        lat = _num(get('latency'))
        if lat is not None and lat < 1000:
            self.latency_total += lat
            self.latency_n += 1
        self.live.append((now if now is not None else time.monotonic(), ft))

    def percentile(self, q):
        if not self.frames:
            return None
        target, run = q * self.frames, 0
        for i, n in enumerate(self.bins):
            run += n
            if run >= target:
                return round((i + 0.5) * BIN_MS, 1)
        return MAX_MS

    def live_fps(self, now=None, span=2.0):
        now = time.monotonic() if now is None else now
        recent = [ft for t, ft in self.live if now - t <= span]
        return round(1000 * len(recent) / sum(recent), 1) if recent and sum(recent) else None

    def summary(self):
        if not self.frames:
            return None
        fps = lambda ms: round(1000 / ms, 1) if ms else None      # noqa: E731
        p50, p99, p999 = self.percentile(0.50), self.percentile(0.99), self.percentile(0.999)
        minutes = self.total_ms / 60000
        stutters = self.stutters
        share = lambda n, d: round(100 * n / d, 1) if d else None   # noqa: E731
        return {'source': 'presentmon', 'frames': self.frames, 'seconds': round(self.total_ms / 1000, 1),
                'fps_avg': round(1000 * self.frames / self.total_ms, 1), 'fps_1low': fps(p99), 'fps_01low': fps(p999),
                'ft_p50': p50, 'ft_p99': p99, 'ft_p999': p999,
                'ft_max': next(round((i + 0.5) * BIN_MS, 1) for i in range(len(self.bins) - 1, -1, -1) if self.bins[i]),
                'dropped_pct': share(self.dropped, self.frames), 'stutters': stutters, 'stutter_def': STUTTER_DEF,
                'refresh_hz': round(1000 / self.refresh_ms) if self.refresh_ms else None,
                'stutter_per_min': round(stutters / minutes, 2) if minutes else None,
                'gpu_bound_pct': share(self.gpu_bound, self.timed), 'cpu_wait_pct': share(self.cpu_wait, self.timed),
                'present_mode': self.modes.most_common(1)[0][0] if self.modes else None,
                'vsync_pct': share(sum(n for k, n in self.sync.items() if k > 0), sum(self.sync.values())),
                'tearing_pct': share(self.tearing, self.frames),
                'latency_ms': round(self.latency_total / self.latency_n, 1) if self.latency_n else None,
                'bad_rows': self.errors}


def _alive(pid):
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:
        return True


def _lines(raw):
    """Text lines from PresentMon's byte stream. Measured on v2.6.0: to a pipe it writes UTF-16 LE with a BOM (and
    stderr, merged, starts its own BOM), so the encoding is detected, never assumed."""
    head = raw.peek(2)[:2] if hasattr(raw, 'peek') else b''
    enc = 'utf-16-le' if head == b'\xff\xfe' or (len(head) == 2 and head[1] == 0) else 'utf-8'
    for line in io.TextIOWrapper(raw, encoding=enc, errors='replace', newline=''):
        yield line.replace('﻿', '')


class FrameCapture:
    """One PresentMon process for one game pid; a daemon thread parses its stdout. stop() always ends it."""

    def __init__(self, exe, pid, popen=subprocess.Popen, stats=None):
        self.stats = stats if stats is not None else FrameStats()     # shared when the game's process changes
        self.state, self.started, self.error = 'starting', time.time(), None
        self._exe, self._session, self._pid = exe, f'{SESSION}_{int(pid)}', int(pid)   # one ETW session per game
        # measured on v2.6.0: stdout (the CSV) is UTF-16, stderr (messages) is ANSI, so they are never merged; each
        # pipe has its own reader, so a full pipe can never stall PresentMon
        self._proc = popen(command(exe, pid), stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           creationflags=(CREATE_NO_WINDOW | BELOW_NORMAL) if os.name == 'nt' else 0)
        self._lock = threading.Lock()
        self._err = deque(maxlen=5)
        self._err_thread = threading.Thread(target=self._drain_err, name='stintoryx-presentmon-err', daemon=True)
        self._err_thread.start()
        self._thread = threading.Thread(target=self._read, name='stintoryx-presentmon', daemon=True)
        self._thread.start()

    def _drain_err(self):
        try:
            for line in self._proc.stderr:
                text = line.decode('utf-8', 'replace').strip() if isinstance(line, bytes) else line.strip()
                if text:
                    self._err.append(text[:200])
        except (OSError, ValueError):
            pass

    def _read(self):
        try:
            for row in csv.reader(_lines(self._proc.stdout)):
                with self._lock:
                    if row and row[0] == 'Application' and self.stats.header(row):   # also a continued stats
                        self.state = 'capturing'
                        continue
                    if self.stats.idx is None:
                        if row and self.stats.header(row):
                            self.state = 'capturing'
                        continue
                    self.stats.row(row)
        except (OSError, ValueError):
            pass
        self._err_thread.join(2.0)
        err = ' '.join(self._err)
        with self._lock:
            if self.state != 'stopped':
                self.state = 'access_denied' if 'access denied' in err.lower() else (
                    'ended' if self.stats.frames else 'failed')
            self.error = err.strip() or None

    def live_fps(self):
        with self._lock:
            return self.stats.live_fps()

    def summary(self):
        with self._lock:
            out = self.stats.summary()
            if out is not None:
                out['state'] = self.state
            return out

    def stop(self, timeout=3.0):
        with self._lock:
            if self.state in ('starting', 'capturing'):
                self.state = 'stopped'
        if self._proc.poll() is None and not _alive(self._pid):
            # the game is gone: PresentMon ends by itself (--terminate_on_proc_exit) and flushes its last rows
            try:
                self._proc.wait(2.0)
            except subprocess.TimeoutExpired:
                pass
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            # a killed controller leaves its ETW session behind: stop it by name (also unprivileged)
            try:
                subprocess.run([str(self._exe), '--terminate_existing_session', '--session_name', self._session],
                               capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                               creationflags=CREATE_NO_WINDOW if os.name == 'nt' else 0)
            except (OSError, subprocess.SubprocessError):
                pass
        self._thread.join(timeout)
        return self.summary()
