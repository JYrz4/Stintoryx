"""AI-ENG-HOST-01: HOST side of the offline AI engineer (E2 + Knowledge Engine + LMU catalogue + Guard).

The AI is an optional ASSISTANT of the existing engineer (Sesión guiada), never a second engineer:
* it receives the HOST context it may talk about (driver, car, circuit/layout, setup SHA, the driver's
  own words, the evidence status ING-02 computed) and returns an attachment shown as HYPOTHESIS;
* its output can never authorise a numeric change, an action or a "measured" value (guard below);
* it runs off the GUI thread (ui/widgets/race_ai_worker.py) with cancellation and a timeout;
* when it is disabled, not installed or failing, the engineer works exactly as before.

Contract: NEXO_HOST_OFFLINE_ADAPTER/1.0. The engine is Codex's delivered package
(NEXO_OFFLINE_ENGINEER_HOST_PREP_V1.zip), installed verified into data/ai_engineer by
scripts/install_ai_engineer.py and used only through its API: make_engine -> prepare -> diagnose ->
adapt_for_host. Nothing of it is rebuilt here; only its documented fields are read.
"""
from __future__ import annotations

from stintoryx.core.paths import APP_DIR, USER_DIR
import hashlib
import json
import re
from pathlib import Path

CONTRACT = 'NEXO_HOST_OFFLINE_ADAPTER/1.0'
CONFIG_PATH = USER_DIR / 'config' / 'race_ai_engineer.json'
INSTALL_DIR = USER_DIR / 'data' / 'ai_engineer'
BINDING_KEYS = ('pilot_id', 'driver_identity', 'host_session_id', 'car_metadata', 'circuit', 'layout', 'setup_sha256')
GOALS = {'race': 'RACE', 'qualifying': 'QUALIFYING', 'practice': 'PRACTICE'}
SPEED_BANDS = {'low': 'LOW', 'high': 'HIGH', None: 'UNKNOWN'}
TRACK_SOURCES = ('user', 'folder', 'unknown', 'internal')
DEFAULT_TIMEOUT_S = 90            # contract budget is 0 < timeout <= 180
MAX_DEBRIEF = 8000                # contract debrief.text maxLength
# Keys that would let a result authorise something; any non-False value is rejected (contract "closed" rule).
_AUTHORITY = ('physical_recommendation_authorized', 'causality_claim_allowed', 'individual_parameter_causality_allowed',
              'numeric_setup_changes_authorized', 'physical_effect_demonstrated', 'lmu_direction_verified',
              'lmu_handling_effect_verified', 'recommendation_authorized', 'physical_recommendations_authorized')


class AiUnavailable(Exception):
    """The AI cannot run; `code` says why (shown to the driver, the engineer keeps working)."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


# -- configuration (owner-controlled; absent = disabled) -------------------------------------------------
ROOT = APP_DIR
PATH_KEYS = ('package_dir', 'artifacts_dir', 'e2_source')


def portable(path):
    """ARCH-FIX-03: a path inside the Stintoryx folder is stored relative to it (Stintoryx can be moved or packaged)."""
    path = Path(path)
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def load_config(path=CONFIG_PATH):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'enabled': False}
    except (OSError, ValueError):
        return {'enabled': False, 'error': 'config_unreadable'}
    if not isinstance(data, dict):
        return {'enabled': False, 'error': 'config_unreadable'}
    for key in PATH_KEYS:           # relative = from the application directory; the absolute paths of existing configs still work
        value = data.get(key)
        if isinstance(value, str) and value and not Path(value).is_absolute():
            data[key] = str(ROOT / value)
    return data


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def verify_package(directory):
    """(ok, code): every file of the package matches its MANIFEST_SHA256.txt and the contract is the one
    this HOST implements. A changed or partial package is never imported."""
    root = Path(directory or '')
    manifest = root / 'MANIFEST_SHA256.txt'
    if not manifest.is_file():
        return False, 'package_missing'
    try:
        rows = [ln.split(None, 1) for ln in manifest.read_text(encoding='utf-8').splitlines() if ln.strip()]
        for digest, name in rows:
            target = (root / name.strip()).resolve()
            if root.resolve() not in target.parents or _sha(target) != digest:
                return False, 'package_changed'
        contract = json.loads((root / 'HOST_OFFLINE_ADAPTER_CONTRACT_V1.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False, 'package_changed'
    return (True, None) if contract.get('version') == CONTRACT else (False, 'contract_version')


def availability(config=None):
    """(available, code): code None = E2 ready; 'no_model' = the package's deterministic fallback only."""
    config = load_config() if config is None else config
    if config.get('error'):
        return False, config['error']
    if not config.get('enabled'):
        return False, 'disabled'
    ok, code = verify_package(config.get('package_dir'))
    if not ok:
        return False, code
    try:
        for name, digest in (config.get('artifacts_sha256') or {}).items():
            if _sha(Path(config['artifacts_dir']) / name) != digest:
                return False, 'artifacts_changed'
    except (OSError, KeyError, TypeError):
        return False, 'artifacts_changed'
    e2 = Path(config.get('e2_source') or '')
    model = e2 / 'claude' / 'gguf' / 'E2-Q6_K.gguf'
    if not (e2 / 'tools' / 'cpu' / 'llama-completion.exe').is_file() or not model.is_file() \
            or model.stat().st_size != config.get('model_bytes'):
        return True, 'no_model'
    return True, None


# -- HOST -> contract ------------------------------------------------------------------------------------
_PILOT = re.compile(r'[^A-Za-z0-9_-]+')


def pilot_id(driver):
    """Contract pilot_id (^[A-Za-z0-9_-]{1,64}$) derived from the HOST driver name; never empty."""
    return (_PILOT.sub('_', (driver or '').strip()).strip('_') or 'driver')[:64]


def context(setup, objective, items, recording=None, words=None):
    """DrivingContext fields of the contract, from HOST data only. The track is the setup's own (the one the
    source registry declares); the layout only comes from a COMPATIBLE recording, else 'unknown'.

    ENG-A: when the driver's `words` name the SAME circuit with another spelling ('Le Mans' for the folder
    'Lemans'), that spelling is passed so the engine's literal comparison sees one circuit. The identity
    (which circuit, and its provenance `track_source`) is unchanged; another circuit is refused earlier
    (check_words)."""
    from stintoryx.core.race_identity import CIRCUITS, canonical_circuit, plain
    track, source = setup.track_identity
    cid = canonical_circuit(track)
    if words and cid:
        text = f' {plain(words)} '
        spoken = [a for a in sorted(CIRCUITS[cid][1], key=len, reverse=True) if f' {plain(a)} ' in text]
        track = spoken[0] if spoken else track
    speeds = {it.get('speed') for it in items or ()} - {None}
    compatible = recording if (recording or {}).get('telemetry') == 'compatible' else None
    return {'car': setup.car[:160], 'track': (track or 'unknown')[:160],
            'layout': ((compatible or {}).get('layout') or 'unknown')[:160],
            'goal': GOALS.get(objective, 'PRACTICE'),
            'speed_band': SPEED_BANDS.get(next(iter(speeds)) if len(speeds) == 1 else None, 'UNKNOWN'),
            'track_source': source if source in TRACK_SOURCES else 'unknown'}


def binding(ctx, setup, pending, driving):
    """The 7 binding fields from the EXISTING HOST state (caller binds identity; never E2); circuit and layout
    are those of `driving` (context()), as the adapter requires."""
    if setup is None or pending is None:
        raise AiUnavailable('needs_planned_session')
    driver = ctx[0]
    out = {'pilot_id': pilot_id(driver), 'driver_identity': (driver or '').strip()[:60] or 'driver',
           'host_session_id': pending['id'], 'car_metadata': setup.car, 'circuit': driving['track'],
           'layout': driving['layout'], 'setup_sha256': setup.digest}
    if any(not str(out[k]).strip() for k in BINDING_KEYS):
        raise AiUnavailable('binding_incomplete')
    return out


def check_words(text, setup):
    """ENG-A: the driver's words must not name ANOTHER car or circuit than the Base .svm (HOST fixes identity;
    such sensations may belong to another context). Same car/circuit under a commercial name is fine."""
    from stintoryx.core.race_identity import text_identity
    seen = text_identity(text, setup.car, setup.track_identity[0])
    if seen['car'] == 'other':
        raise AiUnavailable('text_other_car')
    if seen['track'] == 'other':
        raise AiUnavailable('text_other_track')
    return seen


def debrief(text):
    text = (text or '').replace('\x00', '').strip()
    if not text:
        raise AiUnavailable('debrief_empty')
    if len(text) > MAX_DEBRIEF:
        raise AiUnavailable('debrief_too_long')      # the contract forbids silent truncation
    return text


# -- guard on whatever comes back -----------------------------------------------------------------------
def guard(result):
    """Reject a result that tries to authorise anything, claims measurements or carries actions."""
    def walk(value):
        if isinstance(value, dict):
            for key in _AUTHORITY:
                if key in value and value[key] is not False:
                    raise AiUnavailable('result_claims_authority')
            if value.get('actions') not in (None, []) or value.get('physical_actions') not in (None, []):
                raise AiUnavailable('result_has_actions')
            if 'measured' in value and value['measured'] is not None:
                raise AiUnavailable('result_claims_measurement')
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(result)
    return result


def attachment(result, binding_):
    """What the HOST keeps with the session: provenance and the engine's own words, never an instruction.
    `cycle` is the adapter's full private cycle (kept once per session, never in the journal)."""
    runtime = result.get('runtime') or {}
    return {'contract': CONTRACT, 'binding': dict(binding_), 'status': result.get('status'),
            'verdict': result.get('verdict'), 'origin': runtime.get('origin'), 'elapsed_ms': runtime.get('elapsed_ms'),
            'cleanup_confirmed': runtime.get('cleanup_confirmed'), 'fallback': bool(result.get('fallback')),
            'summary': [str(s)[:400] for s in (result.get('summary') or [])][:12], 'measured': None,
            'hypothesis': {k: str(v)[:80] for k, v in (result.get('hypothesis') or {}).items()
                           if k in ('issue', 'phase', 'axle')} or None,
            'cycle': result.get('host_attachment'), 'bridge': result.get('bridge'),
            # ENG-SYM: each remark's own outcome (guarded fields only: no value, action or measurement)
            'per_symptom': [{'item': int(r['item']), 'symptom': str(r['symptom'])[:40],
                             'phases': [str(p)[:10] for p in r.get('phases') or ()][:3],
                             'speed': r.get('speed') if r.get('speed') in ('low', 'high') else None,
                             'conditions': [str(c)[:20] for c in r.get('conditions') or ()][:7],
                             'status': str(r.get('status'))[:40], 'verdict': str(r.get('verdict'))[:80],
                             'bridge': str(r.get('bridge'))[:40],
                             'hypothesis': {k: str(v)[:80] for k, v in (r.get('hypothesis') or {}).items()
                                            if k in ('issue', 'phase', 'axle')} or None}
                            for r in (result.get('per_symptom') or ())[:MAX_SYMPTOMS + 16]] or None}


_SYMPTOM = (('OVERSTEER', 'oversteer'), ('UNDERSTEER', 'understeer'))
_PHASE = (('ENTRY', 'entry'), ('MID', 'mid'), ('APEX', 'mid'), ('EXIT', 'exit'))


REASONS = ('UNSUPPORTED_INPUT', 'SOURCE_UNCONFIRMED', 'VEHICLE_INCOMPATIBLE', 'TRACK_INCOMPATIBLE', 'SYMPTOM_UNCONFIRMED',
           'PARAMETER_UNKNOWN', 'PARAMETER_NON_ADJUSTABLE', 'CONTRADICTORY_EVIDENCE', 'INSUFFICIENT_EVIDENCE',
           'PIPELINE_ABSTENTION')
_ISSUE_SPEED = (('LOW_SPEED', 'low'), ('HIGH_SPEED', 'high'))


def reason(attachment):
    """ENG-V2: the engine's verdict reason ('SYMPTOM_UNCONFIRMED', ...) for plain-language display, or ''."""
    verdict = (attachment or {}).get('verdict') or ''
    return verdict.rsplit('/', 1)[-1] if '/' in verdict else ''


def hypothesis_item(hypothesis, words):
    """ENG-V2: the AI hypothesis as a HOST remark the DRIVER may adopt ({'symptom', 'phases', 'speed', ...,
    'origin': 'ai'}), or None. Only issue/phase/axle are read (the guarded attachment's fields): no value, no
    action, no measurement can come through, and the remark stays SUBJECTIVE (the driver's confirmation)."""
    issue = ((hypothesis or {}).get('issue') or '').upper()
    if not issue:
        return None
    phase = ((hypothesis or {}).get('phase') or '').upper()
    if 'BRAKING_INSTABILITY' in issue:
        symptom, phases = 'braking_instability', ['entry']
    else:
        symptom = next((s for k, s in _SYMPTOM if k in issue), None)
        stage = next((s for k, s in _PHASE if k in phase), None)
        if symptom is None:
            return None
        phases = [stage] if stage else []
    speed = next((s for k, s in _ISSUE_SPEED if k in issue), None)
    return {'symptom': symptom, 'phases': phases, 'corners': [], 'speed': speed,
            'text': (words or '').strip()[:160], 'origin': 'ai'}


def relate_hypothesis(hypothesis, items):
    """How the AI hypothesis relates to the engineer's own reading of the same words:
    (status, index of the matching remark or None); status agrees / related / differs / no_hypothesis / no_items.
    'related': wheelspin (traction) on exit vs rear exit oversteer: neighbouring, not the same category."""
    if not (hypothesis or {}).get('issue'):
        return 'no_hypothesis', None
    if not items:
        return 'no_items', None
    issue, phase = hypothesis['issue'].upper(), (hypothesis.get('phase') or '').upper()
    symptom = next((s for k, s in _SYMPTOM if k in issue), None)
    stage = next((s for k, s in _PHASE if k in phase), None)
    for i, it in enumerate(items):
        same = it.get('symptom') == symptom or (symptom == 'oversteer' and it.get('symptom') == 'instability')
        if same and (stage is None or not it.get('phases') or stage in it['phases']):
            return 'agrees', i
    for i, it in enumerate(items):
        if symptom == 'oversteer' and stage == 'exit' and it.get('symptom') == 'traction':
            return 'related', i
    return 'differs', None


# -- the delivered engine (loaded on demand, in the worker thread) ----------------------------------------
_MODULE = {}
_ENGINES = {}
_UNCONFIRMED = set()       # engines whose last E2 run ended with cleanup_confirmed False (the package then blocks E2)


def _e2_alive():
    """True / False: is any E2 runtime process (llama-completion.exe) still running? None: cannot tell."""
    import subprocess
    from stintoryx.core.paths import system_tool
    tool = system_tool('tasklist.exe')
    if tool is None:
        return None
    try:
        out = subprocess.run([tool, '/FI', 'IMAGENAME eq llama-completion.exe', '/NH', '/FO', 'CSV'],
                             capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return 'llama-completion.exe' in out.casefold()


def _package(config):
    """Codex's package imported once from its verified install (namespaced; nothing added to sys.path)."""
    import importlib.util
    import sys
    if 'pkg' not in _MODULE:
        root = Path(config['package_dir']) / 'nexo_offline_engineer'
        spec = importlib.util.spec_from_file_location('nexo_offline_engineer', root / '__init__.py',
                                                      submodule_search_locations=[str(root)])
        module = importlib.util.module_from_spec(spec)
        sys.modules['nexo_offline_engineer'] = module
        spec.loader.exec_module(module)
        _MODULE['pkg'] = module
    return _MODULE['pkg']


def effective_reading(report, answers=(), track=None):
    """ENG-CTX: HOST's reading of the driver's description AFTER the driver's short answers (in order) -> (parsed,
    answers applied). The description is never rewritten or concatenated: each answer completes the remark
    its question was about (stintoryx.engineering.race_engineer_session.answer); one whose question is not open is skipped."""
    from stintoryx.engineering.race_engineer_session import answer, parse_sensations
    parsed, used = parse_sensations(report, track), 0
    for ask, reply in answers or ():
        try:
            parsed, used = answer(parsed, ask, reply, track), used + 1
        except ValueError:
            pass
    return parsed, used


def _register_host(pkg, parse=None):
    """ENG-BRIDGE: a release that carries `host_link` (coverage_v1_bridge) interprets the driver's words with
    HOST's own interpreter and identity check; the delivered releases have no such module and run unchanged.
    `parse` (ENG-CTX): the reading to use for this run (the description plus the driver's answers)."""
    import importlib
    name = getattr(pkg, '__name__', None)
    if not name:
        return False
    try:
        link = importlib.import_module(name + '.host_link')
    except ImportError:
        return False
    from stintoryx.engineering.race_engineer_session import parse_sensations
    from stintoryx.core.race_identity import text_identity
    link.register(parse or parse_sensations, text_identity)
    return link


def _bridge_audit(link, answers=0):
    """V2-QA: how the symptom was linked, so the panel never presents HOST's reading as the model's own:
    {'linker': 'host_bridge', 'status', 'e2_used', 'e2_dropped', 'e2_disagrees', 'answers'} or None (delivered
    linker). `answers` (ENG-CTX): how many of the driver's answers the linked reading included."""
    audit = (getattr(link, 'last_audit', None) or {}).get('bridge') if link else None
    if not audit:
        return None
    e2 = audit.get('e2') or {}
    return {'linker': 'host_bridge', 'status': str(audit.get('status'))[:40], 'e2_used': bool(e2.get('used')),
            'e2_dropped': sorted(str(k)[:40] for k in (e2.get('dropped') or {}))[:12],
            'e2_disagrees': len(e2.get('disagreements') or ()), 'answers': int(answers)}


def registry(setups, catalogue_sources):
    """Application-owned source registry: each catalogue source that IS one of the driver's .svm files
    (same SHA-256) -> (relative file, track as HOST names it, its provenance). Never from the model."""
    by_sha = {s.digest: s for s in setups}
    out = {}
    for sid, src in sorted(catalogue_sources.items()):
        setup = by_sha.get(src.get('sha256'))
        if setup is not None and setup.track_identity[0]:
            rel = f'{setup.folder_track}/{setup.name}' if setup.folder_track else setup.name
            out[sid] = (rel, setup.track_identity[0], setup.track_identity[1])
    return out


MAX_SYMPTOMS = 4                   # ENG-SYM: separate engine evaluations per query (E2 CPU ~3 s each)


def job_factory(config, setups_provider):
    """(binding, context, report[, answers]) -> job(cancel, timeout) running the delivered engine end to end.
    `answers` (ENG-CTX): the driver's [(ask, reply)] to the engineer's questions on THIS report; the bridge
    links the KE issue from the description as completed by them (effective_reading), the report text itself
    is sent unchanged (E2 extracts literal data only and can neither veto nor create an issue).

    ENG-SYM: with the bridge and several remarks, the engine runs ONCE PER REMARK (up to MAX_SYMPTOMS): the
    bridge sees only that remark and the context carries only ITS speed band ('UNKNOWN' when the driver did not
    say it for that remark), so nothing of one symptom reaches another. The top-level result is the first
    remark's (contract-compatible); `per_symptom` lists every remark's own verdict / hypothesis / question."""
    def factory(bind, ctx, report, answers=()):
        from stintoryx.core.race_identity import text_identity
        answers = [(dict(a), str(r)[:300]) for a, r in (answers or ())][:20]
        for _ask, reply in answers:               # an answer passes the same identity check as the words
            seen = text_identity(reply, ctx['car'], ctx['track'])
            if seen['car'] == 'other':
                raise AiUnavailable('text_other_car')
            if seen['track'] == 'other':
                raise AiUnavailable('text_other_track')
        effective, used = effective_reading(report, answers, ctx['track'])
        # what the driver said does NOT dominate is kept by HOST but never linked to a KE issue
        live = [i for i in effective['items'] if not i.get('dominated')]
        focus = {'n': None}                       # None: every live remark in one run (single-remark / no bridge)

        def reading(words):
            if words.strip() != report.strip():
                parsed = effective_reading(words, (), ctx['track'])[0]
                return dict(parsed, items=[i for i in parsed['items'] if not i.get('dominated')])
            return dict(effective, items=live if focus['n'] is None else [live[focus['n']]])

        def job(cancel, timeout):
            import time
            catalogue = json.loads((Path(config['artifacts_dir']) / 'lmu_setup_catalogue.json')
                                   .read_text(encoding='utf-8'))
            matches = [sid for sid, src in catalogue['sources'].items() if src.get('sha256') == bind['setup_sha256']]
            if not matches:
                raise AiUnavailable('setup_not_in_catalogue')
            if len(matches) > 1:              # same bytes in two places: keep their origins apart, never guess
                raise AiUnavailable('source_ambiguous')
            source_id = matches[0]
            reg = registry(setups_provider(), catalogue['sources'])
            if source_id not in reg:
                raise AiUnavailable('setup_not_registered')
            # The selected file as HOST identifies it NOW (an owner's circuit confirmation counts), the same
            # identity the context carries; the folder scan alone does not know about that confirmation.
            reg[source_id] = (reg[source_id][0], ctx['track'], ctx['track_source'])
            pkg = _package(config)
            link = _register_host(pkg, reading)
            runs = list(range(min(len(live), MAX_SYMPTOMS))) if link and len(live) > 1 else [None]
            key = (bind['pilot_id'], json.dumps(reg, sort_keys=True))
            start, results = time.perf_counter(), []
            try:
                # ENG-A: after a cancel whose process exit the package could not confirm in its 2 s, it refuses
                # E2 for good (until restart). A fresh engine only once the OS shows no E2 process left.
                if key in _UNCONFIRMED and _e2_alive() is False:
                    _ENGINES.pop(key, None)
                    _UNCONFIRMED.discard(key)
                if key not in _ENGINES:
                    _ENGINES[key] = pkg.make_engine(config['artifacts_dir'], bind['pilot_id'], source_registry=reg,
                                                    e2_source=config['e2_source'])
                engine = _ENGINES[key]
                from nexo_offline_engineer.host_contract_adapter import adapt_for_host
                from nexo_offline_engineer.phase2_pipeline import DrivingContext
                for n in runs:
                    if cancel.is_set() and results:
                        break
                    focus['n'] = n
                    if link:
                        link.last_audit.clear()       # this run's audit only
                    item = live[n] if n is not None else (live[0] if link and len(live) == 1 else None)
                    one = ctx if item is None else dict(ctx, speed_band=SPEED_BANDS.get(item.get('speed'), 'UNKNOWN'))
                    left = max(1.0, timeout - (time.perf_counter() - start))
                    state = engine.prepare(DrivingContext(**one), source_id, session_id=bind['host_session_id'])
                    state = engine.diagnose(state, report, origin='USER_PROVIDED', cancel=cancel, timeout=left)
                    adapted = adapt_for_host(engine, state, bind)
                    runtime = (state.get('diagnosis') or {}).get('runtime') or {}
                    if runtime.get('cleanup_confirmed') is False:
                        _UNCONFIRMED.add(key)
                    results.append((n, dict(summarize(state, adapted), bridge=_bridge_audit(link, used))))
                    if runtime.get('status') == 'CANCELLED':
                        break
            except ValueError as exc:                     # EngineerError / registry change: an explicit code
                code = str(exc)
                raise AiUnavailable(code if code.isupper() else 'engine_error') from None
            out = dict(results[0][1])
            if runs != [None]:
                done = dict(results)
                out['per_symptom'] = [_symptom_result(n, it, done.get(n)) for n, it in enumerate(live)]
            return out
        return job
    return factory


def _symptom_result(n, item, result):
    """One remark's own outcome: hypothesis, question (bridge ASK / contradiction) or explained abstention."""
    base = {'item': n, 'symptom': item['symptom'], 'phases': list(item.get('phases') or ()),
            'speed': item.get('speed'), 'conditions': list(item.get('conditions') or ())}
    if result is None:                            # beyond MAX_SYMPTOMS, or the run was cancelled before it
        return dict(base, status='not_evaluated', verdict=None, hypothesis=None, bridge=None)
    return dict(base, status=result['status'], verdict=result['verdict'], hypothesis=result['hypothesis'],
                bridge=(result.get('bridge') or {}).get('status'), runtime=result['runtime'].get('status'))


def summarize(state, adapted):
    """The engine's own result in words the panel shows (states and wording decided by the engine)."""
    d = state.get('diagnosis') or {}
    payload = ((d.get('result') or {}).get('payload')) or {}
    lines = [f"{payload.get('status', '—')} · {payload.get('reason', '—')}"]
    hyp = payload.get('hypothesis') or {}
    if hyp:
        lines.append(f"{hyp.get('issue', '—')} · {hyp.get('phase', '—')} · {hyp.get('axle', '—')}")
    if payload.get('answer'):
        lines.append(str(payload['answer']))
    for check in payload.get('catalogue_checks') or ():
        p = check.get('parameter') or {}
        lines.append(f"{p.get('section', '?')}/{p.get('key', '?')}: {check.get('state', '—')}")
    if payload.get('needed_evidence'):
        lines.append(str(payload['needed_evidence']))
    return {'status': state.get('stage'), 'verdict': f"{payload.get('status')}/{payload.get('reason')}",
            'runtime': d.get('runtime') or {}, 'fallback': bool(d.get('fallback')), 'summary': list(dict.fromkeys(lines)),
            'hypothesis': {k: hyp.get(k) for k in ('issue', 'phase', 'axle')} if hyp else None,
            'host_attachment': adapted}
