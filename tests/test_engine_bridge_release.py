"""ENG-BRIDGE: the HOST-derived engine release coverage_v1_bridge (build, provenance, invariants, fallback)."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from stintoryx.engineering import race_ai_engineer as ai
from stintoryx.engineering.race_engineer_session import parse_sensations
from stintoryx.core.race_identity import text_identity

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / 'data' / 'ai_engineer'                      # read only (conftest sandboxes module paths, not this)
INSTALLED = REAL / 'coverage_v1_bridge2' / 'package'
pytestmark = pytest.mark.skipif(not (REAL / 'coverage_v1' / 'package').is_dir(), reason='engine not installed here')


def _builder():
    spec = importlib.util.spec_from_file_location('build_engine_release', ROOT / 'scripts' / 'build_engine_release.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load(package_dir, name):
    root = Path(package_dir) / 'nexo_offline_engineer'
    spec = importlib.util.spec_from_file_location(name, root / '__init__.py', submodule_search_locations=[str(root)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    dst = _builder().build(dest_root=tmp_path_factory.mktemp('rel'), source_root=REAL)
    yield dst
    for name in [n for n in sys.modules if n.startswith('eng_bridge_test')]:
        sys.modules.pop(name)


def test_build_is_verified_reproducible_and_leaves_the_delivery_untouched(built):
    before = (REAL / 'coverage_v1' / 'package' / 'MANIFEST_SHA256.txt').read_bytes()
    assert ai.verify_package(built) == (True, None)
    assert ai.verify_package(REAL / 'coverage_v1' / 'package') == (True, None)
    assert (REAL / 'coverage_v1' / 'package' / 'MANIFEST_SHA256.txt').read_bytes() == before
    prov = json.loads((built / 'BRIDGE_PROVENANCE.json').read_text(encoding='utf-8'))
    assert prov['derived_from'] == 'coverage_v1' and prov['edited'] == ['phase2_pipeline.py', 'phase4_pipeline.py']
    if INSTALLED.is_dir():                                 # the installed release is the same build
        def rows(p):
            return {r.split('  ', 1)[1]: r.split('  ', 1)[0] for r in (p / 'MANIFEST_SHA256.txt').read_text().splitlines()
                    if not r.endswith('BRIDGE_PROVENANCE.json')}
        assert rows(built) == rows(INSTALLED)
    with pytest.raises(SystemExit):                        # never overwritten
        _builder().build(dest_root=built.parents[1], source_root=REAL)


def test_host_link_invariants(built):
    pkg = _load(built, 'eng_bridge_test')
    hl = sys.modules['eng_bridge_test.host_link']
    hl.HOST.update(parse=None, identity=None)
    assert not hl.active()                                 # unregistered: the delivered path runs
    hl.register(parse_sensations, text_identity)
    assert hl.active()
    car, track = 'Ferrari_499P Hypercar WEC2026', 'Fuji'
    words = 'Al salir de las curvas lentas se me va la cola cuando acelero.'
    wrong_e2 = json.dumps({'simulator': 'ACC', 'vehicle': 'Porsche 963', 'track': 'Monza', 'corner': None,
                           'speed_kmh': 999, 'corner_phase': 'ENTRY_TRAIL', 'affected_axle': 'FRONT', 'ke_status': 'X'})
    link = hl.link(words, wrong_e2, car, track, 'LOW')     # E2 contradicts phase and axle: it cannot veto
    assert (link.issue, link.phase, link.axle) == ('LOW_SPEED_EXIT_OVERSTEER', 'EXIT_EARLY', 'REAR')
    assert hl.link(words, None, car, track, 'UNKNOWN').issue == 'LOW_SPEED_EXIT_OVERSTEER'     # no E2 at all
    assert hl.link('No sobrevira en la salida de las lentas, va perfecto.', None, car, track, 'LOW').issue is None
    assert hl.link('Subvira en la entrada de las curvas lentas.', None, car, track, 'LOW').issue is None  # no KE rule
    assert hl.link('Con el Toyota en Fuji se me va la cola al salir de las lentas.', None, car, track, 'LOW').issue is None
    # V2-QA: a contradiction HOST asks about is never linked to one of its two symptoms
    hl.last_audit.clear()
    link = hl.link('Subvira y sobrevira a la vez en la entrada de las lentas.', wrong_e2, car, track, 'LOW')
    assert link.issue is None and link.reason == 'BRIDGE_CONTRADICTION'
    assert ai._bridge_audit(hl) == {'linker': 'host_bridge', 'status': 'CONTRADICTION', 'e2_used': True,
                                    'e2_dropped': [], 'e2_disagrees': 0, 'answers': 0}
    hl.link(words, wrong_e2, car, track, 'LOW')
    audit = ai._bridge_audit(hl)
    assert audit['status'] == 'LINKED' and audit['e2_used'] and audit['e2_dropped']   # invented fields audited
    assert ai._bridge_audit(None) is None
    assert hl.other('Con el Toyota en Fuji', car, track, 'car') and not hl.other('Con el Ferrari 499P', car, track, 'car')
    assert hl.other('En Le Mans', car, track, 'track') and not hl.other('En Fuji Speedway', car, track, 'track')
    clean, rejected = hl.lenient({'simulator': 'ACC', 'vehicle': 'Porsche 963', 'corner': 'C3', 'ke_status': 'INCOMPLETE'},
                                 ['vehicle', 'simulator'])
    assert rejected == [] and clean['vehicle'] is None and clean['corner'] == 'C3' and clean['simulator'] == 'LMU'
    assert pkg is not None


def test_connector_registers_only_on_a_release_that_carries_the_link(built):
    pkg = _load(built, 'eng_bridge_test_reg')
    assert ai._register_host(pkg) and sys.modules['eng_bridge_test_reg.host_link'].active()
    plain = _load(REAL / 'coverage_v1' / 'package', 'eng_bridge_test_plain')
    assert ai._register_host(plain) is False               # delivered release: unchanged behaviour
