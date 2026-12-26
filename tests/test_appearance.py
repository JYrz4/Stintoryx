"""NEXO visual preferences must not interfere with existing JARVIS settings."""
from __future__ import annotations
import json
from pathlib import Path

from stintoryx.ui.appearance import (THEMES, palette, effective_theme, AppearanceStore,
                           validate_profile, DEFAULTS)
from stintoryx.ui.theme import build_stylesheet, recolor_inline_styles


def test_18_unique_themes():
    assert len(THEMES) >= 18
    for key in THEMES:
        p = palette(key)
        assert p['bg'].startswith('#')
        assert p['accent'].startswith('#')


def test_auto_priority():
    p = dict(DEFAULTS, theme='purple', auto_day_night=True,
             auto_gaming=True, gaming_theme='wec')
    assert effective_theme(p, gaming=True, hour=12) == 'wec'
    assert effective_theme(p, gaming=False, hour=12) == 'soft_light'
    assert effective_theme(p, gaming=False, hour=22) == 'default'
    p['auto_day_night'] = False
    assert effective_theme(p, gaming=False, hour=22) == 'purple'


def test_bad_preferences_fail_closed():
    p = validate_profile({'theme': '../../../secret', 'density': 'wrong',
                          'auto_gaming': 'true', 'reduced_motion': 1})
    assert p['theme'] == 'default'
    assert p['density'] == 'comfortable'
    assert p['auto_gaming'] is False
    assert p['reduced_motion'] is False


def test_preferences_atomic_and_reload(tmp_path):
    path = tmp_path / 'settings' / 'appearance.json'
    store = AppearanceStore(path)
    assert not path.exists(), 'initial read must not modify user files'
    store.update(theme='wec', density='compact', auto_gaming=True)
    assert AppearanceStore(path).profile['theme'] == 'wec'
    assert json.loads(path.read_text())['density'] == 'compact'
    assert not list(path.parent.glob('*.tmp'))


def test_corrupt_file_is_not_overwritten(tmp_path):
    path = tmp_path / 'appearance.json'
    path.write_text('{broken')
    store = AppearanceStore(path)
    assert store.profile['theme'] == 'default'
    assert path.read_text() == '{broken'


def test_export_contains_only_allowed_keys(tmp_path):
    store = AppearanceStore(tmp_path / 'not_existing.json')
    target = tmp_path / 'export.json'
    store.export(target)
    d = json.loads(target.read_text())
    assert d['format'] == 'nexo-appearance-v4'
    assert set(d) == set(DEFAULTS) | {'format'}


def test_theme_styles_are_built_per_theme():
    wec = build_stylesheet(palette('wec'), 'compact', 'wec')
    cyber = build_stylesheet(palette('cyberpunk'), 'comfortable', 'cyberpunk')
    assert THEMES['wec'].accent in wec
    assert THEMES['cyberpunk'].accent in cyber
    assert '#TopBar { border-bottom: 2px solid' in wec
    assert 'font-size: 13px' in cyber


def test_recolor_only_html_styles_not_user_text():
    before = {'text': '#f1f1f1', 'bg': '#151515'}
    after = {'text': '#232323', 'bg': '#fafafa'}
    html = '<span style="color:#f1f1f1; background-color:#151515;">' + \
           'My literal #f1f1f1 <a href="feedback:+1:abcd">feedback</a></span>'
    got = recolor_inline_styles(html, before, after)
    assert 'color:#232323' in got
    assert 'background-color:#fafafa' in got
    assert 'My literal #f1f1f1' in got
    assert 'feedback:+1:abcd' in got
