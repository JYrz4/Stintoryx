"""Input overlay preferences and screen recovery. The LMU authorization is never one of them: it lasts one session."""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from stintoryx.core.json_store import write_json

HISTORY_SECONDS = (3, 5, 10, 15)
CHOICES = {
    'channel_mode': ('received', 'processed'),
    'performance_profile': ('light', 'standard'),
    'visual_style': ('motorsport_premium', 'pro_telemetry', 'minimal_pro'),
}
MIN_WIDTH, MAX_WIDTH = 220, 1200
MIN_HEIGHT, MAX_HEIGHT = 76, 420
MIN_VISIBLE_W, MIN_VISIBLE_H = 48, 32
# field: (lowest, highest); everything else is a bool, a choice or a shortcut
LIMITS = {
    'x': (-65536, 65536), 'y': (-65536, 65536), 'width': (MIN_WIDTH, MAX_WIDTH), 'height': (MIN_HEIGHT, MAX_HEIGHT),
    'bg_alpha': (0.0, 1.0), 'window_opacity': (0.25, 1.0), 'steering_visual_max_deg': (45.0, 540.0),
    'capture_hz': (60, 100), 'render_fps': (10, 60), 'stale_timeout_ms': (150, 2000),
}


@dataclass
class OverlayConfig:
    x: int | None = None                       # None: bottom centre of the main screen
    y: int | None = None
    width: int = 470
    height: int = 128
    history_seconds: int = 5
    bg_alpha: float = 0.84
    window_opacity: float = 0.96
    show_clutch: bool = True
    show_wheel: bool = True
    show_bars: bool = True
    show_graph: bool = True
    show_percentages: bool = True
    show_overlap: bool = True
    show_bg_texture: bool = True
    steering_visual_max_deg: float = 180.0     # how far the drawing turns, not the car's real steering angle
    invert_steering: bool = False
    toggle_hotkey: str = 'Ctrl+Alt+O'
    edit_hotkey: str = 'Ctrl+Alt+E'
    capture_hz: int = 100
    render_fps: int = 60
    stale_timeout_ms: int = 400
    channel_mode: str = 'received'
    performance_profile: str = 'light'
    adaptive_refresh: bool = True
    visual_style: str = 'motorsport_premium'

    def normalized(self) -> 'OverlayConfig':
        return OverlayConfig(**{f.name: _clean(f.name, getattr(self, f.name), f.default) for f in fields(self)})

    def to_dict(self) -> dict:
        return asdict(self.normalized())

    @classmethod
    def from_dict(cls, raw) -> 'OverlayConfig':
        if not isinstance(raw, dict):
            return cls()
        return cls(**{f.name: raw[f.name] for f in fields(cls) if f.name in raw}).normalized()


def _clean(name, value, default):
    """`value` if it is valid for the field (clamped to its limits), else the default."""
    if name in CHOICES:
        return value if value in CHOICES[name] else default
    if isinstance(default, bool):
        return value if isinstance(value, bool) else default
    if isinstance(default, str):
        return (value.strip()[:64] or default) if isinstance(value, str) else default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    if name == 'history_seconds':
        return min(HISTORY_SECONDS, key=lambda s: abs(s - value))
    low, high = LIMITS[name]
    value = min(high, max(low, value))
    return round(float(value), 3) if isinstance(default, float) else round(value)


def load_config(path: Path) -> OverlayConfig:
    """The saved preferences; the defaults if the file is missing or unreadable."""
    try:
        return OverlayConfig.from_dict(json.loads(Path(path).read_text(encoding='utf-8-sig')))
    except (OSError, ValueError, RecursionError):
        return OverlayConfig()


def save_config(config: OverlayConfig, path: Path) -> None:
    write_json(path, config.to_dict())


def clamp_geometry_to_screens(rect, screens, primary):
    """`rect` (x, y, w, h; Qt logical px) if enough of it is on some screen, else the bottom centre of `primary`."""
    x, y, w, h = rect
    px, py, pw, ph = primary
    w = max(MIN_WIDTH, min(MAX_WIDTH, w, pw))
    h = max(MIN_HEIGHT, min(MAX_HEIGHT, h, ph))
    if x is not None and y is not None:
        for sx, sy, sw, sh in screens:
            if (min(x + w, sx + sw) - max(x, sx) >= MIN_VISIBLE_W
                    and min(y + h, sy + sh) - max(y, sy) >= MIN_VISIBLE_H):
                return x, y, w, h
    return px + (pw - w) // 2, max(py, py + ph - h - 48), w, h
