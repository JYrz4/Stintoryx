"""Synthetic DEMO recording around the bundled Circuit de la Sarthe, for screenshots only.

A point mass with constant grip and power follows the reference centreline. It is not LMU data and says so in
its metadata; the reader verifies it exactly like a real recording.
"""
from __future__ import annotations

from bisect import bisect_right
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START, STEP = 1000.0, 5                                   # seconds on the clock, metres between nodes
EARTH = 6_371_008.8
# Grip missing in some corner of each lap: (metres from the line, width, share of grip lost)
LAPS = (((0, 13_000, .02),), (), ((1400, 160, .06), (6200, 170, .10), (10_600, 190, .22)),
        ((6200, 170, .16), (12_800, 200, .12)), ((3000, 9000, .05), (10_600, 190, .12)))


def smooth(values, reach):
    n = len(values)
    total = sum(values[i % n] for i in range(-reach, reach + 1))
    out = []
    for i in range(n):
        out.append(total / (2 * reach + 1))
        total += values[(i + reach + 1) % n] - values[(i - reach) % n]
    return out


def line():
    points = json.loads((ROOT / "data/tracks/sarthe_v1_1/centerline.json").read_text(encoding="utf-8"))["points"][::STEP]
    x, y = (smooth(smooth([p[axis] for p in points], 3), 3) for axis in (0, 1))
    bend = []
    for i in range(len(x)):
        ax, ay, bx, by, cx, cy = x[i - 2], y[i - 2], x[i], y[i], x[(i + 2) % len(x)], y[(i + 2) % len(x)]
        sides = math.dist((ax, ay), (bx, by)) * math.dist((bx, by), (cx, cy)) * math.dist((ax, ay), (cx, cy))
        bend.append(abs(2 * ((bx - ax) * (cy - ay) - (by - ay) * (cx - ax))) / max(sides, 1e-9))
    return x, y, smooth(bend, 3)


def speeds(bend, losses):
    n, limit = len(bend), []
    for i, k in enumerate(bend):
        grip = 2.3 * (1 - sum(share * math.exp(-((i * STEP - at) / width) ** 2) for at, width, share in losses))
        down = k - grip * .0011
        limit.append(min(79., math.sqrt(grip * 9.81 / down)) if down > 0 else 79.)
    v = limit[:]
    for i in range(2 * n):                                # two turns settle the join at the line
        u = v[(i - 1) % n]
        v[i % n] = min(v[i % n], math.sqrt(u * u + 2 * STEP * (min(6.2, 265 / u) - .00046 * u * u)))
    for i in range(2 * n, 0, -1):
        u = v[i % n]
        v[(i - 1) % n] = min(v[(i - 1) % n], math.sqrt(u * u + 2 * STEP * (11 + .0008 * u * u)))
    return smooth(v, 2)


def build(path):
    import duckdb

    x, y, bend = line()
    n, clock, runs = len(x), START, []
    for losses in LAPS:
        v = speeds(bend, losses)
        times = [clock]
        for i in range(n):
            times.append(times[-1] + STEP * 2 / (v[i] + v[(i + 1) % n]))
        end = round(times[-1], 1)                         # laps start on the reader's 10 Hz grid
        times = [clock + (t - clock) * (end - clock) / (times[-1] - clock) for t in times]
        runs.append((clock, end, times, v))
        clock = end

    def at(t):
        begin, end, times, v = next(run for run in runs if t < run[1] or run is runs[-1])
        i = min(n - 1, bisect_right(times, t) - 1)
        share = min(1., (t - times[i]) / (times[i + 1] - times[i]))
        j = (i + 1) % n
        speed = v[i] + (v[j] - v[i]) * share
        return ((i + share) * STEP, speed, (v[j] ** 2 - v[i] ** 2) / 2 / STEP, x[i] + (x[j] - x[i]) * share,
                y[i] + (y[j] - y[i]) * share)

    ticks = round((clock - START) * 100) + 1
    rows = [at(START + i / 100) for i in range(ticks)]
    drive = [a + .00046 * v * v for _, v, a, _, _ in rows]
    lat0, lon0 = 47.95, .21
    channels = {
        "GPS Time": (100, "s", [START + i / 100 for i in range(ticks)]),
        "Ground Speed": (100, "km/h", [row[1] * 3.6 for row in rows]),
        "Brake Pos": (50, "%", [min(100., max(0., (-d - .8) * 8)) for d in drive[::2]]),
        "Throttle Pos": (50, "%", [0. if d < -.3 else min(100., max(0., 100 * d / min(6.2, 265 / r[1])))
                                    for d, r in zip(drive[::2], rows[::2])]),
        "Lap Dist": (10, "m", [row[0] for row in rows[::10]]),
        "GPS Latitude": (10, "deg", [lat0 + math.degrees(row[4] / EARTH) for row in rows[::10]]),
        "GPS Longitude": (10, "deg", [lon0 + math.degrees(row[3] / EARTH / math.cos(math.radians(lat0))) for row in rows[::10]]),
    }
    with duckdb.connect(str(path)) as c:
        c.execute("CREATE TABLE channelsList(channelName VARCHAR, frequency INTEGER, unit VARCHAR)")
        for name, (rate, unit, values) in channels.items():
            c.execute("INSERT INTO channelsList VALUES (?, ?, ?)", [name, rate, unit])
            c.execute(f'CREATE TABLE "{name}"(value DOUBLE)')
            c.execute(f'INSERT INTO "{name}" SELECT unnest(?::DOUBLE[])', [values])
        c.execute('CREATE TABLE "Lap"(ts DOUBLE, value INTEGER)')
        c.execute('CREATE TABLE "Lap Time"(ts DOUBLE, value DOUBLE)')
        for number, (begin, end, _, _) in enumerate(runs):
            c.execute('INSERT INTO "Lap" VALUES (?, ?)', [begin, number])
            c.execute('INSERT INTO "Lap Time" VALUES (?, ?)', [end, round(end - begin, 3)])
        c.execute('INSERT INTO "Lap" VALUES (?, ?)', [clock, len(runs)])
        c.execute("CREATE TABLE metadata(key VARCHAR, value VARCHAR)")
        c.executemany("INSERT INTO metadata VALUES (?, ?)", [
            ("VehicleName", "DEMO GT3"), ("TrackName", "Circuit de la Sarthe"), ("Session", "DEMO"), ("DriverName", "Piloto DEMO")])
    return [round(end - begin, 3) for begin, end, _, _ in runs]
