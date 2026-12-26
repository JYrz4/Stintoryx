"""D2: incremental catalog index (cache only) of authorized folders (tmp folders, dummy files)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from stintoryx.sessions import race_catalog_index as idx
from stintoryx.sessions.race_catalog_index import CatalogIndex, CatalogIndexError, normalize_folder


def recording(folder: Path, name: str, data: bytes = b"DUCK", age_s: float = 60.0) -> Path:
    path = folder / name
    path.write_bytes(data)
    stamp = time.time() - age_s
    os.utime(path, (stamp, stamp))
    return path


def session(path: Path, status="VERIFIED_READY") -> dict:
    return {"file_path": str(path.resolve()), "file_name": path.name, "data_status": status}


def by_key(*paths):
    return {idx.session_key(str(p.resolve())): session(p) for p in paths}


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "LMU Telemetry"
    root.mkdir()
    return root


def test_folders_are_validated_and_never_drive_roots(tmp_path, folder):
    assert normalize_folder(folder) == str(folder.resolve())
    assert normalize_folder(str(folder) + os.sep) == str(folder.resolve())
    for bad in (tmp_path / "missing", Path(folder.anchor), recording(folder, "x.duckdb")):
        with pytest.raises(CatalogIndexError) as exc:
            normalize_folder(bad)
        assert exc.value.code == "folder_invalid"
    CatalogIndex(tmp_path / "index.json")
    assert not (tmp_path / "index.json").exists()                     # reading never creates it


def test_plan_is_incremental_non_recursive_and_waits_for_files_being_written(tmp_path, folder):
    old = recording(folder, "Fuji_P_1.duckdb")
    fresh = recording(folder, "Fuji_R_2.duckdb", age_s=1.0)            # LMU still writing it
    recording(folder, "Spa_P_3.duckdb", data=b"")
    recording(folder, "notes.txt")
    (folder / "sub").mkdir()
    recording(folder / "sub", "Hidden.duckdb")                          # subfolders are not explored
    folders = [normalize_folder(folder)]
    index = CatalogIndex(tmp_path / "index.json")
    plan = index.plan(folders)
    assert [Path(p).name for p, _, _ in plan.inspect] == ["Fuji_P_1.duckdb"]
    assert sorted(Path(p).name for p in plan.pending) == ["Fuji_R_2.duckdb", "Spa_P_3.duckdb"]
    assert index.apply(plan, by_key(old)) == [str(old.resolve())]
    assert index.plan(folders).inspect == []                            # unchanged: not re-read
    os.utime(fresh, (time.time() - 60, time.time() - 60))
    assert [Path(p).name for p, _, _ in index.plan(folders).inspect] == ["Fuji_R_2.duckdb"]
    old.write_bytes(b"DUCKDB GREW")                                     # size change -> inspect again
    os.utime(old, (time.time() - 60, time.time() - 60))
    plan = index.plan(folders)
    assert str(old.resolve()) in [p for p, _, _ in plan.inspect]
    assert index.apply(plan, by_key(old, fresh)) == [str(fresh.resolve())]   # only fresh is new


def test_changed_during_read_removed_files_missing_and_deauthorized_folders(tmp_path, folder):
    a, b = recording(folder, "a.duckdb"), recording(folder, "b.duckdb")
    folders = [normalize_folder(folder)]
    index = CatalogIndex(tmp_path / "index.json")
    plan = index.plan(folders)
    a.write_bytes(b"CHANGED WHILE READING")                            # stat differs from the plan
    index.apply(plan, by_key(a, b))
    assert list(index.files) == [str(b.resolve())]
    b.unlink()
    plan = index.plan(folders)
    assert plan.removed == [str(b.resolve())]
    index.apply(plan, {})
    assert index.files == {}
    other = tmp_path / "USB"
    other.mkdir()
    c = recording(other, "c.duckdb")
    folders.append(normalize_folder(other))
    index.apply(index.plan(folders), by_key(c))
    kept = dict(index.files)
    c.unlink()
    other.rmdir()                                                       # drive unplugged
    plan = index.plan(folders)
    assert plan.missing_folders == [str(other.resolve())] and plan.removed == []
    assert index.files == kept and [s["file_name"] for s in index.sessions(folders)] == ["c.duckdb"]
    plan = index.plan(folders[:1])                                      # de-authorized: entries go
    assert plan.removed == [str(c.resolve())]
    index.apply(plan, {})
    assert index.files == {} and index.sessions(folders[:1]) == []


def test_index_persists_and_damaged_index_is_moved_aside(tmp_path, folder):
    path = tmp_path / "race_catalog_index.json"
    a = recording(folder, "a.duckdb")
    folders = [normalize_folder(folder)]
    index = CatalogIndex(path)
    index.apply(index.plan(folders), by_key(a))
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["kind"] == idx.KIND and doc["version"] == 1 and set(doc) == {"kind", "version", "files"}
    assert list(doc["files"]) == [str(a.resolve())]                    # a cache: no consent stored here
    again = CatalogIndex(path)
    assert again.existed and again.files == index.files
    for content in ("{broken", '{"kind": "other"}', json.dumps({**doc, "files": {"x": {"size": "1"}}})):
        path.write_text(content, encoding="utf-8")
        recovered = CatalogIndex(path)
        assert recovered.recovered_to is not None and recovered.recovered_to.read_text(encoding="utf-8") == content
        assert recovered.files == {} and not path.exists()
        recovered.recovered_to.unlink()


def test_failed_atomic_write_keeps_the_previous_index(tmp_path, folder, monkeypatch):
    path = tmp_path / "index.json"
    folders = [normalize_folder(folder)]
    index = CatalogIndex(path)
    a = recording(folder, "a.duckdb")
    index.apply(index.plan(folders), by_key(a))
    before = path.read_bytes()

    def fail(*_):
        raise OSError("disk full")
    monkeypatch.setattr("stintoryx.core.json_store.os.replace", fail)
    b = recording(folder, "b.duckdb")
    with pytest.raises(CatalogIndexError) as exc:
        index.apply(index.plan(folders), by_key(b))
    assert exc.value.code == "write_failed" and path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["LMU Telemetry", "index.json"]
