"""External-only game process detector for JARVIS #011-A."""
from __future__ import annotations

import logging
import sys
from typing import List, Optional, Tuple

from .contracts import GameInfo
from .library import GameLibrary

logger = logging.getLogger(__name__)

_NON_GAME_EXECUTABLES = {
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe",
    "vivaldi.exe", "iexplore.exe", "discord.exe", "slack.exe", "teams.exe",
    "zoom.exe", "telegram.exe", "signal.exe", "steam.exe",
    "epicgameslauncher.exe", "goggalaxy.exe", "battlenet.exe", "origin.exe",
    "uplay.exe", "ubisoftconnect.exe", "riotclientservices.exe", "explorer.exe",
    "cmd.exe", "powershell.exe", "conhost.exe", "taskmgr.exe", "searchhost.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "applicationframehost.exe", "code.exe", "devenv.exe", "pycharm64.exe",
    "idea64.exe", "python.exe", "pythonw.exe", "node.exe",
}

_NON_GAME_PATTERNS = (
    "launcher", "updater", "crash", "handler", "helper", "eac",
    "anticheat", "battleye", "steam_api", "steamclient", "steamweb",
    "cef", "renderer", "gc_crash_handler", "crashpad",
)


class GameDetector:
    def __init__(self, library: GameLibrary) -> None:
        self._library = library

    def scan(self) -> List[Tuple[GameInfo, int, float]]:
        try:
            import psutil
        except ImportError:
            logger.warning("psutil not available — game detection disabled")
            return []

        detected: List[Tuple[GameInfo, int, float]] = []
        windows = None                                 # filled lazily, only if a path match needs it
        for proc in psutil.process_iter(["pid", "name", "exe"]):
            try:
                info = proc.info
                pid = int(info.get("pid") or 0)
                name = str(info.get("name") or "")
                exe_path = str(info.get("exe") or "")
                if not name or pid <= 0:
                    continue
                low = name.lower()
                if low in _NON_GAME_EXECUTABLES or any(p in low for p in _NON_GAME_PATTERNS):
                    continue

                game = self._library.lookup(name)
                confidence = 0.95 if game is not None else 0.0
                if game is None and exe_path:
                    game = self._library.lookup_by_path(exe_path)
                    # GAMING-01 (measured): helpers inside a game's folder (Wallpaper Engine's webwallpaper64.exe,
                    # iRacingService64.exe) are not the game: a path match counts only with a visible window
                    if game is not None:
                        if windows is None:
                            windows = self.get_visible_window_pids()
                        if pid not in windows or any(x in low for x in ("service", "server", "wallpaper")):
                            game = None
                    confidence = 0.9 if game is not None else 0.0
                if game is not None:
                    detected.append((game, pid, confidence))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            except Exception:
                continue
        return detected

    @staticmethod
    def get_visible_window_pids() -> set[int]:
        """Return PIDs that currently own a visible top-level Windows window.

        This uses only normal external Windows metadata. It lets JARVIS tell the
        difference between a game window that is still open and a helper/game
        process that remains alive after the visible game window has closed.
        """
        if not sys.platform.startswith("win"):
            return set()
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            pids: set[int] = set()
            EnumWindowsProc = ctypes.WINFUNCTYPE(
                wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
            )

            @EnumWindowsProc
            def callback(hwnd, lparam):
                try:
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    if user32.GetWindow(hwnd, 4):  # GW_OWNER
                        return True
                    rect = wintypes.RECT()
                    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                        return True
                    if rect.right <= rect.left or rect.bottom <= rect.top:
                        return True
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value:
                        pids.add(int(pid.value))
                except Exception:
                    pass
                return True

            user32.EnumWindows(callback, 0)
            return pids
        except Exception:
            return set()

    @staticmethod
    def get_foreground_pid() -> Optional[int]:
        if not sys.platform.startswith("win"):
            return None
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetForegroundWindow()
            if not hwnd:
                return None
            pid = ctypes.c_ulong()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return pid.value or None
        except Exception:
            return None
