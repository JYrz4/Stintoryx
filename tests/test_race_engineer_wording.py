"""ENG-LEX-01: everyday wording (ES/EN) reaches the right symptom, and neutral wording reaches none.

Phrases are grouped in few tests on purpose: tests/conftest.py inventories config/ and data/ around each one.
"""
from stintoryx.engineering.race_engineer_session import parse_sensations


def _symptoms(text):
    return [i['symptom'] for i in parse_sensations(text)['items']]


COMPLAINTS = [
    # the car does not follow the steering
    ('Entro en la curva y el coche sigue recto', 'understeer'),
    ('Giro el volante y no pasa nada', 'understeer'),
    ('Me voy ancho en todas las curvas rápidas', 'understeer'),
    ('Las ruedas de delante no agarran a mitad de curva', 'understeer'),
    ('No me gira el coche en las lentas', 'understeer'),
    ('Tengo que levantar para que entre en el vértice', 'understeer'),
    ('The front just gives up mid corner', 'understeer'),
    ("I can't get the car to the apex", 'understeer'),
    ("The car doesn't turn", 'understeer'),
    # the rear goes
    ('El coche se me pone de lado al acelerar', 'oversteer'),
    ('Voy contravolanteando todo el rato en las rápidas', 'oversteer'),
    ('Atrás no tengo agarre', 'oversteer'),
    ('Las traseras resbalan al salir', 'oversteer'),
    ('Rear end is all over the place on exit', 'oversteer'),
    ('I keep spinning on the way out of the hairpin', 'oversteer'),
    # drive
    ('Cuando piso el acelerador las ruedas derrapan', 'traction'),
    ('No tracciona nada saliendo de las lentas', 'traction'),
    ('No traction on exit', 'traction'),
    ('The wheels are spinning on exit', 'traction'),
    # braking
    ('Freno en línea recta y el coche se cruza', 'braking_instability'),
    ('Al frenar fuerte se me descontrola', 'braking_instability'),
    ('It wants to swap ends under braking', 'braking_instability'),
    # kerbs, confidence
    ('Los pianos me desestabilizan el coche', 'kerbs'),
    ('Al pisar el bordillo salgo volando', 'kerbs'),
    ('No tengo confianza en la curva 1', 'low_confidence'),
]
NEUTRAL = [
    'Ya no me voy ancho', 'El coche ya no se me pone de lado', 'No tengo que contravolantear', 'I never spin',
    "The car doesn't run wide any more", "The rear doesn't slide any more", 'Los pianos no me desestabilizan',
    'Tracciona muy bien', 'Tengo mucha confianza en el coche', 'Atrás tengo mucho agarre',
    'Las ruedas de delante agarran bien', 'The front has plenty of grip', 'Freno en línea recta y el coche va perfecto',
    'Hace dos vueltas atrás cambié los neumáticos', 'Voy largo de gasolina', 'The track is wide here',
    'He adelantado a dos coches en la recta', 'No me da miedo la curva 1',
    # another car, the pits, a yielded line, time: not the balance of this car
    'The car in front spins', 'El coche de delante se va ancho', 'El rival se va de lado', 'Me voy recto a boxes',
    'El de atrás me adelanta en la recta', 'I go wide to let him pass', 'I lose two tenths at the rear of the lap',
    'Pierdo tiempo atrás en el tráfico', 'Freno y el coche no se cruza', 'No salta en los pianos', 'Atrás no resbala',
]


def test_everyday_wording_reaches_its_symptom():
    assert {t: _symptoms(t) for t, _ in COMPLAINTS} == {t: [s] for t, s in COMPLAINTS}


def test_neutral_or_negated_wording_is_never_a_symptom():
    assert {t: _symptoms(t) for t in NEUTRAL if _symptoms(t)} == {}


def test_pulling_to_one_side_is_asked_about_never_read_as_rear_instability():
    # one-sided pull: damage, tyres or camber, not the rear instability the braking patterns describe
    parsed = parse_sensations('Freno en línea recta y el coche tira hacia un lado')
    assert parsed['items'] == [] and parsed['questions'] == ['nothing']


def test_a_symptom_caused_by_the_car_in_front_is_still_the_drivers():
    assert _symptoms('El coche de delante me quita aire y subvira') == ['understeer']


def test_new_exit_wording_gives_the_phase():
    for text in ('Me voy ancho cuando abro gas', 'I run wide on the way out'):
        assert parse_sensations(text)['items'][0]['phases'] == ['exit'], text
