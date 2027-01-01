"""ASSISTANT-CORE-03: the assistant's own memory (preferences, notes, continuity per mode), its management from the
chat, continuity after a restart, several modules about one focus without mixing, and domain routing.
Synthetic stores in tmp only (the CHAT-CORE-02 / APP-INTEGRATION-02 fixtures)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from stintoryx.engineering import driver_memory as am
from stintoryx.engineering import race_engineer_coach as rec
from stintoryx.core import user_data
from stintoryx.engineering.driver_answers import DriverAnswers, Context, Sources
from tests.test_driver_answers_modules import LOG, Run, _test
from tests.test_driver_answers import CAR83, FUJI, _catalog, _kinds, _text, spanish  # noqa: F401


@pytest.fixture
def world(tmp_path):
    """build(memory_file=True, log=(), profile=None) -> a fresh DriverAnswers over the same tmp stores (a 'restart')."""
    (tmp_path / 'tr.json').write_text(json.dumps({'kind': 'nexo.race_training', 'version': 2, 'goals': []}),
                                      encoding='utf-8')
    index = _catalog(tmp_path)

    def build(log=(), profile=None, run=None):
        (tmp_path / 'eng.json').write_text(json.dumps({'version': 1, 'sessions': list(log), 'track_prefs': {}}),
                                           encoding='utf-8')
        if profile is not None:
            (tmp_path / 'profile.json').write_text(json.dumps(profile), encoding='utf-8')
        src = Sources(index_path=index, results_dir='R', log_folder=tmp_path / 'logs', events_path=tmp_path / 'ev.json',
                      run=run or Run(), engineer_log=tmp_path / 'eng.json', journal_path=tmp_path / 'journal.json',
                      training_path=tmp_path / 'tr.json', plans_path=tmp_path / 'pl.json',
                      profile_path=tmp_path / 'profile.json', style_path=tmp_path / 'style.json')
        return DriverAnswers(src, live_blocked=True, memory=am.DriverMemory(tmp_path / 'relmu_memory.json'))
    build.path = tmp_path / 'relmu_memory.json'
    return build


# ------------------------------------------------------------------------------------------------ the store
def test_the_store_validates_keeps_modes_apart_and_never_overwrites_what_it_cannot_read(tmp_path):
    m = am.DriverMemory(tmp_path / 'm.json')
    assert m.set_preference('kind', 'Sometimes', 'x', False) == (None, None)          # not a session type
    item, prev = m.set_preference('driver', 'Jon', 'me llamo Jon', False)
    assert item['value'] == 'Jon' and prev is None
    assert m.set_preference('driver', 'Ana', 'me llamo Ana', False)[1] == 'Jon'       # replaced, said once
    m.add_note('mi volante es un Fanatec', True)
    again = am.DriverMemory(tmp_path / 'm.json')
    assert again.preference('driver', False) == 'Ana' and again.preference('driver', True) is None
    assert [i['text'] for i in again.items(True, 'note')] == ['mi volante es un Fanatec'] and not again.items(False, 'note')
    bad = tmp_path / 'bad.json'
    bad.write_text('{not json', encoding='utf-8')
    broken = am.DriverMemory(bad)
    assert broken.error == 'unreadable' and broken.add_note('x', False) is None
    assert bad.read_text(encoding='utf-8') == '{not json'                           # untouched
    m.save_continuity(False, {'ident': 'k', 'kind': None, 'driver': None, 'strategy': None, 'memory': None},
                      {'intent': 'best', 'title': 'Mejor vuelta'})
    later = datetime.now(timezone.utc) + timedelta(hours=am.CONTINUITY_HOURS + 1)
    assert m.continuity(False) and m.continuity(False, now=later) is None and m.continuity(True) is None
    assert 'config/relmu_memory.json' in user_data.PERSONAL


# ------------------------------------------------------------------------------------------------ manage memories
def test_remember_recall_change_and_forget_from_the_chat(world):
    a = world()
    r = a.ask('Recuerda que me llamo Jon')
    assert r.intent == 'remember' and _kinds(r)[0] == 'DECLARED' and a.context.driver == 'Jon'
    a.ask('recuerda que por defecto miro las sesiones de carrera')
    assert a.context.kind == 'Race'
    a.ask('recuerda que mi volante es un Fanatec DD1')
    a.ask('recuerda que en Fuji la curva 1 me cuesta')
    r = a.ask('¿qué recuerdas de mí?')
    assert r.intent == 'recall' and 'Fanatec' in _text(r) and '3. ' in _text(r)
    assert 'Perfil del piloto' in _text(r) or 'Sin perfil' in _text(r)          # the modules, read where they live
    r = a.ask('cambia la nota 3: mi volante es un Fanatec CSL DD')
    assert 'CSL DD' in _text(r)
    r = a.ask('¿qué recuerdas sobre fuji?')                                    # a search: only what names it
    assert 'curva 1' in _text(r) and 'Fanatec' not in _text(r)
    r = a.ask('olvida la nota 1')                                             # numbered by the last listing
    assert 'curva 1' in _text(r)
    assert 'olvida' not in [i['text'] for i in a.memory.items(False, 'note')]
    r = a.ask('olvida lo del volante')
    assert 'Fanatec' in _text(r) and not a.memory.items(False, 'note')
    r = a.ask('olvida mis prioridades del perfil')                            # module data: edited there
    assert _kinds(r) == ['NOT_AVAILABLE'] and r.links[0]['target'] == {'page': 'coach'}
    r = a.ask('olvida mi piloto')
    assert a.context.driver is None and a.memory.preference('driver', False) is None


def test_forgetting_everything_needs_a_confirmation_and_leaves_the_other_mode(world):
    a = world()
    a.ask('recuerda que me llamo Jon')
    a.memory.add_note('nota de prueba', True)                                 # DEMO
    r = a.ask('olvida todo lo que recuerdas')
    assert a.context.confirm == 'wipe' and a.memory.items(False)
    a.ask('mejor vuelta en Fuji #83')                                         # anything else cancels it
    assert a.context.confirm is None and a.memory.items(False)
    a.ask('olvida todo lo que recuerdas')
    r = a.ask('sí, bórralo todo')
    assert 'Borrados 1' in r.title and not a.memory.items(False)
    assert [i['text'] for i in a.memory.items(True)] == ['nota de prueba']


# ------------------------------------------------------------------------------------------------ continuity
def test_the_conversation_is_resumed_after_a_restart_and_forgotten_on_request(world):
    a = world()
    a.ask('recuerda que me llamo Jon')
    a.ask('mejor vuelta en Fuji #83')
    assert a.context.ident['car'] == CAR83
    b = world()                                                                # restarted: a new DriverAnswers
    r = b.ask('y el ritmo?')
    assert r.intent == 'pace' and b.context.ident['car'] == CAR83 and b.context.driver == 'Jon'
    assert r.lines[0][0] == 'CONTEXT' and 'Retomo la conversación' in r.lines[0][1]
    assert 'Retomo' not in _text(b.ask('y el ritmo?'))                        # said once
    r = b.ask('¿de qué hablamos?')
    assert r.intent == 'resume' and 'Mejor vuelta' in _text(r)
    b.ask('olvida el contexto')
    c = world()
    assert c.ask('y el ritmo?') is None or 'Retomo' not in _text(c.ask('¿de qué hablamos?'))
    assert c.context.ident is None and c.context.driver == 'Jon'              # the preference stays


def test_continuity_is_per_mode_and_a_vanished_focus_is_not_resumed(world, tmp_path):
    a = world()
    a.ask('mejor vuelta en Fuji #83')
    a.ask('modo demo')
    assert a.context.demo
    data = json.loads(world.path.read_text(encoding='utf-8'))
    data['continuity']['real']['ident'] = 'gone|Hyper|Nowhere|Nowhere'
    world.path.write_text(json.dumps(data), encoding='utf-8')
    b = world()
    r = b.ask('mejor vuelta')
    assert b.context.ident is None or b.context.ident['key'] != 'gone|Hyper|Nowhere|Nowhere'
    assert 'ya no están en el catálogo' in _text(r)


def test_the_read_only_tool_never_writes_or_resumes(world):
    a = world()
    a.ask('mejor vuelta en Fuji #83')
    b = world()
    r = b.ask('recuerda que me llamo Eve', context=Context())
    assert _kinds(r) == ['NOT_AVAILABLE'] and b.memory.preference('driver', False) is None
    assert 'Retomo' not in _text(b.ask('mejor vuelta en Fuji #83', context=Context()))


# ------------------------------------------------------------------------------------------------ several modules
def test_one_focus_across_modules_each_in_its_own_identity(world):
    log = [_test('Jon', 'Ferrari 499P', 'Fuji', '2026-11-10T10:00:00', attributable=True, sensations='subvira')]
    a = world(log=log, profile={'priorities': ['rotation', 'traction'], 'focus': {'rotation': 'high'},
                                'stiffness': 'soft', 'stiffness_except': ['Sebring']})
    a.ask('recuerda que me llamo Jon')
    a.ask('recuerda que en Fuji uso el volante con menos fuerza')
    r = a.ask('¿qué sabes de Fuji con el #83?')
    t = _text(r)
    assert r.intent == 'overview' and a.context.pending is None
    for part in ('Historial', 'Ingeniero', 'preferencias del perfil', 'Entrenador', 'Diario', 'notas'):
        assert part in t
    assert 'no es la misma identidad' in t and 'rotación en curvas rápidas' in t and 'suspensión más blanda' in t
    assert 'menos fuerza' in t and 'no se suman' in t
    assert {'MEASURED', 'DECLARED', 'CONTEXT'} <= set(_kinds(r))
    r = a.ask('¿qué setups he probado?')
    assert any(l.startswith('Lo aprendido') for _k, l in r.lines)              # ENGINEER-V5 lessons reach the chat


# ------------------------------------------------------------------------------------------------ routing
class FakeWin:
    def system_status(self):
        return {'cpu_percent': 12.0}

    def list_processes(self, limit=10):
        return {'processes': []}


def test_the_chat_diagnosis_orders_drills_by_the_profile_priorities(world):
    run = Run(coach={'laps': 3, 'excluded': [], 'zones': 0, 'opps': [], 'drills': [], 'goals': {}})
    a = world(run=run, profile=rec.validate_profile({'priorities': ['traction', 'rotation']}))
    a.ask('analiza mi última sesión en Fuji #83')
    assert run.payloads and run.payloads[-1]['profile'] == {'priorities': ['traction', 'rotation']}


def test_a_question_is_never_saved_and_the_tool_never_reads_memories(world):
    a = world()
    r = a.ask('recuérdame cuál fue mi mejor vuelta en Fuji #83')
    assert r is None or r.intent != 'remember'
    assert not a.memory.items(False)
    a.ask('apunta que el viernes corro en Spa')
    assert [i['text'] for i in a.memory.items(False, 'note')] == ['el viernes corro en Spa']
    r = a.ask('¿qué recuerdas?', context=Context())
    assert _kinds(r) == ['NOT_AVAILABLE'] and 'Spa' not in _text(r)


def test_after_forgetting_everything_nothing_is_saved_again_until_a_new_question(world):
    a = world()
    a.ask('recuerda que me llamo Jon')
    a.ask('mejor vuelta en Fuji #83')
    a.ask('olvida todo lo que recuerdas')
    a.ask('sí, bórralo todo')
    assert a.memory.continuity(False) is None and a.context.ident is None
    a.ask('¿qué recuerdas?')
    assert a.memory.continuity(False) is None
    assert 'Retomo' not in _text(world().ask('mejor vuelta en Fuji #83'))


def test_declared_preferences_outlive_a_context_reset_and_the_clear_button(world):
    a = world()
    a.ask('recuerda que me llamo Jon')
    a.ask('recuerda que por defecto miro las sesiones de carrera')
    a.ask('mejor vuelta en Fuji #83')
    a.ask('olvida el contexto')
    assert a.context.ident is None and (a.context.driver, a.context.kind) == ('Jon', 'Race')
    a.reset()                                                                   # chat «Limpiar»
    a.ask('mejor vuelta en Fuji #83')
    assert (a.context.driver, a.context.kind) == ('Jon', 'Race') and a.memory.continuity(False)['ident']
