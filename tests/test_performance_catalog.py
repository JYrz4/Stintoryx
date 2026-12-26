from pathlib import Path
import os,time
import pytest
from stintoryx.telemetry import race_duckdb as reader
from stintoryx.sessions.race_catalog import inspect_real_session
from stintoryx.sessions.race_catalog_index import CatalogIndex,session_key
from tests.test_race_duckdb import _build_lmu_multirate_recording


def test_catalog_omits_only_visual_data(tmp_path):
    p=_build_lmu_multirate_recording(tmp_path/"synthetic.duckdb",float_noise=True)
    full=reader.read_preview(p);light=reader.read_preview(p,include_visual=False)
    assert {k:v for k,v in full.items() if k!="timeline"}=={k:v for k,v in light.items() if k!="timeline"}
    assert full["timeline"] is not None and light["timeline"] is None


def test_catalog_does_not_build_visuals(tmp_path,monkeypatch):
    p=_build_lmu_multirate_recording(tmp_path/"synthetic.duckdb",float_noise=True)
    def forbidden(*a):raise AssertionError("visual work reached")
    monkeypatch.setattr(reader,"_build_timeline",forbidden)
    result=inspect_real_session(p)
    assert result.data_status=="VERIFIED_READY"
    assert result.laps


def test_light_reader_still_detects_file_changes(tmp_path,monkeypatch):
    p=_build_lmu_multirate_recording(tmp_path/"synthetic.duckdb")
    values=iter([b"before",b"after"])
    monkeypatch.setattr(reader,"_digest",lambda p:next(values))
    with pytest.raises(ValueError,match="changed_file"):reader.read_preview(p,include_visual=False)


def test_transient_error_is_retried_after_poll_interval(tmp_path):
    p=tmp_path/"synthetic.duckdb";p.write_bytes(b"fixture")
    now=time.time();os.utime(p,(now-30,now-30))
    idx=CatalogIndex(tmp_path/"index.json");plan=idx.plan([str(tmp_path)],now=now)
    idx.apply(plan,{session_key(str(p)): {"data_status":"DATA_ERROR"}})
    assert not idx.plan([str(tmp_path)],now=now+1).inspect
    assert len(idx.plan([str(tmp_path)],now=now+61).inspect)==1


def test_successful_cache_never_reinspected_only_by_age(tmp_path):
    p=tmp_path/"synthetic.duckdb";p.write_bytes(b"fixture");now=time.time();os.utime(p,(now-30,now-30))
    idx=CatalogIndex(tmp_path/"index.json");idx.apply(idx.plan([str(tmp_path)],now=now),{session_key(str(p)):{"data_status":"VERIFIED_READY"}})
    assert not idx.plan([str(tmp_path)],now=now+3600).inspect
