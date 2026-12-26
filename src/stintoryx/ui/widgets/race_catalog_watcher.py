"""D2: watches user-authorized LMU recording folders and keeps the catalog index current.

Folder authorizations are the user's consent and are persisted by SettingsService
(``race_catalog_folders``); the index is only a rebuildable cache.
The GUI thread only lists folders and compares size/mtime (stintoryx.sessions.race_catalog_index);
DuckDB files are opened exclusively by the read-only reader process (CatalogReader).
Nothing is ever opened, analysed or played automatically: new recordings are announced
through ``new_sessions`` and the user decides what to load.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from stintoryx.sessions.race_catalog import RealSessionInfo
from stintoryx.sessions.race_catalog_index import (DEFAULT_INDEX_PATH, MAX_FOLDERS, CatalogIndex, CatalogIndexError,
                                     normalize_folder, session_key)
from stintoryx.core.settings_service import SettingsSaveError

FOLDERS_KEY = "race_catalog_folders"
from stintoryx.ui.i18n import current_language
from stintoryx.ui.widgets.race_catalog_worker import CatalogReader


def _sessions(dicts) -> list[RealSessionInfo]:
    out = []
    for item in dicts:
        try:
            out.append(RealSessionInfo.from_dict(item))
        except (KeyError, TypeError, ValueError):
            continue          # an entry the current code cannot read is skipped, not fatal
    return out


class CatalogWatcher(QObject):
    sessions_changed = Signal(object)   # list[RealSessionInfo] of all authorized folders
    new_sessions = Signal(object)       # list[RealSessionInfo] that appeared since the last index
    state_changed = Signal(str, object)  # state code, details dict

    DEBOUNCE_MS = 1500
    POLL_PENDING_MS = 5000               # a recording is being written: look again soon
    POLL_IDLE_MS = 60000                 # fallback when the OS sends no folder notification

    def __init__(self, settings, index_path: Path | str = DEFAULT_INDEX_PATH, parent=None, reader=None):
        super().__init__(parent)
        self.settings = settings
        self.error: str | None = None
        try:
            self.index = CatalogIndex(index_path)
        except CatalogIndexError as exc:   # damaged index that cannot even be moved aside
            self.index, self.error = None, exc.code
        self.recovered_to = self.index.recovered_to if self.index else None
        # First indexing of a folder is a baseline, not a stream of "new session" notices.
        self._quiet = set() if self.index is not None and self.index.existed else {"*"}
        self._reader = reader or CatalogReader(self)
        self._reader.finished.connect(self._on_finished)
        self._reader.failed.connect(self._on_failed)
        self._fs = QFileSystemWatcher(self)
        self._fs.directoryChanged.connect(self._schedule)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.timeout.connect(self.refresh)
        self._poll = QTimer(self)
        self._poll.setSingleShot(True)
        self._poll.timeout.connect(self.refresh)
        self._plan = None
        self._request = None
        self._again = False
        self.pending: list[str] = []

    # -- folders ------------------------------------------------------------------
    def folders(self) -> list[str]:
        return list(self.settings.get(FOLDERS_KEY) or [])

    def _store_folders(self, folders: list[str]) -> None:
        try:
            self.settings.set(FOLDERS_KEY, folders)
        except SettingsSaveError:
            raise CatalogIndexError("settings_failed") from None   # consent not stored: not watched
        if self.settings.get(FOLDERS_KEY) != folders:
            raise CatalogIndexError("settings_failed")

    def add_folder(self, folder) -> str:
        path = normalize_folder(folder)
        current = self.folders()
        if any(session_key(f) == session_key(path) for f in current):
            return path
        if len(current) >= MAX_FOLDERS:
            raise CatalogIndexError("folder_limit")
        self._store_folders(current + [path])
        self._quiet.add(session_key(path))
        self._sync_watch()
        self.refresh()
        return path

    def remove_folder(self, folder: str) -> None:
        self._store_folders([f for f in self.folders() if session_key(f) != session_key(folder)])
        self._sync_watch()
        self.sessions_changed.emit(self.sessions())
        self.refresh()

    def _sync_watch(self) -> None:
        current = set(self._fs.directories())
        wanted = {f for f in self.folders() if Path(f).is_dir()}
        if current - wanted:
            self._fs.removePaths(list(current - wanted))
        if wanted - current:
            self._fs.addPaths(sorted(wanted - current))

    # -- refresh ------------------------------------------------------------------
    def sessions(self) -> list[RealSessionInfo]:
        return _sessions(self.index.sessions(self.folders())) if self.index else []

    def start(self) -> None:
        self._sync_watch()
        self.sessions_changed.emit(self.sessions())
        if self.recovered_to is not None:
            self.state_changed.emit("recovered", {"file": self.recovered_to.name})
        elif self.error:
            self.state_changed.emit("error", {"code": self.error})
        self.refresh()

    def stop(self) -> None:
        for timer in (self._debounce, self._poll):
            timer.stop()
        self._reader.cancel(silent=True)

    def _schedule(self, *_):
        self._debounce.start(self.DEBOUNCE_MS)

    @property
    def scanning(self) -> bool:
        return self._request is not None

    def refresh(self) -> None:
        if self.index is None:
            return
        if self._request is not None:
            self._again = True        # one more pass after the read in flight
            return
        self._poll.stop()
        plan = self.index.plan(self.folders())
        self.pending = list(plan.pending)
        if plan.missing_folders:
            self.state_changed.emit("missing_folders", {"folders": plan.missing_folders})
        if plan.inspect:
            self._plan = plan
            self._request = self._reader.start({
                "mode": "scan", "files": [p for p, _, _ in plan.inspect], "directory": None,
                "default_dir": False, "language": current_language(),
            }, item_count=len(plan.inspect))
            self.state_changed.emit("scanning", {"count": len(plan.inspect)})
            return
        if plan.removed:
            self._store(plan, {})
        self._settled()

    def _settled(self) -> None:
        if not self.pending:
            self._quiet.clear()        # baseline done: from now on new files are announced
        if self.pending:
            self.state_changed.emit("pending", {"count": len(self.pending)})
        elif self.error is None:
            self.state_changed.emit("idle", {"files": len(self.index.files) if self.index else 0})
        self._poll.start(self.POLL_PENDING_MS if self.pending else self.POLL_IDLE_MS)

    def _store(self, plan, by_path) -> list[str]:
        try:
            new = self.index.apply(plan, by_path)
            self.error = None
        except CatalogIndexError as exc:
            self.error = exc.code              # memory is current; the file keeps its last good state
            self.state_changed.emit("error", {"code": exc.code})
            new = []
        self.sessions_changed.emit(self.sessions())
        return new

    def _on_finished(self, request_id, items):
        if request_id != self._request:
            return
        plan, self._plan, self._request = self._plan, None, None
        by_path = {session_key(i["session"].get("file_path", "")): i["session"]
                   for i in items if i.get("type") == "session" and isinstance(i.get("session"), dict)}
        new_paths = self._store(plan, by_path)
        loud = [p for p in new_paths
                if "*" not in self._quiet and session_key(str(Path(p).parent)) not in self._quiet]
        fresh = [s for s in _sessions(by_path.get(session_key(p)) for p in loud)
                 if s.data_status == "VERIFIED_READY"]
        if fresh:
            self.new_sessions.emit(fresh)
        self._finish_pass()

    def _on_failed(self, request_id, reason):
        if request_id != self._request:
            return
        self._plan, self._request = None, None
        self.state_changed.emit("error", {"code": reason})   # index untouched; retried on next poll
        self._finish_pass()

    def _finish_pass(self):
        if self._again:
            self._again = False
            self.refresh()
        else:
            self._settled()
