"""Keep the Stintoryx engines independent of the presentation and Qt."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BANNED = ('stintoryx.ui', 'PySide6', 'shiboken6')


def test_domain_packages_never_import_ui_or_qt():
    offenders = []
    source = ROOT / 'src' / 'stintoryx'
    packages = [part for part in source.iterdir() if part.is_dir() and part.name not in ('ui', '__pycache__')]
    for package in packages:
        for path in package.rglob('*.py'):
            tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or '']
                    if node.module == 'stintoryx':
                        names = [f'stintoryx.{alias.name}' for alias in node.names]
                else:
                    continue
                offenders += [f'{path.relative_to(ROOT)}:{node.lineno} {n}' for n in names
                              if any(n == prefix or n.startswith(prefix + '.') for prefix in BANNED)]
    assert offenders == []


def test_ai_config_paths_relative_to_application_and_absolute_still_valid(tmp_path):
    import json
    from stintoryx.engineering import race_ai_engineer as ai
    cfg = tmp_path / 'race_ai_engineer.json'
    cfg.write_text(json.dumps({'enabled': True, 'package_dir': 'data/ai_engineer/x/package',
                               'artifacts_dir': str(tmp_path / 'abs'), 'e2_source': 'data/ai_engineer/e2'}))
    loaded = ai.load_config(cfg)
    assert loaded['package_dir'] == str(ai.ROOT / 'data/ai_engineer/x/package')
    assert loaded['artifacts_dir'] == str(tmp_path / 'abs')                  # absolute: unchanged
    assert ai.portable(ai.ROOT / 'data' / 'ai_engineer' / 'e2') == 'data/ai_engineer/e2'
    separate = ROOT.parent / 'separate-profile'
    assert ai.portable(separate) == str(separate)
