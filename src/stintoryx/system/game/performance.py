"""GAMING-01: per-game performance sessions (no Qt). Built on what already exists, never a second monitor:

* stintoryx.system.game.service publishes game.session_started / game.session_ended (detection, sessions);
* stintoryx.system.telemetry_service publishes telemetry.updated every 5 s in Gaming Mode (CPU, RAM, GPU via ONE nvidia-smi
  call that now also brings clocks, power and throttle reasons).
The recorder aggregates those per session and adds only what is specific to the game, at low cadence in one
thread: the game process (CPU in cores, memory) every 5 s, the background processes competing with it every 15 s,
and the round-trip time to the game's main remote server (ICMP, no admin) every 30 s. At the session's end ONE
summary line is appended to data/gaming/sessions.jsonl (personal data): statistics, the environment read once at
the start (power plan, Game Mode, Game DVR, HAGS, the monitor the game runs on and its refresh rate) and never a
window title, a path or anything typed.

Frames per second and frame times come from stintoryx.system.game.frames (PresentMon, GAMING-02) when it is installed and the user
is in "Performance Log Users"; otherwise the summary says why they are missing, never an estimate.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

DATA_DIR = USER_DIR / 'data' / 'gaming'              # sessions.jsonl (PERSONAL)
KEEP = 500
PROC_EVERY_S, BACKGROUND_EVERY_S, PING_EVERY_S = 5.0, 15.0, 30.0
MIN_SESSION_S = 60                                # shorter "sessions" (a launcher flash) are not recorded
CREATE_NO_WINDOW = 0x08000000
_ACTIVE = None


def active_recorder():
    """The recorder the launcher created (the page reads it), or None."""
    return _ACTIVE


class Stat:
    """Streaming statistics with a bounded sample for percentiles (decimated, never unbounded)."""
    CAP = 4000

    def __init__(self):
        self.n, self.total, self.lo, self.hi, self.samples, self._skip = 0, 0.0, None, None, [], 1

    def add(self, v):
        if v is None:
            return
        v = float(v)
        self.n += 1
        self.total += v
        self.lo = v if self.lo is None else min(self.lo, v)
        self.hi = v if self.hi is None else max(self.hi, v)
        if self.n % self._skip == 0:
            self.samples.append(v)
            if len(self.samples) > self.CAP:
                self.samples, self._skip = self.samples[::2], self._skip * 2

    def summary(self):
        if not self.n:
            return None
        s = sorted(self.samples)
        pct = (lambda q: round(s[min(len(s) - 1, int(q * (len(s) - 1)))], 1)) if s else (lambda q: None)
        return {'avg': round(self.total / self.n, 1), 'p95': pct(0.95), 'p5': pct(0.05), 'max': round(self.hi, 1),
                'min': round(self.lo, 1), 'n': self.n}


METRICS = ('cpu', 'ram', 'gpu', 'vram_pct', 'gpu_temp', 'gpu_clock_pct', 'gpu_power_w', 'game_cores', 'game_ram_mb',
           'background_cpu', 'rtt_ms')


FRAME_METRICS = ('fps_avg', 'fps_1low', 'stutter_per_min', 'ft_p99')


class Recording:
    def __init__(self, session, env):
        g = session.get('game') or {}
        self.id = session.get('session_id')
        self.game_id, self.name = g.get('stable_id'), g.get('display_name')
        # the game's own processes are never "background" (measured on BeamNG.drive: BeamNG.drive.exe launches
        # Bin64/BeamNG.drive.x64.exe, which used to be listed as competing with the game)
        exe = (g.get('executable') or '').lower()
        self.stem = exe[:-4] if exe.endswith('.exe') else exe
        self.pid, self.started = session.get('pid'), session.get('started_at') or time.time()
        self.env = env
        self.stats = {m: Stat() for m in METRICS}
        self.throttle = {'samples': 0, 'power_cap': 0, 'thermal': 0, 'hw_slowdown': 0}
        self.background = {}                      # process name -> [sum of cpu %, samples]
        self.ping = {'sent': 0, 'lost': 0, 'target_scope': None}
        self.telemetry_samples = 0
        self.capture, self.frames_status = None, 'off'
        self.pid_changes = 0

    def add_telemetry(self, s):
        get = (lambda k: s.get(k)) if isinstance(s, dict) else (lambda k: getattr(s, k, None))
        self.telemetry_samples += 1
        self.stats['cpu'].add(get('cpu_percent'))
        self.stats['ram'].add(get('ram_percent'))
        self.stats['gpu'].add(get('gpu_percent'))
        used, total = get('gpu_memory_used_mb'), get('gpu_memory_total_mb')
        if used is not None and total:
            self.stats['vram_pct'].add(100.0 * used / total)
        self.stats['gpu_temp'].add(get('gpu_temperature_c'))
        extra = get('gpu_extra') or {}
        if extra.get('clock_mhz') and extra.get('clock_max_mhz'):
            self.stats['gpu_clock_pct'].add(100.0 * extra['clock_mhz'] / extra['clock_max_mhz'])
        self.stats['gpu_power_w'].add(extra.get('power_w'))
        if extra.get('throttle') is not None:
            from stintoryx.system.gpu_provider import throttle_reasons
            why = throttle_reasons(extra['throttle'])
            self.throttle['samples'] += 1
            self.throttle['power_cap'] += 'power_cap' in why or 'hw_power_brake' in why
            self.throttle['thermal'] += 'sw_thermal' in why or 'hw_thermal' in why
            self.throttle['hw_slowdown'] += 'hw_slowdown' in why

    def summary(self, ended=None):
        ended = ended or time.time()
        bg = sorted(((n, round(t / k, 1)) for n, (t, k) in self.background.items() if k), key=lambda x: -x[1])[:5]
        return {'kind': 'nexo.gaming.session', 'version': 2, 'session_id': self.id, 'game_id': self.game_id,
                'game': self.name, 'started': round(self.started), 'ended': round(ended),
                'minutes': round((ended - self.started) / 60, 1),
                'stats': {m: st.summary() for m, st in self.stats.items()}, 'throttle': dict(self.throttle),
                'background_top': bg, 'ping': dict(self.ping), 'env': self.env,
                'telemetry_samples': self.telemetry_samples, 'frames': self.frames_summary(ended),
                'pid_changes': self.pid_changes}

    def set_refresh(self):
        """Stutters are judged against the refresh rate of the monitor the game runs on (stintoryx.system.game.frames)."""
        hz = ((self.env or {}).get('monitor') or {}).get('hz')
        if self.capture is not None and hz:
            self.capture.stats.refresh_ms = 1000.0 / hz

    def frames_state(self):
        """capturing | starting | stopped | ended | failed | access_denied | missing | tampered | no_permission | off"""
        return self.capture.state if self.capture is not None else self.frames_status

    def frames_summary(self, ended=None):
        out = self.capture.summary() if self.capture else None
        if out is None:
            return {'status': self.frames_status if self.frames_status != 'ready' else 'no_frames'}
        out['status'] = 'ok'
        out['coverage_pct'] = round(min(100.0, 100 * out['seconds'] / max(1.0, (ended or time.time()) - self.started)), 1)
        return out


# -- environment (read ONCE per session, never changed) ------------------------------------------------------------
def _reg(hive, path, name):
    if sys.platform != 'win32':
        return None
    import winreg
    root = winreg.HKEY_CURRENT_USER if hive == 'HKCU' else winreg.HKEY_LOCAL_MACHINE
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def power_plan(run=subprocess.run):
    """{'guid', 'name'} of the active power plan (powercfg, hidden), or None."""
    from stintoryx.core.paths import system_tool
    tool = system_tool('powercfg.exe')
    if tool is None:
        return None
    try:
        out = run([tool, '/getactivescheme'], capture_output=True, text=True, timeout=10,
                  creationflags=CREATE_NO_WINDOW, encoding='utf-8', errors='replace').stdout
    except (OSError, subprocess.SubprocessError):
        return None
    import re
    m = re.search(r'([0-9a-f]{8}-[0-9a-f-]{27})\s*\((.+)\)\s*$', (out or '').strip(), re.I)   # names may nest ()
    return {'guid': m.group(1).lower(), 'name': m.group(2).strip()} if m else None


def game_monitor(pid):
    """{'res', 'hz', 'primary'} of the monitor the game's window is on (user32, in process), or None."""
    if sys.platform != 'win32' or not pid:
        return None
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _l):
        if user32.IsWindowVisible(hwnd):
            p = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
            if p.value == pid:
                found.append(hwnd)
                return False
        return True
    user32.EnumWindows(cb, 0)
    if not found:
        return None

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT), ('rcWork', wintypes.RECT),
                    ('dwFlags', wintypes.DWORD), ('szDevice', wintypes.WCHAR * 32)]
    mon = user32.MonitorFromWindow(found[0], 2)            # MONITOR_DEFAULTTONEAREST
    info = MONITORINFOEXW(cbSize=ctypes.sizeof(MONITORINFOEXW))
    if not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
        return None
    from stintoryx.system.security_center.devices import monitors
    r = info.rcMonitor
    res = f'{r.right - r.left}x{r.bottom - r.top}'
    for m in monitors():
        if m['pos'] == (r.left, r.top):
            return {'res': m['res'], 'hz': m['hz'], 'primary': m['primary'], 'all': [x['hz'] for x in monitors()]}
    return {'res': res, 'hz': None, 'primary': bool(info.dwFlags & 1), 'all': []}


def environment(pid, plan=power_plan, monitor=game_monitor):
    """What may affect a game, read once (registry, powercfg, user32). Nothing is changed."""
    hags = _reg('HKLM', r'SYSTEM\CurrentControlSet\Control\GraphicsDrivers', 'HwSchMode')
    game_mode = _reg('HKCU', r'Software\Microsoft\GameBar', 'AutoGameModeEnabled')
    dvr = _reg('HKCU', r'System\GameConfigStore', 'GameDVR_Enabled')
    capture = _reg('HKCU', r'Software\Microsoft\Windows\CurrentVersion\GameDVR', 'AppCaptureEnabled')
    try:
        mon = monitor(pid)
    except Exception:                             # a read failing is "unknown", never a guess
        mon = None
    import psutil
    return {'power_plan': plan(), 'hags': None if hags is None else hags == 2,
            'game_mode': True if game_mode is None else bool(game_mode),     # Windows' default is on
            'game_dvr': None if dvr is None else bool(dvr), 'capture': None if capture is None else bool(capture),
            'monitor': mon, 'cores': psutil.cpu_count(logical=True)}


# -- round-trip time (ICMP echo through iphlpapi: no admin, no console) -------------------------------------------
def icmp_rtt(ip, timeout_ms=1000):
    """Milliseconds of one ICMP echo to an IPv4 address, or None (lost / filtered)."""
    if sys.platform != 'win32' or ':' in ip:
        return None
    import ctypes
    import socket
    from ctypes import wintypes
    iphlp = ctypes.windll.iphlpapi
    iphlp.IcmpCreateFile.restype = wintypes.HANDLE
    h = iphlp.IcmpCreateFile()
    try:
        addr = int.from_bytes(socket.inet_aton(ip), 'little')
        buf = ctypes.create_string_buffer(64)
        reply = ctypes.create_string_buffer(256)
        n = iphlp.IcmpSendEcho(wintypes.HANDLE(h), wintypes.DWORD(addr), buf, 8, None, reply, 256, timeout_ms)
        if not n:
            return None
        status = int.from_bytes(reply.raw[4:8], 'little')
        rtt = int.from_bytes(reply.raw[8:12], 'little')
        return float(rtt) if status == 0 else None
    except (OSError, ValueError):
        return None
    finally:
        iphlp.IcmpCloseHandle(wintypes.HANDLE(h))


def process_times():
    """{pid: (name, cpu time in 100 ns)} of EVERY process in ONE call (NtQuerySystemInformation, class 5).
    Measured: walking ~300 processes with psutil every 15 s cost the recorder ~12 % of one core; this is one
    syscall. x64 SYSTEM_PROCESS_INFORMATION layout (stable since Windows Vista). Empty off Windows or on error."""
    if sys.platform != 'win32' or ctypes_sizeof_pointer() != 8:
        return {}
    import ctypes
    ntdll = ctypes.windll.ntdll
    size = ctypes.c_ulong(1 << 20)
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value)
        status = ntdll.NtQuerySystemInformation(5, buf, size, ctypes.byref(size))
        if status == 0:
            break
        if status & 0xFFFFFFFF != 0xC0000004:            # STATUS_INFO_LENGTH_MISMATCH: grow and retry
            return {}
        size = ctypes.c_ulong(size.value + (1 << 18))
    else:
        return {}
    raw, base, out, off = buf.raw, ctypes.addressof(buf), {}, 0
    while True:
        nxt = int.from_bytes(raw[off:off + 4], 'little')
        user = int.from_bytes(raw[off + 0x28:off + 0x30], 'little')
        kernel = int.from_bytes(raw[off + 0x30:off + 0x38], 'little')
        length = int.from_bytes(raw[off + 0x38:off + 0x3A], 'little')
        ptr = int.from_bytes(raw[off + 0x40:off + 0x48], 'little')
        pid = int.from_bytes(raw[off + 0x50:off + 0x58], 'little')
        name = ''
        if ptr and length and base <= ptr < base + len(raw):
            start = ptr - base
            name = raw[start:start + length].decode('utf-16-le', errors='replace')
        out[pid] = (name or ('System Idle Process' if pid == 0 else str(pid)), user + kernel)
        if not nxt:
            return out
        off += nxt


def ctypes_sizeof_pointer():
    import ctypes
    return ctypes.sizeof(ctypes.c_void_p)


class SessionRecorder:
    """Subscribes to the bus; one daemon thread does the per-game sampling while a game is being recorded."""

    def __init__(self, bus=None, data_dir=None, clock=time.time, env_reader=environment, rtt=icmp_rtt, frames=None):
        global _ACTIVE
        self.data_dir = Path(data_dir or DATA_DIR)
        self.clock = clock
        self.env_reader, self.rtt = env_reader, rtt
        if frames is None:
            from stintoryx.system.game import frames as _frames
            frames = _frames.start
        self.frames = frames                      # pid -> (capture or None, status)
        self.lock = threading.Lock()
        self.recs = {}
        self._thread, self._stop = None, threading.Event()
        self._procs = {}
        self._times, self._times_at = None, None
        self.cost_s = 0.0                         # CPU time this recorder's sampling used (measured, shown)
        if bus is not None:
            bus.subscribe('game.session_started', self.on_started)
            bus.subscribe('game.session_ended', self.on_ended)
            bus.subscribe('game.session_updated', self.on_updated)
            bus.subscribe('telemetry.updated', self.on_telemetry)
        _ACTIVE = self

    # -- bus events -----------------------------------------------------------------------------------------------
    def on_started(self, payload):
        session = (payload or {}).get('session') or {}
        if not session.get('session_id'):
            return
        try:
            env = self.env_reader(session.get('pid'))
        except Exception:
            env = {}
        rec = Recording(session, env)
        try:
            rec.capture, rec.frames_status = self.frames(session.get('pid'))
        except Exception:
            rec.capture, rec.frames_status = None, 'failed'
        rec.set_refresh()
        with self.lock:
            self.recs[session['session_id']] = rec
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, name='stintoryx-game-performance', daemon=True)
                self._thread.start()

    def on_updated(self, payload):
        """The game's process changed (measured on BeamNG.drive: Steam starts BeamNG.drive.exe, a launcher, and the
        game is Bin64/BeamNG.drive.x64.exe). Follow it: frames keep adding to the same totals, the monitor is re-read."""
        session = (payload or {}).get('session') or {}
        pid = session.get('pid')
        with self.lock:
            rec = self.recs.get(session.get('session_id'))
            if rec is None or not pid or pid == rec.pid:
                return
            old_pid, rec.pid = rec.pid, pid
            rec.pid_changes += 1
            self._procs.pop(old_pid, None)
            old = rec.capture
        stats = old.stats if old is not None else None
        if old is not None:
            old.stop()
        try:
            rec.capture, rec.frames_status = self.frames(pid, **({'stats': stats} if stats is not None else {}))
        except Exception:
            rec.capture, rec.frames_status = None, 'failed'
        try:
            env = self.env_reader(pid)
            if env:
                rec.env = env
        except Exception:
            pass
        rec.set_refresh()

    def on_telemetry(self, snap):
        with self.lock:
            for r in self.recs.values():
                r.add_telemetry(snap)

    def on_ended(self, payload):
        session = (payload or {}).get('session') or {}
        with self.lock:
            rec = self.recs.pop(session.get('session_id'), None)
            if not self.recs:
                self._stop.set()
        if rec is None:
            return None
        if rec.capture is not None:
            rec.capture.stop()
        summ = rec.summary(session.get('ended_at') or self.clock())
        if summ['minutes'] * 60 < MIN_SESSION_S:
            return None
        self._append(summ)
        return summ

    def current(self):
        with self.lock:
            out = []
            for r in self.recs.values():
                s = r.summary(self.clock())
                s['fps_now'] = r.capture.live_fps() if r.capture else None
                s['frames_state'], s['pid'], s['session_id'] = r.frames_state(), r.pid, r.id
                out.append(s)
            return out

    # -- sampling thread ------------------------------------------------------------------------------------------
    def _run(self):
        import psutil
        last_bg = last_ping = 0.0
        while not self._stop.wait(PROC_EVERY_S):
            t0 = time.thread_time()                # THIS thread's CPU only (measured cost, shown on the page)
            now = time.monotonic()
            with self.lock:
                recs = list(self.recs.values())
            for r in recs:
                self._sample_game(r, psutil)
            if now - last_bg >= BACKGROUND_EVERY_S:
                last_bg = now
                self._sample_background(recs, psutil)
            if now - last_ping >= PING_EVERY_S:
                last_ping = now
                for r in recs:
                    self._sample_ping(r, psutil)
            self.cost_s += time.thread_time() - t0

    def _proc(self, pid, psutil):
        p = self._procs.get(pid)
        if p is None:
            p = self._procs[pid] = psutil.Process(pid)
            p.cpu_percent(None)                   # first call primes the counter
        return p

    def _sample_game(self, r, psutil):
        try:
            p = self._proc(r.pid, psutil)
            r.stats['game_cores'].add(p.cpu_percent(None) / 100.0)
            r.stats['game_ram_mb'].add(p.memory_info().rss / 2**20)
        except psutil.Error:
            pass

    def _sample_background(self, recs, psutil, times=None):
        """% of the WHOLE CPU used by every other process since the previous sample (one syscall), per name."""
        now, cur = time.monotonic(), (times or process_times)()
        prev, prev_at = self._times, self._times_at
        self._times, self._times_at = cur, now
        if not cur or not prev or now <= prev_at:
            return
        games = {r.pid for r in recs}
        stems = tuple(r.stem for r in recs if len(r.stem or '') >= 4)
        ncpu = psutil.cpu_count(logical=True) or 1
        span = (now - prev_at) * 1e7 * ncpu              # 100 ns units of all cores
        total, seen = 0.0, {}
        for pid, (name, t) in cur.items():
            if pid in (0, 4) or pid in games or pid not in prev or prev[pid][0] != name:
                continue
            if stems and name.lower().startswith(stems):
                continue
            pct = 100.0 * max(0, t - prev[pid][1]) / span
            if pct > 0.05:
                seen[name] = seen.get(name, 0.0) + pct
                total += pct
        for pid in [k for k in self._procs if k not in cur]:
            self._procs.pop(pid, None)
        for r in recs:
            r.stats['background_cpu'].add(total)
            for name, c in seen.items():
                tot, k = r.background.get(name, (0.0, 0))
                r.background[name] = (tot + c, k + 1)

    def _sample_ping(self, r, psutil):
        from stintoryx.system.security_center.netmon import scope
        try:
            remotes = {}
            for c in psutil.Process(r.pid).net_connections('inet'):
                if c.raddr and scope(c.raddr.ip) == 'internet' and ':' not in c.raddr.ip:
                    remotes[c.raddr.ip] = remotes.get(c.raddr.ip, 0) + 1
        except psutil.Error:
            return
        if not remotes:
            return
        target = max(remotes, key=remotes.get)
        r.ping['target_scope'] = 'internet'
        r.ping['sent'] += 1
        ms = self.rtt(target)
        if ms is None:
            r.ping['lost'] += 1
        else:
            r.stats['rtt_ms'].add(ms)

    # -- store ----------------------------------------------------------------------------------------------------
    def _append(self, summ):
        path = self.data_dir / 'sessions.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = history(self.data_dir)[-(KEEP - 1):] + [summ]
        tmp = path.with_suffix('.tmp')
        tmp.write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in rows), encoding='utf-8')
        tmp.replace(path)


def history(data_dir=None, game_id=None):
    try:
        lines = (Path(data_dir or DATA_DIR) / 'sessions.jsonl').read_text(encoding='utf-8').splitlines()
    except OSError:
        return []
    out = []
    for x in lines:
        try:
            row = json.loads(x)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get('kind') == 'nexo.gaming.session' and (game_id is None or row.get('game_id') == game_id):
            out.append(row)
    return out


IDLE_CORES = 0.05


def invalid_reason(row):
    """Why a recorded session must not be used for advice or comparisons, or None.

    'idle_process': the measured process never used the CPU (max < 0.05 cores over the whole session), so it was not
    the game. Measured on the 27/11 21:50 BeamNG.drive session: the recorder followed the launcher (BeamNG.drive.exe)
    instead of Bin64/BeamNG.drive.x64.exe. Derived from the stored data: the history file is never rewritten."""
    cores = (row.get('stats') or {}).get('game_cores') or {}
    if cores.get('n') and (cores.get('max') or 0) < IDLE_CORES:
        return 'idle_process'
    return None


def valid(rows):
    return [r for r in rows if not invalid_reason(r)]


def baseline(rows, n=10):
    """Median of each metric's average over a game's last `n` VALID sessions (the "usual" for that game), or {}."""
    rows = valid(rows)
    out = {}
    for m in METRICS:
        vals = sorted(r['stats'][m]['avg'] for r in rows[-n:] if (r.get('stats') or {}).get(m))
        if vals:
            out[m] = vals[len(vals) // 2]
    for m in FRAME_METRICS:                       # GAMING-02: only sessions that had real frame data
        vals = sorted(r['frames'][m] for r in rows[-n:] if (r.get('frames') or {}).get(m) is not None)
        if vals:
            out[m] = vals[len(vals) // 2]
    return out


def games(data_dir=None):
    """[{'game_id', 'game', 'sessions', 'minutes', 'last'}] of games with recorded sessions, most recent first."""
    agg = {}
    for r in history(data_dir):
        a = agg.setdefault(r['game_id'], {'game_id': r['game_id'], 'game': r['game'], 'sessions': 0, 'minutes': 0.0,
                                          'last': 0})
        a['sessions'] += 1
        a['minutes'] += r.get('minutes') or 0
        a['last'] = max(a['last'], r.get('ended') or 0)
    return sorted(agg.values(), key=lambda x: -x['last'])
