"""ENG-A: circuit/car identity with provenance, no cross-circuit evidence, intact memory, natural wording."""
import json
from pathlib import Path

import pytest

from stintoryx.engineering import race_ai_engineer as ai
from stintoryx.engineering import race_engineer_session as ses
from stintoryx.setups import race_setup_memory as mem
from stintoryx.setups.race_engineer import compare_setups, confirm_track, read_setup, with_confirmation
from stintoryx.core.race_identity import canonical_circuit, circuits_mentioned, same_circuit, svm_car, text_identity
from tests.test_race_engineer_session import SVM, _session

FOLDER_SVM = SVM.replace('TrackName="Fuji"\n', '')          # like every real .svm: no TrackName inside


def _svm(tmp_path, folder, car='Ferrari_499P Hypercar WEC2026', name='a.svm', body=FOLDER_SVM):
    d = tmp_path / folder
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(body.replace('Test_Car Hypercar', car), encoding='utf-8')
    return read_setup(p)


# -- identity tables --------------------------------------------------------------------------------------
def test_circuit_aliases_join_spellings_and_keep_unknown_names_apart():
    assert canonical_circuit('Lemans') == canonical_circuit('Le Mans') == canonical_circuit('Circuit de la Sarthe')
    assert canonical_circuit('Portimão') == canonical_circuit('Algarve International Circuit') == 'portimao'
    assert same_circuit('Road Atlanta', 'Michelin Raceway Road Atlanta') is True
    assert same_circuit('Road Atlanta', 'Circuit de la Sarthe') is False
    assert same_circuit('Bahrain', 'Fuji') is None and canonical_circuit('Bahrain') is None   # never guessed
    assert circuits_mentioned('salida de Arnage en Le Mans, no en Fuji') == ['lemans', 'fuji']
    from stintoryx.core.race_identity import CIRCUITS
    assert all(canonical_circuit(display) == cid for cid, (display, _) in CIRCUITS.items())   # confirmation names


def test_car_aliases_follow_the_svm_identity():
    assert svm_car('BMW_M_Hybrid Hypercar WEC2026') == 'bmw' and svm_car('Hypercar Toyota_GR010 WEC2026') == 'toyota'
    assert svm_car('Cadillac_V_lmdh Hypercar WEC2026') == 'cadillac' and svm_car('Test_Car Hypercar') is None
    bmw = text_identity('Con el BMW M Hybrid V8 en Fuji patina', 'BMW_M_Hybrid Hypercar WEC2026', 'Fuji')
    assert bmw['car'] == 'ok' and bmw['track'] == 'ok'
    assert text_identity('Toyota GR010 en Le Mans', 'Ferrari_499P Hypercar WEC2026', 'Lemans')['car'] == 'other'
    assert text_identity('Oreca en Le Mans', 'ELMS2026 LMP2_ELMS Oreca_07', 'Portimao')['track'] == 'other'
    # 'Porsche Curves' / 'Ford chicane' are corners, not cars
    assert text_identity('subvira en las Porsche Curves y en la Ford', 'Hypercar Toyota_GR010 WEC2026',
                         'Lemans')['car'] == 'none'


# -- the reported contamination: one .svm run at Le Mans (2x) and at Road Atlanta (1x) ---------------------
def test_road_atlanta_setup_never_takes_sarthe_recordings_as_evidence(tmp_path):
    ra = _svm(tmp_path, 'Road Atlanta')
    lm = _svm(tmp_path, 'Lemans')                   # same bytes, copied to the Le Mans folder
    runs = [_session(ra, 's1', circuit='Circuit de la Sarthe'), _session(ra, 's2', circuit='Circuit de la Sarthe'),
            _session(ra, 'r1', circuit='Michelin Raceway Road Atlanta')]
    ev = ses.setup_evidence(ra, [ra, lm], runs)
    assert ev['circuits'] == {('Circuit de la Sarthe', 'Circuit de la Sarthe')}      # where it was run most...
    tel = {r.file_sha256: ses.recording_context(r, ra, ev) for r in runs}
    assert tel['s1']['telemetry'] == 'other_circuit' and tel['s1']['link'] == 'exact_values'   # ...is not its circuit
    assert tel['r1']['telemetry'] == 'compatible' and tel['r1']['declared_by'] == 'folder'
    ev_lm = ses.setup_evidence(lm, [ra, lm], runs)
    assert ses.recording_context(runs[0], lm, ev_lm)['telemetry'] == 'compatible'
    assert ses.recording_context(runs[2], lm, ev_lm)['telemetry'] == 'other_circuit'


def test_undeclared_track_is_inferred_never_compatible(tmp_path):
    setup = _svm(tmp_path, 'Road Atlanta')
    from dataclasses import replace
    loose = replace(setup, folder_track='')
    run = _session(loose, 'x', circuit='Fuji Speedway')
    ev = ses.setup_evidence(loose, [loose], [run])
    ctx = ses.recording_context(run, loose, ev)
    assert dict(ctx['checks'])['circuit'] == 'inferred' and ctx['telemetry'] == 'unknown'


def test_fuji_internal_track_still_compatible_and_other_circuit_rejected(tmp_path):
    p = tmp_path / 'f.svm'
    p.write_text(SVM, encoding='utf-8')
    setup = read_setup(p)                                    # TrackName="Fuji" inside the file
    run = _session(setup, 'a')
    ev = ses.setup_evidence(setup, [setup], [run])
    assert ses.recording_context(run, setup, ev)['telemetry'] == 'compatible'
    assert ses.recording_context(_session(setup, 'b', circuit='Circuit de la Sarthe'), setup, ev)['telemetry'] \
        == 'other_circuit'


# -- confirmation: persisted per file + folder, declared (not measured), never over the file's own track -----
def test_track_confirmation_persists_per_folder_and_keeps_existing_memory(tmp_path):
    path = tmp_path / 'memory.json'
    path.write_text(json.dumps({'version': 1, 'corrections': {'abc': {'svm_sha': 'x'}}, 'marks': {'v': {'note': 'n'}}}),
                    encoding='utf-8')
    lm = _svm(tmp_path, 'Lemans')
    ra = _svm(tmp_path, 'Road Atlanta')
    assert lm.digest == ra.digest
    mem.save_track(lm, 'Circuit de la Sarthe (Le Mans)', path)
    memory, error = mem.load_memory(path)
    assert error is None and memory['corrections'] == {'abc': {'svm_sha': 'x'}} and memory['marks'] == {'v': {'note': 'n'}}
    assert with_confirmation(lm, memory).track_identity == ('Circuit de la Sarthe (Le Mans)', 'user')
    assert with_confirmation(ra, memory).track_identity == ('Road Atlanta', 'folder')       # other folder: untouched
    mem.save_track(lm, None, path)
    assert mem.load_memory(path)[0]['tracks'] == {}


def test_confirmation_never_overrides_the_track_written_in_the_file(tmp_path):
    p = tmp_path / 'f.svm'
    p.write_text(SVM, encoding='utf-8')
    setup = read_setup(p)
    with pytest.raises(ValueError):
        confirm_track(setup, 'Le Mans')
    assert confirm_track(setup, 'Fuji Speedway').track_identity == ('Fuji', 'internal')     # same circuit: fine
    memory = {'version': 1, 'corrections': {}, 'marks': {}, 'tracks': {mem.track_slot(setup): {'track': 'Le Mans'}}}
    assert with_confirmation(setup, memory).track_identity == ('Fuji', 'internal')


def test_alias_confirmed_setups_compare_as_the_same_track(tmp_path):
    a = confirm_track(_svm(tmp_path, 'Lemans'), 'Le Mans')
    b = confirm_track(_svm(tmp_path, 'X', name='b.svm'), 'Circuit de la Sarthe')
    compare_setups(a, b)                         # 'Different tracks' before ENG-A


# -- memory: spellings of one circuit are one memory; stored records are never rewritten ----------------
def test_history_and_prefs_join_circuit_spellings_without_rewriting(tmp_path):
    path = tmp_path / 'sessions.json'
    # every record NEXO has written carries objective + changes (ENGINEER-CONTEXT-01 reads only complete records)
    old = {'id': 'aaaaaaaaaaaa', 'created': '2026-11-01', 'context': ['Piloto', 'Car', 'Lemans'], 'status': 'planned',
           'objective': 'practice', 'changes': [{'key': 'RWSetting', 'section': 'REARWING', 'direction': 'stiffer'}]}
    broken = {'id': 'bbbbbbbbbbbb', 'created': '2026-11-02', 'context': ['Piloto', 'Car', 'Lemans'], 'status': 'planned'}
    data = {'version': 1, 'sessions': [old, broken], 'track_prefs': {'piloto|lemans': {'kerbs': 'high'}}}
    path.write_text(json.dumps(data), encoding='utf-8')
    before = path.read_bytes()
    log, _ = ses.load_log(path)
    ctx = ('Piloto', 'Car', 'Le Mans')
    assert [s['id'] for s in ses.history(log, ctx)] == ['aaaaaaaaaaaa']
    assert ses.history(log, ('Piloto', 'Car', 'Fuji')) == []
    assert ses.track_prefs(log, ctx) == {'kerbs': 'high'}
    assert path.read_bytes() == before
    ses.save_prefs(ctx, path, stiffness='soft')
    log, _ = ses.load_log(path)
    assert log['track_prefs']['piloto|lemans'] == {'kerbs': 'high', 'stiffness': 'soft'}   # same key as before
    assert log['sessions'] == [old, broken]                                         # kept, never rewritten


# -- interpreter: natural wording, negations, no invented symptoms ------------------------------------------
@pytest.mark.parametrize('text,expected', [
    ('Al salir de las curvas lentas se me va la cola cuando acelero.', [('oversteer', ['exit'], 'low')]),
    ('Pierdo la parte de atrás a mitad de curva en las rápidas.', [('oversteer', ['mid'], 'high')]),
    ('En las curvas lentas el morro no entra, se me abre la trazada en el vértice.', [('understeer', ['mid'], 'low')]),
    ('El coche no quiere girar en la entrada de las horquillas.', [('understeer', ['entry'], 'low')]),
    ('Me cuesta poner la potencia en el suelo a la salida.', [('traction', ['exit'], None)]),
    ('Frenando en recta el coche se cruza.', [('braking_instability', ['entry'], None)]),
    ('La dirección está muy lenta al girar.', [('slow_response', [], None)]),
    ('Sobrevira a la salida, aunque en la entrada va bien.', [('oversteer', ['exit'], None)]),
])
def test_natural_wording(text, expected):
    got = [(i['symptom'], i['phases'], i['speed']) for i in ses.parse_sensations(text)['items']]
    assert got == expected


@pytest.mark.parametrize('text', ['No subvira nada, la entrada va perfecta.', 'La tracción ya no es problema.',
                                  'Ni sobrevira ni subvira, el coche está equilibrado.', 'Sin problemas de frenada.',
                                  'Hoy hacía mucho calor en la pista.', 'No understeer at all, turn-in is great.',
                                  'La frenada está estable y la trasera va asentada.'])
def test_negations_and_noise_give_no_symptom(text):
    assert ses.parse_sensations(text)['items'] == []


# -- Sesión guiada end to end: words -> proposal -> plan (reference) -> result -> memory, one context ---------
def test_guided_session_keeps_one_context_from_words_to_memory(tmp_path):
    from PySide6.QtWidgets import QApplication
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    QApplication.instance() or QApplication([])
    ra = _svm(tmp_path, 'Road Atlanta')
    _svm(tmp_path, 'Lemans')                                       # the same file in the Le Mans folder
    runs = [_session(ra, 'sarthe1', circuit='Circuit de la Sarthe'), _session(ra, 'sarthe2', circuit='Circuit de la Sarthe'),
            _session(ra, 'atlanta', circuit='Michelin Raceway Road Atlanta')]
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        view._folder = tmp_path
        view._session_panel._real_sessions = runs
        page = view._session
        view.load_setup(tmp_path / 'Road Atlanta' / 'a.svm')
        page._driver.setText('Piloto')
        page.refresh_setup()
        ctx = {sha: c['telemetry'] for sha, (_, c) in page._contexts.items()}
        assert ctx == {'atlanta': 'compatible', 'sarthe1': 'other_circuit', 'sarthe2': 'other_circuit'}
        assert page._recording.itemData(1) == 'atlanta'                  # compatible first
        # words about another circuit: nothing is proposed for this Base
        page._feel.setPlainText('En Le Mans, al salir de las curvas lentas se me va la cola')
        page.interpret()
        assert page.options == [] and 'Le Mans' in page._parsed.text()
        # same car under its commercial name, natural wording: understood and proposed
        page._feel.setPlainText('Con el Ferrari 499P en Road Atlanta, al salir de las curvas lentas se me va la cola')
        page.interpret()
        assert [(i['symptom'], i['phases'], i['speed']) for i in page.parsed['items']] == [('oversteer', ['exit'], 'low')]
        assert page.options and page._btn_plan.isEnabled()
        page._recording.setCurrentIndex(page._recording.findData('atlanta'))
        page._linked = 'atlanta'                     # what _pick_recording sets (without starting the analysis)
        page.plan_test()
        assert page.pending, page._status.text()
        assert page.pending['context'] == ['Piloto', ra.car, 'Road Atlanta']
        assert page.pending['reference']['circuit'] == 'Michelin Raceway Road Atlanta'
        assert all(c['tier'] in ('exploratory', 'backed', 'blocked') for c in page.pending['changes'])
        page._verdict.setCurrentIndex(page._verdict.findData('worse'))
        page._decision.setCurrentIndex(page._decision.findData('revert'))
        page.record_result()
        assert page.pending is None and view._history.rowCount() == 1
        log, _ = ses.load_log(tmp_path / 'race_engineer_sessions.json')
        assert len(ses.history(log, ('Piloto', ra.car, 'Michelin Raceway Road Atlanta'))) == 1     # same circuit
        # the same bytes in the Le Mans folder: another context, its own evidence, no Road Atlanta memory
        view.load_setup(tmp_path / 'Lemans' / 'a.svm')
        page.refresh_setup()
        ctx = {sha: c['telemetry'] for sha, (_, c) in page._contexts.items()}
        assert ctx == {'sarthe1': 'compatible', 'sarthe2': 'compatible', 'atlanta': 'other_circuit'}
        assert ses.history(log, page._ctx()) == [] and page.pending is None
    finally:
        view.close()


# -- AI connector: identity in the words, spelling passed, identity unchanged -------------------------------
def test_ai_refuses_words_about_another_car_or_circuit_and_passes_the_spoken_spelling(tmp_path):
    lm = _svm(tmp_path, 'Lemans', car='Hypercar Toyota_GR010 WEC2026')
    with pytest.raises(ai.AiUnavailable) as e:
        ai.check_words('Ferrari 499P en Fuji, patina', lm)
    assert e.value.code == 'text_other_car'
    with pytest.raises(ai.AiUnavailable) as e:
        ai.check_words('En Portimão patina al salir', lm)
    assert e.value.code == 'text_other_track'
    assert ai.check_words('Toyota GR010 en Le Mans, patina al salir', lm)['car'] == 'ok'
    ctx = ai.context(lm, 'practice', [], None, words='En Le Mans patina al salir')
    assert ctx['track'] == 'Le Mans' and ctx['track_source'] == 'folder'
    assert ai.context(lm, 'practice', [], None, words='patina al salir')['track'] == 'Lemans'
    assert ai.context(lm, 'practice', [], None)['track'] == 'Lemans'


def test_engine_is_renewed_after_unconfirmed_cleanup_only_when_no_e2_process_is_left(tmp_path, monkeypatch):
    import sys
    import threading
    import types
    setup = _svm(tmp_path, 'Fuji')
    art = tmp_path / 'art'
    art.mkdir()
    (art / 'lmu_setup_catalogue.json').write_text(json.dumps({'sources': {'mine': {'sha256': setup.digest}}}),
                                                  encoding='utf-8')
    made, cleanup = [], [False]

    class Engine:                                                   # SCRIPTED stand-in for the package engine
        def prepare(self, ctx, sid, session_id):
            return {}

        def diagnose(self, state, *args, **kwargs):
            return {'diagnosis': {'runtime': {'cleanup_confirmed': cleanup[0]}}}

    def make_engine(*a, **k):
        made.append(Engine())
        return made[-1]
    monkeypatch.setattr(ai, '_package', lambda config: types.SimpleNamespace(make_engine=make_engine))
    monkeypatch.setattr(ai, '_ENGINES', {})
    monkeypatch.setattr(ai, '_UNCONFIRMED', set())
    for name, attrs in (('nexo_offline_engineer', {}),
                        ('nexo_offline_engineer.host_contract_adapter', {'adapt_for_host': lambda e, s, b: {}}),
                        ('nexo_offline_engineer.phase2_pipeline', {'DrivingContext': lambda **k: k})):
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))
    factory = ai.job_factory({'artifacts_dir': str(art), 'e2_source': ''}, lambda: [setup])
    ctx = ai.context(setup, 'race', [], None)
    bind = ai.binding(('Piloto', setup.car, 'Fuji'), setup, {'id': 'abcdef123456'}, ctx)
    run = lambda: factory(bind, ctx, 'x')(threading.Event(), 5)            # noqa: E731
    run()                                                                  # cleanup unconfirmed
    monkeypatch.setattr(ai, '_e2_alive', lambda: True)
    cleanup[0] = True
    run()
    assert len(made) == 1                                                  # a process may live: keep the block
    monkeypatch.setattr(ai, '_e2_alive', lambda: None)
    run()
    assert len(made) == 1                                                  # cannot tell: keep the block
    cleanup[0] = False
    run()
    cleanup[0] = True
    monkeypatch.setattr(ai, '_e2_alive', lambda: False)
    run()
    assert len(made) == 2                                                  # OS shows none left: fresh engine
    run()
    assert len(made) == 2
