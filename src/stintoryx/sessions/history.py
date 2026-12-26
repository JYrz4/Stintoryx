"""Session contracts backed by Stintoryx's existing atomic JSON trial journal.

No SQLite, automatic migration, or creation on read. Unknown fields and legacy
trials survive writes. All operations use the existing per-file lock.

ARCH-FIX-03 (I3): ONE journal writer. Setup trials and session comparisons are appended to the journal's
`trials` list (stintoryx.setups.race_engineer._append_trial, kind 'comparison' / 'session_trial'), the same list as the
manual, driving and guided trials. `session_history.trials` is never written again: its existing rows are still
read (legacy), never migrated, rewritten or deleted. list_trials / list_all_trials return both.
"""
from dataclasses import asdict, fields, replace
import json
import re
from pathlib import Path

from datetime import datetime, timezone

from stintoryx.core.json_store import _lock_for, update_json
from stintoryx.setups.race_engineer import JOURNAL_PATH, _append_trial, read_trials
from .models import Identity, LapRecord, Note, Session, SetupTrial, SourceRef, validate_id

SECTION = "session_history"
JOURNAL_KINDS = ("comparison", "session_trial")      # journal rows that belong to this store's sessions
MAX_BYTES = 2 * 1024 * 1024
_MODELS = {"sessions": Session, "sources": SourceRef, "laps": LapRecord,
           "notes": Note, "trials": SetupTrial}
_KEYS = {"sessions": ("session_id",), "sources": ("session_id", "source_key"),
         "laps": ("session_id", "lap_number"), "notes": ("note_id",), "trials": ("trial_id",)}


class HistoryError(RuntimeError):
    """Safe public boundary; never includes paths or serialized records."""


def _empty():
    return dict(version=1, **{key: [] for key in _MODELS})


def _decode(kind, raw):
    if not isinstance(raw, dict):
        raise ValueError("Invalid record")
    cls = _MODELS[kind]
    values = {f.name: raw[f.name] for f in fields(cls) if f.name in raw}
    if kind == "sessions":
        for key in ("car", "track"):
            ident = values.get(key)
            if not isinstance(ident, dict):
                raise ValueError("Invalid identity")
            values[key] = Identity(ident.get("label"), ident.get("origin"))
    if kind == "trials":
        keys = values.get("changed_internal_keys")
        if not isinstance(keys, list):
            raise ValueError("Invalid keys")
        values["changed_internal_keys"] = tuple(keys)
    return cls(**values)


def _validated(data):
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("trials"), list):
        raise ValueError("Invalid journal")
    section = data.get(SECTION, _empty())
    if not isinstance(section, dict) or type(section.get("version")) is not int or section["version"] != 1:
        raise ValueError("Invalid history")
    decoded = {}
    for kind in _MODELS:
        rows = section.get(kind)
        if not isinstance(rows, list) or len(rows) > 10000:
            raise ValueError("Invalid collection")
        decoded[kind] = tuple(_decode(kind, row) for row in rows)
        keys = [tuple(getattr(row, k) for k in _KEYS[kind]) for row in decoded[kind]]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate records")
    ids = {s.session_id for s in decoded["sessions"]}
    if any(x.session_id not in ids for kind in _MODELS if kind != "sessions" for x in decoded[kind]):
        raise ValueError("Orphan record")
    for row in section["trials"]:
        if "baseline_session_id" in row:
            if row["baseline_session_id"] not in ids:
                raise ValueError("Missing baseline")
            for key in ("base_setup_hash", "candidate_setup_hash"):
                if not isinstance(row.get(key), str) or not re.fullmatch('[0-9a-f]{64}', row[key]):
                    raise ValueError("Invalid setup reference")
    return decoded


class HistoryStore:
    def __init__(self, path=JOURNAL_PATH):
        if not isinstance(path, (str, Path)) or not str(path) or str(path) == ":memory:":
            raise ValueError("A local journal is required")
        self.path = Path(path)
        # No handles are retained and no file is created by construction.

    def _check_path(self):
        if self.path.is_symlink() or (self.path.exists() and self.path.stat().st_size > MAX_BYTES):
            raise ValueError("Invalid journal file")

    def _read(self):
        try:
            with _lock_for(self.path):
                self._check_path()
                if not self.path.exists():
                    decoded = _validated(dict(version=1, trials=[]))
                    decoded["legacy_trials"] = decoded["trials"]
                    return decoded
                read_trials(self.path)  # Preserve the legacy journal contract.
                data = json.loads(self.path.read_text(encoding="utf-8"))
                decoded = _validated(data)
                ids = {s.session_id for s in decoded["sessions"]}
                rows = [r for r in data["trials"] if r.get("kind") in JOURNAL_KINDS and r.get("session_id") in ids]
                decoded["legacy_trials"] = decoded["trials"]
                decoded["trials"] = decoded["trials"] + tuple(_decode("trials", r) for r in rows)
                return decoded
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise HistoryError("Cannot read local session history") from None

    def _mutate(self, action):
        try:
            with _lock_for(self.path):
                self._read()  # Fail closed before update_json can write anything.
                def change(data):
                    if not data and not self.path.exists():
                        data.update(version=1, trials=[])
                    _validated(data)
                    section = data.setdefault(SECTION, _empty())
                    action(section)
                    _validated(data)
                    if len(json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")) + 1 > MAX_BYTES:
                        raise ValueError("Journal full")
                update_json(self.path, change)
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise HistoryError("Cannot save local session history") from None

    def _add(self, kind, value):
        if not isinstance(value, _MODELS[kind]):
            raise TypeError("A validated record is required")
        if kind == "trials":
            self._append_journal(value, "session_trial")
            return
        record = asdict(value)
        self._mutate(lambda section: section[kind].append(record))

    def _append_journal(self, trial, kind, baseline_session_id=None, base_hash="", candidate_hash=""):
        """The single write path for trials: one row in the journal's `trials` list (validated first)."""
        try:
            with _lock_for(self.path):
                read = self._read()
                sessions = {s.session_id: s for s in read["sessions"]}
                if trial.session_id not in sessions or (baseline_session_id and baseline_session_id not in sessions):
                    raise ValueError("Orphan record")
                if any(t.trial_id == trial.trial_id for t in read["trials"]):
                    raise ValueError("Duplicate records")
                for value in (base_hash, candidate_hash):
                    if baseline_session_id and not re.fullmatch("[0-9a-f]{64}", value or ""):
                        raise ValueError("Invalid setup reference")
                base = sessions.get(baseline_session_id) if baseline_session_id else None
                label = " | ".join(x or "—" for x in (base.started_at, base.car.label, base.track.label)) if base else ""
                row = asdict(trial)
                row["changed_internal_keys"] = list(trial.changed_internal_keys)
                row.update(time=datetime.now(timezone.utc).isoformat(), kind=kind, base=label,
                           base_hash=base_hash or "", candidate_hash=candidate_hash or "",
                           change=", ".join(trial.changed_internal_keys))
                if baseline_session_id:
                    row.update(baseline_session_id=baseline_session_id, base_setup_hash=base_hash,
                               candidate_setup_hash=candidate_hash)
                _append_trial(row, self.path)
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise HistoryError("Cannot save local session history") from None

    def add_session(self, session): self._add("sessions", session)
    def add_source(self, source): self._add("sources", source)
    def add_lap(self, lap): self._add("laps", lap)
    def add_note(self, note): self._add("notes", note)
    def add_trial(self, trial): self._add("trials", trial)

    def add_comparison(self, trial, baseline_session_id, base_setup_hash, candidate_setup_hash):
        """Persist the explicit session/setup association in the same journal."""
        if not isinstance(trial, SetupTrial): raise TypeError("A validated trial is required")
        validate_id(baseline_session_id)
        self._append_journal(trial, "comparison", baseline_session_id, base_setup_hash, candidate_setup_hash)

    def get_session(self, session_id):
        validate_id(session_id)
        return next((s for s in self._read()["sessions"] if s.session_id == session_id), None)

    def list_sessions(self, *, limit=50):
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Limit must be between 1 and 500")
        return tuple(sorted(self._read()["sessions"],
                            key=lambda s: (s.started_at or "", s.session_id), reverse=True)[:limit])

    def _list(self, kind, session_id):
        validate_id(session_id)
        return tuple(x for x in self._read()[kind] if x.session_id == session_id)

    def list_sources(self, session_id):
        return tuple(sorted(self._list("sources", session_id), key=lambda x: x.source_key))

    def list_laps(self, session_id):
        return tuple(sorted(self._list("laps", session_id), key=lambda x: x.lap_number))

    def list_notes(self, session_id): return self._list("notes", session_id)
    def list_trials(self, session_id): return self._list("trials", session_id)

    def list_all_trials(self):
        """One bounded read for the UI, rather than reopening for every session."""
        return self._read()["trials"]

    def legacy_trials(self):
        """Rows written before ARCH-FIX-03 in session_history.trials (read-only, shown in the Diary)."""
        return self._read()["legacy_trials"]

    def update_identities(self, session_id, *, car=None, track=None):
        validate_id(session_id)
        if any(x is not None and not isinstance(x, Identity) for x in (car, track)):
            raise TypeError("A validated identity is required")
        result = []
        def change(section):
            for raw in section["sessions"]:
                if raw["session_id"] == session_id:
                    current = _decode("sessions", raw)
                    updated = replace(current, car=car or current.car, track=track or current.track)
                    # Preserve unknown fields, including within identities.
                    if car is not None: raw["car"].update(asdict(car))
                    if track is not None: raw["track"].update(asdict(track))
                    result.append(updated)
                    return
            raise ValueError("Missing session")
        self._mutate(change)
        return result[0]

    def delete_session(self, session_id):
        validate_id(session_id)
        found = []
        def change(section):
            found.append(any(x["session_id"] == session_id for x in section["sessions"]))
            for kind in _MODELS:
                section[kind] = [x for x in section[kind] if x["session_id"] != session_id
                                 and x.get("baseline_session_id") != session_id]
        self._mutate(change)
        return found[0]
