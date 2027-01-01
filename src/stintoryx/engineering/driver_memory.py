"""What the Engineer's conversation remembers about the driver between runs (no Qt, no model, no network).

Only what has no other home in Stintoryx is stored here; everything a module already keeps (driver profile and its
declared preferences, declared style, training goals and conclusions, the Engineer's memory and ledger, the Journal,
Competition) is READ where it lives and never copied (stintoryx.engineering.driver_answers builds those views).

Three kinds, never mixed:
* preference: a DECLARED general preference the conversation really uses, by key: `driver` (who "I" am in the chat)
  and `kind` (the session type asked about when none is said). Saying it again replaces it.
* note: a DECLARED free fact the driver asked to remember ("recuerda que mi volante es un Fanatec"); only recalled,
  never used as data.
* continuity: the TEMPORARY working context of the last conversation (focus, session type, strategy identity,
  Engineer memory, driver) and its last topics, per mode. It expires after CONTINUITY_HOURS.

REAL and DEMO never mix: every item and the continuity are kept per mode and only the current mode is read.
The file is personal data (stintoryx.core.user_data.PERSONAL) and is written atomically; an unreadable file is never
overwritten (the conversation then works without memory and says why).
"""
from __future__ import annotations

import json
import functools
import secrets
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from stintoryx.core.paths import USER_DIR

MEMORY_PATH = USER_DIR / 'config' / 'relmu_memory.json'      # same name and format as in NEXO: the file can be copied over
VERSION = 1
KINDS = ('preference', 'note')
PREFERENCES = {'driver': 60, 'kind': 10}            # key -> max length of its value
SESSION_KINDS = ('Practice', 'Qualify', 'Race')
MAX_ITEMS = 200
MAX_TEXT = 300
MAX_RECENT = 8
CONTINUITY_HOURS = 72                               # a choice, not a measurement: older contexts are not resumed
MAX_FILE_BYTES = 2 * 1024 * 1024


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _mode(demo):
    return 'demo' if demo else 'real'


def _clip(value, n):
    return value.strip()[:n] if isinstance(value, str) else ''


def _empty():
    return {'version': VERSION, 'items': [], 'continuity': {}}


def _valid_item(x):
    if not isinstance(x, dict) or x.get('kind') not in KINDS or not isinstance(x.get('id'), str):
        return None
    out = {'id': x['id'][:16], 'kind': x['kind'], 'demo': bool(x.get('demo')), 'text': _clip(x.get('text'), MAX_TEXT),
           'created': _clip(x.get('created'), 40), 'updated': _clip(x.get('updated'), 40)}
    if x['kind'] == 'preference':
        key = x.get('key')
        if not isinstance(key, str) or key not in PREFERENCES:
            return None
        value = _clip(x.get('value'), PREFERENCES[key])
        if not value or (key == 'kind' and value not in SESSION_KINDS):
            return None
        out.update(key=key, value=value)
    elif not out['text']:
        return None
    return out


def _valid_continuity(c):
    if not isinstance(c, dict) or not isinstance(c.get('saved'), str):
        return None
    out = {'saved': c['saved'][:40]}
    for k, n in (('ident', 200), ('kind', 10), ('driver', 60)):
        v = c.get(k)
        out[k] = v[:n] if isinstance(v, str) else None
    for k in ('strategy', 'memory'):
        v = c.get(k)
        out[k] = [str(x)[:120] if x is not None else '' for x in v][:3] if isinstance(v, list) else None
    recent = c.get('recent')
    if not isinstance(recent, list):
        recent = []
    out['recent'] = [{'at': _clip(r.get('at'), 40), 'intent': _clip(r.get('intent'), 20), 'title': _clip(r.get('title'), 160)}
                     for r in recent if isinstance(r, dict)][-MAX_RECENT:]
    return out


def _locked(method):
    """One writer at a time: the chat's worker thread and «Limpiar» on the GUI thread (held for a small write)."""
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return run


class DriverMemory:
    """The conversation's own store. `path` None keeps everything in memory only (tests, the read-only tool)."""

    def __init__(self, path=MEMORY_PATH):
        self.path = Path(path) if path else None
        self._lock = threading.RLock()
        self.error = None
        self.data = self._load()

    # -- file ------------------------------------------------------------------------------------------------------
    def _load(self):
        if self.path is None or not self.path.exists():
            return _empty()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise ValueError('too_large')
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(raw, dict) or raw.get('version') != VERSION:
                raise ValueError('format')
            raw_items = raw.get('items', [])
            raw_continuity = raw.get('continuity', {})
            if not isinstance(raw_items, list) or not isinstance(raw_continuity, dict):
                raise ValueError('format')
        except (OSError, ValueError, UnicodeError) as exc:
            self.error = 'too_large' if str(exc) == 'too_large' else 'unreadable'
            return _empty()
        items = []
        cont = {}
        # Read the valid subset, but never silently overwrite fields rejected
        # while loading. Unknown keys and normal retention caps are not errors.
        for value in raw_items:
            item = _valid_item(value)
            if item is None or ('demo' in value and not isinstance(value['demo'], bool)):
                self.error = 'unreadable'
            elif len(items) < MAX_ITEMS:
                items.append(item)
        for mode in ('real', 'demo'):
            if mode not in raw_continuity:
                continue
            value = raw_continuity[mode]
            state = _valid_continuity(value)
            if state is None:
                self.error = 'unreadable'
                continue
            for key, expected in (('ident', str), ('kind', str), ('driver', str),
                                  ('strategy', list), ('memory', list)):
                if value.get(key) is not None and not isinstance(value[key], expected):
                    self.error = 'unreadable'
            raw_recent = value.get('recent', [])
            if not isinstance(raw_recent, list) or any(
                not isinstance(topic, dict) or any(
                    key in topic and not isinstance(topic[key], str)
                    for key in ('at', 'intent', 'title')
                ) for topic in raw_recent
            ):
                self.error = 'unreadable'
            cont[mode] = state
        return {'version': VERSION, 'items': items, 'continuity': cont}

    @property
    def _locked_out(self):
        """The file holds something this version could not read: never overwrite it. A write that failed (disk full,
        file in use) is not that: the next change tries again."""
        return self.error not in (None, 'unwritable')

    def _commit(self, data):
        """Under the writer lock, persist a candidate before publishing it to readers."""
        if self._locked_out:
            return False
        if self.path is not None:
            from stintoryx.core.json_store import write_json
            try:
                write_json(self.path, data)
            except OSError:
                self.error = 'unwritable'
                return False
        self.error = None
        self.data = data
        return True

    def _replace_item(self, previous, item):
        items = [item if entry is previous else entry for entry in self.data['items']]
        return self._commit(dict(self.data, items=items))

    # -- items -----------------------------------------------------------------------------------------------------
    def items(self, demo, kind=None):
        return [i for i in self.data['items'] if i['demo'] == bool(demo) and (kind is None or i['kind'] == kind)]

    def preference(self, key, demo):
        return next((i['value'] for i in self.items(demo, 'preference') if i['key'] == key), None)

    @_locked
    def set_preference(self, key, value, said, demo):
        """Declare (or replace) one preference. Returns (item, previous value) or (None, None) when invalid."""
        if self._locked_out:
            return None, None
        cand = _valid_item({'id': 'x', 'kind': 'preference', 'key': key, 'value': value, 'text': said})
        if cand is None:
            return None, None
        old = next((i for i in self.items(demo, 'preference') if i['key'] == key), None)
        if old is not None:
            prev = old['value']
            new = dict(old, value=cand['value'], text=cand['text'], updated=_now())
            return (new, prev) if self._replace_item(old, new) else (None, None)
        item = dict(cand, id=self._new_id(), demo=bool(demo), created=_now(), updated=_now())
        if not self._room():
            return None, None
        data = dict(self.data, items=[*self.data['items'], item])
        return (item, None) if self._commit(data) else (None, None)

    @_locked
    def add_note(self, text, demo):
        if self._locked_out:
            return None
        cand = _valid_item({'id': 'x', 'kind': 'note', 'text': text})
        if cand is None or not self._room():
            return None
        same = next((i for i in self.items(demo, 'note') if i['text'].casefold() == cand['text'].casefold()), None)
        if same is not None:
            return same                     # said twice: one note
        item = dict(cand, id=self._new_id(), demo=bool(demo), created=_now(), updated=_now())
        data = dict(self.data, items=[*self.data['items'], item])
        return item if self._commit(data) else None

    @_locked
    def update_note(self, item_id, text, demo):
        if self._locked_out:
            return None
        item = next((i for i in self.items(demo, 'note') if i['id'] == item_id), None)
        new = _clip(text, MAX_TEXT)
        if item is None or not new:
            return None
        candidate = dict(item, text=new, updated=_now())
        return candidate if self._replace_item(item, candidate) else None

    @_locked
    def remove(self, item_ids, demo):
        if self._locked_out:
            return 0
        ids = set(item_ids)
        keep = [i for i in self.data['items'] if not (i['demo'] == bool(demo) and i['id'] in ids)]
        gone = len(self.data['items']) - len(keep)
        return gone if gone and self._commit(dict(self.data, items=keep)) else 0

    @_locked
    def wipe(self, demo):
        """Every item and the continuity of ONE mode (the other mode is never touched)."""
        if self._locked_out:
            return 0
        keep = [i for i in self.data['items'] if i['demo'] != bool(demo)]
        gone = len(self.data['items']) - len(keep)
        continuity = dict(self.data['continuity'])
        previous = continuity.pop(_mode(demo), None)
        if not gone and previous is None:
            return 0
        return gone if self._commit(dict(self.data, items=keep, continuity=continuity)) else 0

    def _room(self):
        return len(self.data['items']) < MAX_ITEMS

    def _new_id(self):
        used = {i['id'] for i in self.data['items']}
        while True:
            k = secrets.token_hex(3)
            if k not in used:
                return k

    # -- continuity --------------------------------------------------------------------------------------------------
    def continuity(self, demo, now=None):
        """The last conversation's context of this mode, if it is recent enough; None otherwise."""
        c = self.data['continuity'].get(_mode(demo))
        if not c:
            return None
        try:
            saved = datetime.fromisoformat(c['saved'])
        except ValueError:
            return None
        now = now or datetime.now(timezone.utc)
        if saved.utcoffset() is None or now.utcoffset() is None:
            return None
        return c if timedelta(0) <= now - saved <= timedelta(hours=CONTINUITY_HOURS) else None

    @_locked
    def save_continuity(self, demo, state, topic=None):
        """`state`: {'ident', 'kind', 'strategy', 'memory', 'driver'}; `topic`: {'intent', 'title'} of the answer."""
        if self._locked_out:
            return False
        mode = _mode(demo)
        old = self.data['continuity'].get(mode) or {}
        recent = list(old.get('recent') or ())
        if topic and topic.get('title'):
            if not recent or recent[-1].get('title') != topic['title']:
                recent.append({'at': _now(), 'intent': topic.get('intent') or '', 'title': topic['title']})
        c = _valid_continuity(dict(state, saved=_now(), recent=recent))
        if c == {k: v for k, v in old.items()} or c is None:
            return False
        continuity = dict(self.data['continuity'])
        continuity[mode] = c
        return self._commit(dict(self.data, continuity=continuity))

    @_locked
    def clear_continuity(self, demo):
        if self._locked_out:
            return None
        continuity = dict(self.data['continuity'])
        if continuity.pop(_mode(demo), None) is not None:
            self._commit(dict(self.data, continuity=continuity))

