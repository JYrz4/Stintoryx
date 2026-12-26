"""AI-ENG-HOST-01: HOST side of the offline AI engineer (adapter, guard, Qt worker, Sesión guiada wiring).

The engine is replaced by test stubs (SCRIPTED); the real package is only read to check its manifest.
"""

from tests.recordings import E2_PACKAGE
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.engineering import race_ai_engineer as ai  # noqa: E402
from tests.test_race_engineer_session import SVM  # noqa: E402



@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def setup(tmp_path):
    from stintoryx.setups.race_engineer import read_setup
    path = tmp_path / 'base.svm'
    path.write_text(SVM, encoding='utf-8')
    return read_setup(path)


def _package(root, version=ai.CONTRACT):
    import hashlib
    root.mkdir()
    (root / 'HOST_OFFLINE_ADAPTER_CONTRACT_V1.json').write_text(json.dumps({'version': version}), encoding='utf-8')
    (root / 'engine.py').write_text('x = 1\n', encoding='utf-8')
    rows = [f"{hashlib.sha256((root / n).read_bytes()).hexdigest()}  {n}"
            for n in ('HOST_OFFLINE_ADAPTER_CONTRACT_V1.json', 'engine.py')]
    (root / 'MANIFEST_SHA256.txt').write_text('\n'.join(rows) + '\n', encoding='utf-8')
    return root


def test_availability_is_explicit_and_never_imports_an_unverified_package(tmp_path):
    assert ai.availability({'enabled': False}) == (False, 'disabled')
    assert ai.load_config(tmp_path / 'absent.json') == {'enabled': False}
    (tmp_path / 'bad.json').write_text('{', encoding='utf-8')
    assert ai.availability(ai.load_config(tmp_path / 'bad.json')) == (False, 'config_unreadable')
    assert ai.availability({'enabled': True, 'package_dir': str(tmp_path / 'none')}) == (False, 'package_missing')
    pkg = _package(tmp_path / 'pkg')
    assert ai.availability({'enabled': True, 'package_dir': str(pkg)}) == (True, 'no_model')     # fallback only
    (tmp_path / 'art.json').write_text('{}', encoding='utf-8')
    assert ai.availability({'enabled': True, 'package_dir': str(pkg), 'artifacts_dir': str(tmp_path),
                            'artifacts_sha256': {'art.json': '0' * 64}}) == (False, 'artifacts_changed')
    (pkg / 'engine.py').write_text('x = 2\n', encoding='utf-8')                       # tampered after its manifest
    assert ai.verify_package(pkg) == (False, 'package_changed')
    assert ai.verify_package(_package(tmp_path / 'old', 'NEXO_HOST_OFFLINE_ADAPTER/0.9')) == (False, 'contract_version')


@pytest.mark.skipif(not E2_PACKAGE.is_dir(), reason='Codex package not on this machine')
def test_the_codex_package_verifies_against_its_own_manifest_read_only():
    assert ai.verify_package(E2_PACKAGE) == (True, None)


def test_binding_and_context_come_from_host_state_only(setup):
    pending = {'id': 'abc123', 'objective': 'race'}
    ctx = ai.context(setup, 'qualifying', [{'speed': 'low'}], {'telemetry': 'compatible', 'circuit': 'Fuji Speedway',
                                                               'layout': 'Fuji Speedway'})
    assert ctx == {'car': setup.car, 'track': 'Fuji', 'layout': 'Fuji Speedway', 'goal': 'QUALIFYING',
                   'speed_band': 'LOW', 'track_source': 'internal'}       # track = the setup's (the registry's)
    b = ai.binding((' Piloto Y. ', setup.car, 'Fuji'), setup, pending, ctx)
    assert set(b) == set(ai.BINDING_KEYS) and b['pilot_id'] == 'Piloto_Y' and b['setup_sha256'] == setup.digest
    assert b['host_session_id'] == 'abc123' and (b['circuit'], b['layout']) == ('Fuji', 'Fuji Speedway')
    with pytest.raises(ai.AiUnavailable):
        ai.binding(('Piloto', setup.car, 'Fuji'), setup, None, ctx)                     # no planned session
    other = ai.context(setup, 'race', [{'speed': 'low'}, {'speed': 'high'}], {'telemetry': 'incompatible',
                                                                               'layout': 'Algarve'})
    assert other['layout'] == 'unknown' and other['speed_band'] == 'UNKNOWN'      # never an incompatible layout
    with pytest.raises(ai.AiUnavailable) as exc:
        ai.debrief('x' * 8001)
    assert exc.value.code == 'debrief_too_long'                                    # never silently truncated


def test_guard_rejects_authority_actions_and_measurements():
    ok = {'status': 'DIAGNOSED', 'summary': ['subviraje en entrada'], 'nested': {'recommendation_authorized': False}}
    assert ai.guard(ok) is ok
    for bad, code in (({'x': {'numeric_setup_changes_authorized': True}}, 'result_claims_authority'),
                      ({'actions': ['RWSetting +1']}, 'result_has_actions'),
                      ({'deep': [{'measured': {'lap': 99.1}}]}, 'result_claims_measurement')):
        with pytest.raises(ai.AiUnavailable) as exc:
            ai.guard(bad)
        assert exc.value.code == code


def _wait(qapp, cond, seconds=10):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end and not cond():
        qapp.processEvents()
        time.sleep(0.01)


def test_worker_runs_off_the_gui_thread_cancels_at_once_and_measures_the_child(qapp):
    from stintoryx.ui.widgets.race_ai_worker import AiWorker
    worker, events = AiWorker(), []
    worker.finished.connect(lambda j, r, m: events.append(('ok', r, m)))
    worker.failed.connect(lambda j, c, m: events.append(('fail', c, m)))

    def child_job(cancel, timeout):            # a real child process stands in for the E2 executable
        proc = subprocess.Popen([sys.executable, '-c', 'import time; x = bytearray(60_000_000); time.sleep(0.6)'])
        while proc.poll() is None:
            if cancel.is_set():
                proc.kill()
                proc.wait()
                return None
            time.sleep(0.02)
        return {'status': 'DIAGNOSED'}
    worker.start(child_job, 30)
    assert worker.busy
    _wait(qapp, lambda: events)
    kind, result, m = events.pop()
    assert kind == 'ok' and result == {'status': 'DIAGNOSED'} and m['peak_child_rss'] > 50_000_000 and m['unloaded']
    worker.start(child_job, 30)
    _wait(qapp, lambda: worker._metrics['samples'] > 2)
    t = time.perf_counter()
    worker.cancel()
    assert (time.perf_counter() - t) < 0.2                                          # the GUI is never held
    assert events.pop()[:2] == ('fail', 'cancelled')
    _wait(qapp, lambda: not worker.busy)
    worker.start(lambda cancel, timeout: cancel.wait(5), 0.3)                        # honours the Event
    _wait(qapp, lambda: events)
    assert events.pop()[1] == 'timeout'
    _wait(qapp, lambda: not worker.busy)
    worker.start(lambda cancel, timeout: 1 / 0, 5)
    _wait(qapp, lambda: events)
    assert events.pop()[1] == 'error:ZeroDivisionError'
    worker.start(lambda cancel, timeout: cancel.wait(5), 30)
    assert worker.start(lambda c, t: None, 30) == 0 and events.pop()[1] == 'busy'   # one model at a time
    worker.cancel()
    t = time.perf_counter()
    worker.shutdown(2)                                       # app quitting: the engine gets to clean up, bounded
    assert not worker._draining.is_alive() and time.perf_counter() - t < 1


def test_session_page_keeps_working_without_ai_and_persists_an_ai_attachment(setup, tmp_path, qapp):
    from stintoryx.engineering import race_engineer_session as ses
    from stintoryx.setups.race_engineer import read_trials
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView

    def open_view():
        view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
        view.load_setup(tmp_path / 'base.svm')
        view._session._driver.setText('Piloto')
        view._session.refresh_setup()
        return view
    view = open_view()
    try:
        page = view._session
        assert not page._btn_ai.isEnabled() and ('no disponible' in page._ai_status.text()
                                                 or 'not available' in page._ai_status.text())
        page._feel.setPlainText('Subvira en la entrada')
        page.interpret()
        page.plan_test()                                                             # the engineer works as before
        calls = []

        def stub(bind, ctx, report):                                                 # SCRIPTED stand-in
            def job(cancel, timeout):
                calls.append((bind, ctx, report))
                return {'status': 'DIAGNOSED', 'summary': ['subviraje en entrada (extracción)'], 'fallback': False,
                        'runtime': {'origin': 'SCRIPTED_TEST', 'elapsed_ms': 5, 'cleanup_confirmed': True}}
            return job
        page.ai_job = stub
        page._ai_avail = None                                                        # re-check with the injected job
        page._sync()
        assert page._btn_ai.isEnabled()
        page._notes.setText('Tras el cambio entra mejor en C3')
        page.run_ai()
        _wait(qapp, lambda: not page._ai.busy and page.ai_metrics)
        bind, ctx, report = calls[0]
        assert bind['host_session_id'] == page.pending['id'] and report == 'Tras el cambio entra mejor en C3'
        assert 'HIPÓTESIS' in page._ai_status.text() or 'HYPOTHESIS' in page._ai_status.text()
        page.record_result()
    finally:
        view.close()
    view = open_view()                                                                # after a restart
    try:
        stored = ses.history(ses.load_log(view._session._log_path)[0], view._session._ctx())[0]
        assert stored['ai'][0]['summary'] == ['subviraje en entrada (extracción)'] and stored['ai'][0]['measured'] is None
        assert read_trials(view._journal)[0]['evidence']['ai'][0]['binding']['host_session_id'] == stored['id']
    finally:
        view.close()


def test_ai_hypothesis_is_related_to_the_engineers_reading_never_replacing_it():
    items = [{'symptom': 'understeer', 'phases': ['entry']}, {'symptom': 'oversteer', 'phases': ['exit']}]
    hyp = {'issue': 'LOW_SPEED_EXIT_OVERSTEER', 'phase': 'EXIT_EARLY', 'axle': 'REAR'}
    assert ai.relate_hypothesis(hyp, items) == ('agrees', 1)
    assert ai.relate_hypothesis(hyp, items[:1]) == ('differs', None)
    assert ai.relate_hypothesis(None, items) == ('no_hypothesis', None)
    assert ai.relate_hypothesis(hyp, []) == ('no_items', None)
    assert ai.relate_hypothesis(hyp, [{'symptom': 'traction', 'phases': ['exit']}]) == ('related', 0)


def test_initial_sensations_ai_and_test_mode_never_touch_the_real_memory(setup, tmp_path, qapp):
    from stintoryx.engineering import race_engineer_session as ses
    from stintoryx.setups.race_engineer import read_trials
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    journal = tmp_path / 'journal.json'
    view = RaceEngineerView(journal_path=journal)
    try:
        view.load_setup(tmp_path / 'base.svm')
        page = view._session
        page._driver.setText('Piloto')
        page.refresh_setup()

        def stub(bind, ctx, report):                                              # SCRIPTED stand-in
            def job(cancel, timeout):
                return {'status': 'DIAGNOSED', 'verdict': 'ABSTAIN/INSUFFICIENT_EVIDENCE', 'fallback': False,
                        'hypothesis': {'issue': 'ENTRY_UNDERSTEER', 'phase': 'ENTRY_TRAIL', 'axle': 'FRONT'},
                        'summary': ['ABSTAIN · INSUFFICIENT_EVIDENCE'],
                        'runtime': {'origin': 'SCRIPTED_TEST', 'elapsed_ms': 5, 'cleanup_confirmed': True}}
            return job
        page.ai_job, page._ai_avail = stub, None
        page._demo.setChecked(True)
        page._feel.setPlainText('Subvira en la entrada')
        page.run_ai_feel()                                                         # before any plan
        _wait(qapp, lambda: not page._ai.busy and page._feel_ai)
        shown = page._ai_feel.text()
        assert ('HIPÓTESIS' in shown or 'HYPOTHESIS' in shown) and page._feel_ai[0]['kind'] == 'interpretation'
        assert 'entrada' in shown or 'entry' in shown                               # related to the engineer's reading
        assert page.options and all(o['tier'] == 'exploratory' for o in page.options)  # abstention accredits nothing
        bound = page._feel_ai[0]['binding']['host_session_id']
        page.plan_test()
        assert page.pending['demo'] and page.pending['id'] == bound
        stored = ses.history(ses.load_log(page._log_path)[0], page._ctx(), True)[0]
        assert stored['ai'][0]['kind'] == 'interpretation' and stored['changes'][0]['tier'] == 'exploratory'
        page._verdict.setCurrentIndex(page._verdict.findData('worse'))
        page.record_result()
        page._demo.setChecked(False)                                               # back to the real memory
        log = ses.load_log(page._log_path)[0]
        assert ses.history(log, page._ctx()) == [] and len(ses.history(log, page._ctx(), True)) == 1
        assert read_trials(journal) == [] and read_trials(journal, demo=True)[0]['demo'] is True
        page._feel.setPlainText('Subvira en la entrada')
        page.interpret()
        assert all(not o['previous'] for o in page.options)                        # the demo 'worse' taught nothing
        assert page._feel_ai is None and page.pending is None
    finally:
        view.close()


def test_job_selects_the_exact_source_with_the_hosts_current_identity(setup, tmp_path, monkeypatch):
    import threading
    import types
    from dataclasses import replace
    art = tmp_path / 'art'
    art.mkdir()

    def catalogue(sources):
        (art / 'lmu_setup_catalogue.json').write_text(json.dumps({'sources': sources}), encoding='utf-8')
    seen = {}

    class Engine:                                                                  # SCRIPTED stand-in
        def prepare(self, ctx, sid, session_id):
            seen['prepare'] = (ctx['track'], sid)
            return {}

        def diagnose(self, state, *args, **kwargs):
            return {'diagnosis': {}}

    def make_engine(artifacts, pilot, source_registry, e2_source):
        seen['registry'] = source_registry
        return Engine()
    monkeypatch.setattr(ai, '_package', lambda config: types.SimpleNamespace(make_engine=make_engine))
    monkeypatch.setattr(ai, '_ENGINES', {})
    for name, attrs in (('nexo_offline_engineer', {}),
                        ('nexo_offline_engineer.host_contract_adapter', {'adapt_for_host': lambda e, s, b: {}}),
                        ('nexo_offline_engineer.phase2_pipeline', {'DrivingContext': lambda **k: k})):
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))
    folder_copy = replace(setup, track='', folder_track='Fuji')                   # what the folder scan sees
    factory = ai.job_factory({'artifacts_dir': str(art), 'e2_source': ''}, lambda: [folder_copy])
    ctx = ai.context(setup, 'race', [], None)                                      # HOST now: internal track
    bind = ai.binding(('Piloto', setup.car, 'Fuji'), setup, {'id': 'abcdef123456'}, ctx)
    catalogue({'mine': {'sha256': setup.digest}, 'other': {'sha256': 'f' * 64}})
    factory(bind, ctx, 'x')(threading.Event(), 5)
    assert seen['registry'] == {'mine': (f'Fuji/{setup.name}', 'Fuji', 'internal')} and seen['prepare'][1] == 'mine'
    for sources, code in (({'other': {'sha256': 'f' * 64}}, 'setup_not_in_catalogue'),
                          ({'a': {'sha256': setup.digest}, 'b': {'sha256': setup.digest}}, 'source_ambiguous')):
        catalogue(sources)
        with pytest.raises(ai.AiUnavailable) as exc:
            factory(bind, ctx, 'x')(threading.Event(), 5)
        assert exc.value.code == code


def test_registry_maps_only_the_drivers_own_files_by_sha(setup):
    sources = {'mine': {'sha256': setup.digest}, 'other': {'sha256': 'f' * 64}}
    reg = ai.registry([setup], sources)
    assert reg == {'mine': (f'{setup.folder_track}/{setup.name}', 'Fuji', 'internal')}
