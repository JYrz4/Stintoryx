"""AUDIT-FIX-01/02: Stintoryx's real config/ and data/ stay out of reach of tests and of the processes they start.

* `_deny_real_writes(root)`: a Python audit hook (it cannot be removed) that refuses and records every write into
  root's config/ or data/, whatever path a module computed: open for writing, rename or replace, remove, mkdir,
  truncate and SQLite connections. conftest installs it in pytest's own process; `_isolate` in any other process.
* `_isolate(home)`: for a process without conftest (a test subprocess, a smoke script). Every module that holds a
  config/ or data/ path is redirected to `home`, modules imported later are redirected as they load, Steam
  detection is off, and it stops before anything runs while a real writable path is left.
* `sandbox_process()`: `_isolate` on a temporary home removed when the process ends.
"""
import os
import sys
from pathlib import Path

_BLOCKED = []
_GUARDED = set()
# Modules known to hold config/ or data/ paths: imported first so they are redirected before anything runs.
_PATH_HOLDERS = ('stintoryx.system.security_center', 'stintoryx.system.game.performance', 'stintoryx.system.game.profiles', 'stintoryx.engineering.engineer_v3', 'stintoryx.live.race_log', 'stintoryx.engineering.race_ai_engineer',
                 'stintoryx.sessions.race_catalog_index', 'stintoryx.setups.race_engineer', 'stintoryx.engineering.race_engineer_coach',
                 'stintoryx.engineering.race_engineer_session', 'stintoryx.telemetry.race_reference_laps', 'stintoryx.setups.race_setup_memory',
                 'stintoryx.strategy.race_strategy_plans', 'stintoryx.tracks.race_track_physical', 'stintoryx.tracks.race_track_reference_store',
                 'stintoryx.tracks.race_vehicle_assets', 'stintoryx.core.settings_service', 'stintoryx.core.lmu_paths', 'stintoryx.system.game.library', 'stintoryx.ui.appearance',
                 'stintoryx.ui.widgets.race_engineer', 'stintoryx.ui.widgets.race_catalog_watcher', 'stintoryx.ui.widgets.race_history_panel',
                 'stintoryx.ui.widgets.race_session_panel', 'stintoryx.ui.widgets.settings_view')


def _deny_real_writes(root):
    """Last barrier: writing into root's config/ or data/ is refused and recorded (once per process and root)."""
    import os
    protected = tuple(os.path.normcase(os.path.join(os.path.abspath(root), f)) for f in ('config', 'data'))
    if protected in _GUARDED:
        return
    _GUARDED.add(protected)
    writing = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC

    def real(path):
        if not isinstance(path, (str, bytes, os.PathLike)):
            return False
        full = os.path.normcase(os.path.abspath(os.fsdecode(path)))
        return any(full == p or full.startswith(p + os.sep) for p in protected)

    def hook(event, args):
        if event == 'open':
            targets = args[:1] if isinstance(args[2], int) and args[2] & writing else ()
        elif event in ('os.rename', 'os.link', 'os.symlink'):
            targets = args[:2]
        elif event in ('os.remove', 'os.rmdir', 'os.mkdir', 'os.truncate', 'sqlite3.connect'):
            targets = args[:1]
        else:
            return
        for path in targets:
            if real(path):
                _BLOCKED.append(str(path))
                raise PermissionError(f'REAL_DATA_WRITE_BLOCKED: {path}')
    sys.addaudithook(hook)


def _check_guard(base):
    """Exercised on a FAKE project folder: proving the barrier never touches the real config/ or data/."""
    import os
    import sqlite3
    fake = base / 'fake'
    (fake / 'config').mkdir(parents=True)
    (fake / 'data').mkdir()
    kept, outside = fake / 'data' / 'index.json', base / 'outside.json'
    kept.write_text('{"files": 1}')
    outside.write_text('{}')
    _deny_real_writes(fake)
    for attempt in (lambda: open(kept, 'w'), lambda: open(fake / 'config' / 'new.json', 'x'),
                    lambda: os.replace(outside, kept), lambda: os.remove(kept),
                    lambda: sqlite3.connect(fake / 'data' / 'new.db')):
        try:
            attempt()
        except PermissionError:
            continue
        raise SystemExit('GUARD_FAILED')
    assert kept.read_text() == '{"files": 1}' and outside.exists() and len(_BLOCKED) == 5
    assert not (fake / 'config' / 'new.json').exists() and not (fake / 'data' / 'new.db').exists()
    (base / 'allowed.json').write_text('{}')                               # anything else stays writable
    print('GUARD_OK', flush=True)


def _real_write_paths():
    """Every Path held by a project module (constant or default argument) that points into the real config/ or
    data/ outside the read-only assets: what the process could write to."""
    from tests import conftest
    found = set()

    def check(value, where):
        if isinstance(value, Path) and conftest._sandboxed(value, Path('X:/sandbox')) != value:
            found.add(f'{where} -> {value}')

    for name, module in list(sys.modules.items()):
        if not conftest._project_file(getattr(module, '__file__', None)):
            continue
        for attr, value in list(vars(module).items()):
            check(value, f'{name}.{attr}')
            members = [value] + (list(vars(value).values()) if isinstance(value, type) else [])
            for member in members:
                func = getattr(member, '__func__', member)
                for default in (getattr(func, '__defaults__', None) or ()):
                    check(default, f'{name}.{attr}()')
                for default in (getattr(func, '__kwdefaults__', None) or {}).values():
                    check(default, f'{name}.{attr}()')
    return sorted(found)


def _isolate(home):
    """Redirect every config/ and data/ path to `home` (now and as modules load), Steam detection off; refuse to
    continue if a real writable path is left. The write barrier is installed first."""
    import importlib
    from tests import conftest
    _deny_real_writes(conftest.ROOT)
    home = Path(home)
    for folder in ('config', 'data'):
        (home / folder).mkdir(parents=True, exist_ok=True)
    conftest.install_sweep_on_import(home)
    for name in _PATH_HOLDERS + conftest._HOLDERS:
        importlib.import_module(name)
    conftest._sweep(home)
    left = _real_write_paths()
    if left:
        raise SystemExit('REAL_DATA_PATHS_NOT_ISOLATED: ' + '; '.join(left))
    return home


def sandbox_process(prefix='stintoryx_sandbox_'):
    """`_isolate` on a temporary home that is removed when this process ends."""
    import atexit
    import shutil
    import tempfile
    home = Path(tempfile.mkdtemp(prefix=prefix))
    atexit.register(shutil.rmtree, home, True)
    return _isolate(home)
