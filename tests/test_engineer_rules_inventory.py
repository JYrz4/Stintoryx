"""ARCH-FIX-03 I2: inventory of the two symptom -> setup rule sources (analysis only, docs/ENGINEER_RULES_COMPARISON.md).

It pins both tables as they are today, so a change in either fails here until the comparison is reviewed.
The Knowledge Engine file is read with the AST (never executed). No rule is changed by this test.
"""
import ast
from pathlib import Path

import pytest

from stintoryx.engineering import race_engineer_coach as coach
from stintoryx.engineering import race_engineer_session as session

ROOT = Path(__file__).resolve().parents[1]
KE = ROOT / 'data/ai_engineer/coverage_v1_bridge2/package/nexo_offline_engineer/vendor/knowledge_engine/rules.py'

COACH = {
    'understeer_entry': ('RearBrakeSetting', 'FrontAntiSwaySetting', 'BrakeMigrationSetting'),
    'understeer_mid': ('FrontAntiSwaySetting', 'RearAntiSwaySetting', 'FWSetting'),
    'understeer_exit': ('DiffPreloadSetting', 'RearAntiSwaySetting'),
    'oversteer_entry': ('RearBrakeSetting', 'EngineBrakingMapSetting', 'BrakeMigrationSetting', 'RearAntiSwaySetting'),
    'oversteer_mid': ('RearAntiSwaySetting', 'RWSetting'),
    'oversteer_exit': ('TractionControlMapSetting', 'RearAntiSwaySetting', 'RWSetting'),
    'traction_exit': ('TractionControlMapSetting', 'RearAntiSwaySetting', 'RWSetting'),
    'abs_entry': ('BrakePressureSetting', 'AntilockBrakeSystemMapSetting'),
}
HOST_EXTRA = {'kerbs': ('FastBumpSetting', 'FastBumpSetting', 'Front3rdFastBumpSetting', 'RideHeightSetting'),
              'slow_response': ('FrontAntiSwaySetting', 'SlowBumpSetting')}
KE_RULES = {
    'RULE_HYPERCAR_HS_UNDERSTEER': ('HIGH_SPEED_UNDERSTEER', 'FrontRideHeight / Front3rdPackerSetting', 'DECREASE'),
    'RULE_LMP2_GT3_HS_UNDERSTEER': ('HIGH_SPEED_UNDERSTEER', 'FrontWingSetting / FrontFlapSetting', 'INCREASE'),
    'RULE_HS_OVERSTEER_LOW_DRAG': ('HIGH_SPEED_OVERSTEER', 'RearRideHeight / DiffCoastSetting', 'DECREASE'),
    'RULE_HS_OVERSTEER_HIGH_DOWNFORCE': ('HIGH_SPEED_OVERSTEER', 'RearWingSetting', 'INCREASE'),
    'RULE_MECH_LS_EXIT_OVERSTEER': ('LOW_SPEED_EXIT_OVERSTEER', 'DiffPowerSetting', 'DECREASE'),
    'RULE_MECH_LS_APEX_UNDERSTEER': ('LOW_SPEED_APEX_UNDERSTEER', 'FrontAntiRollBar', 'DECREASE'),
    'RULE_HYPERCAR_TRAIL_ENTRY_INSTABILITY': ('ENTRY_OVERSTEER_TRAIL_BRAKING', 'DiffCoastSetting / BrakeMigrationSetting',
                                              'INCREASE'),
    'RULE_LMP2_GT3_TRAIL_ENTRY_INSTABILITY': ('ENTRY_OVERSTEER_TRAIL_BRAKING', 'DiffCoastSetting / RearBrakeSetting',
                                              'INCREASE'),
    'RULE_BRAKE_STRAIGHT_LINE_INSTABILITY': ('STRAIGHT_LINE_BRAKING_INSTABILITY', 'RearBrakeSetting / BrakeBiasSetting',
                                             'INCREASE'),
    'RULE_DAMP_KERB_HARSHNESS': ('KERB_RIDING_INSTABILITY', 'FastReboundDamping', 'INCREASE'),
}
# documented relations (docs/ENGINEER_RULES_COMPARISON.md): KE rule -> coach/HOST symptom it was compared with
RELATIONS = {'RULE_LMP2_GT3_HS_UNDERSTEER': ('understeer_mid', 'equivalent'),
             'RULE_MECH_LS_APEX_UNDERSTEER': ('understeer_mid', 'equivalent'),
             'RULE_HS_OVERSTEER_HIGH_DOWNFORCE': ('oversteer_mid', 'equivalent'),
             'RULE_MECH_LS_EXIT_OVERSTEER': ('oversteer_exit', 'partial'),
             'RULE_HYPERCAR_TRAIL_ENTRY_INSTABILITY': ('oversteer_entry', 'possible_contradiction_migration'),
             'RULE_LMP2_GT3_TRAIL_ENTRY_INSTABILITY': ('oversteer_entry', 'partial'),
             'RULE_DAMP_KERB_HARSHNESS': ('kerbs', 'complementary')}


def _ke_rules():
    tree = ast.parse(KE.read_text(encoding='utf-8-sig'))
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'EngineeringRule':
            kw = {k.arg: k.value for k in node.keywords}
            out[ast.literal_eval(kw['rule_id'])] = tuple(ast.literal_eval(kw[k]) for k in
                                                         ('issue_pattern', 'lmu_parameter_key', 'recommended_direction'))
    return out


def test_coach_and_host_tables_are_the_compared_ones():
    assert {s: tuple(k for k, _d, _r in rows) for s, rows in coach.SETUP_OPTIONS.items()} == COACH
    assert {s: tuple(r[0] for r in rows) for s, rows in session._EXTRA.items()} == HOST_EXTRA


def test_knowledge_engine_rules_are_the_compared_ones():
    if not KE.is_file():
        pytest.skip('AI engineer release coverage_v1_bridge2 not installed here')
    assert _ke_rules() == KE_RULES


