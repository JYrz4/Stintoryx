"""Thread-safe GameSession lifecycle management for JARVIS #011-A."""
from __future__ import annotations

import threading
import time
import uuid
from collections import defaultdict
from typing import Callable, Dict, List, Optional, Tuple

from .contracts import GameInfo, GameSession

DEFAULT_GRACE_PERIOD_S = 5.0


class GameSessionManager:
    def __init__(
        self,
        grace_period_s: float = DEFAULT_GRACE_PERIOD_S,
        *,
        time_fn: Callable[[], float] = time.time,
    ) -> None:
        self._lock = threading.RLock()
        self._sessions: Dict[str, GameSession] = {}
        self._game_sessions: Dict[str, str] = {}
        self._pending_end: Dict[str, float] = {}
        self._grace_period = max(0.0, float(grace_period_s))
        self._time = time_fn
        self._current_session_id: Optional[str] = None
        self._visible_pids: set[int] = set()

    def scan_and_update(
        self,
        detected: List[Tuple[GameInfo, int, float]],
        foreground_pid: Optional[int] = None,
        visible_pids: Optional[set[int]] = None,
    ) -> List[dict]:
        events: List[dict] = []
        now = self._time()
        with self._lock:
            previous_current = self._current_session_id
            if visible_pids is not None:
                self._visible_pids = {
                    int(pid) for pid in visible_pids if int(pid) > 0
                }

            # One logical session per stable game id. If several related
            # processes match, prefer foreground, then the existing PID, then
            # the highest-confidence candidate. This avoids PID oscillation.
            grouped: dict[str, list[Tuple[GameInfo, int, float]]] = defaultdict(list)
            for item in detected:
                info, pid, confidence = item
                grouped[info.stable_id].append((info, int(pid), float(confidence)))

            active_ids = set(grouped)
            for stable_id, candidates in grouped.items():
                existing_id = self._game_sessions.get(stable_id)
                existing = self._sessions.get(existing_id) if existing_id else None
                chosen = self._choose_candidate(candidates, foreground_pid, existing)
                info, pid, confidence = chosen

                if existing is not None and existing.active:
                    if existing.pid != pid:
                        existing.pid = pid
                        events.append({"event": "session_updated", "session": existing.to_dict()})
                    self._pending_end.pop(existing.session_id, None)
                    old_fg = existing.foreground
                    existing.foreground = foreground_pid is not None and foreground_pid == pid
                    existing.detection_confidence = max(existing.detection_confidence, confidence)
                    if old_fg != existing.foreground:
                        events.append({"event": "active_changed", "session": existing.to_dict()})
                else:
                    session = GameSession(
                        session_id=uuid.uuid4().hex,
                        game=info,
                        pid=pid,
                        started_at=now,
                        active=True,
                        foreground=foreground_pid is not None and foreground_pid == pid,
                        detection_confidence=confidence,
                    )
                    self._sessions[session.session_id] = session
                    self._game_sessions[stable_id] = session.session_id
                    events.append({"event": "session_started", "session": session.to_dict()})

            # Gracefully end games that disappeared.
            for stable_id, session_id in list(self._game_sessions.items()):
                if stable_id in active_ids:
                    continue
                session = self._sessions.get(session_id)
                if session is None or not session.active:
                    continue
                lost_at = self._pending_end.setdefault(session_id, now)
                if now - lost_at < self._grace_period:
                    continue
                session.active = False
                session.ended_at = now
                session.foreground = False
                events.append({"event": "session_ended", "session": session.to_dict()})
                self._sessions.pop(session_id, None)
                self._game_sessions.pop(stable_id, None)
                self._pending_end.pop(session_id, None)

            current = self._select_current_locked(previous_current)
            self._current_session_id = current.session_id if current else None
            if self._current_session_id != previous_current:
                events.append({
                    "event": "current_changed",
                    "session": current.to_dict() if current else None,
                })
        return events

    @staticmethod
    def _choose_candidate(
        candidates: list[Tuple[GameInfo, int, float]],
        foreground_pid: Optional[int],
        existing: Optional[GameSession],
    ) -> Tuple[GameInfo, int, float]:
        if foreground_pid is not None:
            for item in candidates:
                if item[1] == foreground_pid:
                    return item
        if existing is not None:
            for item in candidates:
                if item[1] == existing.pid:
                    return item
        return max(candidates, key=lambda item: item[2])

    def _select_current_locked(self, previous_session_id: Optional[str] = None) -> Optional[GameSession]:
        """Return the game the user is actually playing.

        A foreground game always wins. If the user briefly alt-tabs to JARVIS
        or another desktop app, keep the previously selected game while its
        process is still active. Never select an arbitrary background game
        merely because its process is running.
        """
        active = [s for s in self._sessions.values() if s.active]
        if not active:
            return None
        for session in active:
            if session.foreground:
                return session
        sid = previous_session_id or self._current_session_id
        if sid:
            previous = self._sessions.get(sid)
            if (
                previous is not None
                and previous.active
                and (not self._visible_pids or previous.pid in self._visible_pids)
            ):
                return previous
        return None

    def get_active_sessions(self) -> List[GameSession]:
        with self._lock:
            return [s for s in self._sessions.values() if s.active]

    def get_current_session(self) -> Optional[GameSession]:
        with self._lock:
            if self._current_session_id:
                current = self._sessions.get(self._current_session_id)
                if current is not None and current.active:
                    return current
            return self._select_current_locked(self._current_session_id)

    def set_session_gaming_mode_owned(self, session_id: str, owned: bool) -> None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                session.jarvis_enabled_gaming_mode = bool(owned)

    def set_all_session_gaming_mode_owned(self, owned: bool) -> None:
        with self._lock:
            for session in self._sessions.values():
                if session.active:
                    session.jarvis_enabled_gaming_mode = bool(owned)

    def shutdown(self) -> List[GameSession]:
        """End all sessions and return snapshots for optional event publishing."""
        with self._lock:
            now = self._time()
            ended: List[GameSession] = []
            for session in self._sessions.values():
                if session.active:
                    session.active = False
                    session.ended_at = now
                    session.foreground = False
                    ended.append(session)
            self._sessions.clear()
            self._game_sessions.clear()
            self._pending_end.clear()
            self._current_session_id = None
            self._visible_pids.clear()
            return ended
