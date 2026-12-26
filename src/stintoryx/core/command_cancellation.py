"""Cooperative command scope; cancellation must escape adapter error fallbacks."""
from contextlib import contextmanager, nullcontext
import threading
import time

_local = threading.local()


class CommandCancelled(BaseException):
    """Control flow like asyncio.CancelledError, not a provider failure to retry."""


def current_scope():
    return getattr(_local, "scope", None)


def checkpoint():
    scope = current_scope()
    if scope is not None:
        event, deadline = scope
        if event.is_set() or time.monotonic() >= deadline:
            raise CommandCancelled()


@contextmanager
def command_scope(event, budget_s=120.0, commit_lock=None):
    previous = current_scope()
    previous_lock = getattr(_local, "commit_lock", None)
    _local.scope = (event, time.monotonic() + budget_s)
    _local.commit_lock = commit_lock
    try:
        checkpoint()
        yield
        checkpoint()
    finally:
        _local.scope = previous
        _local.commit_lock = previous_lock


@contextmanager
def command_commit():
    """Gate short in-memory updates against close; never hold across I/O."""
    with getattr(_local, "commit_lock", None) or nullcontext():
        checkpoint()
        yield


def cancellable_wait(seconds):
    scope = current_scope()
    if scope is None:
        time.sleep(seconds)
    else:
        scope[0].wait(max(0, min(seconds, scope[1] - time.monotonic())))
        checkpoint()
