"""0.3: resilient profiles, preset catalogue, UI controls, and embedded art assets."""
import json
from pathlib import Path
import pytest
from stintoryx.ui.appearance import (THEMES, DEFAULTS, AppearanceStore,
                           palette, validate_profile, valid_hex_color)
from stintoryx.ui.theme import build_stylesheet


def test_all_themes_and_custom_overrides():
    assert len(THEMES) == 29
    assert len({t.name for t in THEMES.values()}) == len(THEMES)
    p = dict(DEFAULTS, custom_accent='#ab38f4', custom_bg='#090909',
             custom_panel='#151515')
    generated = palette('rally', p)
    assert generated['accent'] == '#ab38f4'
    assert generated['bg'] == '#090909'
    assert generated['bg_panel'] == '#151515'
    assert palette('rally')['accent'] == THEMES['rally'].accent


def test_profile_03_roundtrip_with_color_animation(tmp_path):
    s = AppearanceStore(tmp_path/'a.json')
    s.update(theme='sakura', custom_accent='#fF0066', animation_level=3,
             pause_effects_in_gaming=False)
    target = tmp_path/'export.json'
    s.export(target)
    assert json.loads(target.read_text())['format'] == 'nexo-appearance-v4'
    fresh = AppearanceStore(tmp_path/'b.json')
    fresh.import_profile(target)
    assert fresh.profile == s.profile
    assert fresh.profile['custom_accent'] == '#ff0066'


def test_legacy_v1_export_still_imports(tmp_path):
    legacy = {key: value for key,value in DEFAULTS.items()
              if key not in ('custom_accent', 'custom_bg', 'custom_panel', 'custom_text',
                             'animation_level','effects_enabled','pause_effects_in_gaming')}
    path = tmp_path/'v1.json'
    path.write_text(json.dumps({'format':'nexo-appearance-v1',**legacy}))
    s = AppearanceStore(tmp_path/'new.json')
    s.import_profile(path)
    assert s.profile['effects_enabled'] is True
    assert s.profile['custom_accent'] is None


@pytest.mark.parametrize('key,value', [('custom_accent','#zzzzzz'),
    ('custom_bg','#ff'), ('animation_level',4),('animation_level',True),
    ('pause_effects_in_gaming','true')])
def test_malformed_v3_import_fails_without_touching_existing(tmp_path,key,value):
    s = AppearanceStore(tmp_path/'existing.json')
    s.update(theme='gt')
    old = s.path.read_bytes()
    candidate = {**DEFAULTS, key:value,'format':'nexo-appearance-v4'}
    f=tmp_path/'bad.json';f.write_text(json.dumps(candidate))
    with pytest.raises(ValueError): s.import_profile(f)
    assert s.path.read_bytes()==old


def test_shared_controls_and_assets():
    css=build_stylesheet(palette('default'))
    assert 'QComboBox::down-arrow' in css
    assert 'QCheckBox::indicator:checked' in css
    assets=Path(__file__).resolve().parent.parent/'assets'/'ui'
    assert (assets/'chevron_down.svg').is_file()
    assert (assets/'check.svg').is_file()
    assert (assets/'stintoryx.ico').is_file()


def test_palette_validation():
    assert valid_hex_color('#DDaaff')
    assert not valid_hex_color('#xyzxyz')
    assert validate_profile({'custom_bg':'invalid'})['custom_bg'] is None
