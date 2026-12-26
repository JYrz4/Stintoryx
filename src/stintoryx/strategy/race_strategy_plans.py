"""STRATEGY-UX-02: offline library of pre-race strategy plans (no Qt).

Only the form inputs are stored, never results: a plan is recalculated with the
current engine every time it is opened or compared, so nothing stale is shown
as valid. The file is versioned JSON, written atomically through
stintoryx.core.json_store. A file this module does not fully understand (corrupt, foreign
or from a newer version) is never overwritten: writes are refused until the
user moves it aside with `quarantine()`, which renames it and deletes nothing.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from stintoryx.core.json_store import update_json

KIND = "nexo.strategy_plans"
SCHEMA_VERSION = 1
DEFAULT_PATH = USER_DIR / 'data' / "strategy_plans.json"
MAX_PLANS = 500
MAX_NAME = 80
MAX_VALUE = 64
MAX_FILE_BYTES = 2 * 1024 * 1024

TEXT_INPUTS = (
    "circuit", "race_laps", "duration_minutes", "average_lap_seconds",
    "fuel_l_per_lap", "fuel_stint_budget_l", "fuel_reserve_l",
    "safety_laps", "formation_laps", "tyre_stint_limit_laps",
    "nrg_pct_per_lap", "nrg_stint_budget_pct", "nrg_reserve_pct",
    "fuel_better_pct", "fuel_worse_pct", "nrg_better_pct", "nrg_worse_pct",
)
CHOICE_INPUTS = {
    "race_mode": ("laps", "duration"),
    "nrg_status": ("unknown", "not_applicable", "confirmed"),
    "fuel_source": ("manual", "measured", "estimated"),
    "lap_source": ("manual", "measured", "estimated"),
}
INPUT_KEYS = TEXT_INPUTS + tuple(CHOICE_INPUTS)
_PLAN_KEYS = {"id", "name", "created_at", "updated_at", "inputs"}
_ID = re.compile(r"[0-9a-f]{32}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class PlanStoreError(Exception):
    """Stable code for the UI; the file on disk is untouched when it is raised."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    created_at: str          # ISO 8601, UTC
    updated_at: str
    inputs: Mapping[str, str]

    @property
    def circuit(self) -> str:
        return self.inputs.get("circuit", "").strip()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_name(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise PlanStoreError("name_required")
    name = name.strip()
    if len(name) > MAX_NAME:
        raise PlanStoreError("name_too_long")
    if _CONTROL.search(name):
        raise PlanStoreError("name_invalid")
    return name


def clean_inputs(inputs: Mapping[str, object]) -> dict[str, str]:
    """Allowlisted form inputs as strings; anything else is rejected, not dropped."""
    if not isinstance(inputs, Mapping) or not set(inputs) <= set(INPUT_KEYS):
        raise PlanStoreError("invalid_inputs")
    clean = {}
    for key, value in inputs.items():
        if not isinstance(value, str) or len(value) > MAX_VALUE or _CONTROL.search(value):
            raise PlanStoreError("invalid_inputs")
        if key in CHOICE_INPUTS and value not in CHOICE_INPUTS[key]:
            raise PlanStoreError("invalid_inputs")
        clean[key] = value
    return clean


def _timestamp(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError
    return value


def _validate(data: object) -> list[Plan]:
    """Whole-document schema check. Raises PlanStoreError; never repairs silently."""
    if data == {}:  # missing file, as loaded by update_json
        return []
    if not isinstance(data, dict):
        raise PlanStoreError("corrupt")
    if data.get("kind") != KIND:
        raise PlanStoreError("unknown_file")
    version = data.get("version")
    if isinstance(version, int) and not isinstance(version, bool) and version > SCHEMA_VERSION:
        raise PlanStoreError("unsupported_version")
    plans = data.get("plans")
    if version != SCHEMA_VERSION or set(data) != {"kind", "version", "plans"} or not isinstance(plans, list):
        raise PlanStoreError("corrupt")
    if len(plans) > MAX_PLANS:
        raise PlanStoreError("too_many")
    result, ids, names = [], set(), set()
    for item in plans:
        try:
            if not isinstance(item, dict) or set(item) != _PLAN_KEYS:
                raise ValueError
            if not isinstance(item["id"], str) or not _ID.fullmatch(item["id"]):
                raise ValueError
            plan = Plan(item["id"], clean_name(item["name"]), _timestamp(item["created_at"]),
                        _timestamp(item["updated_at"]), clean_inputs(item["inputs"]))
        except (ValueError, TypeError, PlanStoreError):
            raise PlanStoreError("corrupt") from None
        if plan.id in ids or plan.name.casefold() in names:
            raise PlanStoreError("corrupt")
        ids.add(plan.id)
        names.add(plan.name.casefold())
        result.append(plan)
    return result


def _document(plans: list[Plan]) -> dict:
    return {"kind": KIND, "version": SCHEMA_VERSION, "plans": [
        {"id": p.id, "name": p.name, "created_at": p.created_at,
         "updated_at": p.updated_at, "inputs": dict(p.inputs)} for p in plans]}


def differing_inputs(a: Mapping[str, str], b: Mapping[str, str]) -> tuple[str, ...]:
    """Input keys whose values differ (a decimal comma equals a decimal point)."""
    def norm(m: Mapping[str, str], k: str) -> str:
        return m.get(k, "").strip().replace(",", ".").casefold()
    return tuple(k for k in INPUT_KEYS if norm(a, k) != norm(b, k))


class PlanStore:
    def __init__(self, path: Path | str = DEFAULT_PATH):
        self.path = Path(path)

    # -- reading ----------------------------------------------------------------
    def _check_size(self) -> None:
        try:
            if self.path.exists() and self.path.stat().st_size > MAX_FILE_BYTES:
                raise PlanStoreError("too_large")
        except OSError:
            raise PlanStoreError("unreadable") from None

    def plans(self) -> list[Plan]:
        self._check_size()
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise PlanStoreError("corrupt") from None
        except OSError:
            raise PlanStoreError("unreadable") from None
        if data == {}:
            raise PlanStoreError("unknown_file")
        return _validate(data)

    def list_plans(self, query: str = "") -> list[Plan]:
        """Most recently updated first; `query` matches name or circuit."""
        needle = query.strip().casefold()
        found = [p for p in self.plans()
                 if not needle or needle in p.name.casefold() or needle in p.circuit.casefold()]
        return sorted(found, key=lambda p: p.updated_at, reverse=True)

    def get(self, plan_id: str) -> Plan:
        for plan in self.plans():
            if plan.id == plan_id:
                return plan
        raise PlanStoreError("not_found")

    def find_by_name(self, name: str) -> Plan | None:
        key = name.strip().casefold()
        return next((p for p in self.plans() if p.name.casefold() == key), None)

    # -- writing ----------------------------------------------------------------
    def _mutate(self, change) -> Plan | None:
        """Re-read, validate, change and write atomically; any failure leaves the file as it was."""
        self._check_size()
        out: list[Plan | None] = [None]

        def apply(data: dict) -> None:
            if data == {} and self.path.exists():
                raise PlanStoreError("unknown_file")  # an existing `{}` is not ours to claim
            plans = _validate(data)
            out[0] = change(plans)
            if len(plans) > MAX_PLANS:
                raise PlanStoreError("too_many")
            data.clear()
            data.update(_document(plans))

        try:
            update_json(self.path, apply)
        except PlanStoreError:
            raise
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            raise PlanStoreError("corrupt") from None
        except OSError:
            raise PlanStoreError("write_failed") from None
        return out[0]

    @staticmethod
    def _index(plans: list[Plan], plan_id: str) -> int:
        for i, plan in enumerate(plans):
            if plan.id == plan_id:
                return i
        raise PlanStoreError("not_found")

    @staticmethod
    def _check_free(plans: list[Plan], name: str, except_id: str | None = None) -> None:
        if any(p.name.casefold() == name.casefold() and p.id != except_id for p in plans):
            raise PlanStoreError("name_taken")

    def save(self, name: str, inputs: Mapping[str, str], *, replace_id: str | None = None) -> Plan:
        """New plan, or replace the inputs of `replace_id` (explicit, confirmed by the caller)."""
        name, inputs = clean_name(name), clean_inputs(inputs)

        def change(plans: list[Plan]) -> Plan:
            self._check_free(plans, name, replace_id)
            now = _now()
            if replace_id is None:
                plan = Plan(uuid.uuid4().hex, name, now, now, inputs)
                plans.append(plan)
            else:
                i = self._index(plans, replace_id)
                plan = Plan(replace_id, name, plans[i].created_at, now, inputs)
                plans[i] = plan
            return plan
        return self._mutate(change)

    def duplicate(self, plan_id: str, new_name: str) -> Plan:
        new_name = clean_name(new_name)

        def change(plans: list[Plan]) -> Plan:
            source = plans[self._index(plans, plan_id)]
            self._check_free(plans, new_name)
            now = _now()
            plan = Plan(uuid.uuid4().hex, new_name, now, now, dict(source.inputs))
            plans.append(plan)
            return plan
        return self._mutate(change)

    def rename(self, plan_id: str, new_name: str) -> Plan:
        new_name = clean_name(new_name)

        def change(plans: list[Plan]) -> Plan:
            i = self._index(plans, plan_id)
            self._check_free(plans, new_name, plan_id)
            plans[i] = Plan(plan_id, new_name, plans[i].created_at, _now(), plans[i].inputs)
            return plans[i]
        return self._mutate(change)

    def delete(self, plan_id: str) -> None:
        def change(plans: list[Plan]) -> None:
            plans.pop(self._index(plans, plan_id))
        self._mutate(change)

    def quarantine(self) -> Path:
        """Move an unreadable file aside (rename, never delete) so a new library can start."""
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for n in range(100):
            target = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}{'-%d' % n if n else ''}.json")
            if not target.exists():
                break
        else:
            raise PlanStoreError("write_failed")
        try:
            self.path.rename(target)  # on Windows rename never replaces an existing target
        except OSError:
            raise PlanStoreError("write_failed") from None
        return target
