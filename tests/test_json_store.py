"""Tests for core/json_store.py: atomic writes and locked read-modify-write."""

import json
import threading
from unittest import mock

import pytest

from stintoryx.core.json_store import update_json, write_json


def test_write_json_failure_keeps_old_file(tmp_path):
    path = tmp_path / "settings.json"
    write_json(path, {"a": 1})
    with mock.patch("stintoryx.core.json_store.json.dump", side_effect=RuntimeError("crash")):
        with pytest.raises(RuntimeError):
            write_json(path, {"a": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]  # no temp left


def test_update_json_concurrent_writers_keep_both_changes(tmp_path):
    path = tmp_path / "games.json"
    write_json(path, {})

    def bump(key):
        for _ in range(50):
            update_json(path, lambda d: d.__setitem__(key, d.get(key, 0) + 1))

    threads = [threading.Thread(target=bump, args=(k,)) for k in ("game", "vision")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert json.loads(path.read_text(encoding="utf-8")) == {"game": 50, "vision": 50}


def test_update_json_refuses_to_overwrite_corrupt_file(tmp_path):
    path = tmp_path / "games.json"
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        update_json(path, lambda d: d.__setitem__("enabled", True))
    assert path.read_text(encoding="utf-8") == "{broken"
