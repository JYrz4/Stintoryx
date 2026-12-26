"""This PC's device inventory and health (SECURITY-SHIELD-01 · Device Intelligence). Read-only, on demand.

ONE hidden PowerShell process at below-normal priority: every PRESENT device (class, name, Windows' own status and
problem code), its driver (version, date, provider, signed), physical disks (type, bus, health), graphics adapters
and monitors (resolution, refresh rate). Sim racing gear is recognised by its USB vendor ID. Nothing is written to
Windows; the inventory's fingerprint (class|name) is kept to say what was connected or removed since last time.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from stintoryx.system import security_center as sc

CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
OLD_DRIVER_DAYS = 3 * 365
SIMRACING_VID = {'0EB7': 'Fanatec', '046D': 'Logitech', '044F': 'Thrustmaster', '346E': 'Moza', '16D0': 'Simucube',
                 '2433': 'Asetek', '30B7': 'Heusinkveld', '3416': 'Cammus', '1DD2': 'Leo Bodnar', '1209': 'Open hardware'}
_WHEEL = re.compile(r'wheel|volante|pedal|racing|driving force|G(?:2[579]|9[2-3]\d)|PRO Racing|shifter', re.I)
PROBLEM = {1: 'mal configurado', 3: 'driver dañado', 10: 'no puede iniciarse', 12: 'sin recursos suficientes',
           14: 'requiere reiniciar', 18: 'reinstalar el driver', 19: 'registro dañado', 21: 'Windows lo está quitando',
           22: 'deshabilitado', 24: 'no presente o incompleto', 28: 'sin driver', 31: 'no funciona correctamente',
           32: 'servicio deshabilitado', 39: 'driver dañado o ausente', 43: 'Windows lo detuvo (fallo notificado)',
           45: 'desconectado', 47: 'listo para extraer', 48: 'driver bloqueado', 52: 'firma no verificada'}

PS_SCRIPT = r'''
$ErrorActionPreference = 'SilentlyContinue'
$drv = @{}
Get-CimInstance Win32_PnPSignedDriver | ForEach-Object { if ($_.DeviceID) { $drv[$_.DeviceID] = $_ } }
$devs = @(Get-PnpDevice -PresentOnly | ForEach-Object {
    $d = $drv[$_.InstanceId]
    [ordered]@{ name = "$($_.FriendlyName)"; cls = "$($_.Class)"; status = "$($_.Status)"; code = $_.ConfigManagerErrorCode
        id = "$($_.InstanceId)"; maker = "$($_.Manufacturer)"; ver = "$($d.DriverVersion)"; provider = "$($d.DriverProviderName)"
        date = if ($d.DriverDate) { $d.DriverDate.ToString('yyyy-MM-dd') } else { '' }; signed = $d.IsSigned }
})
$disks = @(Get-PhysicalDisk | ForEach-Object { [ordered]@{ name = "$($_.FriendlyName)"; media = "$($_.MediaType)"; bus = "$($_.BusType)"
    health = "$($_.HealthStatus)"; op = "$($_.OperationalStatus)"; gb = [math]::Round($_.Size / 1GB) } })
$gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object { [ordered]@{ name = "$($_.Name)"; ver = "$($_.DriverVersion)"
    date = if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') } else { '' }; hz = $_.CurrentRefreshRate
    res = "$($_.CurrentHorizontalResolution)x$($_.CurrentVerticalResolution)" } })
[ordered]@{ devices = $devs; disks = $disks; gpus = $gpus } | ConvertTo-Json -Depth 4 -Compress
'''


def collect(run=subprocess.run, timeout=90):
    from stintoryx.core.paths import system_tool
    tool = system_tool('WindowsPowerShell/v1.0/powershell.exe')
    if tool is None:
        return {'error': 'windows_only'}
    try:
        r = run([tool, '-NoProfile', '-NonInteractive', '-Command', PS_SCRIPT], capture_output=True,
                text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS,
                encoding='utf-8', errors='replace')
        return json.loads((r.stdout or '').strip() or '{}')
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {'error': type(exc).__name__}


def monitors():
    """[{'name', 'res', 'hz', 'primary', 'pos'}] from user32 (in process, no console)."""
    if sys.platform != 'win32':
        return []
    import ctypes
    from ctypes import wintypes

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('DeviceName', wintypes.WCHAR * 32), ('DeviceString', wintypes.WCHAR * 128),
                    ('StateFlags', wintypes.DWORD), ('DeviceID', wintypes.WCHAR * 128), ('DeviceKey', wintypes.WCHAR * 128)]

    class DEVMODEW(ctypes.Structure):
        _fields_ = [('dmDeviceName', wintypes.WCHAR * 32), ('dmSpecVersion', wintypes.WORD), ('dmDriverVersion', wintypes.WORD),
                    ('dmSize', wintypes.WORD), ('dmDriverExtra', wintypes.WORD), ('dmFields', wintypes.DWORD),
                    ('dmPositionX', wintypes.LONG), ('dmPositionY', wintypes.LONG), ('dmDisplayOrientation', wintypes.DWORD),
                    ('dmDisplayFixedOutput', wintypes.DWORD), ('dmColor', ctypes.c_short), ('dmDuplex', ctypes.c_short),
                    ('dmYResolution', ctypes.c_short), ('dmTTOption', ctypes.c_short), ('dmCollate', ctypes.c_short),
                    ('dmFormName', wintypes.WCHAR * 32), ('dmLogPixels', wintypes.WORD), ('dmBitsPerPel', wintypes.DWORD),
                    ('dmPelsWidth', wintypes.DWORD), ('dmPelsHeight', wintypes.DWORD), ('dmDisplayFlags', wintypes.DWORD),
                    ('dmDisplayFrequency', wintypes.DWORD)]
    user32 = ctypes.windll.user32
    out, i = [], 0
    while True:
        dd = DISPLAY_DEVICEW(cb=ctypes.sizeof(DISPLAY_DEVICEW))
        if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
            break
        i += 1
        if not dd.StateFlags & 0x1:                       # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
            continue
        dm = DEVMODEW(dmSize=ctypes.sizeof(DEVMODEW))
        if user32.EnumDisplaySettingsW(dd.DeviceName, -1, ctypes.byref(dm)):   # ENUM_CURRENT_SETTINGS
            mon = DISPLAY_DEVICEW(cb=ctypes.sizeof(DISPLAY_DEVICEW))
            label = mon.DeviceString if user32.EnumDisplayDevicesW(dd.DeviceName, 0, ctypes.byref(mon), 0) else dd.DeviceString
            out.append({'name': label, 'res': f'{dm.dmPelsWidth}x{dm.dmPelsHeight}', 'hz': dm.dmDisplayFrequency,
                        'primary': bool(dd.StateFlags & 0x4), 'pos': (dm.dmPositionX, dm.dmPositionY)})
    return out


def _vid(instance_id):
    m = re.search(r'VID_([0-9A-F]{4})', instance_id or '', re.I)
    return m.group(1).upper() if m else None


def analyse(raw, now=None):
    """{'classes': {cls: n}, 'problems', 'old_drivers', 'unsigned', 'simracing', 'disks', 'gpus', 'monitors',
    'n', 'fingerprint'} from one collection."""
    now = now or time.time()
    devs = raw.get('devices') or []
    classes, problems, old, unsigned, sim = {}, [], [], [], {}
    for d in devs:
        classes[d['cls'] or '—'] = classes.get(d['cls'] or '—', 0) + 1
        if d['status'] in ('Error', 'Degraded', 'Unknown') or (d.get('code') or 0) not in (0, None):
            problems.append(dict(d, why=PROBLEM.get(d.get('code'), f"código {d.get('code')}")))
        if d.get('date'):
            try:                                          # 1601/1968 placeholders mean "no date", not old
                day = datetime.strptime(d['date'], '%Y-%m-%d')
                age = (now - day.timestamp()) / 86400 if day.year >= 1990 else None
            except (ValueError, OverflowError, OSError):
                age = None
            inbox = 'microsoft' in (d.get('provider') or '').lower()   # Windows' own drivers carry a 2006 date
            if age and age > OLD_DRIVER_DAYS and not inbox                     and d['cls'] not in ('System', 'Volume', 'Computer', 'Processor', 'SoftwareDevice'):
                old.append(dict(d, years=round(age / 365, 1)))
        if d.get('signed') is False:
            unsigned.append(d)
        vendor = SIMRACING_VID.get(_vid(d.get('id')))
        # measured: Logitech's vendor id also covers its headsets, mice and keyboards -> only names of wheels/pedals
        if vendor == 'Logitech' and not _WHEEL.search(d.get('name') or ''):
            vendor = None
        if vendor and d['cls'] in ('HIDClass', 'USB', 'MEDIA', 'Ports') and d['name']:
            sim.setdefault(vendor, set()).add(d['name'])
    return {'n': len(devs), 'classes': dict(sorted(classes.items(), key=lambda x: -x[1])), 'problems': problems,
            'old_drivers': sorted(old, key=lambda x: -x['years'])[:30], 'unsigned': unsigned,
            'simracing': {k: sorted(v) for k, v in sim.items()}, 'disks': raw.get('disks') or [],
            'gpus': raw.get('gpus') or [], 'monitors': raw.get('monitors') or [],
            'fingerprint': sorted({f"{d['cls']}|{d['name']}" for d in devs if d['name']})}


def _path(data_dir=None):
    return Path(data_dir or sc.DATA_DIR) / 'devices.json'


def inventory(data_dir=None, collector=collect, displays=monitors, now=None):
    """Collect, analyse and compare with the previous inventory: 'added' / 'removed' since then. Keeps only the
    last fingerprint (class|name), never instance paths or serial numbers."""
    t0 = time.perf_counter()
    raw = collector()
    if raw.get('error'):
        return {'error': raw['error']}
    raw['monitors'] = displays()
    rep = analyse(raw, now)
    path = _path(data_dir)
    try:
        before = json.loads(path.read_text(encoding='utf-8')).get('fingerprint') or []
    except (OSError, ValueError):
        before = None
    rep['added'] = sorted(set(rep['fingerprint']) - set(before)) if before is not None else []
    rep['removed'] = sorted(set(before) - set(rep['fingerprint'])) if before is not None else []
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps({'at': time.time(), 'fingerprint': rep['fingerprint']}, ensure_ascii=False), encoding='utf-8')
    tmp.replace(path)
    rep['seconds'] = round(time.perf_counter() - t0, 2)
    return rep
