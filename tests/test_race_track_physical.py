"""TRACK-3D-INTEGRATION-01: physical tile sets — integrity, budget, no alignment claims, tiler output."""
from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import pytest

from stintoryx.tracks import race_track_physical as ph
from stintoryx.tracks.race_track_glb import load_track, SourceFrame

FIXTURE = Path(__file__).parent / "fixtures" / "track_glb" / "track_v1_8.glb"


def make_set(folder: Path, *, count=1, registration="unregistered", circuit="Fuji Speedway", **card):
    folder.mkdir(parents=True)
    entries = []
    for i in range(count):
        name = f"tile_{i:03d}.glb"
        raw = FIXTURE.read_bytes()
        (folder / name).write_bytes(raw)
        entries.append({"file": name, "sha256": hashlib.sha256(raw).hexdigest(), "triangles": 8})
    data = {"kind": "nexo_track_tileset", "version": 1, "contract": "TRACK_GLB_V1", "name": "Test set",
            "circuit_ids": [circuit], "model_version": "1.0", "provenance": "synthetic test geometry",
            "attribution": ["own"], "lmu_registration": registration,
            "frame": {"frame_id": "local", "up": "Y", "meters_per_unit": 1.0, "origin_m": [0, 0, 0],
                      "vertical_datum": "synthetic"}, "tiles": entries}
    data.update(card)
    (folder / ph.CARD).write_text(json.dumps(data), encoding="utf-8")
    return folder


def test_valid_set_loads_into_one_hash_checked_buffer(tmp_path):
    root = tmp_path / "tracks"
    make_set(root / "fuji", count=3)
    tileset = ph.find_tileset("  fuji speedway ", root)
    assert tileset is not None and tileset.triangles == 24 and tileset.registration == "unregistered"
    seen = []
    model = ph.load_model(tileset, progress=lambda done, total: seen.append((done, total)))
    assert model.triangles == 24 and len(model.vertices) == 24 * 3 * 10
    assert seen[-1] == (3, 3) and model.extent > 0 and model.cameras == ()
    assert ph.find_tileset("Sebring", root) is None


@pytest.mark.parametrize("change, code", [
    ({"lmu_registration": "registered"}, "registration_claim_rejected"),   # never taken from a card
    ({"contract": "OTHER"}, "card_unsupported"),
    ({"frame": {"frame_id": "x", "vertical_datum": "y", "up": "Q"}}, "card_frame"),
    ({"tiles": [{"file": "../x.glb", "sha256": "0" * 64, "triangles": 8}]}, "card_tiles"),
    ({"tiles": [{"file": "tile_000.glb", "sha256": "0" * 64, "triangles": ph.MAX_TRIANGLES + 1}]}, "memory_budget"),
])
def test_invalid_cards_are_rejected_with_a_reason(tmp_path, change, code):
    folder = make_set(tmp_path / "set", **change)
    with pytest.raises(ph.TileSetError, match=code):
        ph.read_tileset(folder)
    assert ph.find_tileset("Fuji Speedway", tmp_path) is None


def test_changed_or_missing_tiles_and_cancellation_never_load(tmp_path):
    folder = make_set(tmp_path / "set", count=2)
    tileset = ph.read_tileset(folder)
    raw = bytearray((folder / "tile_001.glb").read_bytes())
    raw[-1] ^= 1                                       # same size, different content
    (folder / "tile_001.glb").write_bytes(bytes(raw))
    with pytest.raises(ph.TileSetError, match="tile_changed|tile_"):
        ph.load_model(tileset)
    with pytest.raises(ph.TileSetError, match="cancelled"):
        ph.load_model(tileset, cancelled=lambda: True)
    (folder / "tile_000.glb").unlink()
    with pytest.raises(ph.TileSetError, match="tile_read_failed"):
        ph.load_model(tileset)


def test_second_load_uses_the_verified_cache_and_stale_caches_are_ignored(tmp_path, monkeypatch):
    folder = make_set(tmp_path / "set", count=2)
    tileset = ph.read_tileset(folder)
    first = ph.load_model(tileset)
    assert (folder / ph.CACHE).exists() and (folder / ph.CACHE_CARD).exists()

    def no_import(*_a, **_k):
        raise AssertionError("the importer must not run when the cache is valid")
    monkeypatch.setattr(ph, "load_track", no_import)
    cached = ph.load_model(tileset)
    assert cached.vertices == first.vertices and cached.bounds == first.bounds
    raw = bytearray((folder / ph.CACHE).read_bytes())
    raw[0] ^= 1                                                   # tampered cache: hash mismatch
    (folder / ph.CACHE).write_bytes(bytes(raw))
    with pytest.raises(AssertionError, match="importer must not run"):
        ph.load_model(tileset)                                    # falls back to a real import
    monkeypatch.undo()
    assert ph.load_model(tileset).vertices == first.vertices      # and rebuilds the cache
    card = json.loads((folder / ph.CACHE_CARD).read_text())
    card["key"]["importer_sha256"] = "0" * 64                     # another importer version
    (folder / ph.CACHE_CARD).write_text(json.dumps(card))
    assert ph._read_cache(tileset) is None
