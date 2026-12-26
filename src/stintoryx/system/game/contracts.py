"""Stintoryx — game/contracts.py

Core contracts for the Game Assistant subsystem (V0.10.0, Task #011-A).

Provider-independent, platform-neutral contracts for:
- GameInfo: metadata about a known/installed game.
- GameSession: a live session of a running game.
- GameSafetyProfile: anti-cheat safety classification.
- GameDetectionSource: how a game was detected.

These contracts are used by:
- game/library.py (game discovery)
- game/detector.py (process-based detection)
- game/session_manager.py (session lifecycle)
- game/service.py (periodic scan + EventBus)
- tools/catalog.py (game.current AI tool)
- ui/widgets/gaming_view.py (Gaming UI page)

Security (D-181): JARVIS only observes external OS information
(process list, window title, install path). NO DLL injection,
NO memory reading, NO hooks, NO kernel drivers.
"""

from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class GameSafetyProfile(Enum):
    """Anti-cheat safety classification.

    Used for FUTURE decisions about which features are safe to
    activate while a specific game is running. In V0.10.0 (#011-A)
    this is metadata only — no feature is blocked based on it.

    UNKNOWN is the default when JARVIS doesn't have enough
    information to classify a game. NEVER assume "safe" — the
    design must minimize interaction surface with games.
    """
    NORMAL = "NORMAL"
    """Known to not use invasive anti-cheat. Normal JARVIS features
    are safe (future: vision, overlay, etc.)."""

    COMPETITIVE_RESTRICTED = "COMPETITIVE_RESTRICTED"
    """Known to use invasive anti-cheat (e.g. kernel-level). JARVIS
    should be extra conservative — future sensitive features
    (screen capture, overlay) should be blocked. In V0.10.0 this
    is metadata only."""

    UNKNOWN = "UNKNOWN"
    """Default. JARVIS doesn't have enough information. Treat
    conservatively."""


class GameDetectionSource(Enum):
    """How a game was detected."""
    STEAM_LIBRARY = "steam_library"
    """Detected via Steam app manifests / libraryfolders.vdf."""

    EPIC_MANIFEST = "epic_manifest"
    """Detected via Epic Games Launcher manifest files."""

    KNOWN_EXECUTABLE = "known_executable"
    """Detected via the known-executable mapping in config/games.json."""

    USER_CONFIGURED = "user_configured"
    """Explicitly configured by the user in config/games.json."""

    PROCESS_MATCH = "process_match"
    """Fallback: the executable name matches a game pattern but no
    library metadata was found. Low confidence."""

    UNKNOWN = "unknown"
    """Fallback."""


@dataclass
class GameInfo:
    """Metadata about a known or installed game.

    Immutable once created (except for optional fields that may be
    filled in lazily by the detector).
    """
    stable_id: str
    """Stable identifier (e.g. Steam appid, Epic item ID, or
    a slugified executable name for fallback)."""

    display_name: str
    """Human-readable name (e.g. "SnowRunner", "Roblox")."""

    executable: str
    """The main game executable name (e.g. "SnowRunner.exe",
    "RobloxPlayerBeta.exe"). Case-insensitive matching."""

    install_path: Optional[str] = None
    """Install directory if known. Used to match running processes
    by full path (more reliable than just exe name)."""

    detection_source: GameDetectionSource = GameDetectionSource.UNKNOWN
    """How this game was discovered."""

    launcher: Optional[str] = None
    """Launcher/platform if known (e.g. "steam", "epic", "roblox",
    "standalone")."""

    safety_profile: GameSafetyProfile = GameSafetyProfile.UNKNOWN
    """Anti-cheat safety classification. Default UNKNOWN."""

    def to_dict(self) -> dict:
        return {
            "stable_id": self.stable_id,
            "display_name": self.display_name,
            "executable": self.executable,
            "install_path": self.install_path,
            "detection_source": self.detection_source.value,
            "launcher": self.launcher,
            "safety_profile": self.safety_profile.value,
        }


@dataclass
class GameSession:
    """A live session of a running game.

    Created by GameSessionManager when a game process is detected.
    Ended when the process disappears (after grace period).
    """
    session_id: str
    """Unique opaque ID (UUID)."""

    game: GameInfo
    """The game being played."""

    pid: int
    """OS process ID of the game."""

    started_at: float
    """time.time() when the session started."""

    ended_at: Optional[float] = None
    """time.time() when the session ended (None if still active)."""

    active: bool = True
    """True while the session is live."""

    foreground: bool = False
    """True when the game's window is in the foreground."""

    detection_confidence: float = 0.5
    """0.0-1.0. How confident JARVIS is that this is actually a game.
    Library matches = 0.9+. Process-name-only matches = 0.5."""

    jarvis_enabled_gaming_mode: bool = False
    """True if JARVIS auto-enabled Gaming Mode for this session.
    Used by GamingModeController to restore the previous state on
    session end."""

    @property
    def session_seconds(self) -> float:
        """Duration in seconds (from started_at to ended_at or now)."""
        import time
        end = self.ended_at if self.ended_at is not None else time.time()
        return max(0.0, end - self.started_at)

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "game": self.game.to_dict(),
            "pid": self.pid,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "active": self.active,
            "foreground": self.foreground,
            "detection_confidence": round(self.detection_confidence, 2),
            "jarvis_enabled_gaming_mode": self.jarvis_enabled_gaming_mode,
            "session_seconds": round(self.session_seconds, 1),
        }

    def to_ai_dict(self) -> dict:
        """AI-safe representation for the game.current tool.

        Limited, useful info — no secrets, no filesystem paths
        beyond the executable name, no process dumps.
        """
        return {
            "active": self.active,
            "game": self.game.display_name,
            "executable": self.game.executable,
            "foreground": self.foreground,
            "session_seconds": round(self.session_seconds, 1),
            "safety_profile": self.game.safety_profile.value,
        }
