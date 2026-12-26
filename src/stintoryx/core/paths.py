"""Read-only application resources, writable user data and worker launch paths."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = 'Stintoryx'


def frozen() -> bool:
    """True in the standalone build (Nuitka sets __compiled__)."""
    return '__compiled__' in globals() or bool(getattr(sys, 'frozen', False))


APP_DIR = Path(sys.executable).resolve().parent if frozen() else Path(__file__).resolve().parents[3]
UI_ASSETS = APP_DIR / 'assets' / 'ui'


def _user_dir() -> Path:
    override = os.environ.get('STINTORYX_HOME')
    if override:
        return Path(override)
    base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    return Path(base) / APP_NAME


USER_DIR = _user_dir()


def system_tool(name: str) -> str | None:
    """The full path of a Windows tool in System32, asked to Windows itself: never PATH or the working folder."""
    if sys.platform != 'win32':
        return None
    import ctypes
    folder = ctypes.create_unicode_buffer(260)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(folder, len(folder)):
        return None
    path = Path(folder.value) / name
    return str(path) if path.is_file() else None


def worker_command(module: str) -> list[str]:
    """Use the same restricted worker dispatch in source and standalone builds."""
    exe = Path(sys.executable)
    args = ['--worker', module]
    if frozen():
        return [str(exe), *args]
    # A pythonw.exe launcher has no stdout pipe on Windows; use the console sibling.
    if exe.name.lower() == 'pythonw.exe' and exe.with_name('python.exe').is_file():
        exe = exe.with_name('python.exe')
    return [str(exe), '-B', str(APP_DIR / 'run_stintoryx.py'), *args]
