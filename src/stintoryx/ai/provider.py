"""Stintoryx — ai/provider.py

Base abstracta para AI providers. No Qt, no EventBus, no AppState.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from .contracts import AIRequest, AIResponse, ProviderCapabilities

class AIProvider(ABC):
    name: str = "base"
    @abstractmethod
    def is_available(self) -> bool: ...
    @abstractmethod
    def is_configured(self) -> bool: ...
    @abstractmethod
    def capabilities(self) -> ProviderCapabilities: ...
    @abstractmethod
    def generate(self, request: AIRequest) -> AIResponse: ...
