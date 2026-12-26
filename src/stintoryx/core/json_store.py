"""Stintoryx — core/json_store.py

Crash-safe JSON file writes shared by every service that persists config.

- `write_json(path, data)`: write to a temp file, then swap it in with
  `os.replace`, so a crash mid-save never leaves a half-written file.
- `update_json(path, change)`: read-modify-write under a per-file lock, so two
  services sharing one file (e.g. games.json) never undo each other's change.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    key = os.path.normcase(str(Path(path).resolve()))
    with _locks_guard:
        return _locks.setdefault(key, threading.RLock())


def write_json(path: Path, data: Any, *, indent: int = 2, ensure_ascii: bool = False) -> None:
    """Write `data` as JSON atomically. Raises on failure; the old file stays intact."""
    path = Path(path)
    with _lock_for(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.stem}-", suffix=".tmp", delete=False,
            ) as f:
                temp_name = f.name
                json.dump(data, f, indent=indent, ensure_ascii=ensure_ascii)
                f.write("\n")
            os.replace(temp_name, path)
        finally:
            if temp_name and os.path.exists(temp_name):
                os.unlink(temp_name)


def update_json(path: Path, change: Callable[[dict], None]) -> dict:
    """Load the JSON object at `path` (or {}), apply `change` in place, save atomically.

    Raises json.JSONDecodeError for corrupt files and ValueError for a non-object
    root. Neither failure invokes the callback nor overwrites the original.
    """
    path = Path(path)
    with _lock_for(path):
        data: dict = {}
        if path.exists():
            loaded = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(loaded, dict):
                raise ValueError("JSON root must be an object")
            data = loaded
        change(data)
        write_json(path, data)
        return data
