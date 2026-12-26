"""Stintoryx shell: data location, self-relaunching workers, LMU-only PC monitor, texts and the main window."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_user_dir_is_outside_the_program_and_follows_the_override(tmp_path, monkeypatch):
    import importlib
    from stintoryx.core import paths
    monkeypatch.setenv('STINTORYX_HOME', str(tmp_path / 'home'))
    assert paths._user_dir() == tmp_path / 'home'
    monkeypatch.delenv('STINTORYX_HOME')
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'local'))
    assert paths._user_dir() == tmp_path / 'local' / 'Stintoryx'
    assert paths.APP_DIR == ROOT
    importlib.reload(paths)                       # back to the session's sandbox (conftest sets STINTORYX_HOME)


def test_worker_command_from_source_and_compiled(monkeypatch):
    from stintoryx.core import paths
    cmd = paths.worker_command('stintoryx.telemetry.race_duckdb')
    assert cmd[1:] == ['-B', str(ROOT / 'run_stintoryx.py'), '--worker', 'stintoryx.telemetry.race_duckdb'] and Path(cmd[0]).name.lower() == 'python.exe'
    monkeypatch.setattr(paths, 'frozen', lambda: True)
    assert paths.worker_command('stintoryx.telemetry.race_duckdb')[1:] == ['--worker', 'stintoryx.telemetry.race_duckdb']


def test_every_worker_module_the_ui_starts_is_allowed():
    import ast
    import importlib
    from stintoryx.cli import WORKER_MODULES
    started = set()
    source = ROOT / 'src'
    for path in (source / 'stintoryx').rglob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == 'MODULE' for t in node.targets) \
                    and isinstance(node.value, ast.Constant):
                started.add(node.value.value)
            if isinstance(node, ast.Call) and getattr(node.func, 'id', getattr(node.func, 'attr', '')) \
                    in ('worker_command', '_module_command') and node.args and isinstance(node.args[0], ast.Constant):
                started.add(node.args[0].value)
    assert started <= WORKER_MODULES, started - WORKER_MODULES
    for module in WORKER_MODULES:
        assert (source / (module.replace('.', '/') + '.py')).is_file(), module
        assert callable(getattr(importlib.import_module(module), 'main', None)), module


@pytest.mark.parametrize('worker', ['stintoryx.telemetry.race_duckdb', 'core.race_duckdb'])
def test_the_worker_dispatch_refuses_unknown_modules_and_runs_a_known_one(worker):
    env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
    bad = subprocess.run([sys.executable, str(ROOT / 'run_stintoryx.py'), '--worker', 'os'], capture_output=True,
                         text=True, timeout=60, env=env)
    assert bad.returncode == 2 and 'unknown worker' in bad.stderr
    ok = subprocess.run([sys.executable, str(ROOT / 'run_stintoryx.py'), '--worker', worker],
                        input=json.dumps({'path': str(ROOT / 'missing.duckdb')}) + '\n', capture_output=True,
                        text=True, timeout=60, env=env, cwd=ROOT)
    assert ok.stdout.strip(), ok.stderr                # the reader answered over stdout (an error reply is fine)


def test_pc_monitor_records_only_lmu():
    from stintoryx.system.pc_monitor import is_lmu
    assert is_lmu({'session': {'game': {'stable_id': 'steam:2399420'}}})
    assert not is_lmu({'session': {'game': {'stable_id': 'steam:284160'}}})
    assert not is_lmu(None) and not is_lmu({})


def test_pc_monitor_forwards_lmu_sessions_to_the_recorder(monkeypatch):
    from stintoryx.system import pc_monitor
    from stintoryx.core.settings_service import SettingsService
    lmu = {'session': {'session_id': 'x', 'pid': 0, 'game': {'stable_id': 'steam:2399420'}}}
    other = {'session': {'session_id': 'y', 'pid': 0, 'game': {'stable_id': 'steam:1'}}}
    calls = []
    from stintoryx.system.game.performance import SessionRecorder
    monkeypatch.setattr(SessionRecorder, 'on_started', lambda self, p: calls.append(p))   # bound at construction
    mon = pc_monitor.PcMonitor(SettingsService())
    mon.bus.publish('game.session_started', other)
    mon.bus.publish('game.session_started', lmu)
    assert calls == [lmu]


def test_shell_texts_are_complete_in_both_languages():
    from stintoryx.ui.stintoryx_texts import check
    assert check() == []


def test_brand_strings_no_longer_say_nexo():
    import re
    from stintoryx.i18n.locales import en_US, es_ES
    rx = re.compile(r'(?<![\w-])NEXO(?![\w-])')
    for catalogue in (es_ES, en_US):
        table = next(v for v in vars(catalogue).values() if isinstance(v, dict) and len(v) > 100)
        assert not [k for k, v in table.items() if isinstance(v, str) and rx.search(v)]


def test_main_window_starts_with_three_pages_and_closes_cleanly():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from stintoryx.core.settings_service import SettingsService
    from stintoryx.ui.stintoryx_window import MainWindow

    class FakeMonitor:
        started = stopped = 0

        def start(self):
            FakeMonitor.started += 1

        def stop(self):
            FakeMonitor.stopped += 1

    window = MainWindow(settings=SettingsService(), monitor_factory=lambda s: FakeMonitor())
    assert window._stack.count() == 3 and FakeMonitor.started == 1
    window._set_monitor(False)
    assert FakeMonitor.stopped == 1 and not window.pc.off.isHidden()
    window.close()
    app.processEvents()
