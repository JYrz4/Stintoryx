"""Stintoryx/JARVIS appearance presets and safe local preferences.

Pure Python; no Qt imports, network, providers or game side-effects.
The application's existing functional settings remain in SettingsService.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR
import json
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Mapping

from stintoryx.core.json_store import write_json


def tr(key: str, **values) -> str:
    """Interface text (ui/i18n.py), imported lazily: this module stays Qt-free."""
    from stintoryx.ui.i18n import tr as _tr
    return _tr(key, **values)

CONFIG_PATH = USER_DIR / 'config' / 'appearance.json'

BASE = {
    'bg': '#0b101b', 'bg_panel': '#121b2a', 'bg_input': '#0e1624',
    'bg_hover': '#1c2a3e', 'bg_active': '#203750', 'border': '#29384c',
    'text': '#edf4fc', 'text_dim': '#a6b6c9', 'accent': '#55a4ff',
    'accent_dim': '#2864b7', 'ok': '#36d49b', 'warn': '#ffbd5a',
    'err': '#ff697d', 'user_bubble': '#203750', 'jarvis_bubble': '#121b2a',
}

@dataclass(frozen=True)
class Theme:
    name: str
    description: str
    accent: str
    bg: str
    panel: str
    secondary: str
    family: str = 'Tech'
    light: bool = False
    key: str = ''

    @property
    def special(self) -> bool:
        """Has its own artwork or window styling (shown with a preview card)."""
        return self.key in SPECIAL_THEMES

    @property
    def display_description(self) -> str:
        """Description in the active interface language (ui/i18n)."""
        from stintoryx.ui.i18n import has_key
        catalog_key = f'theme.desc.{self.key}'
        return tr(catalog_key) if self.key and has_key(catalog_key) else self.description

# Special themes have their own artwork (theme_signature / theme_personality)
# or window styling (theme.build_stylesheet). Every other theme is a plain
# colour theme: same layout, its own palette.
SPECIAL_THEMES = ('cyberpunk', 'rally', 'f1', 'wec', 'retro', 'matrix',
                  'stealth', 'titanium', 'neon_blue', 'purple', 'arctic', 'carbon')

# Removed near-duplicate themes and the closest one that remains, so saved
# profiles and exported files that still name them keep working.
RETIRED_THEMES = {'dark': 'stealth', 'motorsport_red': 'f1',
                  'amber': 'retro', 'vapor': 'synthwave'}

# Essential colours a user can override on top of any theme:
# profile key -> palette key.
CUSTOM_COLORS = {'custom_accent': 'accent', 'custom_bg': 'bg',
                 'custom_panel': 'bg_panel', 'custom_text': 'text'}

HOME_IDENTITIES = ('sky_pop', 'midnight_pulse', 'deep_bloom')


def contrast_text(background: str) -> str:
    """Choose black or white with the higher relative-luminance contrast."""
    channels = [int(background[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    luminance = sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))
    return '#000000' if (luminance + .05) / .05 >= 1.05 / (luminance + .05) else '#FFFFFF'


THEMES: dict[str, Theme] = {
    'sky_pop': Theme('Sky Pop', 'Cielo luminoso y superficies claras', '#B31368', '#F3F7FA', '#FFFFFF', '#DDE8F5', light=True),
    'midnight_pulse': Theme('Midnight Pulse', 'Luz azul eléctrica sobre negro', '#FF946F', '#07090E', '#11151E', '#171D28'),
    'deep_bloom': Theme('Deep Bloom', 'Azul profundo hacia superficies blancas', '#B31368', '#F3F7FA', '#FFFFFF', '#DDE8F5', light=True),
    'default': Theme('Default Tech', 'Azul profundo · equilibrado', '#55a4ff', '#0b101b', '#121b2a', '#203750'),
    'soft_light': Theme('Soft Light', 'Claro cálido · sin deslumbrar', '#326caf', '#eef1f5', '#ffffff', '#dde8f5', light=True),
    'stealth': Theme('Stealth', 'Negro grafito · sin distracciones', '#91b1c7', '#090b0e', '#111418', '#18232b'),
    'neon_blue': Theme('Neon Blue', 'Cian eléctrico · tecnológico', '#00c8fb', '#07121e', '#0b2134', '#143d57'),
    'oled': Theme('OLED Pure Dark', 'Negro puro · luminosidad contenida', '#5ea4d4', '#000000', '#090c10', '#11283d'),
    'titanium': Theme('Titanium', 'Metal industrial · premium', '#a2c4d0', '#161b20', '#232c33', '#35424a'),
    'purple': Theme('Midnight Purple', 'Púrpura nocturno · suave', '#ba92ff', '#11101b', '#201b30', '#372951'),
    'f1': Theme('Formula', 'Rojo, blanco y ritmo', '#f3454f', '#100d12', '#21191f', '#47262c', family='Motorsport'),
    'wec': Theme('Endurance', 'Pitwall · verde lima', '#bddc58', '#101717', '#1a2625', '#354a35', family='Motorsport'),
    'gt': Theme('GT', 'GT racing · naranja', '#ffa259', '#151315', '#282127', '#45312b', family='Motorsport'),
    'indycar': Theme('Indy', 'Velocidad · azul y rojo', '#6aa4ff', '#111320', '#1a2235', '#263f62', family='Motorsport'),
    'rally': Theme('Rally', 'Grava · ámbar técnico', '#e7b56c', '#191613', '#2a241e', '#41382b', family='Motorsport'),
    'retro': Theme('Retro Terminal', 'Instrumentación ámbar', '#ffc071', '#14120c', '#211d14', '#3d3020', family='Experimental'),
    'cyberpunk': Theme('Cyberpunk', 'Amarillo ácido · neón controlado', '#f8e74b', '#12131b', '#1d2230', '#3d3b24', family='Experimental'),
    'synthwave': Theme('Synthwave', 'Violeta · retrofuturismo', '#fc8fc9', '#161023', '#291c39', '#50315c', family='Experimental'),
    'nordic': Theme('Nordic Tech', 'Azul frío · relajado', '#8ebee0', '#141c26', '#222e3b', '#30475b'),
    'carbon': Theme('Carbon', 'Carbón mate · precisión', '#d5d9e1', '#0c0e12', '#171b20', '#333942'),
    'aurora': Theme('Aurora', 'Verde azulado · aurora suave', '#6fe2c8', '#0b1822', '#142833', '#24515b'),
    'emerald': Theme('Emerald', 'Verde esmeralda · estudio', '#63dfa7', '#101b1a', '#192e28', '#2b5243'),
    'arctic': Theme('Arctic', 'Blanco azulado · claridad', '#4a8bbd', '#e5edf2', '#f8fbfd', '#cbdde9', light=True),
    'sakura': Theme('Sakura', 'Rosa tenue · pétalos', '#f09cbd', '#1c1520', '#2b202d', '#513249', family='Experimental'),
    'matrix': Theme('Green Terminal', 'Verde terminal · datos', '#7dea9c', '#080e0a', '#122116', '#1e4026', family='Experimental'),
    'crimson': Theme('Crimson', 'Rojo profundo · alto contraste', '#ee7182', '#180f16', '#2d1923', '#502833'),
    'solar': Theme('Solar', 'Atardecer · naranja cálido', '#f8b16e', '#1d1720', '#332332', '#62405c', family='Experimental'),
    'ocean': Theme('Deep Ocean', 'Azul oceánico · serenidad', '#63c7ea', '#091522', '#142b42', '#254b69'),
    'tactical': Theme('Tactical', 'Oliva · instrumentación', '#c9d093', '#171a15', '#272f23', '#414e34', family='Motorsport'),
}
# Each theme knows its own ID so its description can be localized.
THEMES = {theme_id: replace(theme, key=theme_id) for theme_id, theme in THEMES.items()}

DEFAULTS = {
    'theme': 'default', 'density': 'comfortable', 'reduced_motion': False,
    'auto_day_night': False, 'auto_gaming': False,
    'day_theme': 'soft_light', 'night_theme': 'default',
    'gaming_theme': 'wec',
    'custom_accent': None, 'custom_bg': None, 'custom_panel': None,
    'custom_text': None,
    'effects_enabled': True, 'animation_level': 1,
    'pause_effects_in_gaming': True,
}


def palette(theme_id: str, profile: Mapping | None = None) -> dict[str, str]:
    theme = THEMES.get(theme_id, THEMES['default'])
    p = dict(BASE)
    p.update(bg=theme.bg, bg_panel=theme.panel, bg_input=theme.panel,
             bg_hover=theme.secondary, bg_active=theme.secondary,
             accent=theme.accent, accent_dim=theme.accent,
             border=theme.secondary, user_bubble=theme.secondary,
             jarvis_bubble=theme.panel)
    if theme.light:
        p.update(text='#192a3e', text_dim='#52657c', ok='#177656',
                 warn='#a6640a', err='#ae3949')
    if profile:
        for name, dest in CUSTOM_COLORS.items():
            value = profile.get(name)
            if valid_hex_color(value):
                p[dest] = value
                if dest == 'bg_panel':
                    p['bg_input'] = value
                    p['jarvis_bubble'] = value
                elif dest == 'accent':
                    p['accent_dim'] = value
        # Keep the dark/light text rules of the underlying preset.
    return p


def valid_hex_color(value) -> bool:
    if not isinstance(value, str) or len(value) != 7 or value[0] != '#':
        return False
    return all(c in '0123456789abcdefABCDEF' for c in value[1:])


def validate_profile(data: Mapping) -> dict:
    if not isinstance(data, dict):
        raise ValueError('The appearance profile must be an object')
    result = dict(DEFAULTS)
    for k in ('theme', 'day_theme', 'night_theme', 'gaming_theme'):
        value = data.get(k)
        if isinstance(value, str):
            value = RETIRED_THEMES.get(value, value)
            if value in THEMES:
                result[k] = value
    if data.get('density') in ('compact', 'comfortable'):
        result['density'] = data['density']
    for k in ('reduced_motion', 'auto_day_night', 'auto_gaming', 'effects_enabled', 'pause_effects_in_gaming'):
        if type(data.get(k)) is bool:
            result[k] = data[k]
    for key in CUSTOM_COLORS:
        if key in data:
            result[key] = data[key].lower() if valid_hex_color(data[key]) else None
    if type(data.get('animation_level')) is int and 0 <= data['animation_level'] <= 3:
        result['animation_level'] = data['animation_level']
    return result


def effective_theme(profile: Mapping, *, gaming: bool = False, hour: int | None = None) -> str:
    """Gaming overrides time, which overrides the manual selection."""
    p = validate_profile(profile)
    if gaming and p['auto_gaming']:
        return p['gaming_theme']
    if p['auto_day_night']:
        h = datetime.now().hour if hour is None else hour
        return p['day_theme'] if 7 <= h < 19 else p['night_theme']
    return p['theme']


class AppearanceStore:
    def __init__(self, path: Path | None = None):
        self.path = path if path is not None else CONFIG_PATH
        self.profile = dict(DEFAULTS)
        try:
            if self.path.is_file():
                self.profile = validate_profile(json.loads(self.path.read_text(encoding='utf-8')))
        except (OSError, ValueError, TypeError):
            # Never overwrite a corrupt profile without an explicit user action.
            pass

    def update(self, **changes) -> None:
        data = dict(self.profile)
        data.update(changes)
        new_profile = validate_profile(data)
        if new_profile == self.profile:
            return
        self._persist(new_profile)
        self.profile = new_profile

    def _persist(self, profile: dict) -> None:
        write_json(self.path, profile)

    def import_profile(self, source: Path) -> None:
        """Import an exported Stintoryx visual profile, without altering functional settings.

        Invalid/oversized files are rejected *before* any disk write.  The
        existing profile remains unchanged if validation or persistence fails.
        """
        if not source.is_file() or source.stat().st_size > 65536:
            raise ValueError(tr('appearance.error.invalid_file'))
        try:
            data = json.loads(source.read_text(encoding='utf-8-sig'))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(tr('appearance.error.invalid_json')) from exc
        formats = ('nexo-appearance-v1', 'nexo-appearance-v3', 'nexo-appearance-v4')
        if not isinstance(data, dict) or data.get('format') not in formats:
            raise ValueError(tr('appearance.error.unknown_format'))
        v3_keys = set(DEFAULTS) - {'custom_text'}
        permitted = {
            'nexo-appearance-v1': v3_keys - {'custom_accent', 'custom_bg', 'custom_panel',
                                             'effects_enabled', 'animation_level',
                                             'pause_effects_in_gaming'},
            'nexo-appearance-v3': v3_keys,
            'nexo-appearance-v4': set(DEFAULTS),
        }[data['format']] | {'format'}
        if set(data) != permitted:
            raise ValueError(tr('appearance.error.bad_keys'))
        for name in ('theme', 'day_theme', 'night_theme', 'gaming_theme'):
            if not isinstance(data[name], str) or RETIRED_THEMES.get(data[name], data[name]) not in THEMES:
                raise ValueError(tr('appearance.error.unknown_theme', field=name))
        if data['density'] not in ('compact', 'comfortable'):
            raise ValueError(tr('appearance.error.unknown_density'))
        for name in ('reduced_motion', 'auto_day_night', 'auto_gaming'):
            if type(data[name]) is not bool:
                raise ValueError(tr('appearance.error.invalid_value', field=name))
        if data['format'] != 'nexo-appearance-v1':
            for key in CUSTOM_COLORS:
                if key in data and data[key] is not None and not valid_hex_color(data[key]):
                    raise ValueError(tr('appearance.error.invalid_hex', field=key))
            for key in ('effects_enabled', 'pause_effects_in_gaming'):
                if type(data[key]) is not bool:
                    raise ValueError(tr('appearance.error.invalid_value', field=key))
            if type(data['animation_level']) is not int or not 0 <= data['animation_level'] <= 3:
                raise ValueError(tr('appearance.error.invalid_animation'))
        profile = validate_profile(data)
        self._persist(profile)
        self.profile = profile

    def reset(self) -> None:
        """Restore defaults only for appearance; never modify AI settings."""
        profile = dict(DEFAULTS)
        self._persist(profile)
        self.profile = profile

    def export(self, target: Path) -> None:
        # No credentials, telemetry, provider info or user paths in this format.
        write_json(target, {'format': 'nexo-appearance-v4', **self.profile})
