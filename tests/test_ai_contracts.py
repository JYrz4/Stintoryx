"""Tests for ai/contracts.py — provider-independent dataclasses.

Cobertura:
- AIMessage creation + to_dict
- AIToolCall creation + to_dict
- AIUsage defaults + to_dict
- AIRequest building + to_dict
- AIResponse to_dict (incl. with tool calls)
- ProviderCapabilities defaults + to_dict
- AIResponse.to_json (no secrets leak)
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from stintoryx.ai.contracts import (
    AIMessage,
    AIRequest,
    AIResponse,
    AIToolCall,
    AIUsage,
    ProviderCapabilities,
)


def test_ai_message_creation_and_to_dict():
    m = AIMessage(role="user", content="hello")
    assert m.role == "user"
    assert m.content == "hello"
    d = m.to_dict()
    assert d == {"role": "user", "content": "hello"}
    print("  OK — AIMessage creation + to_dict")


def test_ai_tool_call_creation_and_to_dict():
    tc = AIToolCall(id="call_1", name="open_app", arguments={"name": "notepad"})
    assert tc.id == "call_1"
    assert tc.name == "open_app"
    assert tc.arguments == {"name": "notepad"}
    d = tc.to_dict()
    assert d["id"] == "call_1"
    assert d["name"] == "open_app"
    assert d["arguments"] == {"name": "notepad"}
    print("  OK — AIToolCall creation + to_dict")


def test_ai_usage_defaults_and_to_dict():
    u = AIUsage()
    assert u.input_tokens is None
    assert u.output_tokens is None
    u2 = AIUsage(input_tokens=10, output_tokens=20)
    assert u2.input_tokens == 10
    assert u2.output_tokens == 20
    d = u2.to_dict()
    assert d == {"input_tokens": 10, "output_tokens": 20}
    print("  OK — AIUsage defaults + to_dict")


def test_ai_request_and_capabilities_and_response_to_dict():
    msgs = [
        AIMessage(role="user", content="hi"),
        AIMessage(role="assistant", content="hello"),
    ]
    req = AIRequest(
        messages=msgs,
        system_prompt="You are JARVIS.",
        preferred_provider="openai",
        preferred_model="gpt-4o-mini",
    )
    d = req.to_dict()
    assert d["system_prompt"] == "You are JARVIS."
    assert d["preferred_provider"] == "openai"
    assert d["preferred_model"] == "gpt-4o-mini"
    assert len(d["messages"]) == 2
    assert d["messages"][0] == {"role": "user", "content": "hi"}

    caps = ProviderCapabilities()
    assert caps.text is True
    assert caps.tools is False
    assert caps.local is False
    cd = caps.to_dict()
    assert cd["text"] is True
    assert cd["tools"] is False

    resp = AIResponse(
        text="hello there",
        provider="openai",
        model="gpt-4o-mini",
        tool_calls=[AIToolCall(id="c1", name="x", arguments={"a": 1})],
        usage=AIUsage(input_tokens=5, output_tokens=3),
        finish_reason="stop",
    )
    rd = resp.to_dict()
    assert rd["text"] == "hello there"
    assert rd["provider"] == "openai"
    assert rd["model"] == "gpt-4o-mini"
    assert len(rd["tool_calls"]) == 1
    assert rd["tool_calls"][0]["name"] == "x"
    assert rd["usage"] == {"input_tokens": 5, "output_tokens": 3}
    assert rd["finish_reason"] == "stop"
    print("  OK — AIRequest + ProviderCapabilities + AIResponse.to_dict")


def test_ai_response_to_json_no_secrets():
    """to_json must never carry secrets. AIResponse has no secret fields
    by construction — verify by parsing the JSON and checking keys.
    """
    resp = AIResponse(
        text="hello",
        provider="openai",
        model="gpt-4o-mini",
        tool_calls=[],
        usage=AIUsage(input_tokens=1, output_tokens=1),
        finish_reason="stop",
    )
    raw = resp.to_json()
    parsed = json.loads(raw)
    # There must be NO key that looks secret.
    for forbidden in ("api_key", "apikey", "secret", "token", "password"):
        assert forbidden not in parsed, f"forbidden key {forbidden!r} in response JSON"
    assert parsed["text"] == "hello"
    assert parsed["provider"] == "openai"
    print("  OK — AIResponse.to_json contains no secret keys")


if __name__ == "__main__":
    print("=== AI contracts tests ===")
    test_ai_message_creation_and_to_dict()
    test_ai_tool_call_creation_and_to_dict()
    test_ai_usage_defaults_and_to_dict()
    test_ai_request_and_capabilities_and_response_to_dict()
    test_ai_response_to_json_no_secrets()
    print("\nTodos los tests de AI contracts pasaron.")
