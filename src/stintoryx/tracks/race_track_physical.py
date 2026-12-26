"""TRACK-3D-INTEGRATION-01: physical circuit tile sets for the 3D viewer (no Qt, no OpenGL).

A tile set is a folder with ``tileset.json`` (provenance card) and TRACK_GLB_V1 tiles read by
stintoryx.tracks.race_track_glb (Astra's importer). Every tile must match the SHA-256 in the card; the
whole set must fit MAX_TRIANGLES (memory budget). Positions are in the physical model's own
frame (metres, Z up). LMU registration is always 'unregistered' here: a card that claims
anything else is rejected, and no car or telemetry position is ever placed on this geometry.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from array import array
from dataclasses import dataclass
from pathlib import Path

from stintoryx.tracks.race_track_glb import ImportFailure, SourceFrame, load_track
from stintoryx.tracks.race_track_scene import VERTEX_FLOATS

from stintoryx.core.paths import APP_DIR, frozen

DEFAULT_DIR = APP_DIR / "data" / "tracks"
CARD = "tileset.json"
CACHE = "vertices.f32"           # TRACK-3D-RECOVERY-01: importer output, reused across loads
CACHE_CARD = "vertices.json"
IMPORTER = Path(__file__).with_name("race_track_glb.py")
MAX_TRIANGLES = 1_000_000        # ~120 MB of expanded vertices (40 B x 3 per triangle), CPU and GPU
MAX_TILES = 256
_FILE = re.compile(r"^tile_\d{3}\.glb$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


class TileSetError(ValueError):
    """Stable reason code only (never a path or file content)."""


@dataclass(frozen=True)
class TileSet:
    folder: Path
    name: str
    circuit_ids: tuple[str, ...]
    model_version: str
    frame: SourceFrame
    provenance: str
    attribution: tuple[str, ...]
    tiles: tuple[tuple[str, str, int], ...]     # (file, sha256, triangles)
    triangles: int
    registration: str = "unregistered"

    def matches(self, circuit: str) -> bool:
        key = (circuit or "").strip().casefold()
        return bool(key) and key in {c.casefold() for c in self.circuit_ids}


@dataclass(frozen=True)
class PhysicalModel:
    """What the GL widget draws and the camera fits: one interleaved buffer and its extent."""
    tileset: TileSet
    vertices: array                              # VERTEX_FLOATS per vertex, GL_TRIANGLES
    triangles: int
    bounds: tuple[tuple[float, float, float], tuple[float, float, float]]
    center: tuple[float, float]
    extent: float
    cameras: tuple = ()                           # no broadcast spots: no car to follow


def _text(value, code):
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise TileSetError(code)
    return value.strip()


def read_tileset(folder: Path) -> TileSet:
    folder = Path(folder)
    try:
        card = json.loads((folder / CARD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise TileSetError("card_unreadable") from None
    if not isinstance(card, dict) or card.get("kind") != "nexo_track_tileset" or card.get("version") != 1 \
            or card.get("contract") != "TRACK_GLB_V1":
        raise TileSetError("card_unsupported")
    if card.get("lmu_registration") != "unregistered":
        raise TileSetError("registration_claim_rejected")   # alignment is never taken from a card
    frame_data = card.get("frame")
    if not isinstance(frame_data, dict):
        raise TileSetError("card_frame")
    try:
        origin = tuple(float(v) for v in frame_data.get("origin_m", (0, 0, 0)))
        frame = SourceFrame(_text(frame_data.get("frame_id"), "card_frame"), _text(card.get("provenance"), "card_provenance"),
                            _text(frame_data.get("vertical_datum"), "card_frame"),
                            float(frame_data.get("meters_per_unit", 1.0)), frame_data.get("up", "Y"), origin)
    except (TypeError, ValueError):
        raise TileSetError("card_frame") from None
    if len(origin) != 3 or not all(math.isfinite(v) for v in origin) or frame.up not in ("Y", "Z"):
        raise TileSetError("card_frame")
    tiles = card.get("tiles")
    if not isinstance(tiles, list) or not 0 < len(tiles) <= MAX_TILES:
        raise TileSetError("card_tiles")
    parsed = []
    for tile in tiles:
        if not isinstance(tile, dict):
            raise TileSetError("card_tiles")
        name, sha, tris = tile.get("file"), tile.get("sha256"), tile.get("triangles")
        if not (isinstance(name, str) and _FILE.match(name) and isinstance(sha, str) and _SHA.match(sha)
                and type(tris) is int and tris > 0):
            raise TileSetError("card_tiles")
        parsed.append((name, sha, tris))
    if len({p[0] for p in parsed}) != len(parsed):
        raise TileSetError("card_tiles")
    total = sum(p[2] for p in parsed)
    if total > MAX_TRIANGLES:
        raise TileSetError("memory_budget")
    circuits = card.get("circuit_ids")
    if not isinstance(circuits, list) or not circuits:
        raise TileSetError("card_identity")
    return TileSet(folder, _text(card.get("name"), "card_identity"),
                   tuple(_text(c, "card_identity") for c in circuits), str(card.get("model_version", "")),
                   frame, frame.provenance,
                   tuple(_text(a, "card_provenance") for a in card.get("attribution") or ()),
                   tuple(parsed), total)


def find_tileset(circuit: str, root: Path = DEFAULT_DIR) -> TileSet | None:
    """The single valid tile set declared for this circuit, or None (invalid sets are skipped)."""
    found = []
    for card in sorted(Path(root).glob(f"*/{CARD}")) if Path(root).is_dir() else ():
        try:
            tileset = read_tileset(card.parent)
        except TileSetError:
            continue
        if tileset.matches(circuit):
            found.append(tileset)
    return found[0] if len(found) == 1 else None


def _cache_key(tileset: TileSet) -> dict:
    """What a cached buffer must have been built from: these exact tiles and this importer."""
    if frozen():
        digest = (APP_DIR / 'assets' / 'track-importer.sha256').read_text(encoding='ascii').strip()
    else:
        digest = hashlib.sha256(IMPORTER.read_bytes()).hexdigest()
    return {"tiles": [list(t) for t in tileset.tiles], "frame": [tileset.frame.frame_id, tileset.frame.up,
            tileset.frame.meters_per_unit, list(tileset.frame.origin_m)], "importer_sha256": digest}


def _read_cache(tileset: TileSet):
    """(vertices, bounds) from a valid cache, else None. Hash-checked, never trusted blindly."""
    try:
        card = json.loads((tileset.folder / CACHE_CARD).read_text(encoding="utf-8"))
        raw = (tileset.folder / CACHE).read_bytes()          # file I/O and hashing release the GIL
        key = _cache_key(tileset)
    except (OSError, ValueError):
        return None
    if not isinstance(card, dict) or card.get("key") != key             or card.get("sha256") != hashlib.sha256(raw).hexdigest()             or len(raw) != tileset.triangles * 3 * VERTEX_FLOATS * 4:
        return None
    vertices = array("f")
    vertices.frombytes(raw)
    lo, hi = card.get("bounds", (None, None))
    return vertices, (tuple(map(float, lo)), tuple(map(float, hi)))


def write_cache(model: "PhysicalModel") -> None:
    """Store the importer output next to the tiles (local data/, gitignored), atomically."""
    tileset = model.tileset
    raw = model.vertices.tobytes()
    tmp = tileset.folder / (CACHE + ".tmp")
    tmp.write_bytes(raw)
    tmp.replace(tileset.folder / CACHE)
    card = {"key": _cache_key(tileset), "sha256": hashlib.sha256(raw).hexdigest(),
            "bounds": [list(model.bounds[0]), list(model.bounds[1])]}
    tmp = tileset.folder / (CACHE_CARD + ".tmp")
    tmp.write_text(json.dumps(card), encoding="utf-8")
    tmp.replace(tileset.folder / CACHE_CARD)


def _model(tileset, vertices, bounds) -> PhysicalModel:
    lo, hi = bounds
    center = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2)
    extent = max(hi[0] - lo[0], hi[1] - lo[1], 1.0)
    return PhysicalModel(tileset, vertices, tileset.triangles, (tuple(lo), tuple(hi)), center, extent)


def load_model(tileset: TileSet, progress=None, cancelled=lambda: False, use_cache: bool = True) -> PhysicalModel:
    """The verified vertex cache when it matches these tiles and importer; otherwise import every
    tile (hash-checked, pure Python: slow and GIL-heavy) and refresh the cache for the next load."""
    if use_cache:
        cached = _read_cache(tileset)
        if cached is not None:
            if progress is not None:
                progress(len(tileset.tiles), len(tileset.tiles))
            return _model(tileset, *cached)
    vertices = array("f")
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    triangles = 0
    for done, (name, sha, expected) in enumerate(tileset.tiles, 1):
        if cancelled():
            raise TileSetError("cancelled")
        try:
            asset = load_track(tileset.folder / name, frame=tileset.frame)
        except ImportFailure as exc:
            raise TileSetError(f"tile_{exc}") from None
        if asset.sha256 != sha:
            raise TileSetError("tile_changed")
        if asset.triangles != expected:
            raise TileSetError("tile_triangles")
        for buf, _colour in asset.batches:
            vertices.extend(buf)
        for k in range(3):
            lo[k], hi[k] = min(lo[k], asset.bounds[0][k]), max(hi[k], asset.bounds[1][k])
        triangles += asset.triangles
        del asset
        if progress is not None:
            progress(done, len(tileset.tiles))
    if len(vertices) != triangles * 3 * VERTEX_FLOATS:
        raise TileSetError("buffer_layout")
    model = _model(tileset, vertices, (lo, hi))
    if use_cache and not frozen():
        try:
            write_cache(model)
        except OSError:
            pass                       # read-only folder: the next load imports again (slower)
    return model
