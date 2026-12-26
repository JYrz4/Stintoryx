"""Synthetic regressions for the driver's corrections and cited evidence."""
import pytest

from stintoryx.engineering import engineer_chat, engineer_evidence, race_engineer_session as session


@pytest.mark.parametrize(('words', 'phase', 'speed', 'axle'), (
    ('Subvira en el vértice de las curvas rápidas. Rectifico, en la salida de las curvas lentas.',
     ['exit'], 'low', None),
    ('La trasera sobrevira al salir. Corrijo, en la entrada y en el eje delantero.',
     ['entry'], None, 'front'),
    ('Understeer on entry in slow corners. I meant at the apex in fast corners.',
     ['mid'], 'high', None),
))
def test_explicit_correction_replaces_the_named_fields(words, phase, speed, axle):
    result = session.parse_sensations(words)
    assert not result.get('correction_pending')
    assert len(result['items']) == 1
    item = result['items'][0]
    assert (item['phases'], item['speed'], item.get('declared_axle')) == (phase, speed, axle)
    assert item['corrections']


@pytest.mark.parametrize('correction', (
    'Corrijo, no en la salida.',
    'Rectifico, en curvas lentas y rápidas.',
    'Corrijo, quiero priorizar otro objetivo.',
    'Corrijo, en el eje delantero y en el eje trasero.',
))
def test_ambiguous_correction_suspends_old_remark(correction):
    result = session.parse_sensations('Subvira en el vértice. ' + correction)
    assert result['correction_pending']
    assert result['items'][0]['dominated']
    assert 'correction' in result['questions']


def test_explicit_withdrawal_and_ordinary_negative_symptom():
    withdrawn = session.parse_sensations('Sobrevira en la salida. Corrijo, ya no sobrevira.')
    assert not withdrawn.get('correction_pending')
    assert withdrawn['items'][0]['dominated'] and withdrawn['positives']
    negative = session.parse_sensations('El coche no gira en la entrada.')
    assert negative['items'][0]['symptom'] == 'understeer'


def test_chat_correction_and_base_digest_bind_the_context():
    chat = engineer_chat.Conversation()
    first = {'setup': {'name': 'base', 'car': 'test', 'track': 'Fuji', 'digest': 'old'}}
    chat.ask('Subvira en el vértice en curvas lentas.', first)
    turn = chat.ask('Rectifico, en curvas rápidas.', first)
    follow = chat.ask('¿Y eso?', first)
    assert next(line for line in turn['lines'] if line['key'] == 'heard')['speed'] == 'high'
    assert follow['words'] == turn['words']
    second = {'setup': dict(first['setup'], digest='new')}
    turn = chat.ask('Corrijo, en la salida.', second)
    assert turn['notice'] == 'context_changed'
    assert turn['words'] is None


def test_new_objective_revalidates_prior_verdict_without_rewriting_it():
    record = {'created': '2026-11-30', 'objective': 'race',
              'result': {'verdict': 'worse', 'decision': 'revert', 'applied': 'all'}}
    past = session._past(record, {'objective': 'qualifying'})
    assert past['verdict'] == 'worse' and past['revalidate'] == ['objective']
    assert not session.counts_as_worse(past)
    assert session.counts_as_worse(session._past(record, {'objective': 'race'}))


@pytest.mark.parametrize(('phrase', 'verdict'), (
    ('Tu velocidad mínima no fue superior.', 'direction'),
    ('Tu velocidad mínima no fue inferior.', None),
    ('Your minimum speed was not higher.', 'direction'),
    ('Your minimum speed was higher.', None),
))
def test_comparison_polarity(phrase, verdict):
    facts = [{'id': 'F1', 'data': [{'q': 'min_speed', 'yours': 125, 'ref': 115, 'unit': 'km/h'}]}]
    assert engineer_evidence.check({'text': phrase}, facts) == verdict


def test_typed_comparison_rejects_equality_as_lower_and_invalid_types():
    facts = [{'id': 'F1', 'data': [{'q': 'min_speed', 'yours': 125, 'ref': 125, 'unit': 'km/h'}]}]
    claim = {'fact': 'F1', 'quantity': 'min_speed', 'subject': 'yours'}
    assert engineer_evidence.check({'assert': dict(claim, relation='equal')}, facts) is None
    assert engineer_evidence.check({'assert': dict(claim, relation='lower')}, facts) == 'assert_mismatch'
    assert engineer_evidence.check({'assert': dict(claim, value='125')}, facts) == 'assert_mismatch'
    assert engineer_chat.check_claim({'kind': 'measured', 'text': '125', 'sources': [{}]}, facts) == 'source'


def test_guided_session_receives_the_corrected_words_and_refreshes_memory(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from tests.test_engineer_v3 import _v3_view

    app = QApplication.instance() or QApplication([])
    view = _v3_view(tmp_path, monkeypatch)
    guided, cycle = view._session, view._cycle
    try:
        cycle.ask('Subvira en el vértice de las curvas rápidas.')
        turn = cycle.ask('Rectifico, en la salida de las curvas lentas.')
        cycle._btn_carry.click()
        assert guided._feel.toPlainText() == turn['words']
        guided.interpret()
        item = guided.parsed['items'][0]
        assert item['phases'] == ['exit'] and item['speed'] == 'low'
        index = guided._objective.findData('qualifying')
        assert index >= 0
        guided._objective.setCurrentIndex(index)
        guided._objective.activated.emit(index)
        assert guided.memory_context()['objective'] == 'qualifying'
        assert guided.parsed['items'][0]['phases'] == ['exit']
    finally:
        view.close()


def test_a_later_explicit_correction_resolves_a_pending_one():
    chat = engineer_chat.Conversation()
    facts = {'setup': {'name': 'base', 'track': 'Fuji'}}
    chat.ask('Subvira en la salida de curvas lentas.', facts)
    pending = chat.ask('Corrijo, no al salir.', facts)
    assert any(line['key'] == 'correction_pending' for line in pending['lines'])
    resolved = chat.ask('Rectifico, en la entrada.', facts)
    assert next(line for line in resolved['lines'] if line['key'] == 'heard')['phases'] == ['entry']


def test_a_speed_change_cannot_resolve_an_uncertain_phase():
    result = session.parse_sensations(
        'Subvira en la salida. Corrijo, no al salir. Rectifico, en curvas lentas.')
    assert result['correction_pending'] and result['items'][0]['dominated']
