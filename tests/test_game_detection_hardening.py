"""Hardening regressions for #011-A Game Detection + GameSession."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from stintoryx.system.game.contracts import GameInfo, GameSafetyProfile, GameDetectionSource
from stintoryx.system.game.detector import GameDetector
from stintoryx.system.game.gaming_mode_controller import GamingModeController
from stintoryx.system.game.library import GameLibrary
from stintoryx.system.game.service import GameService, MIN_SCAN_INTERVAL_S, MAX_SCAN_INTERVAL_S
from stintoryx.system.game.session_manager import GameSessionManager
from stintoryx.core.event_bus import EventBus


class _State:
    def __init__(self, gaming=False, bus=None):
        self.gaming_mode = gaming
        self._bus = bus
    def update_gaming_mode(self, value):
        old = self.gaming_mode
        self.gaming_mode = bool(value)
        if self._bus is not None and old != self.gaming_mode:
            self._bus.publish("state.gaming_mode", (old, self.gaming_mode))
        return old != self.gaming_mode


class _Proc:
    def __init__(self, pid, name, exe=""):
        self.info = {"pid": pid, "name": name, "exe": exe}


def test_steam_manifest_uses_real_steamapps_common_layout(tmp_path: Path):
    steamapps = tmp_path / "steamapps"
    install = steamapps / "common" / "RealGame"
    install.mkdir(parents=True)
    (install / "RealGame.exe").touch()
    manifest = steamapps / "appmanifest_42.acf"
    manifest.write_text('"AppState"\n{\n"name" "Real Game"\n"installdir" "RealGame"\n}', encoding="utf-8")
    lib = GameLibrary(discover=False)
    info = lib._parse_steam_manifest(manifest)
    assert info is not None
    assert Path(info.install_path) == install
    assert info.executable == "RealGame.exe"


def test_steam_game_subfolder_process_matches_install_root(tmp_path: Path):
    install = tmp_path / "steamapps" / "common" / "NestedGame"
    exe = install / "bin" / "Nested-Win64-Shipping.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    info = GameInfo(
        stable_id="steam:77", display_name="Nested Game", executable="NestedGame.exe",
        install_path=str(install), detection_source=GameDetectionSource.STEAM_LIBRARY,
        launcher="steam",
    )
    lib = GameLibrary(discover=False); lib._add(info)
    detector = GameDetector(lib)
    with patch("psutil.process_iter", return_value=iter([_Proc(77, exe.name, str(exe))])), \
            patch.object(GameDetector, "get_visible_window_pids", staticmethod(lambda: {77})):
        found = detector.scan()
    assert len(found) == 1
    assert found[0][0].stable_id == "steam:77"
    # GAMING-01: a windowless helper in the same folder (a service, a wallpaper renderer) is not the game
    helper = install / "bin" / "NestedService64.exe"
    helper.touch()
    with patch("psutil.process_iter", return_value=iter([_Proc(78, helper.name, str(helper)),
                                                         _Proc(79, exe.name, str(exe))])), \
            patch.object(GameDetector, "get_visible_window_pids", staticmethod(lambda: {78})):
        assert detector.scan() == []


def test_the_main_executable_is_the_game_not_its_crash_reporter(tmp_path: Path):
    from stintoryx.system.game.library import main_executable
    root = tmp_path / "Le Mans Ultimate"
    root.mkdir()
    for name, size in (("BsSndRpt64.exe", 10), ("Le Mans Ultimate.exe", 5), ("UnityCrashHandler64.exe", 50)):
        (root / name).write_bytes(b"x" * size)
    assert main_executable(list(root.glob("*.exe")), "Le Mans Ultimate", "Le Mans Ultimate") == "Le Mans Ultimate.exe"
    (root / "Le Mans Ultimate.exe").unlink()
    (root / "Game.exe").write_bytes(b"x" * 99)
    assert main_executable(list(root.glob("*.exe")), "Other", "Other") == "Game.exe"   # largest non-helper


def test_epic_relative_launch_executable_is_normalized_to_basename(tmp_path: Path):
    item = tmp_path / "game.item"
    item.write_text(json.dumps({
        "DisplayName": "Epic Game",
        "LaunchExecutable": r"Game\Binaries\Win64\Game-Win64-Shipping.exe",
        "InstallLocation": r"D:\Epic\Game",
        "AppName": "epic-game",
    }), encoding="utf-8")
    lib = GameLibrary(discover=False)
    info = lib._parse_epic_manifest(item)
    assert info is not None
    assert info.executable == "Game-Win64-Shipping.exe"


def test_duplicate_same_game_same_scan_prefers_foreground_pid():
    mgr = GameSessionManager()
    info = GameInfo(stable_id="g", display_name="G", executable="g.exe")
    events = mgr.scan_and_update([(info, 10, .9), (info, 20, .9)], foreground_pid=20)
    assert sum(e["event"] == "session_started" for e in events) == 1
    session = mgr.get_current_session()
    assert session is not None and session.pid == 20 and session.foreground


def test_duplicate_same_game_does_not_oscillate_existing_pid():
    mgr = GameSessionManager()
    info = GameInfo(stable_id="g", display_name="G", executable="g.exe")
    mgr.scan_and_update([(info, 10, .9)], foreground_pid=10)
    events = mgr.scan_and_update([(info, 10, .9), (info, 20, .9)])
    assert not any(e["event"] == "session_updated" for e in events)
    assert mgr.get_current_session().pid == 10


def test_gaming_mode_stays_on_until_last_game_ends():
    state = _State(False)
    ctrl = GamingModeController(state)
    ctrl.on_session_started("a", True)
    ctrl.on_session_started("b", True)
    assert state.gaming_mode is True and ctrl.is_session_owned
    ctrl.on_session_ended("a")
    assert state.gaming_mode is True and ctrl.is_session_owned
    ctrl.on_session_ended("b")
    assert state.gaming_mode is False and not ctrl.is_session_owned


def test_external_gaming_mode_change_yields_ownership():
    state = _State(False)
    ctrl = GamingModeController(state)
    ctrl.on_session_started("a", True)
    assert ctrl.is_session_owned
    state.gaming_mode = False
    ctrl.on_state_changed((True, False))
    assert not ctrl.is_session_owned
    ctrl.on_session_ended("a")
    assert state.gaming_mode is False


def test_game_service_clamps_scan_interval(tmp_path: Path):
    bus = EventBus(); state = _State(False, bus)
    lib = GameLibrary(discover=False)
    low = GameService(bus, state, library=lib, scan_interval_s=0, enabled=False,
                      config_path=tmp_path / "games.json")
    high = GameService(bus, state, library=lib, scan_interval_s=999, enabled=False,
                       config_path=tmp_path / "games2.json")
    assert low.scan_interval_s == MIN_SCAN_INTERVAL_S
    assert high.scan_interval_s == MAX_SCAN_INTERVAL_S
    low.close(); high.close()


def test_game_service_persists_settings_without_overwriting_games(tmp_path: Path):
    cfg = tmp_path / "games.json"
    cfg.write_text(json.dumps({"enabled": True, "auto_gaming_mode": True, "games": [{"stable_id": "x"}]}), encoding="utf-8")
    bus = EventBus(); state = _State(False, bus)
    svc = GameService(bus, state, library=GameLibrary(discover=False), enabled=False,
                      config_path=cfg)
    svc.configure(auto_gaming_mode=False, persist=True)
    raw = cfg.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    data = json.loads(raw.decode("utf-8"))
    assert data["auto_gaming_mode"] is False
    assert data["games"] == [{"stable_id": "x"}]
    svc.close()


def test_unknown_safety_remains_conservative():
    info = GameInfo(stable_id="x", display_name="X", executable="x.exe")
    assert info.safety_profile is GameSafetyProfile.UNKNOWN
