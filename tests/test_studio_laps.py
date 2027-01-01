"""The common distance axis of Telemetry says exactly what the product's own comparison says."""
import math

import pytest

from stintoryx.telemetry.race_telemetry import LapTrace, Sample, analyze_lap, compare_laps
from stintoryx.ui.studio.laps import Lap, Pair, figures
from stintoryx.ui.studio.relief import Stretch
from stintoryx.ui.widgets.race_timeline import TimelineSeries


def trace(slow=0., stretch=1., origin=3., car='A', complete=True):
    """5 km at 10 Hz with one braking zone at 2 km; `slow` takes speed off around it."""
    samples, metres, t = [], 0., 0.
    while metres < 5000:
        near = math.exp(-((metres - 2100) / 160) ** 2)
        speed = 70 - (38 + slow) * near
        samples.append(Sample(round(t, 3), origin + metres * stretch, speed, .9 if 1850 < metres < 2050 else 0.,
                              0. if 1840 < metres < 2150 else 1.))
        metres += speed * .1
        t += .1
    return LapTrace(car, 'T', tuple(samples), complete)


def test_accumulated_difference_matches_the_engine():
    a, b = trace(), trace(slow=9, stretch=1.004)
    pair = Pair(Lap(1, a), Lap(2, b))
    found = compare_laps(a, b, points=201)
    assert pair.total == pytest.approx(found.candidate_minus_reference_s, abs=1e-9)
    for point in found.delta_points:
        metres = pair.reference.length * point.progress_percent / 100
        assert pair.delta(metres) == pytest.approx(point.delta_time_s, abs=1e-6)
    assert pair.line.at[-1] == pytest.approx(pair.reference.length)
    assert pair.line.values[-1] == pytest.approx(pair.total, abs=1e-6)
    # Both laps end on the same point of the axis although their own distances differ.
    assert pair.channels['Ground Speed'].at[-1] == pytest.approx(pair.reference.length)


@pytest.mark.parametrize('other', [dict(car='B'), dict(stretch=1.05), dict(origin=400.), dict(complete=False)])
def test_a_pair_the_engine_rejects_is_never_drawn(other):
    with pytest.raises(ValueError):
        Pair(Lap(1, trace()), Lap(2, trace(**other)))


def test_zone_figures_come_from_the_recorded_samples():
    a, b = trace(), trace(slow=9)
    pair = Pair(Lap(1, a), Lap(2, b))
    rows = {f.name: f for f in figures(pair.reference, pair, Stretch(1800., 2400., 0., 2100.))}
    assert rows['Velocidad mínima'].reference == pytest.approx(min(s.speed_mps for s in a.samples) * 3.6)
    assert rows['Velocidad mínima'].gap < 0 < rows['Tiempo'].gap
    start = analyze_lap(a).brake_zones[0].start_distance_m - a.samples[0].distance_m
    assert rows['Empieza a frenar'].reference == pytest.approx(start / 1000)
    late = {f.name: f for f in figures(pair.reference, pair, Stretch(start + 40, 2400., 0., 2100.))}
    assert late['Empieza a frenar'].reference == pytest.approx(start / 1000)     # the braking already under way counts
    whole = {f.name: f for f in figures(pair.reference, pair, None)}
    assert whole['Tiempo'].gap == pytest.approx(pair.total) and 'Empieza a frenar' not in whole
    alone = figures(pair.reference, None, None)
    assert all(f.other is None and f.gap is None for f in alone)


def test_channels_keep_their_rate_and_the_state_the_lap_starts_with():
    a = trace()
    end = a.samples[-1].time_s
    fast = [100 + i / 100 for i in range(int(end * 100))]
    speed = TimelineSeries('Ground Speed', 'km/h', fast, [float(i) for i in range(len(fast))], kind='continuous',
                           basis='reconstructed', hz=100)
    gear = TimelineSeries('Gear', '', [90., 110., 500.], [4, 3, 6], kind='step', basis='measured')
    lap = Lap(1, a, (100., 100. + end), (speed, gear))
    assert len(lap.channels['Ground Speed'].at) == len(fast) and lap.channels['Ground Speed'].hz == 100
    assert lap.channels['Gear'].values == (4, 3) and lap.channels['Gear'].value(0.) == 4
    assert lap.channels['Gear'].at[1] == pytest.approx(lap.metres_at(10.))
    assert 'Steering Pos' not in lap.channels and lap.channels['Brake Pos'].hz == 0


def test_the_total_is_the_recorded_one_when_both_laps_have_it():
    a, b = trace(), trace(slow=9)
    calculated = Pair(Lap(1, a), Lap(2, b))
    assert calculated.gap == calculated.total
    assert Pair(Lap(1, a, seconds=80.123), Lap(2, b, seconds=80.5)).gap == pytest.approx(.377)
