"""REAL-TRACK-DRIVING-01: converted vehicle models for the 3D viewer (no Qt, no OpenGL).

Each asset folder (data/vehicles/<id>/) holds vertices.f32 (viewer layout, 10 floats per vertex)
and card.json written by scripts/build_vehicle_assets.py. Assets are offered for MANUAL selection
only: their identity is not accredited against the recording, and their licence is shown as given.
"""
from __future__ import annotations

import hashlib
import json
import re
from array import array
from dataclasses import dataclass
from pathlib import Path

from stintoryx.tracks.race_track_scene import VERTEX_FLOATS

from stintoryx.core.paths import APP_DIR

DEFAULT_DIR = APP_DIR / "data" / "vehicles"
_ID = re.compile(r"^[a-z0-9_\-]{1,80}$")
MAX_TRIANGLES = 1_000_000


@dataclass(frozen=True)
class VehicleAsset:
    id: str
    title: str
    author: str
    license: str
    source_url: str
    category: str
    triangles: int
    vertices_sha256: str
    folder: Path

    @property
    def key(self) -> str:
        return "asset:" + self.id


def list_assets(root: Path = DEFAULT_DIR) -> list[VehicleAsset]:
    """Valid cards only, sorted by category then title; broken folders are skipped."""
    out = []
    for card_path in sorted(Path(root).glob("*/card.json")) if Path(root).is_dir() else ():
        try:
            c = json.loads(card_path.read_text(encoding="utf-8"))
            if c.get("kind") != "nexo_vehicle_asset" or c.get("version") != 1 or not _ID.match(c.get("id", "")) \
                    or c["id"] != card_path.parent.name or not 0 < int(c["triangles"]) <= MAX_TRIANGLES:
                continue
            out.append(VehicleAsset(c["id"], str(c["title"]), str(c["author"]), str(c["license"]),
                                    str(c.get("source_url", "")), str(c["category"]), int(c["triangles"]),
                                    str(c["vertices_sha256"]), card_path.parent))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(out, key=lambda a: (a.category, a.title))


def load_vertices(asset: VehicleAsset) -> array:
    """The asset's vertex buffer, hash-checked; raises ValueError if it does not match its card."""
    raw = (asset.folder / "vertices.f32").read_bytes()
    if hashlib.sha256(raw).hexdigest() != asset.vertices_sha256 or len(raw) != asset.triangles * 3 * VERTEX_FLOATS * 4:
        raise ValueError("vehicle_asset_changed")
    vertices = array("f")
    vertices.frombytes(raw)
    return vertices
