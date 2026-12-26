"""Ownership-safe automatic Gaming Mode controller."""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class GamingModeController:
    """Auto-enables Gaming Mode without fighting manual user choices."""

    def __init__(self, app_state) -> None:
        self._state = app_state
        self._active_sessions: set[str] = set()
        self._owned = False
        self._previous_state = bool(app_state.gaming_mode)
        self._internal_change = False

    def _set_state(self, value: bool) -> None:
        self._internal_change = True
        try:
            self._state.update_gaming_mode(bool(value))
        finally:
            self._internal_change = False

    def on_session_started(self, session_id: str, auto_gaming_mode: bool) -> None:
        first = not self._active_sessions
        self._active_sessions.add(session_id)
        if not first:
            return
        current = bool(self._state.gaming_mode)
        self._previous_state = current
        if auto_gaming_mode and not current:
            self._owned = True
            self._set_state(True)
            logger.info("Auto-enabled Gaming Mode for game session")
        else:
            self._owned = False

    def on_session_ended(self, session_id: str) -> None:
        self._active_sessions.discard(session_id)
        # Do not restore while another game is still active.
        if self._active_sessions:
            return
        if self._owned:
            self._set_state(self._previous_state)
            logger.info("Restored Gaming Mode to %s", self._previous_state)
        self._owned = False

    def sync_current_session(self, session_id: str | None, auto_gaming_mode: bool) -> None:
        """Drive automatic Gaming Mode from the current played game only.

        Background game/helper sessions must not enable Gaming Mode. Replacing
        one foreground game with another keeps ownership without an OFF/ON
        flicker.
        """
        current_ids = set(self._active_sessions)
        current_id = next(iter(current_ids), None) if current_ids else None
        if session_id == current_id:
            return
        if session_id is None:
            if current_id is not None:
                self.on_session_ended(current_id)
            return
        if current_id is None:
            self.on_session_started(session_id, auto_gaming_mode)
            return
        self._active_sessions = {session_id}

    def on_state_changed(self, payload: Any) -> None:
        """Yield ownership when Gaming Mode is changed outside this controller."""
        if self._internal_change or not self._active_sessions:
            return
        if isinstance(payload, tuple) and len(payload) == 2:
            self._owned = False
            logger.debug("External Gaming Mode change detected — yielding ownership")

    def reset(self) -> None:
        """Shutdown helper: restore only if JARVIS still owns the state."""
        self._active_sessions.clear()
        if self._owned:
            self._set_state(self._previous_state)
        self._owned = False

    @property
    def is_session_owned(self) -> bool:
        return self._owned
