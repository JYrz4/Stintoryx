"""RE-TRACK-REFERENCE-V2.1: manual spatial references saved by the user (offline JSON, no Qt).

A manual reference keeps the raw game-frame positions (degrees) of one recorded span, so it can
be projected into any later recording's frame, plus its provenance (file, SHA-256, GPS span,
lap uid) and its D1 tier at save time. It may be invalid for time comparison: that is recorded,
never upgraded. The file is versioned and validated; writes are atomic (stintoryx.core.json_store); an
unreadable or foreign file is never overwritten — writes are refused until it is moved aside.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
import math
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from stintoryx.core.json_store import update_json

KIND = "nexo.track_references"
SCHEMA_VERSION = 1
DEFAULT_PATH = USER_DIR / 'data' / "race_track_references.json"
MAX_REFERENCES = 200
MAX_POINTS = 20_000
MAX_NAME = 80
MAX_FILE_BYTES = 32 * 1024 * 1024
TIERS = ("verified", "plausible", "ambiguous", "not_eligible", "none")
_KEYS = {"id", "name", "created_at", "identity", "provenance", "hz", "latitude", "longitude", "times", "lap_dist"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class ReferenceStoreError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ManualReference:
    id: str
    name: str
    created_at: str
    identity: dict          # circuit, layout, car (declared; '' when absent)
    provenance: dict        # file_name, file_sha256, gps_start_s, gps_end_s, lap_uid, d1_status, recorded_lap_time_s
    hz: float
    latitude: tuple
    longitude: tuple
    times: tuple            # seconds from the span start
    lap_dist: tuple         # m or None per point

    def spatial(self):
        """build_track-compatible payload (times relative; measured tick basis kept)."""
        return {"status": "ready", "latitude": list(self.latitude), "longitude": list(self.longitude),
                "hz": self.hz, "times": list(self.times), "time_basis": "reference_tick_by_rate",
                "phase_uncertainty_s": 1.0 / self.hz}


def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _text(v, limit=256):
    return isinstance(v, str) and len(v) <= limit and not _CONTROL.search(v)


def _validate_item(item):
    if not isinstance(item, dict) or set(item) != _KEYS:
        raise ValueError
    name = item["name"]
    if not (_text(name, MAX_NAME) and name.strip()) or not _text(item["id"], 64) or not _text(item["created_at"], 40):
        raise ValueError
    datetime.fromisoformat(item["created_at"])
    ident, prov = item["identity"], item["provenance"]
    if not isinstance(ident, dict) or set(ident) != {"circuit", "layout", "car"} or not all(_text(v) for v in ident.values()):
        raise ValueError
    if (not isinstance(prov, dict) or set(prov) != {"file_name", "file_sha256", "gps_start_s", "gps_end_s",
                                                    "lap_uid", "d1_status", "recorded_lap_time_s"}
            or not _text(prov["file_name"]) or not _text(prov["file_sha256"], 64) or prov["d1_status"] not in TIERS
            or not (prov["lap_uid"] is None or _text(prov["lap_uid"], 200))
            or not all(prov[k] is None or _finite(prov[k]) for k in ("gps_start_s", "gps_end_s", "recorded_lap_time_s"))):
        raise ValueError
    n = len(item["latitude"])
    if (not _finite(item["hz"]) or item["hz"] <= 0 or not 2 <= n <= MAX_POINTS
            or not all(len(item[k]) == n for k in ("longitude", "times", "lap_dist"))
            or not all(_finite(v) for k in ("latitude", "longitude", "times") for v in item[k])
            or not all(v is None or _finite(v) for v in item["lap_dist"])):
        raise ValueError
    return ManualReference(item["id"], name.strip(), item["created_at"], dict(ident), dict(prov), float(item["hz"]),
                           tuple(item["latitude"]), tuple(item["longitude"]), tuple(item["times"]),
                           tuple(item["lap_dist"]))


def _validate(data):
    if data == {}:
        return []
    if not isinstance(data, dict):
        raise ReferenceStoreError("corrupt")
    if data.get("kind") != KIND:
        raise ReferenceStoreError("unknown_file")
    if isinstance(data.get("version"), int) and data["version"] > SCHEMA_VERSION:
        raise ReferenceStoreError("unsupported_version")
    refs = data.get("references")
    if set(data) != {"kind", "version", "references"} or data.get("version") != SCHEMA_VERSION or not isinstance(refs, list):
        raise ReferenceStoreError("corrupt")
    if len(refs) > MAX_REFERENCES:
        raise ReferenceStoreError("too_many")
    out, ids = [], set()
    for item in refs:
        try:
            ref = _validate_item(item)
        except (ValueError, TypeError, KeyError):
            raise ReferenceStoreError("corrupt") from None
        if ref.id in ids:
            raise ReferenceStoreError("corrupt")
        ids.add(ref.id)
        out.append(ref)
    return out


def _document(refs):
    return {"kind": KIND, "version": SCHEMA_VERSION, "references": [
        {"id": r.id, "name": r.name, "created_at": r.created_at, "identity": r.identity, "provenance": r.provenance,
         "hz": r.hz, "latitude": list(r.latitude), "longitude": list(r.longitude), "times": list(r.times),
         "lap_dist": list(r.lap_dist)} for r in refs]}


class ReferenceStore:
    def __init__(self, path=DEFAULT_PATH):
        self.path = Path(path)

    def references(self):
        try:
            if not self.path.exists():
                return []
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise ReferenceStoreError("too_large")
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ReferenceStoreError("corrupt") from None
        except OSError:
            raise ReferenceStoreError("unreadable") from None
        if data == {}:
            raise ReferenceStoreError("unknown_file")
        return _validate(data)

    def for_place(self, circuit, layout):
        """References whose declared circuit and layout equal these (missing never matches)."""
        def same(a, b):
            return bool(a.strip()) and bool(b.strip()) and a.strip().casefold() == b.strip().casefold()
        return [r for r in self.references()
                if same(r.identity["circuit"], circuit or "") and same(r.identity["layout"], layout or "")]

    def add(self, name, *, identity, provenance, hz, latitude, longitude, times, lap_dist):
        """Validate and append one reference atomically; returns it. The file is never repaired."""
        item = {"id": uuid.uuid4().hex, "name": name.strip() if isinstance(name, str) else name,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "identity": dict(identity), "provenance": dict(provenance), "hz": hz,
                "latitude": list(latitude), "longitude": list(longitude), "times": list(times),
                "lap_dist": list(lap_dist)}
        try:
            ref = _validate_item(item)
        except (ValueError, TypeError, KeyError):
            raise ReferenceStoreError("invalid_reference") from None
        if self.path.exists() and self.path.stat().st_size > MAX_FILE_BYTES:
            raise ReferenceStoreError("too_large")

        def change(data):
            if data == {} and self.path.exists():
                raise ReferenceStoreError("unknown_file")
            refs = _validate(data)
            if len(refs) >= MAX_REFERENCES:
                raise ReferenceStoreError("too_many")
            data.clear()
            data.update(_document(refs + [ref]))
        try:
            update_json(self.path, change)
        except ReferenceStoreError:
            raise
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            raise ReferenceStoreError("corrupt") from None
        except OSError:
            raise ReferenceStoreError("write_failed") from None
        return ref


def decimate(indices, points, min_step_m=0.5, limit=MAX_POINTS):
    """Indices kept so consecutive kept points are >= min_step_m apart (ends kept), at most `limit`."""
    if not indices:
        return []
    kept = [0]
    for k in range(1, len(indices)):
        (ax, ay), (bx, by) = points[kept[-1]], points[k]
        if math.hypot(bx - ax, by - ay) >= min_step_m:
            kept.append(k)
    if kept[-1] != len(indices) - 1:
        kept.append(len(indices) - 1)
    if len(kept) > limit:
        step = len(kept) / limit
        kept = [kept[int(i * step)] for i in range(limit - 1)] + [kept[-1]]
    return [indices[k] for k in kept]
