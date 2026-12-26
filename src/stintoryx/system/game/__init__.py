"""Stintoryx — game/ package.

Game Assistant subsystem (V0.10.0, Task #011-A).

Submodules:
- contracts          : GameInfo, GameSession, GameSafetyProfile, GameDetectionSource.
- library            : Game library discovery (Steam, Epic, known executables, user config).
- detector           : Process-based game detection (psutil + foreground PID).
- session_manager    : GameSession lifecycle (start, end, grace period, foreground).
- gaming_mode_controller : Auto Gaming Mode ownership + restore.
- service            : GameService (periodic scan + EventBus events).

Security (D-181): JARVIS only observes external OS information.
NO DLL injection, NO memory reading, NO hooks, NO kernel drivers.
"""

from .contracts import (
    GameInfo, GameSession, GameSafetyProfile, GameDetectionSource,
)
from .library import GameLibrary
from .detector import GameDetector
from .session_manager import GameSessionManager
from .gaming_mode_controller import GamingModeController
from .service import GameService

__all__ = [
    "GameInfo", "GameSession", "GameSafetyProfile", "GameDetectionSource",
    "GameLibrary", "GameDetector", "GameSessionManager",
    "GamingModeController", "GameService",
]
