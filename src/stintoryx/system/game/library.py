"""Game library discovery for JARVIS #011-A.

Reads only ordinary launcher metadata / user config. It does not inspect game
memory or anti-cheat internals.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
import logging
import os
from pathlib import Path, PureWindowsPath
from typing import Dict, List, Optional

from .contracts import GameInfo, GameDetectionSource, GameSafetyProfile

logger = logging.getLogger(__name__)

_KNOWN_EXECUTABLES = {
    "RobloxPlayerBeta.exe": GameInfo(
        stable_id="roblox", display_name="Roblox", executable="RobloxPlayerBeta.exe",
        detection_source=GameDetectionSource.KNOWN_EXECUTABLE,
        launcher="roblox", safety_profile=GameSafetyProfile.UNKNOWN,
    ),
}


DEFAULT_CONFIG_PATH = USER_DIR / 'config' / "games.json"


# GAMING-01 (measured on the owner's PC): Steam apps that are not games, and helpers that are not the game's exe.
NON_GAME_APPIDS = {
    "228980": "Steamworks Common Redistributables", "431960": "Wallpaper Engine", "250820": "SteamVR",
    "1070560": "Steam Linux Runtime", "1391110": "Steam Linux Runtime - Soldier",
    "1628350": "Steam Linux Runtime - Sniper", "1493710": "Proton Experimental", "2180100": "Proton Hotfix",
}
_HELPER_EXE = ("launcher", "updater", "crash", "report", "bssndrpt", "handler", "eac", "anticheat", "battleye",
               "steam_api", "unins", "setup", "redist", "vcredist", "dxsetup", "installer", "helper", "service",
               "server", "uploader", "benchmark", "config", "settings", "editor")


def _norm_name(value: str) -> str:
    return "".join(ch for ch in value.lower() if ch.isalnum())


def main_executable(candidates, name: str, installdir: str) -> Optional[str]:
    """The game's own exe among the files at the install root: the one named like the game, else the largest
    non-helper (measured: the first *.exe of «Le Mans Ultimate» was its crash reporter BsSndRpt64.exe)."""
    keep = [c for c in candidates if not any(x in c.name.lower() for x in _HELPER_EXE)]
    targets = {_norm_name(name), _norm_name(installdir)}
    for c in keep:
        if _norm_name(c.stem) in targets:
            return c.name
    sized = []
    for c in keep:
        try:
            sized.append((c.stat().st_size, c.name))
        except OSError:
            continue
    return max(sized)[1] if sized else None


class GameLibrary:
    def __init__(self, *, config_path: Optional[Path] = None, discover: bool = True) -> None:
        self._games: Dict[str, GameInfo] = {}
        self._install_roots: List[GameInfo] = []
        self._config_path = config_path or DEFAULT_CONFIG_PATH
        if discover:
            self._discover()

    def _discover(self) -> None:
        self._games.clear()
        self._install_roots.clear()
        for info in _KNOWN_EXECUTABLES.values():
            self._add(info)
        self._discover_steam()
        self._discover_epic()
        self._discover_user_config()
        logger.info("GameLibrary: discovered %d executable mappings", len(self._games))

    def _add(self, info: GameInfo) -> None:
        if info.executable:
            self._games[PureWindowsPath(info.executable).name.lower()] = info
        if info.install_path:
            # Keep only one entry per stable id/root pair.
            key = (info.stable_id, os.path.normcase(os.path.normpath(info.install_path)))
            existing = {
                (g.stable_id, os.path.normcase(os.path.normpath(g.install_path or "")))
                for g in self._install_roots
            }
            if key not in existing:
                self._install_roots.append(info)

    def lookup(self, executable: str) -> Optional[GameInfo]:
        if not executable:
            return None
        return self._games.get(PureWindowsPath(executable).name.lower())

    def lookup_by_path(self, executable_path: str) -> Optional[GameInfo]:
        """Match a running executable path to a known install root.

        This is important for Steam games whose actual main executable is in a
        subdirectory and cannot be inferred reliably from appmanifest metadata.
        """
        if not executable_path:
            return None
        try:
            candidate = os.path.normcase(os.path.abspath(executable_path))
        except Exception:
            return None
        matches: list[tuple[int, GameInfo]] = []
        for info in self._install_roots:
            if not info.install_path:
                continue
            try:
                root = os.path.normcase(os.path.abspath(info.install_path))
                common = os.path.commonpath([candidate, root])
            except (ValueError, OSError):
                continue
            if common == root:
                matches.append((len(root), info))
        if not matches:
            return None
        matches.sort(key=lambda item: item[0], reverse=True)
        return matches[0][1]

    def list_all(self) -> List[GameInfo]:
        seen: dict[str, GameInfo] = {}
        for info in list(self._games.values()) + list(self._install_roots):
            seen[info.stable_id] = info
        return list(seen.values())

    def reload(self) -> None:
        self._discover()

    # ---------------- Steam ----------------
    def _discover_steam(self) -> None:
        steam_path = self._find_steam_path()
        if steam_path is None:
            return
        steamapps = Path(steam_path) / "steamapps"
        library_folders = self._parse_library_folders(steamapps / "libraryfolders.vdf")
        seen: set[str] = set()
        for lib_path in [steamapps, *library_folders]:
            key = os.path.normcase(os.path.normpath(str(lib_path)))
            if key in seen or not lib_path.exists():
                continue
            seen.add(key)
            for manifest in lib_path.glob("appmanifest_*.acf"):
                info = self._parse_steam_manifest(manifest)
                if info is not None:
                    self._add(info)

    def _find_steam_path(self) -> Optional[str]:
        # Prefer the registry on Windows so non-default Steam installs work.
        if os.name == "nt":
            try:
                import winreg
                for hive, key_name in (
                    (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
                ):
                    try:
                        with winreg.OpenKey(hive, key_name) as key:
                            for value_name in ("SteamPath", "InstallPath"):
                                try:
                                    value, _ = winreg.QueryValueEx(key, value_name)
                                    if value and os.path.isdir(value):
                                        return value
                                except OSError:
                                    pass
                    except OSError:
                        pass
            except Exception:
                pass
        for p in (
            r"C:\Program Files (x86)\Steam",
            r"C:\Program Files\Steam",
            os.path.expanduser("~/Library/Application Support/Steam"),
        ):
            if os.path.exists(p):
                return p
        return None

    def _parse_library_folders(self, vdf_path: Path) -> List[Path]:
        if not vdf_path.exists():
            return []
        try:
            text = vdf_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        paths: List[Path] = []
        for line in text.splitlines():
            line = line.strip()
            if '"path"' not in line:
                continue
            parts = line.split('"')
            if len(parts) >= 4:
                raw = parts[3].replace("\\\\", "\\")
                path = Path(raw) / "steamapps"
                if path.exists():
                    paths.append(path)
        return paths

    def _parse_steam_manifest(self, manifest_path: Path) -> Optional[GameInfo]:
        try:
            text = manifest_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        appid = manifest_path.stem.replace("appmanifest_", "")
        name = installdir = None
        for line in text.splitlines():
            parts = line.strip().split('"')
            if len(parts) < 4:
                continue
            key, value = parts[1], parts[3]
            if key == "name":
                name = value
            elif key == "installdir":
                installdir = value
        if not name or not installdir:
            return None
        if appid in NON_GAME_APPIDS:
            return None                        # GAMING-01: Steam tools and runtimes are not games (measured)

        # Real Steam layout is <library>/steamapps/common/<installdir>.
        full_install = manifest_path.parent / "common" / installdir
        executable = f"{installdir}.exe"
        if full_install.exists():
            try:
                candidates = list(full_install.glob("*.exe"))
            except OSError:
                candidates = []
            executable = main_executable(candidates, name, installdir) or executable
        return GameInfo(
            stable_id=f"steam:{appid}", display_name=name, executable=executable,
            install_path=str(full_install) if full_install.exists() else str(full_install),
            detection_source=GameDetectionSource.STEAM_LIBRARY,
            launcher="steam", safety_profile=GameSafetyProfile.UNKNOWN,
        )

    # ---------------- Epic ----------------
    def _discover_epic(self) -> None:
        manifests = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / \
            "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
        if not manifests.exists():
            return
        for item in manifests.glob("*.item"):
            info = self._parse_epic_manifest(item)
            if info is not None:
                self._add(info)

    def _parse_epic_manifest(self, item_path: Path) -> Optional[GameInfo]:
        try:
            data = json.loads(item_path.read_text(encoding="utf-8-sig", errors="replace"))
        except (OSError, json.JSONDecodeError):
            return None
        display_name = data.get("DisplayName")
        launch_exe = data.get("LaunchExecutable")
        install_location = data.get("InstallLocation")
        app_id = data.get("AppName", item_path.stem)
        if not display_name or not launch_exe:
            return None
        exe_name = PureWindowsPath(str(launch_exe)).name
        return GameInfo(
            stable_id=f"epic:{app_id}", display_name=str(display_name),
            executable=exe_name, install_path=install_location,
            detection_source=GameDetectionSource.EPIC_MANIFEST,
            launcher="epic", safety_profile=GameSafetyProfile.UNKNOWN,
        )

    # ---------------- User config ----------------
    def _discover_user_config(self) -> None:
        if not self._config_path.exists():
            return
        try:
            data = json.loads(self._config_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("games.json parse failed: %s", exc)
            return
        games = data.get("games", [])
        if not isinstance(games, list):
            return
        for entry in games:
            if not isinstance(entry, dict):
                continue
            exe = entry.get("executable")
            name = entry.get("display_name")
            if not exe or not name:
                continue
            try:
                safety = GameSafetyProfile(entry.get("safety_profile", "UNKNOWN"))
            except ValueError:
                safety = GameSafetyProfile.UNKNOWN
            self._add(GameInfo(
                stable_id=entry.get("stable_id", f"user:{str(exe).lower()}"),
                display_name=str(name), executable=PureWindowsPath(str(exe)).name,
                install_path=entry.get("install_path"),
                detection_source=GameDetectionSource.USER_CONFIGURED,
                launcher=entry.get("launcher", "standalone"),
                safety_profile=safety,
            ))
