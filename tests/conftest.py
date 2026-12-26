"""QA isolation (RE-UX-UNIFY-01, AUDIT-FIX-01/02): no test may create, change or delete Stintoryx's real config/ or data/.

1. Prevention: every Path that project modules hold for config/ or data/ (module constants and default
   arguments, e.g. ``def read_trials(path=JOURNAL_PATH)``) is redirected to a session sandbox, before each test and
   as soon as a module is imported in the middle of one. data/tracks and data/vehicles are read-only assets and
   keep their real paths. Steam detection is off, so no test watches the real LMU folders.
2. Barrier: a write into the real config/ or data/ is refused by an audit hook (tests/isolation.py), whatever path
   a module computed, relative ones included; a refused write fails the test even if the code swallowed it.
3. Detection: config/ and data/ are inventoried (size, mtime) around each test; any difference fails
   that test and names the files. Nothing is restored or deleted: the owner decides.
"""
from __future__ import annotations

import importlib
import importlib.machinery
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# Stintoryx: the driver's data folder (stintoryx.core.paths.USER_DIR) is a throwaway folder for the whole test run.
os.environ['STINTORYX_HOME'] = tempfile.mkdtemp(prefix='stintoryx_test_home_')

# Pixel tests sample grabbed images in logical coordinates: with Windows display scaling (e.g. 150 %) the image
# is 1.5x larger and they fail without any code change. One device pixel per logical pixel, whatever the monitor.
os.environ.setdefault('QT_ENABLE_HIGHDPI_SCALING', '0')

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'src'
os.environ['PYTHONPATH'] = os.pathsep.join((str(SOURCE), str(ROOT)))
REAL = (ROOT / 'config', ROOT / 'data')
READ_ONLY = (ROOT / 'data' / 'tracks', ROOT / 'data' / 'vehicles')
_swept: set[str] = set()
_HOME: list[Path] = []
# Every module defining a config/ or data/ path (grep of the code base, RE-UX-UNIFY-01; tests/isolation.py has more).
_HOLDERS = ('stintoryx.core.settings_service', 'stintoryx.core.lmu_paths', 'stintoryx.sessions.race_catalog_index', 'stintoryx.setups.race_engineer',
            'stintoryx.engineering.race_engineer_coach', 'stintoryx.setups.race_setup_memory', 'stintoryx.strategy.race_strategy_plans',
            'stintoryx.tracks.race_track_reference_store', 'stintoryx.ui.appearance',
            # Only in the private development tree; the public source has no model provider.
            *(('stintoryx.ai.config_service',) if (SOURCE / 'stintoryx/ai/config_service.py').is_file() else ()))


def _inventory():
    out = {}
    for folder in REAL:
        for path in folder.rglob('*') if folder.is_dir() else ():
            try:
                if path.is_file():
                    stat = path.stat()
                    out[str(path)] = (stat.st_size, stat.st_mtime_ns)
            except OSError:
                continue
    return out


def _sandboxed(value, home):
    if not isinstance(value, Path) or not value.is_absolute():
        return value
    try:
        rel = value.resolve().relative_to(ROOT)
    except (ValueError, OSError):
        return value
    if not rel.parts or rel.parts[0] not in ('config', 'data'):
        return value
    if any(value.resolve().is_relative_to(r) for r in READ_ONLY):
        return value
    return home / rel


def _redirect_defaults(func, home):
    func = getattr(func, '__func__', func)
    defaults = getattr(func, '__defaults__', None)
    if defaults:
        func.__defaults__ = tuple(_sandboxed(v, home) for v in defaults)
    kw = getattr(func, '__kwdefaults__', None)
    if kw:
        func.__kwdefaults__ = {k: _sandboxed(v, home) for k, v in kw.items()}


def _project_file(file):
    """A production module from this source tree."""
    if not file:
        return False
    try:
        path = Path(file).resolve()
    except OSError:
        return False
    return path.is_relative_to(SOURCE / 'stintoryx')


def _sweep_module(name, module, home):
    if name in _swept or not _project_file(getattr(module, '__file__', None)):
        return
    _swept.add(name)
    for attr, value in list(vars(module).items()):
        if isinstance(value, Path):
            setattr(module, attr, _sandboxed(value, home))
        elif callable(value) and getattr(value, '__module__', None) == name:
            _redirect_defaults(value, home)
            for member in vars(value).values() if isinstance(value, type) else ():
                if callable(member) or isinstance(member, (staticmethod, classmethod)):
                    _redirect_defaults(member, home)
    if name == 'stintoryx.core.lmu_paths':
        _no_steam_in(module)


def _sweep(home):
    """Redirect config/ and data/ paths held by project modules imported so far."""
    for name, module in list(sys.modules.items()):
        _sweep_module(name, module, home)
    lmu = sys.modules.get('stintoryx.core.lmu_paths')
    if lmu is not None:
        _no_steam_in(lmu)


def _no_steam_in(lmu):
    if lmu.steam_install is not _no_steam:
        lmu.steam_install = _no_steam
        lmu.LmuFolders.__init__.__defaults__ = (None, _no_steam)


def _no_steam():
    return None


class _SweptLoader:
    """The module's own loader; once the module has run, its paths are redirected (before anyone can use them)."""

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def create_module(self, spec):
        return self._inner.create_module(spec)

    def exec_module(self, module):
        self._inner.exec_module(module)
        _swept.discard(module.__name__)          # a fresh module object (first import or a re-import)
        if _HOME:
            _sweep_module(module.__name__, module, _HOME[0])


class _SweepOnImport:
    """AUDIT-FIX-02: a project module imported in the middle of a test is redirected as it loads, not afterwards."""

    @staticmethod
    def find_spec(name, path=None, target=None):
        spec = importlib.machinery.PathFinder.find_spec(name, path, target)
        if spec is None or spec.loader is None or not _project_file(spec.origin):
            return None
        spec.loader = _SweptLoader(spec.loader)
        return spec


def install_sweep_on_import(home):
    """Redirect to `home` every project module imported from now on (one finder per process)."""
    _HOME[:] = [Path(home)]
    if not any(isinstance(f, _SweepOnImport) for f in sys.meta_path):
        sys.meta_path.insert(0, _SweepOnImport())


@pytest.fixture(scope='session')
def _qa_home():
    # Outside pytest's kept tmp dirs and removed at the end: the sandbox leaves nothing behind.
    with tempfile.TemporaryDirectory(prefix='stintoryx_qa_home_') as temp:
        home = Path(temp)
        for folder in ('config', 'data'):
            (home / folder).mkdir()
        # Repository templates (never personal data) are visible in the sandbox too.
        for template in (ROOT / 'config').glob('*.example.json'):
            shutil.copy2(template, home / 'config' / template.name)
        yield home


@pytest.fixture(autouse=True)
def _protect_real_data(_qa_home, request):
    from tests import isolation
    isolation._deny_real_writes(ROOT)
    install_sweep_on_import(_qa_home)
    # Modules that hold real config/data paths are imported first, so a test that imports them
    # for the first time already gets the sandboxed paths.
    for name in _HOLDERS:
        importlib.import_module(name)
    _sweep(_qa_home)
    before, blocked = _inventory(), len(isolation._BLOCKED)
    yield
    _sweep(_qa_home)          # modules the test imported: sandboxed for the following tests
    after = _inventory()
    changed = sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
    if changed:
        pytest.fail('real Stintoryx data changed during this test (not restored): ' + ', '.join(changed),
                    pytrace=False)
    refused = isolation._BLOCKED[blocked:]
    if refused:
        pytest.fail('a write into the real config/ or data/ was refused during this test: ' + ', '.join(refused),
                    pytrace=False)
