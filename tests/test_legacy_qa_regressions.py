from dataclasses import replace
import pytest

def test_deleted_qprocess_callback_is_discarded():
    from PySide6.QtCore import QProcess
    from PySide6.QtWidgets import QApplication
    from shiboken6 import delete
    from stintoryx.ui.widgets.race_catalog_worker import CatalogReader
    app=QApplication.instance() or QApplication([])
    reader=CatalogReader(); process=QProcess();reader._process=process
    try:
        delete(process)
        reader._read(process,1)
        reader._finished(process,1,0,QProcess.NormalExit)
    finally:
        reader._process=None
        delete(reader)


def test_modern_catalog_identity_and_time_contract():
    from stintoryx.sessions.race_catalog import RealLapInfo,RealSessionInfo,evaluate_comparison_eligibility
    def session(tag):
        uid=tag+":segment"
        lap=RealLapInfo(1,True,90,4500,0,4500,gps_start_s=0,gps_end_s=90,
                        verification_status="verified",lap_uid=uid)
        return RealSessionInfo(tag,"synthetic","synthetic.duckdb",1,tag,"Fuji","GP","car","class","Race","",90,1,0,[lap])
    a,b=session("a"),session("b")
    verdict=lambda x,y:evaluate_comparison_eligibility(x,x.laps[0].lap_uid,y,y.laps[0].lap_uid)
    assert verdict(a,b).eligible
    assert not verdict(a,a).eligible
    assert not verdict(replace(a,circuit_id=""),b).eligible
    missing=replace(a,laps=[replace(a.laps[0],gps_start_s=None,gps_end_s=None)])
    assert not verdict(missing,b).eligible
    assert not verdict(replace(a,laps=[replace(a.laps[0],verification_status="complete")]),b).eligible
