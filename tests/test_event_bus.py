"""Tests para core/event_bus.py — independientes de Qt."""

from __future__ import annotations

import sys
import os
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from stintoryx.core.event_bus import EventBus


def test_subscribe_publish_basic():
    """Subscribe + publish entrega el payload al callback."""
    bus = EventBus()
    received = []
    bus.subscribe("test.event", lambda p: received.append(p))
    bus.publish("test.event", {"text": "hola"})
    assert received == [{"text": "hola"}], f"got {received}"
    print("  OK — subscribe + publish básico")


def test_publish_no_subscribers():
    """Publish sin suscriptores no rompe."""
    bus = EventBus()
    bus.publish("orphan.event", "payload")
    assert bus.publish_count == 1
    assert bus.last_event == "orphan.event"
    print("  OK — publish sin suscriptores")


def test_unsubscribe():
    """Unsubscribe detiene la entrega."""
    bus = EventBus()
    received = []
    cb = lambda p: received.append(p)
    bus.subscribe("test.event", cb)
    bus.publish("test.event", "first")
    assert received == ["first"]
    removed = bus.unsubscribe("test.event", cb)
    assert removed is True
    bus.publish("test.event", "second")
    assert received == ["first"], f"no debería recibir tras unsubscribe: {received}"
    print("  OK — unsubscribe")


def test_unsubscribe_not_subscribed():
    """Unsubscribe de callback no suscrito devuelve False."""
    bus = EventBus()
    removed = bus.unsubscribe("x", lambda p: None)
    assert removed is False
    print("  OK — unsubscribe de no suscrito")


def test_multiple_subscribers():
    """Múltiples suscriptores al mismo evento reciben en orden de suscripción."""
    bus = EventBus()
    calls = []
    bus.subscribe("ev", lambda p: calls.append(("A", p)))
    bus.subscribe("ev", lambda p: calls.append(("B", p)))
    bus.subscribe("ev", lambda p: calls.append(("C", p)))
    bus.publish("ev", 42)
    assert calls == [("A", 42), ("B", 42), ("C", 42)], f"got {calls}"
    print("  OK — múltiples suscriptores en orden")


def test_subscribe_idempotent():
    """Suscribir el mismo callback dos veces no duplica entrega."""
    bus = EventBus()
    received = []
    cb = lambda p: received.append(p)
    bus.subscribe("ev", cb)
    bus.subscribe("ev", cb)  # duplicado
    assert bus.subscriber_count("ev") == 1
    bus.publish("ev", "x")
    assert received == ["x"]
    print("  OK — subscribe idempotente")


def test_callback_exception_does_not_break_chain():
    """Si un callback lanza, los siguientes se ejecutan igualmente."""
    bus = EventBus()
    received = []

    def bad(_p):
        raise RuntimeError("boom")

    bus.subscribe("ev", bad)
    bus.subscribe("ev", lambda p: received.append(p))
    bus.publish("ev", "payload")
    assert received == ["payload"], f"segundo callback no recibió: {received}"
    print("  OK — excepción en callback no rompe cadena")


def test_payload_none_default():
    """Si no se pasa payload, el callback recibe None."""
    bus = EventBus()
    received = []
    bus.subscribe("ev", lambda p: received.append(p))
    bus.publish("ev")
    assert received == [None]
    print("  OK — payload None por defecto")


def test_thread_safe_concurrent_publish():
    """Múltiples threads publicando concurrentemente: no se pierden eventos."""
    bus = EventBus()
    counter = {"n": 0}
    lock = threading.Lock()

    def cb(_p):
        with lock:
            counter["n"] += 1

    bus.subscribe("ev", cb)

    N_THREADS = 8
    N_PER_THREAD = 100
    threads = []
    for _ in range(N_THREADS):
        t = threading.Thread(
            target=lambda: [bus.publish("ev", i) for i in range(N_PER_THREAD)]
        )
        threads.append(t)

    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)

    assert counter["n"] == N_THREADS * N_PER_THREAD, \
        f"perdidos: esperado {N_THREADS * N_PER_THREAD}, got {counter['n']}"
    print(f"  OK — thread-safe ({N_THREADS}x{N_PER_THREAD} = {counter['n']} publicaciones)")


def test_clear():
    """Clear vacía suscriptores y stats."""
    bus = EventBus()
    bus.subscribe("ev", lambda p: None)
    bus.publish("ev", 1)
    assert bus.subscriber_count("ev") == 1
    bus.clear()
    assert bus.subscriber_count("ev") == 0
    assert bus.publish_count == 0
    assert bus.last_event is None
    print("  OK — clear")


def test_reentrant_publish():
    """Un callback puede publicar otro evento sin deadlock."""
    bus = EventBus()
    sequence = []

    def cb(p):
        sequence.append(("outer", p))
        # Publicar otro evento desde dentro del callback
        bus.publish("ev.inner", p)

    def cb_inner(p):
        sequence.append(("inner", p))

    bus.subscribe("ev", cb)
    bus.subscribe("ev.inner", cb_inner)
    bus.publish("ev", 42)

    # Ambos callbacks deben haberse ejecutado, sin deadlock
    assert ("outer", 42) in sequence
    assert ("inner", 42) in sequence
    print("  OK — publish reentrant sin deadlock")


def test_invalid_callback_type():
    """subscribe rechaza no-callable."""
    bus = EventBus()
    try:
        bus.subscribe("ev", "not a callable")
        assert False, "debería lanzar TypeError"
    except TypeError as e:
        assert "callable" in str(e).lower()
    print("  OK — subscribe rechaza no-callable")


if __name__ == "__main__":
    print("=== EventBus tests ===")
    test_subscribe_publish_basic()
    test_publish_no_subscribers()
    test_unsubscribe()
    test_unsubscribe_not_subscribed()
    test_multiple_subscribers()
    test_subscribe_idempotent()
    test_callback_exception_does_not_break_chain()
    test_payload_none_default()
    test_thread_safe_concurrent_publish()
    test_clear()
    test_reentrant_publish()
    test_invalid_callback_type()
    print("\nTodos los tests de EventBus pasaron.")
