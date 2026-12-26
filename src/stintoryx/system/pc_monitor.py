"""Stintoryx: PC performance while Le Mans Ultimate runs (no Qt).

Reuses Stintoryx's validated pieces unchanged: GameService detects running games, TelemetryService samples CPU/RAM/GPU
(every 5 s while a game runs), SessionRecorder aggregates one summary per session into USER_DIR/data/gaming.
Stintoryx only forwards LMU's sessions to the recorder (no other game is recorded) and leaves frame capture off
(PresentMon is not shipped).
"""
from __future__ import annotations

import logging

from stintoryx.core.lmu_paths import LMU_STEAM_ID
from stintoryx.core.paths import USER_DIR

log = logging.getLogger(__name__)
SETTING = 'pc_monitor_enabled'
_EVENTS = ('game.session_started', 'game.session_updated', 'game.session_ended')


def is_lmu(payload) -> bool:
    game = ((payload or {}).get('session') or {}).get('game') or {}
    return game.get('stable_id') == LMU_STEAM_ID


class PcMonitor:
    def __init__(self, settings):
        from stintoryx.core.app_state import AppState
        from stintoryx.core.event_bus import EventBus
        from stintoryx.system.telemetry_service import TelemetryService
        from stintoryx.system.game.performance import SessionRecorder
        from stintoryx.system.game.service import GameService
        self.bus = bus = EventBus()
        self.state = AppState(_event_bus=bus)
        self.telemetry = TelemetryService(bus, self.state, settings=settings)
        self.games = GameService(bus, self.state, auto_gaming_mode=True, enabled=True,
                                 config_path=USER_DIR / 'config' / 'games.json')
        self.recorder = SessionRecorder(None, frames=lambda pid: (None, 'off'))
        handlers = dict(zip(_EVENTS, (self.recorder.on_started, self.recorder.on_updated, self.recorder.on_ended)))
        for name, handler in handlers.items():
            bus.subscribe(name, lambda payload, h=handler: h(payload) if is_lmu(payload) else None)
        bus.subscribe('telemetry.updated', self.recorder.on_telemetry)
        self.running = False

    def start(self):
        if not self.running:
            self.telemetry.start()
            self.games.start()
            self.running = True
            log.info('PC monitor started')

    def stop(self):
        if self.running:
            self.games.stop()
            self.telemetry.shutdown()
            self.running = False
            log.info('PC monitor stopped')
