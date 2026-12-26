"""GAMING-01: the owner's profile per game (config/gaming_profiles.json, personal data). No Qt.

What the owner DECLARES about a game: a target frame rate, the settings he uses (free notes) and what matters to
him. It is read by the advisor (e.g. a target above the monitor's refresh rate) and never applied to the game or
to Windows. An unreadable or foreign file is never overwritten.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
from datetime import datetime, timezone
from pathlib import Path

PROFILES_PATH = USER_DIR / 'config' / 'gaming_profiles.json'
KIND, VERSION = 'nexo.gaming.profiles', 1
PRIORITIES = ('balanced', 'fps', 'quality', 'latency', 'quiet')


def _clean(p):
    target = p.get('target_fps')
    if target is not None:
        target = int(target)
        if not 20 <= target <= 1000:
            raise ValueError('target_fps')
    pr = p.get('priority') or 'balanced'
    if pr not in PRIORITIES:
        raise ValueError('priority')
    return {'name': str(p.get('name') or '')[:80], 'target_fps': target, 'priority': pr,
            'settings': str(p.get('settings') or '')[:2000], 'notes': str(p.get('notes') or '')[:2000],
            'updated': str(p.get('updated') or '')[:40]}


def load(path=None):
    """({game_id: profile}, error): error 'unreadable' | 'foreign' keeps the file untouched."""
    path = Path(path or PROFILES_PATH)
    if not path.exists():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}, 'unreadable'
    if not isinstance(data, dict) or data.get('kind') != KIND:
        return {}, 'foreign'
    out = {}
    for gid, p in (data.get('games') or {}).items():
        try:
            out[str(gid)[:80]] = _clean(p)
        except (ValueError, TypeError):
            continue
    return out, None


def save_profile(game_id, profile, path=None):
    """Validate and store one game's profile; returns it. Refuses to overwrite an unreadable/foreign file."""
    from stintoryx.core.json_store import write_json
    path = Path(path or PROFILES_PATH)
    profiles, err = load(path)
    if err:
        raise ValueError(err)
    p = _clean(dict(profile, updated=datetime.now(timezone.utc).isoformat(timespec='seconds')))
    profiles[str(game_id)] = p
    write_json(path, {'kind': KIND, 'version': VERSION, 'games': profiles})
    return p
