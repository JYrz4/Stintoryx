"""Stintoryx — ai/contracts.py

Contratos internos de AI. NO devolver objetos del SDK directamente.
Todos los modelos son dataclasses plain Python.

Provider != Agent Role. Los providers son backends intercambiables.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(frozen=True)
class AIImage:
    """Ephemeral image attachment for one AI request.

    Image bytes are deliberately excluded from generic serialization/logging.
    """
    data: bytes
    mime_type: str = "image/jpeg"

    def to_metadata(self) -> dict:
        return {"mime_type": self.mime_type, "data_size": len(self.data)}


@dataclass
class AIMessage:
    """Mensaje en la conversación."""
    role: str  # "user" | "assistant" | "system"
    content: str
    images: Optional[list[AIImage]] = None

    def to_dict(self) -> dict:
        # Never serialize image bytes through the generic/logging path.
        return {"role": self.role, "content": self.content}


@dataclass
class AIToolCall:
    """Tool call devuelto por el modelo."""
    id: str
    name: str
    arguments: Any

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "arguments": self.arguments}


@dataclass
class AIUsage:
    """Uso de tokens."""
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None

    def to_dict(self) -> dict:
        d = {}
        if self.input_tokens is not None:
            d["input_tokens"] = self.input_tokens
        if self.output_tokens is not None:
            d["output_tokens"] = self.output_tokens
        return d


@dataclass
class ProviderCapabilities:
    """Capacidades del provider."""
    text: bool = True
    tools: bool = False
    streaming: bool = False
    vision: bool = False
    local: bool = False

    def to_dict(self) -> dict:
        return {"text": self.text, "tools": self.tools, "streaming": self.streaming,
                "vision": self.vision, "local": self.local}


@dataclass
class AIRequest:
    """Request al AI Router."""
    messages: list  # list[AIMessage]
    system_prompt: Optional[str] = None
    preferred_provider: Optional[str] = None
    preferred_model: Optional[str] = None
    metadata: Optional[dict] = None  # routing hints (task_type, etc.)
    # V0.6.2 (D-100): unique routing request id; propagated by AIRouter
    # into the resulting AIResponse so the learning layer can correlate
    # outcomes with feedback. UUIDv4 hex; no PII.
    routing_request_id: Optional[str] = None

    def to_dict(self) -> dict:
        d = {
            "messages": [m.to_dict() if isinstance(m, AIMessage) else m for m in self.messages],
            "system_prompt": self.system_prompt,
            "preferred_provider": self.preferred_provider,
            "preferred_model": self.preferred_model,
            "routing_request_id": self.routing_request_id,
        }
        if self.metadata:
            d["metadata"] = self.metadata
        return d


@dataclass
class AIResponse:
    """Response normalizado del provider."""
    text: str
    provider: str
    model: str
    tool_calls: list = field(default_factory=list)  # list[AIToolCall]
    usage: Optional[AIUsage] = None
    finish_reason: Optional[str] = None
    metadata: Optional[dict] = None  # provider-specific metadata (upstream provider, routing, etc.)
    # V0.6.2 (D-100): unique routing request id for outcome correlation.
    # The AIRoutingCoordinator sets this BEFORE calling AIRouter.generate()
    # so even an error response can be tracked back to the same routing
    # decision. UUIDv4 hex; contains NO user content.
    routing_request_id: Optional[str] = None

    def to_dict(self) -> dict:
        d = {
            "text": self.text,
            "provider": self.provider,
            "model": self.model,
            "tool_calls": [tc.to_dict() if isinstance(tc, AIToolCall) else tc for tc in self.tool_calls],
            "usage": self.usage.to_dict() if self.usage else None,
            "finish_reason": self.finish_reason,
            "routing_request_id": self.routing_request_id,
        }
        if self.metadata:
            d["metadata"] = self.metadata
        return d

    def to_json(self) -> str:
        """JSON serialization. No secrets."""
        import json
        return json.dumps(self.to_dict())
