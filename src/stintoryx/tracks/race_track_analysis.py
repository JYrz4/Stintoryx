"""TRACK-VIS-02: driving analysis over the car's RECORDED path (no Qt). Reuses stintoryx.tracks.race_spatial_track (the path and
its measured reference ticks) and stintoryx.tracks.race_track_scene (channel colours, last-real-sample channels).

* Colours: the recorded channel sample (Ground Speed, Brake Pos, Throttle Pos) at each recorded position's time, as the
  3D viewer colours its line (stintoryx.tracks.race_track_scene.sample_colors). Positions and channels are aligned by RECONSTRUCTED
  time (GPS ticks by rate, phase within one period not verified); a sample older than one own period is no value, and a
  position without time or value has no colour.
* Stretch: the samples whose measured time lies in the timeline's window [lo, hi] (a lap, a braking event or a Lab
  stretch opened in Telemetry); never extended to neighbouring samples, never joined across a gap.
* Readout: the last real value of each channel at a sample's time (no interpolation).
Nothing here is circuit geometry: the path is where the car went, never the track's layout, width or limits.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from types import SimpleNamespace

from stintoryx.tracks import race_track_scene as sc

PATH_MODES = ('path', 'speed', 'brake', 'throttle')
READOUT_CHANNELS = ('Ground Speed', 'Brake Pos', 'Throttle Pos', 'Lap Dist')


def path_colors(track, mode, channels):
    """({index: rgb 0-1}, (lo, hi, unit)) for a channel mode; ({}, None) for the plain path or without a time link."""
    if mode == 'path' or not track or not track.get('timed'):
        return {}, None
    return sc.sample_colors(SimpleNamespace(times=track['times'], segments=track['segments']), mode, channels or {})


def window_indices(track, lo, hi):
    """Sample indices whose measured time is within [lo, hi], in time order; [] without a time link."""
    if not track or not track.get('timed') or lo is None or hi is None or hi < lo:
        return []
    times = track['timed_times']
    return track['timed_index'][bisect_left(times, lo - 1e-9):bisect_right(times, hi + 1e-9)]


def is_partial(track, lo, hi):
    """Is [lo, hi] a stretch, i.e. narrower than the recorded positions' own time span?"""
    if not track or not track.get('timed') or not track['timed_times'] or lo is None or hi is None:
        return False
    return lo > track['timed_times'][0] + 1e-9 or hi < track['timed_times'][-1] - 1e-9


def window_bounds(track, indices):
    """(x0, y0, x1, y1) of the samples, or None."""
    xy = track.get('xy_by_index') or {}
    points = [xy[i] for i in indices if i in xy]
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def readout(track, channels, index):
    """{'time', channel name: last real value at the sample's time (None if none)} or None without a time."""
    times = track.get('times') if track and track.get('timed') else None
    if times is None or index is None or not 0 <= index < len(times):
        return None
    t = times[index]
    out = {'time': t}
    for name in READOUT_CHANNELS:
        channel = (channels or {}).get(name)
        out[name] = channel.at(t) if channel is not None else None
    return out


class NearestIndex:
    """Grid of the recorded samples (CELL_M squares): the sample nearest a point within `radius`, without scanning a
    whole stint (22 648 positions) on every mouse move."""
    CELL_M = 25.0

    def __init__(self, track):
        self.cells, self.xy = {}, {}
        for segment in (track or {}).get('segments') or ():
            for i, (x, y) in zip(segment['indices'], segment['points']):
                self.xy[i] = (x, y)
                self.cells.setdefault((int(x // self.CELL_M), int(y // self.CELL_M)), []).append((i, x, y))

    def nearest(self, x, y, radius, allowed=None):
        """Index of the closest sample within `radius` (only among `allowed` indices when given), or None."""
        reach = int(radius // self.CELL_M) + 1
        cx, cy = int(x // self.CELL_M), int(y // self.CELL_M)
        best = None
        for gx in range(cx - reach, cx + reach + 1):
            for gy in range(cy - reach, cy + reach + 1):
                for i, px, py in self.cells.get((gx, gy), ()):
                    if allowed is not None and i not in allowed:
                        continue
                    d = (px - x) ** 2 + (py - y) ** 2
                    if d <= radius * radius and (best is None or d < best[0]):
                        best = (d, i)
        return None if best is None else best[1]


def channels_of(series):
    """TimelineView series -> {name: stintoryx.tracks.race_track_scene.Channel} (as the 3D viewer builds them)."""
    return {s.name: sc.Channel(s.times, s.values, s.hz, s.kind == 'step') for s in series or ()}
