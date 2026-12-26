"""Qualitative coupling from the Engineer Intelligence Lab for the existing V3 options."""

# A link is a consideration for the next test. Keep the coupled settings fixed.
COUPLED = {
    'FrontAntiSwaySetting': ('RearAntiSwaySetting', 'SpringSetting', 'RideHeightSetting'),
    'RearAntiSwaySetting': ('FrontAntiSwaySetting', 'DiffPreloadSetting', 'SpringSetting'),
    'SpringSetting': ('RideHeightSetting', 'SlowBumpSetting', 'FastBumpSetting', 'FrontAntiSwaySetting', 'RearAntiSwaySetting'),
    'FWSetting': ('RWSetting', 'RideHeightSetting'),
    'RWSetting': ('FWSetting', 'RideHeightSetting'),
    'RideHeightSetting': ('SpringSetting', 'FWSetting', 'RWSetting', 'FastBumpSetting'),
    'RearBrakeSetting': ('BrakeMigrationSetting', 'EngineBrakingMapSetting', 'BrakePressureSetting'),
    'BrakeMigrationSetting': ('RearBrakeSetting', 'EngineBrakingMapSetting'),
    'EngineBrakingMapSetting': ('RearBrakeSetting', 'DiffPreloadSetting'),
    'DiffPreloadSetting': ('RearAntiSwaySetting', 'TractionControlMapSetting'),
    'SlowBumpSetting': ('SpringSetting', 'FastBumpSetting'),
    'FastBumpSetting': ('SlowBumpSetting', 'SpringSetting', 'RideHeightSetting'),
    'TractionControlMapSetting': ('DiffPreloadSetting', 'RearAntiSwaySetting'),
    'BrakePressureSetting': ('RearBrakeSetting', 'AntilockBrakeSystemMapSetting'),
}
SIDE_EFFECTS = {
    ('FrontAntiSwaySetting', 'softer'): 'front_roll',
    ('RearAntiSwaySetting', 'stiffer'): 'rear_traction',
    ('SpringSetting', 'softer'): 'platform',
    ('FWSetting', 'more_front_wing'): 'aero_balance',
    ('RWSetting', 'more_rear_wing'): 'rear_aero_balance',
    ('RideHeightSetting', 'lower'): 'bottoming_risk',
    ('RearBrakeSetting', 'bias_rearward'): 'rear_brake_stability',
}


def fast_slow_tension(items):
    usable = [i for i in items if not (i.get('dominated') or i.get('conflict'))]
    return (any(i.get('speed') == 'high' and i.get('symptom') == 'understeer' for i in usable)
            and any(i.get('speed') == 'low' and i.get('symptom') in ('oversteer', 'instability', 'traction') for i in usable))


MECHANISM = {
    'FWSetting': 'platform', 'RWSetting': 'platform', 'RideHeightSetting': 'platform',
    'SpringSetting': 'spring', 'FrontAntiSwaySetting': 'roll', 'RearAntiSwaySetting': 'roll',
    'SlowBumpSetting': 'damper', 'FastBumpSetting': 'damper',
    'DiffPreloadSetting': 'traction', 'TractionControlMapSetting': 'traction',
    'RearBrakeSetting': 'braking', 'BrakeMigrationSetting': 'braking',
    'EngineBrakingMapSetting': 'braking', 'BrakePressureSetting': 'braking',
}


def describe(key, direction, available, *, tension=False, speed=None):
    return {'coupled': [p for p in COUPLED.get(key, ()) if p in available],
            'mechanism': MECHANISM.get(key),
            'side_effect': SIDE_EFFECTS.get((key, direction)),
            'regime_risk': tension and (key, direction) == ('RearAntiSwaySetting', 'stiffer'),
            'regime_specific': tension and speed == 'high' and (key, direction) == ('FWSetting', 'more_front_wing')}
