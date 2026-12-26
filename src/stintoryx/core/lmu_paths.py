"""FILES-01: where Le Mans Ultimate keeps recordings and setups, found once and remembered.

Read-only: it lists folders and never writes inside the LMU installation.
- Install: a manually chosen folder (setting ``lmu_install_path``) wins while it still looks
  like LMU; otherwise Steam (registry + libraryfolders.vdf, any drive) via stintoryx.system.game.library.
- Folders: ``UserData/Telemetry`` (*.duckdb) and ``UserData/player/Settings`` (*.svm per track).
- ``start_dir(kind)`` gives file dialogs the last folder used for that kind, else the detected one.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

LMU_STEAM_ID = "steam:2399420"
KINDS = {"telemetry": ("UserData", "Telemetry"), "setups": ("UserData", "player", "Settings"),
         "results": ("UserData", "Log", "Results")}   # STINT-01: LMU session results (*.xml)
INSTALL_KEY, LAST_KEY = "lmu_install_path", "lmu_last_folders"


def looks_like_lmu(folder) -> bool:
    return bool(folder) and (Path(folder) / "UserData").is_dir()


def install_root(folder) -> Optional[Path]:
    """The LMU root for a chosen folder or any folder inside it (e.g. Telemetry)."""
    path = Path(folder)
    for candidate in (path, *path.parents):
        if looks_like_lmu(candidate):
            return candidate
    return None


def steam_install() -> Optional[Path]:
    try:
        from stintoryx.system.game.library import GameLibrary
        info = next((g for g in GameLibrary().list_all() if g.stable_id == LMU_STEAM_ID), None)
    except Exception as exc:  # detection is a convenience: never break the UI over it
        logger.warning("LMU Steam detection failed (%s)", type(exc).__name__)
        return None
    return Path(info.install_path) if info and info.install_path and looks_like_lmu(info.install_path) else None


@dataclass(frozen=True)
class LmuInstall:
    root: Optional[Path]
    source: str                 # manual | steam | none
    manual_missing: bool = False  # a saved manual folder no longer looks like LMU

    def folder(self, kind) -> Optional[Path]:
        path = self.root.joinpath(*KINDS[kind]) if self.root else None
        return path if path and path.is_dir() else None

    def count(self, kind) -> int:
        folder = self.folder(kind)
        pattern = "*.duckdb" if kind == "telemetry" else "*/*.svm"
        try:
            return sum(1 for _ in folder.glob(pattern)) if folder else 0
        except OSError:
            return 0


class LmuFolders:
    """Detection plus persisted choices; ``settings`` is a SettingsService or None (no memory)."""

    def __init__(self, settings=None, detect_steam: Callable[[], Optional[Path]] = steam_install):
        self._settings, self._detect_steam = settings, detect_steam
        self._install: Optional[LmuInstall] = None

    def install(self, refresh=False) -> LmuInstall:
        if self._install is None or refresh:
            manual = self._get(INSTALL_KEY, "")
            if manual and looks_like_lmu(manual):
                self._install = LmuInstall(Path(manual), "manual")
            else:
                steam = self._detect_steam()
                self._install = LmuInstall(steam, "steam" if steam else "none", manual_missing=bool(manual))
        return self._install

    def choose_install(self, folder) -> bool:
        """Manual alternative to Steam; False if the folder is not (inside) an LMU install."""
        root = install_root(folder) if folder else None
        if root is None:
            return False
        self._set(INSTALL_KEY, str(root))
        self.install(refresh=True)
        return True

    def start_dir(self, kind) -> str:
        last = self._get(LAST_KEY, {}).get(kind)
        if last and Path(last).is_dir():
            return last
        folder = self.install().folder(kind)
        return str(folder) if folder else ""

    def remember(self, kind, path) -> None:
        if not path:
            return
        path = Path(path)
        folder = path if path.is_dir() else path.parent
        last = dict(self._get(LAST_KEY, {}))
        if last.get(kind) != str(folder):
            last[kind] = str(folder)
            self._set(LAST_KEY, last)

    def _get(self, key, default):
        value = self._settings.get(key, default) if self._settings is not None else default
        return value if isinstance(value, type(default)) else default

    def _set(self, key, value):
        if self._settings is None:
            return
        try:
            self._settings.set(key, value)
        except Exception as exc:  # remembering is a convenience; a protected settings file stays untouched
            logger.warning("LMU folder not remembered (%s)", type(exc).__name__)


def dialog_dir(lmu: Optional[LmuFolders], kind) -> str:
    """Start folder for a file dialog; '' (the OS default) when the widget has no LmuFolders."""
    return lmu.start_dir(kind) if lmu is not None else ""


def remember(lmu: Optional[LmuFolders], kind, path) -> None:
    if lmu is not None:
        lmu.remember(kind, path)
