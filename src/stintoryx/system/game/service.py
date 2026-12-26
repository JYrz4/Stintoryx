"""GameService: lightweight external-only game detection lifecycle."""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

from stintoryx.core.json_store import update_json

from .contracts import GameSession
from .library import GameLibrary
from .detector import GameDetector
from .session_manager import GameSessionManager
from .gaming_mode_controller import GamingModeController

logger = logging.getLogger(__name__)

DEFAULT_SCAN_INTERVAL_S = 10.0
GAMING_SCAN_INTERVAL_S = 5.0
MIN_SCAN_INTERVAL_S = 2.0
MAX_SCAN_INTERVAL_S = 60.0


class GameService:
    def __init__(
        self,
        event_bus,
        app_state,
        *,
        library: Optional[GameLibrary] = None,
        detector: Optional[GameDetector] = None,
        session_manager: Optional[GameSessionManager] = None,
        gaming_mode_controller: Optional[GamingModeController] = None,
        scan_interval_s: float = DEFAULT_SCAN_INTERVAL_S,
        auto_gaming_mode: bool = True,
        enabled: bool = True,
        config_path: Optional[str | Path] = None,
    ) -> None:
        self._bus = event_bus
        self._state = app_state
        self._config_path = Path(config_path) if config_path else None
        self._library = library or GameLibrary(config_path=self._config_path)
        self._detector = detector or GameDetector(self._library)
        self._session_mgr = session_manager or GameSessionManager()
        self._gaming_mode_ctrl = gaming_mode_controller or GamingModeController(app_state)
        self._scan_interval = self._clamp_interval(scan_interval_s)
        self._auto_gaming_mode = bool(auto_gaming_mode)
        self._enabled = bool(enabled)
        self._thread: Optional[threading.Thread] = None
        self._wake = threading.Event()
        self._closed = False
        self._requested = False
        self._cancel = threading.Event()
        # AppState publishes synchronously while holding its RLock. Reuse that
        # lock for atomic session/ownership commits: a separate service lock
        # would invert AppState -> callback and service -> update_gaming_mode.
        # Lightweight injected states without a lock retain a private RLock.
        self._lock = getattr(app_state, "_lock", None) or threading.RLock()
        self._bus.subscribe("state.gaming_mode", self._on_gaming_mode_changed)

    @staticmethod
    def _clamp_interval(value: float) -> float:
        try:
            value = float(value)
        except (TypeError, ValueError):
            value = DEFAULT_SCAN_INTERVAL_S
        return max(MIN_SCAN_INTERVAL_S, min(MAX_SCAN_INTERVAL_S, value))

    def start(self) -> None:
        with self._lock:
            if self._closed or not self._enabled:
                return
            self._requested = True
            self._start_locked()

    def _start_locked(self) -> None:
        if self._thread is not None or not self._requested or self._closed:
            return
        cancel = self._cancel = threading.Event()
        self._wake.clear()
        thread = threading.Thread(target=self._run, args=(cancel,), name="GameDetection", daemon=True)
        self._thread = thread
        thread.start()
        # Only this waiter releases the reference, after actual thread exit.
        threading.Thread(target=self._retire, args=(thread,),
                         name="GameDetection-exit", daemon=True).start()
        logger.info("GameService started (interval=%ss)", self._scan_interval)

    def _retire(self, thread) -> None:
        thread.join()
        with self._lock:
            if self._thread is thread:
                self._thread = None
                logger.info("GameService worker stopped")
                self._start_locked()

    def stop(self) -> None:
        with self._lock:
            self._requested = False
            self._cancel.set()
            self._wake.set()
            ended = self._session_mgr.shutdown()
            self._gaming_mode_ctrl.reset()
            for session in ended:
                self._bus.publish("game.session_ended", {"session": session.to_dict()})
            if ended:
                self._bus.publish("game.current_changed", {"session": None})

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self.stop()
            self._bus.unsubscribe("state.gaming_mode", self._on_gaming_mode_changed)

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def auto_gaming_mode(self) -> bool:
        return self._auto_gaming_mode

    @property
    def scan_interval_s(self) -> float:
        return self._scan_interval

    def configure(
        self,
        *,
        enabled: Optional[bool] = None,
        auto_gaming_mode: Optional[bool] = None,
        persist: bool = True,
    ) -> None:
        with self._lock:
            if self._closed:
                return
            if auto_gaming_mode is not None:
                self._auto_gaming_mode = bool(auto_gaming_mode)
            if enabled is not None:
                new_enabled = bool(enabled)
                changed = new_enabled != self._enabled
                self._enabled = new_enabled
                if changed:
                    if new_enabled:
                        self.start()
                    else:
                        self.stop()
            if persist:
                self._persist_config()
            self._bus.publish("game.settings_changed", {
                "enabled": self._enabled,
                "auto_gaming_mode": self._auto_gaming_mode,
            })

    def _persist_config(self) -> None:
        if self._config_path is None:
            return
        try:
            update_json(self._config_path, lambda data: data.update(
                enabled=self._enabled, auto_gaming_mode=self._auto_gaming_mode,
            ))
        except Exception as exc:
            logger.warning("Could not persist game settings: %s", exc)

    def get_current_session(self) -> Optional[GameSession]:
        return self._session_mgr.get_current_session()

    def get_active_sessions(self) -> list[GameSession]:
        return self._session_mgr.get_active_sessions()

    def _on_gaming_mode_changed(self, payload) -> None:
        with self._lock:
            if self._closed:
                return
            self._gaming_mode_ctrl.on_state_changed(payload)
            self._session_mgr.set_all_session_gaming_mode_owned(
                self._gaming_mode_ctrl.is_session_owned
            )

    def _run(self, cancel) -> None:
        while not cancel.is_set():
            try:
                self._scan_once(cancel)
            except Exception:
                logger.exception("GameService scan failed")
            if cancel.is_set():
                break
            interval = GAMING_SCAN_INTERVAL_S if self._state.gaming_mode else self._scan_interval
            self._wake.wait(timeout=interval)
            self._wake.clear()

    def _scan_once(self, cancel=None) -> None:
        detected = self._detector.scan()
        if cancel is not None and cancel.is_set():
            return
        foreground_pid = GameDetector.get_foreground_pid()
        visible_pids = GameDetector.get_visible_window_pids()
        with self._lock:
            if self._closed or (cancel is not None and cancel.is_set()):
                return
            events = self._session_mgr.scan_and_update(
                detected, foreground_pid, visible_pids
            )

            # Automatic Gaming Mode follows the *current played game*, not every
            # game-like process that happens to be running in the background.
            current = self._session_mgr.get_current_session()
            self._gaming_mode_ctrl.sync_current_session(
                current.session_id if current else None,
                self._auto_gaming_mode,
            )
            if self._closed or (cancel is not None and cancel.is_set()):
                return
            self._session_mgr.set_all_session_gaming_mode_owned(False)
            if current is not None and self._gaming_mode_ctrl.is_session_owned:
                self._session_mgr.set_session_gaming_mode_owned(current.session_id, True)

            for event in events:
                if cancel is not None and cancel.is_set():
                    return
                kind = event.get("event")
                session_data = event.get("session")
                if kind == "session_started":
                    self._publish_activity(cancel, "game.session_started", {"session": session_data})
                    self._publish_activity(cancel, "game.detected", {
                        "game": (session_data or {}).get("game", {}),
                        "session_id": (session_data or {}).get("session_id"),
                    })
                elif kind == "session_ended":
                    self._publish_activity(cancel, "game.session_ended", {"session": session_data})
                elif kind == "session_updated":
                    self._publish_activity(cancel, "game.session_updated", {"session": session_data})
                elif kind == "active_changed":
                    self._publish_activity(cancel, "game.active_changed", {"session": session_data})
                elif kind == "current_changed":
                    current = self._session_mgr.get_current_session()
                    self._publish_activity(cancel, "game.current_changed", {
                        "session": current.to_dict() if current else None,
                    })

            # Ownership may have changed without a current_changed event (e.g.
            # first session auto-enabled Gaming Mode). Refresh current metadata.
            if any(e.get("event") in {"session_started", "session_ended"} for e in events):
                current = self._session_mgr.get_current_session()
                self._publish_activity(cancel, "game.current_changed", {
                    "session": current.to_dict() if current else None,
                })

    def _publish_activity(self, cancel, event, payload):
        if not self._closed and (cancel is None or not cancel.is_set()):
            self._bus.publish(event, payload)
