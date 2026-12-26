from __future__ import annotations

from stintoryx.system.game.contracts import GameInfo
from stintoryx.system.game.gaming_mode_controller import GamingModeController
from stintoryx.system.game.session_manager import GameSessionManager


class _State:
    def __init__(self, gaming=False):
        self.gaming_mode = gaming
    def update_gaming_mode(self, value):
        old = self.gaming_mode
        self.gaming_mode = bool(value)
        return old != self.gaming_mode


def _game(stable_id, name, exe):
    return GameInfo(stable_id=stable_id, display_name=name, executable=exe)


def test_background_game_is_not_current_on_startup():
    mgr = GameSessionManager()
    bg = _game("iracing", "iRacing", "iRacing.exe")
    mgr.scan_and_update([(bg, 100, .9)], foreground_pid=999)
    assert mgr.get_current_session() is None
    assert len(mgr.get_active_sessions()) == 1


def test_foreground_game_wins_over_older_background_game():
    mgr = GameSessionManager()
    bg = _game("iracing", "iRacing", "iRacing.exe")
    roblox = _game("roblox", "Roblox", "RobloxPlayerBeta.exe")
    mgr.scan_and_update([(bg, 100, .9)], foreground_pid=999)
    mgr.scan_and_update([(bg, 100, .9), (roblox, 200, .95)], foreground_pid=200)
    current = mgr.get_current_session()
    assert current is not None and current.game.display_name == "Roblox"


def test_alt_tab_keeps_last_played_game_selected():
    mgr = GameSessionManager()
    roblox = _game("roblox", "Roblox", "RobloxPlayerBeta.exe")
    mgr.scan_and_update([(roblox, 200, .95)], foreground_pid=200)
    mgr.scan_and_update([(roblox, 200, .95)], foreground_pid=999)
    current = mgr.get_current_session()
    assert current is not None and current.game.display_name == "Roblox"
    assert current.foreground is False


def test_switching_to_second_foreground_game_updates_current():
    mgr = GameSessionManager()
    g1 = _game("g1", "Game One", "g1.exe")
    g2 = _game("g2", "Game Two", "g2.exe")
    mgr.scan_and_update([(g1, 100, .9), (g2, 200, .9)], foreground_pid=100)
    assert mgr.get_current_session().game.display_name == "Game One"
    mgr.scan_and_update([(g1, 100, .9), (g2, 200, .9)], foreground_pid=200)
    assert mgr.get_current_session().game.display_name == "Game Two"


def test_gaming_mode_not_enabled_for_background_only_session():
    state = _State(False)
    ctrl = GamingModeController(state)
    ctrl.sync_current_session(None, True)
    assert state.gaming_mode is False
    assert not ctrl.is_session_owned


def test_gaming_mode_follows_current_game_and_restores_when_none():
    state = _State(False)
    ctrl = GamingModeController(state)
    ctrl.sync_current_session("roblox-session", True)
    assert state.gaming_mode is True and ctrl.is_session_owned
    ctrl.sync_current_session(None, True)
    assert state.gaming_mode is False and not ctrl.is_session_owned


def test_switching_current_game_does_not_drop_gaming_mode():
    state = _State(False)
    ctrl = GamingModeController(state)
    ctrl.sync_current_session("game-a", True)
    assert state.gaming_mode is True
    ctrl.sync_current_session("game-b", True)
    assert state.gaming_mode is True and ctrl.is_session_owned



def test_alt_tab_keeps_game_only_while_game_window_is_visible():
    mgr = GameSessionManager()
    roblox = _game("roblox", "Roblox", "RobloxPlayerBeta.exe")
    mgr.scan_and_update(
        [(roblox, 200, .95)], foreground_pid=200, visible_pids={200}
    )
    assert mgr.get_current_session() is not None

    mgr.scan_and_update(
        [(roblox, 200, .95)], foreground_pid=999, visible_pids={200, 999}
    )
    assert mgr.get_current_session() is not None

    mgr.scan_and_update(
        [(roblox, 200, .95)], foreground_pid=999, visible_pids={999}
    )
    assert mgr.get_current_session() is None


def test_closed_game_window_does_not_remain_current_if_process_lingers():
    mgr = GameSessionManager()
    game = _game("g", "Game", "game.exe")
    mgr.scan_and_update(
        [(game, 123, .9)], foreground_pid=123, visible_pids={123}
    )
    assert mgr.get_current_session().game.display_name == "Game"

    mgr.scan_and_update(
        [(game, 123, .9)], foreground_pid=456, visible_pids={456}
    )
    assert mgr.get_current_session() is None
