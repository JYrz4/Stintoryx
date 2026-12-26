"""D2: incremental index of LMU recordings in user-authorized folders (no Qt, no DuckDB here).

* Only folders the user authorized are listed, never recursively, only ``*.duckdb``.
* A file is re-inspected only when its size or modification time changed; inspection
  itself runs in the read-only reader process (stintoryx.sessions.race_catalog_async).
* A file still being written (modified less than SETTLE_S ago, or with a DuckDB ``.wal`` beside
  it) is "pending": it is not inspected until it stops changing, so an incomplete recording is
  never cached as final.
* UI-LAG-01: a file whose recording stopped changing STALLED_S ago but still looks unfinished (an orphan ``.wal`` left
  by a crash, or an empty file) is "stalled": still never inspected, but it no longer keeps the watcher polling every
  few seconds forever.
* The index is only a CACHE: versioned JSON written atomically (stintoryx.core.json_store). The folder
  authorizations are the user's consent and live in SettingsService (race_catalog_folders);
  a damaged index is renamed aside (never deleted) and simply rebuilt from those folders.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from stintoryx.core.json_store import write_json

KIND = "nexo.race_catalog_index"
SCHEMA_VERSION = 1
DEFAULT_INDEX_PATH = USER_DIR / 'data' / "race_catalog_index.json"
ERROR_RETRY_S = 60.0  # retry DATA_ERROR on the next idle polling interval; valid cache stays warm
SETTLE_S = 10.0
STALLED_S = 1800.0  # nothing written to the file or its .wal for 30 min: not a recording in progress
# PRACTICE-COACH-01: version of what the reader (D1/D2: stintoryx.sessions.race_catalog + stintoryx.telemetry.race_duckdb) extracts. An entry
# stored by an older reader is inspected again once, so a reader fix reaches recordings already in the cache.
# Bump it whenever a change in those readers can change an indexed session (2: STINT-01 raised MAX_SAMPLES;
# 3: OFFLINE-TRAMOS-01 stores D1's reason, analysis_reason, for the recording class;
# 4: LONG-READ-01 reads recordings up to 24 h / 2 GB that were rejected before).
READER_VERSION = 4
MAX_FOLDERS = 16
MAX_FILES = 5000
MAX_INDEX_BYTES = 64 * 1024 * 1024
_ENTRY_KEYS = {"size", "mtime_ns", "session", "indexed_at"}


class CatalogIndexError(Exception):
    """Stable code for the UI (folder_invalid, write_failed)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def normalize_folder(folder: str | os.PathLike) -> str:
    """Absolute, resolved directory path; drive roots are refused (too broad to watch)."""
    try:
        path = Path(folder).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        raise CatalogIndexError("folder_invalid") from None
    if not path.is_dir() or path.parent == path:
        raise CatalogIndexError("folder_invalid")
    return str(path)


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


@dataclass
class RefreshPlan:
    inspect: list[tuple[str, int, int]] = field(default_factory=list)   # (path, size, mtime_ns)
    pending: list[str] = field(default_factory=list)                    # still being written
    stalled: list[str] = field(default_factory=list)                    # looks unfinished, unchanged for STALLED_S
    removed: list[str] = field(default_factory=list)
    missing_folders: list[str] = field(default_factory=list)
    truncated: bool = False

    @property
    def changed(self) -> bool:
        return bool(self.inspect or self.removed)


def _valid_entry(entry: object) -> bool:
    return (isinstance(entry, dict) and set(entry) == _ENTRY_KEYS
            and isinstance(entry["size"], int) and not isinstance(entry["size"], bool) and entry["size"] >= 0
            and isinstance(entry["mtime_ns"], int) and not isinstance(entry["mtime_ns"], bool)
            and isinstance(entry["session"], dict) and isinstance(entry["indexed_at"], str))


def _validate(data: object) -> dict[str, dict]:
    if not isinstance(data, dict) or data.get("kind") != KIND or data.get("version") != SCHEMA_VERSION:
        raise ValueError("index_unknown")
    files = data.get("files")
    if (set(data) != {"kind", "version", "files"} or not isinstance(files, dict) or len(files) > MAX_FILES
            or not all(isinstance(k, str) and _valid_entry(v) for k, v in files.items())):
        raise ValueError("index_corrupt")
    return dict(files)


class CatalogIndex:
    """In-memory cache backed by one JSON file; every change is saved atomically."""

    def __init__(self, path: Path | str = DEFAULT_INDEX_PATH):
        self.path = Path(path)
        self.files: dict[str, dict] = {}
        self.existed = False            # an index was on disk (so "new" files can be notified)
        self.recovered_to: Path | None = None
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            if self.path.stat().st_size > MAX_INDEX_BYTES:
                raise ValueError("index_too_large")
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            self.files = _validate(data)
            self.existed = True
        except (OSError, UnicodeError, ValueError, RecursionError):
            self._quarantine()

    def _quarantine(self) -> None:
        """Damaged or foreign file: rename it aside (no deletion) and start from an empty index."""
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for n in range(100):
            target = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}{'-%d' % n if n else ''}.json")
            if not target.exists():
                break
        try:
            self.path.rename(target)
            self.recovered_to = target
        except OSError:
            self.recovered_to = None   # cannot move it: keep it untouched and never write over it
            raise CatalogIndexError("write_failed") from None
        self.files = {}

    def save(self) -> None:
        try:
            write_json(self.path, {"kind": KIND, "version": SCHEMA_VERSION, "files": self.files})
        except OSError:
            raise CatalogIndexError("write_failed") from None

    # -- refresh ----------------------------------------------------------------
    @staticmethod
    def discover(folders: list[str]) -> tuple[list[tuple[str, os.stat_result]], list[str], bool]:
        """(*.duckdb files with their stat, folders that vanished, list truncated?) — no recursion."""
        found, missing, truncated = [], [], False
        for folder in folders[:MAX_FOLDERS]:
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if not entry.name.lower().endswith(".duckdb"):
                            continue
                        try:
                            if not entry.is_file(follow_symlinks=False):
                                continue
                            stat = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if len(found) >= MAX_FILES:
                            truncated = True
                            break
                        found.append((str(Path(entry.path).resolve()), stat))
            except OSError:
                missing.append(folder)
        return sorted(found, key=lambda item: _key(item[0])), missing, truncated

    def plan(self, folders: list[str], now: float | None = None) -> RefreshPlan:
        """What changed in the authorized `folders` since the last index (stat calls only)."""
        now = time.time() if now is None else now
        found, missing, truncated = self.discover(folders)
        plan = RefreshPlan(missing_folders=missing, truncated=truncated)
        seen = set()
        for path, stat in found:
            seen.add(path)
            entry = self.files.get(path)
            # RACE-ENGINEER-03: entries indexed before CarSetup was read are inspected once more.
            stale = entry is not None and (entry["session"].get("reader_version") != READER_VERSION or (
                entry["session"].get("data_status") == "VERIFIED_READY" and "car_setup" not in entry["session"]))
            if (entry is not None and not stale and entry["size"] == stat.st_size
                    and entry["mtime_ns"] == stat.st_mtime_ns):
                retry_due = False
                if entry["session"].get("data_status") == "DATA_ERROR":
                    try:
                        indexed = datetime.fromisoformat(entry["indexed_at"]).timestamp()
                        retry_due = now - indexed >= ERROR_RETRY_S
                    except (ValueError, OverflowError, OSError):
                        retry_due = True
                if not retry_due:
                    continue
            wal = path + ".wal"
            if now - stat.st_mtime < SETTLE_S or stat.st_size == 0 or os.path.exists(wal):
                try:
                    last = max(stat.st_mtime, os.stat(wal).st_mtime)
                except OSError:
                    last = stat.st_mtime
                # being written (or not started): never cached yet; stalled ones only stop the fast polling
                (plan.stalled if now - last >= STALLED_S else plan.pending).append(path)
            else:
                plan.inspect.append((path, stat.st_size, stat.st_mtime_ns))
        # A vanished folder keeps its entries (e.g. an unplugged drive); vanished files go, and
        # so do entries of folders that are no longer authorized.
        missing_keys = {_key(f) for f in missing}
        allowed = {_key(f) for f in folders}
        plan.removed = [p for p in self.files if p not in seen
                        and (_key(str(Path(p).parent)) not in missing_keys
                             or _key(str(Path(p).parent)) not in allowed)]
        return plan

    def apply(self, plan: RefreshPlan, sessions_by_path: dict[str, dict]) -> list[str]:
        """Store inspection results of `plan`; returns the paths that were NOT indexed before."""
        new = []
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for path in plan.removed:
            self.files.pop(path, None)
        for path, size, mtime_ns in plan.inspect:
            session = sessions_by_path.get(_key(path))
            if session is None:
                continue                         # not inspected this time: retried next refresh
            try:
                stat = os.stat(path)
            except OSError:
                continue
            if stat.st_size != size or stat.st_mtime_ns != mtime_ns:
                continue                         # changed while being read: inspect again later
            if path not in self.files:
                new.append(path)
            # Stored with car_setup (even empty): only entries written before RACE-ENGINEER-03 are stale.
            session = {**session, "car_setup": session.get("car_setup") or {}, "reader_version": READER_VERSION}
            self.files[path] = {"size": size, "mtime_ns": mtime_ns, "session": session, "indexed_at": stamp}
        if plan.changed:
            self.save()
        return new

    def sessions(self, folders: list[str] | None = None) -> list[dict]:
        """Indexed sessions (only of `folders` when given), newest file first."""
        allowed = None if folders is None else {_key(f) for f in folders}
        return [{k: v for k, v in entry["session"].items() if k != "reader_version"} for path, entry in
                sorted(self.files.items(), key=lambda item: (-item[1]["mtime_ns"], _key(item[0])))
                if allowed is None or _key(str(Path(path).parent)) in allowed]


def session_key(path: str) -> str:
    """Key to match reader results (file_path as resolved by the reader) to planned paths."""
    return _key(path)
