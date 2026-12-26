"""RE-VIS-03: read-only adapter between existing reader data and the visual panels.

Inputs are only what Stintoryx already reads:
  * ``session_metadata`` from stintoryx.telemetry.race_duckdb (LMU-declared identity, declared layout and the
    native channel catalogue: name / rate / unit, never values);
  * timeline series (stintoryx.telemetry.race_duckdb timeline contract, as built by stintoryx.ui.widgets.race_timeline):
    any object with ``name``, ``unit``, ``hz``, ``basis``, ``kind``, ``values`` and
    ``sample_at_or_before(t)``.
Every value carries its provenance. Nothing is interpolated, extrapolated or simulated: a channel
that does not exist stays NOT_AVAILABLE, and a channel present in the recording but not read by
Stintoryx is reported as such, without a value.
"""

MEASURED = 'measured'            # own timestamp on the reference clock (GPS Time, Gear events)
RECONSTRUCTED = 'reconstructed'  # continuous channel placed on measured reference ticks by rate
DECLARED = 'declared'            # LMU metadata or channel catalogue
CALCULATED = 'calculated'        # derived by Stintoryx from real samples (ranges, ages)
PARTIAL = 'partial'              # present but not alignable / not verified
NOT_AVAILABLE = 'not_available'
CATALOG_ONLY = 'catalog_only'    # declared in the recording, not read by Stintoryx

# (instrument key, native LMU channel, unit as declared by the reader)
INSTRUMENTS = (
    ('speed', 'Ground Speed', 'km/h'),
    ('rpm', 'Engine RPM', 'RPM'),
    ('throttle', 'Throttle Pos', '%'),
    ('brake', 'Brake Pos', '%'),
    ('gear', 'Gear', ''),
    ('steering', 'Steering Pos', '%'),
    ('distance', 'Lap Dist', 'm'),
)

# Catalogue groups for "other channels": names only, matched by the native LMU name.
CHANNEL_GROUPS = (
    ('tyres', ('Tyres', 'Wheel Speed')),
    ('brakes', ('Brake', 'Brakes')),
    ('powertrain', ('Engine', 'Clutch', 'Turbo', 'Regen', 'SoC', 'Virtual Energy', 'Fuel', 'TC')),
    ('chassis', ('RideHeight', 'FrontRideHeight', 'RearRideHeight', 'Front3rd', 'Rear3rd', 'Susp',
                 'G Force', 'Steering Shaft', 'FFB')),
    ('position', ('GPS', 'Lap Dist', 'Total Dist', 'Path Lateral', 'Track Edge')),
    ('environment', ('Ambient', 'Track Temperature', 'Wind', 'SurfaceTypes')),
)

SPATIAL_CHANNELS = ('GPS Latitude', 'GPS Longitude')


def _declared(meta, value_key, origin_key):
    value = (meta or {}).get(value_key)
    ok = isinstance(value, str) and value.strip() and (meta or {}).get(origin_key) == 'VERIFIED'
    return {'value': value.strip() if ok else None, 'provenance': DECLARED if ok else NOT_AVAILABLE}


def identity(meta):
    """Car, class, circuit, layout and session exactly as LMU declared them (or not available)."""
    meta = meta if isinstance(meta, dict) else {}
    car = _declared(meta, 'car_name', 'car_origin')
    car_class = (_declared(dict(meta, class_origin=meta.get('car_origin')), 'car_class', 'class_origin')
                 if car['value'] else {'value': None, 'provenance': NOT_AVAILABLE})
    return {
        'car': car,
        'car_class': car_class,
        'circuit': _declared(meta, 'circuit_id', 'circuit_origin'),
        'layout': _declared(meta, 'track_layout', 'layout_origin'),
        'session': _declared(meta, 'session_type', 'session_origin'),
    }


def catalog(meta):
    entries = (meta or {}).get('channel_catalog') if isinstance(meta, dict) else None
    return {e['name']: e for e in entries or () if isinstance(e, dict) and isinstance(e.get('name'), str)}


def channel_groups(meta):
    """Native channels by group: availability (name, rate, unit) only, no values."""
    names = catalog(meta)
    groups = []
    for key, prefixes in CHANNEL_GROUPS:
        members = sorted(n for n in names if n.startswith(prefixes))
        groups.append({'key': key, 'channels': [names[n] for n in members]})
    return groups


def instruments(meta, series, unavailable=()):
    """Status of every instrument channel: read by Stintoryx (with basis), partial, catalogue-only or absent."""
    by_name = {s.name: s for s in series or ()}
    reasons = dict(unavailable or ())
    names = catalog(meta)
    result = []
    for key, channel, unit in INSTRUMENTS:
        s = by_name.get(channel)
        entry = {'key': key, 'channel': channel, 'unit': unit, 'hz': None, 'reason': None}
        if s is not None:
            entry.update(status=MEASURED if s.basis == 'measured' else RECONSTRUCTED,
                         hz=getattr(s, 'hz', None), unit=s.unit or unit,
                         phase_s=getattr(s, 'phase_s', None),
                         range=getattr(s, 'value_range', None) or (min(s.values), max(s.values)))  # CALCULATED from
            # real samples; a series computes it once at load (a 37k-sample stint cost 17 ms per cursor move)
        elif channel in reasons:
            entry.update(status=PARTIAL, reason=reasons[channel])
        elif channel in names:
            entry.update(status=CATALOG_ONLY, hz=names[channel].get('hz'), unit=names[channel].get('unit') or unit)
        else:
            entry.update(status=NOT_AVAILABLE)
        result.append(entry)
    return result


def snapshot(series, t):
    """Values of the last real sample at or before t, with sample time and age. Never interpolated."""
    if t is None:
        return {}
    by_name = {s.name: s for s in series or ()}
    values = {}
    for key, channel, _unit in INSTRUMENTS:
        s = by_name.get(channel)
        hit = s.sample_at_or_before(t) if s is not None else None
        if hit is None:
            continue
        sample_t, value = hit
        values[key] = {'value': value, 'sample_time': sample_t, 'age_s': max(0.0, t - sample_t),
                       'provenance': MEASURED if s.basis == 'measured' else RECONSTRUCTED}
    return values


def gear_label(value):
    """LMU gear convention: 0 neutral, negative reverse."""
    if value is None:
        return None
    gear = int(round(value))
    return 'N' if gear == 0 else 'R' if gear < 0 else str(gear)


def spatial(meta):
    """What spatial evidence the recording declares. Declared channels are not geometry."""
    names = catalog(meta)
    gps = all(n in names for n in SPATIAL_CHANNELS)
    distance = 'Lap Dist' in names
    if not names:
        status = 'unknown'
    elif gps:
        status = 'gps_declared_not_read'
    elif distance:
        status = 'distance_only'
    else:
        status = 'none'
    return {'status': status, 'gps': gps, 'lap_distance': distance,
            'path_lateral': 'Path Lateral' in names, 'track_edge': 'Track Edge' in names,
            'channels': [names[n] for n in (*SPATIAL_CHANNELS, 'Lap Dist', 'Path Lateral', 'Track Edge')
                         if n in names]}


def track(meta, svm_track=None):
    """Circuit card data: declared name/layout, identification origin and spatial availability."""
    ident = identity(meta)
    if ident['circuit']['value']:
        origin = 'lmu_metadata'
    elif svm_track:
        origin = 'svm_file'
    else:
        origin = 'none'
    return {'circuit': ident['circuit'], 'layout': ident['layout'], 'origin': origin,
            'svm_track': svm_track, 'spatial': spatial(meta)}
