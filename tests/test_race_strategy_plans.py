"""STRATEGY-UX-02: offline strategy plan library (synthetic manual inputs, tmp files only)."""
from __future__ import annotations

import json

import pytest

from stintoryx.strategy import race_strategy_plans as plans_mod
from stintoryx.strategy.race_strategy_plans import INPUT_KEYS, PlanStore, PlanStoreError, differing_inputs

INPUTS = {"circuit": "Fuji", "race_mode": "laps", "race_laps": "40", "fuel_l_per_lap": "2,9",
          "fuel_stint_budget_l": "75", "fuel_reserve_l": "2", "fuel_source": "measured"}


def code(excinfo) -> str:
    return excinfo.value.code


def test_save_reload_and_document_shape(tmp_path):
    path = tmp_path / "strategy_plans.json"
    store = PlanStore(path)
    assert store.list_plans() == [] and not path.exists()   # reading never creates the file
    plan = store.save("  Fuji 6h  ", INPUTS)
    assert plan.name == "Fuji 6h" and plan.circuit == "Fuji"
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["kind"] == plans_mod.KIND and doc["version"] == 1
    assert set(doc["plans"][0]) == {"id", "name", "created_at", "updated_at", "inputs"}
    assert doc["plans"][0]["inputs"] == INPUTS               # inputs only, no results
    again = PlanStore(path).get(plan.id)
    assert again == plan and again.created_at.endswith("+00:00")
    assert [p.name for p in store.list_plans("fuj")] == ["Fuji 6h"]
    assert store.list_plans("spa") == []


def test_names_are_unique_and_replace_is_explicit(tmp_path):
    store = PlanStore(tmp_path / "p.json")
    first = store.save("Plan", INPUTS)
    with pytest.raises(PlanStoreError) as exc:
        store.save("plan", INPUTS)
    assert code(exc) == "name_taken"
    replaced = store.save("plan", {**INPUTS, "race_laps": "41"}, replace_id=first.id)
    assert replaced.id == first.id and replaced.created_at == first.created_at
    assert [p.inputs["race_laps"] for p in store.plans()] == ["41"]
    for bad, expected in (("", "name_required"), ("x" * 81, "name_too_long"), ("a\nb", "name_invalid")):
        with pytest.raises(PlanStoreError) as exc:
            store.save(bad, INPUTS)
        assert code(exc) == expected


def test_duplicate_rename_delete(tmp_path):
    store = PlanStore(tmp_path / "p.json")
    a = store.save("A", INPUTS)
    b = store.duplicate(a.id, "B")
    assert b.id != a.id and b.inputs == a.inputs
    with pytest.raises(PlanStoreError) as exc:
        store.rename(b.id, "a")
    assert code(exc) == "name_taken"
    assert store.rename(b.id, "B2").name == "B2"
    assert store.rename(b.id, "b2").name == "b2"            # same plan may change case
    store.delete(a.id)
    assert [p.name for p in store.plans()] == ["b2"]
    with pytest.raises(PlanStoreError) as exc:
        store.delete(a.id)
    assert code(exc) == "not_found"


def test_inputs_are_allowlisted(tmp_path):
    store = PlanStore(tmp_path / "p.json")
    for bad in ({"path": "x"}, {"race_laps": 40}, {"race_mode": "sprint"}, {"circuit": "x" * 65}):
        with pytest.raises(PlanStoreError) as exc:
            store.save("P", bad)
        assert code(exc) == "invalid_inputs"
    assert not (tmp_path / "p.json").exists()


@pytest.mark.parametrize("content, expected", [
    ("{not json", "corrupt"),
    ("[]", "corrupt"),
    ("{}", "unknown_file"),
    ('{"settings": 1}', "unknown_file"),
    ('{"kind": "nexo.strategy_plans", "version": 99, "plans": []}', "unsupported_version"),
    ('{"kind": "nexo.strategy_plans", "version": 1, "plans": [{"id": "x"}]}', "corrupt"),
    ('{"kind": "nexo.strategy_plans", "version": 1, "plans": [], "extra": 1}', "corrupt"),
])
def test_unreadable_files_are_never_overwritten(tmp_path, content, expected):
    path = tmp_path / "strategy_plans.json"
    path.write_text(content, encoding="utf-8")
    store = PlanStore(path)
    with pytest.raises(PlanStoreError) as exc:
        store.plans()
    assert code(exc) == expected
    with pytest.raises(PlanStoreError) as exc:
        store.save("P", INPUTS)
    assert code(exc) == expected
    assert path.read_text(encoding="utf-8") == content


def test_one_bad_plan_blocks_writes_instead_of_dropping_it(tmp_path):
    path = tmp_path / "p.json"
    store = PlanStore(path)
    plan = store.save("Good", INPUTS)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["plans"].append({**doc["plans"][0], "id": "f" * 32, "name": "Dup", "inputs": {"race_mode": "??"}})
    path.write_text(json.dumps(doc), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(PlanStoreError):
        store.delete(plan.id)
    assert path.read_bytes() == before


def test_quarantine_renames_and_starts_empty(tmp_path):
    path = tmp_path / "strategy_plans.json"
    path.write_text("{broken", encoding="utf-8")
    target = PlanStore(path).quarantine()
    assert target.read_text(encoding="utf-8") == "{broken" and not path.exists()
    assert target.name.startswith("strategy_plans.corrupt-")
    PlanStore(path).save("New", INPUTS)
    assert target.exists() and len(PlanStore(path).plans()) == 1


def test_failed_atomic_write_keeps_previous_file(tmp_path, monkeypatch):
    path = tmp_path / "p.json"
    store = PlanStore(path)
    store.save("A", INPUTS)
    before = path.read_bytes()

    def fail(*_):
        raise OSError("disk full")
    monkeypatch.setattr("stintoryx.core.json_store.os.replace", fail)
    with pytest.raises(PlanStoreError) as exc:
        store.save("B", INPUTS)
    assert code(exc) == "write_failed"
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["p.json"]   # no temp file left behind


def test_differing_inputs_ignores_decimal_separator():
    assert differing_inputs({"fuel_l_per_lap": "2,9"}, {"fuel_l_per_lap": "2.9 "}) == ()
    assert differing_inputs({"race_laps": "40"}, {"race_laps": "41"}) == ("race_laps",)
    assert set(differing_inputs({}, {k: "x" for k in INPUT_KEYS})) == set(INPUT_KEYS)
