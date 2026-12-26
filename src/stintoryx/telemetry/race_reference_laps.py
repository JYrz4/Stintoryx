"""PRACTICE-COACH-01: the driver's own reference lap ("banker") per car + circuit + layout. No Qt.

Personal data (config/race_reference_laps.json, in stintoryx.core.user_data.PERSONAL): written only when the driver presses
"Save as reference", never automatically. A reference points at one verified lap by the recording's SHA-256 and
its D1 lap_uid, and keeps the lap time and sectors MEASURED/CALCULATED at that moment (with their labels), so it
can be compared from any other recording. A damaged file is never overwritten (fail closed).
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
from datetime import datetime, timezone
from pathlib import Path

from stintoryx.core.json_store import update_json

REFERENCE_PATH = USER_DIR / 'config' / 'race_reference_laps.json'
KIND, VERSION, MAX_REFERENCES = 'nexo.race_reference_laps', 1, 500


def key(car, circuit, layout):
    """Same car / circuit / layout strings, case-insensitive; None when any is missing (never guessed)."""
    parts = [(v or '').strip() for v in (car, circuit, layout or circuit)]
    return '|'.join(p.casefold() for p in parts) if all(parts) else None


def _validated(data):
    if not data:
        return {'kind': KIND, 'version': VERSION, 'references': {}}
    if (not isinstance(data, dict) or data.get('kind') != KIND or data.get('version') != VERSION
            or not isinstance(data.get('references'), dict)):
        raise ValueError('reference_file_invalid')
    return data


def load(path=REFERENCE_PATH):
    """{key: reference}; {} when absent. Raises ValueError on a damaged file (shown, never repaired)."""
    path = Path(path)
    if not path.exists():
        return {}
    return dict(_validated(json.loads(path.read_text(encoding='utf-8')))['references'])


def get(identity, path=REFERENCE_PATH):
    k = key(identity.get('car_id'), identity.get('circuit_id'), identity.get('track_layout'))
    return load(path).get(k) if k else None


def save(identity, lap, file_sha256, file_name, path=REFERENCE_PATH):
    """Store `lap` (a verified STINT-01 / D1 lap dict) as the reference of its car / circuit / layout."""
    k = key(identity.get('car_id'), identity.get('circuit_id'), identity.get('track_layout'))
    if not k or not file_sha256 or not lap.get('lap_uid') or not lap.get('lap_time_s'):
        raise ValueError('reference_incomplete')
    record = {'car': identity['car_id'], 'circuit': identity['circuit_id'],
              'layout': identity.get('track_layout') or identity['circuit_id'],
              'file_sha256': file_sha256, 'file_name': file_name, 'lap_uid': lap['lap_uid'],
              'catalog_lap_uid': f"{file_sha256}:{lap['lap_uid']}", 'lap_number': lap.get('lap_number'),
              'lap_time_s': lap['lap_time_s'], 'time_label': 'measured', 'sectors': lap.get('sectors'),
              'sectors_label': 'calculated', 'set_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}

    def change(data):
        current = _validated(data)
        data.update(current)
        if k not in data['references'] and len(data['references']) >= MAX_REFERENCES:
            raise ValueError('reference_file_full')
        data['references'][k] = record
    update_json(Path(path), change)
    return record


def clear(identity, path=REFERENCE_PATH):
    k = key(identity.get('car_id'), identity.get('circuit_id'), identity.get('track_layout'))
    if not k or k not in load(path):
        return False

    def change(data):
        data.update(_validated(data))
        data['references'].pop(k, None)
    update_json(Path(path), change)
    return True
