"""Read-only SVM inspection; the only writes are to Stintoryx's local trial journal."""
from stintoryx.core.paths import USER_DIR
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from stintoryx.core.json_store import update_json
from stintoryx.core.race_identity import circuit_key, same_circuit

MAX_BYTES = 512 * 1024
JOURNAL_PATH = USER_DIR / 'config' / 'race_trials.json'


@dataclass(frozen=True)
class Parameter:
    section: str
    key: str
    raw: str
    annotation: str


@dataclass(frozen=True)
class Setup:
    name: str
    digest: str
    car: str
    track: str
    upgrade: str
    parameters: tuple[Parameter, ...]
    folder_track: str = ''
    confirmed_track: str = ''

    @property
    def track_identity(self):
        if self.track:
            return self.track, 'internal'
        if self.confirmed_track:
            return self.confirmed_track, 'user'
        if self.folder_track:
            return self.folder_track, 'folder'
        return '', 'unknown'


def confirm_track(setup, track):
    track = track.strip()
    if not track or len(track) > 120:
        raise ValueError('Invalid track identification')
    if setup.track and setup.track.casefold() != track.casefold() and same_circuit(setup.track, track) is not True:
        raise ValueError('Conflicts with internal track')
    return replace(setup, confirmed_track=track)


def with_confirmation(setup, memory):
    """`setup` with the driver's stored circuit confirmation (ENG-A, persisted per file+folder) applied."""
    from stintoryx.setups.race_setup_memory import confirmed_track
    track = confirmed_track(memory, setup) if setup is not None else ''
    if not track:
        return setup
    try:
        return confirm_track(setup, track)
    except ValueError:
        return setup            # a stored confirmation never overrides the circuit written inside the file



def _split_comment(line):
    quoted = False
    for i, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        if not quoted and line[i:i+2] == '//':
            return line[:i].strip(), line[i+2:].strip()
    if quoted:
        raise ValueError('Unclosed quote')
    return line.strip(), ''


def read_setup(path):
    path = Path(path)
    if path.suffix.lower() != '.svm' or not path.is_file():
        raise ValueError('Select an SVM file')
    with path.open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES or b'\x00' in data:
        raise ValueError('Invalid setup size or binary file')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = data.decode('cp1252')
    section = 'ROOT'
    params = {}
    for line in text.splitlines():
        if len(line) > 8192:
            raise ValueError('Line too long')
        body, annotation = _split_comment(line)
        if not body or body.startswith(';'):
            continue
        if body.startswith('[') and body.endswith(']'):
            section = body[1:-1].strip().upper()
            if not section:
                raise ValueError('Empty section')
            continue
        key, sep, raw = body.partition('=')
        key = key.strip()
        if not sep or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', key) or not raw.strip():
            raise ValueError('Unsupported SVM syntax')
        identity = (section, key.casefold())
        if identity in params:
            raise ValueError('Duplicate parameter')
        params[identity] = Parameter(section, key, raw.strip(), annotation)
    def metadata(key):
        values = {p.raw.strip('"').strip() for p in params.values() if p.key.casefold() == key}
        if len(values) > 1:
            raise ValueError('Ambiguous metadata')
        return next(iter(values), '')
    car = metadata('vehicleclasssetting')
    if not car or not any(p.section != 'ROOT' for p in params.values()):
        raise ValueError('Missing vehicle or sections')
    # Never infer track or car from filenames, folders or the private VEH path.
    track = metadata('trackname')
    return Setup(path.name, hashlib.sha256(data).hexdigest(), car, track,
                 metadata('upgradesetting'), tuple(params.values()), path.parent.name)


def compare_setups(base, candidate, *, comments_only=False):
    if base.car.casefold() != candidate.car.casefold() or base.upgrade != candidate.upgrade:
        raise ValueError('Different vehicle or upgrade configuration')
    track_a, source_a = base.track_identity
    track_b, source_b = candidate.track_identity
    if source_a in ('internal','user') and source_b in ('internal','user') and circuit_key(track_a) != circuit_key(track_b):
        raise ValueError('Different tracks')
    def indexed(setup):
        return {(p.section, p.key.casefold()): p for p in setup.parameters
                if p.key.casefold() not in ('notes', 'vehicleclasssetting', 'trackname', 'upgradesetting')}
    left, right = indexed(base), indexed(candidate)
    if comments_only:
        return [(left[k], right[k]) for k in sorted(left.keys() & right.keys())
                if left[k].raw == right[k].raw and left[k].annotation != right[k].annotation]
    # Values stay opaque: no arithmetic on indices and no physical conversion.
    return [(left.get(k), right.get(k)) for k in sorted(left.keys() | right.keys())
            if left.get(k) is None or right.get(k) is None or left[k].raw != right[k].raw]


def read_trials(path=JOURNAL_PATH, demo=False):
    """Validated journal rows; demonstration rows (`demo`) are validated but only returned when asked for."""
    path = Path(path)
    if not path.exists():
        return []
    if path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError('Journal too large')
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('trials'), list):
        raise ValueError('Invalid journal')
    for row in data['trials']:
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) for k in
                ('time', 'base', 'base_hash', 'candidate_hash', 'change', 'symptom', 'result', 'decision')):
            raise ValueError('Invalid journal entry')
    return [row for row in data['trials'] if bool(row.get('demo')) == demo]


def record_trial(base, candidate, symptom, result, decision, path=JOURNAL_PATH, evidence=None):
    changes = compare_setups(base, candidate)
    if len(changes) != 1 or any(p is None for p in changes[0]):
        raise ValueError('Exactly one existing parameter must change')
    if decision not in ('keep', 'revert') or any(not s.strip() or len(s) > 1000 for s in (symptom, result)):
        raise ValueError('Complete the trial fields')
    old, new = changes[0]
    row = dict(time=datetime.now(timezone.utc).isoformat(), base=base.name,
               base_hash=base.digest, candidate_hash=candidate.digest,
               change=f'{old.section}/{old.key}: {old.raw} -> {new.raw}',
               symptom=symptom.strip(), result=result.strip(), decision=decision,
               base_track=base.track_identity[0], base_track_source=base.track_identity[1],
               candidate_track=candidate.track_identity[0], candidate_track_source=candidate.track_identity[1])
    if evidence is not None:
        row['evidence'] = evidence
    return _append_trial(row, path)


def record_measured_trial(base_recording, base_hash, candidate_recording, candidate_hash, change,
                          symptom, result, decision, evidence, path=JOURNAL_PATH):
    """RACE-ENGINEER-ADAPT-01: a driving trial (same setup) measured between two recordings.

    Same journal and schema as record_trial; `kind` and the measured comparison are extra fields.
    """
    if decision not in ('keep', 'revert') or any(not isinstance(s, str) or not s.strip() or len(s) > 1000
                                                  for s in (change, symptom, result)):
        raise ValueError('Complete the trial fields')
    if base_hash == candidate_hash:
        raise ValueError('Same recording')
    row = dict(time=datetime.now(timezone.utc).isoformat(), base=str(base_recording)[:200],
               base_hash=base_hash, candidate_hash=candidate_hash, change=change.strip(),
               symptom=symptom.strip(), result=result.strip(), decision=decision,
               kind='driving', candidate=str(candidate_recording)[:200], evidence=evidence)
    return _append_trial(row, path)


def _append_trial(row, path):
    """Append `row`; returns the row the journal holds (a session's first row stands: a retry never adds another)."""
    stored = [row]

    def append(data):
        # Validate the on-disk journal before touching it; preserve unknown fields.
        if data:
            read_trials(path)
        else:
            if Path(path).exists():
                raise ValueError('Invalid journal')
            data.update(version=1, trials=[])
        session = row.get('session_id')
        done = next((t for t in data['trials'] if session and t.get('session_id') == session), None)
        if done is not None:
            stored[0] = done
            return
        if len(data['trials']) >= 1000:
            raise ValueError('Journal full')
        data['trials'].append(row)
        if len(json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')) + 1 > 2 * 1024 * 1024:
            raise ValueError('Journal full')
    update_json(Path(path), append)
    return stored[0]
