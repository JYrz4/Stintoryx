"""Stintoryx — ai/secret_resolver.py

SecretResolver: gestión de API keys via env vars.
NUNCA loguear el valor de la key.
"""
import os
from typing import Optional

class SecretResolver:
    def __init__(self, env: dict = None) -> None:
        self._env = env if env is not None else dict(os.environ)
    def exists(self, env_name: str) -> bool:
        return bool(self._env.get(env_name, "").strip())
    def get(self, env_name: str) -> Optional[str]:
        v = self._env.get(env_name, "").strip()
        return v or None
    def snapshot(self, env_names: list) -> dict:
        """Devuelve {env_name: bool} — presencia solo, NO valores."""
        return {name: self.exists(name) for name in env_names}
